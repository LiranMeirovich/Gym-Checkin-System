// The customer page's latest check-ins, newest first: the day and time
// (decision 0037). Who checked someone in at the desk is in the activity
// log, not here. A check-in from the dialog refreshes it.
//
// A cancelled check-in stays in the list, marked "בוטלה". The owner and
// managers cancel a check-in made by mistake from here (requested change
// 7): the server marks which rows they may cancel (`cancellable`), the
// browser asks to confirm, since a cancellation can't be undone, and the
// visit then counts nowhere. If that month's report was already prepared,
// the section says to prepare it again before sending.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import {
  CUSTOMER_LIST_KEY,
  checkinsKey,
  formatDate,
  formatTime,
  planKey,
  type Customer,
} from "../customers";
import { formatMonth } from "../../shared/plans";
import { StatusBadge } from "../../shared/Status";
import {
  NoConnection,
  NO_CONNECTION_TRY_AGAIN,
} from "../../shared/NoConnection";
import ui from "../layout/ui.module.css";

type Entry = Schemas["CheckInHistoryEntry"];
type Refusal = Schemas["CheckInCancelRefused"]["error"];

const REFUSALS: Record<Refusal, string> = {
  already_cancelled: "הכניסה כבר בוטלה.",
  too_old: "אפשר לבטל רק כניסות מהחודש הזה ומהחודש הקודם.",
  report_sent: "הדוח של החודש הזה כבר אושר ונשלח, ולכן אי אפשר לבטל את הכניסה.",
};

async function fetchCheckins(id: number) {
  const { data, response } = await api.GET(
    "/api/customers/{customer_id}/checkins",
    { params: { path: { customer_id: id } } },
  );
  if (data) return data.checkins;
  throw new Error(
    `GET /api/customers/${id}/checkins failed: ${response.status}`,
  );
}

export function CustomerCheckins({ customer }: { customer: Customer }) {
  const queryClient = useQueryClient();
  const { data, isPending, isError } = useQuery({
    queryKey: checkinsKey(customer.id),
    queryFn: () => fetchCheckins(customer.id),
  });
  const [message, setMessage] = useState<string | null>(null);
  const [regenerate, setRegenerate] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const anyCancellable = data?.some((checkin) => checkin.cancellable) ?? false;

  async function cancel(checkin: Entry) {
    const when = `${formatDate(checkin.checked_in_at)} בשעה ${formatTime(checkin.checked_in_at)}`;
    if (!window.confirm(`לבטל את הכניסה מ־${when}? אי אפשר להחזיר אותה.`)) {
      return;
    }
    setSending(true);
    setMessage(null);
    setRegenerate(null);
    try {
      const { data: answer, error } = await api.POST(
        "/api/checkins/{checkin_id}/cancel",
        { params: { path: { checkin_id: checkin.id } } },
      );
      if (answer) {
        setMessage("הכניסה בוטלה.");
        setRegenerate(answer.report_to_regenerate);
      } else if (error && "error" in error) {
        setMessage(REFUSALS[error.error]);
      } else {
        setMessage("הביטול נכשל. נסו שוב.");
      }
      // The list, the card's entries and the last visit may have changed.
      void queryClient.invalidateQueries({
        queryKey: checkinsKey(customer.id),
      });
      void queryClient.invalidateQueries({ queryKey: planKey(customer.id) });
      void queryClient.invalidateQueries({ queryKey: CUSTOMER_LIST_KEY });
    } catch {
      setMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  return (
    <section className={ui.panel}>
      <h2>כניסות אחרונות</h2>
      {message && <p role="status">{message}</p>}
      {regenerate && (
        <p role="alert">
          הדוח של {formatMonth(regenerate)} כבר הוכן: יש להכין אותו מחדש לפני
          השליחה.
        </p>
      )}
      {isPending ? null : isError ? (
        <NoConnection />
      ) : data.length === 0 ? (
        <p className={ui.muted}>עדיין אין כניסות.</p>
      ) : (
        <div className={ui.flushTable}>
          <table>
            <thead>
              <tr>
                <th>תאריך</th>
                <th>שעה</th>
                <th>
                  <span className="visually-hidden">מצב</span>
                </th>
                {anyCancellable && (
                  <th className={ui.rowAction}>
                    <span className="visually-hidden">ביטול</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {data.map((checkin) => (
                <tr key={checkin.id}>
                  <td>{formatDate(checkin.checked_in_at)}</td>
                  <td>{formatTime(checkin.checked_in_at)}</td>
                  <td>
                    {checkin.cancelled_at && (
                      <StatusBadge tone="stop">בוטלה</StatusBadge>
                    )}
                  </td>
                  {anyCancellable && (
                    <td className={ui.rowAction}>
                      {checkin.cancellable && (
                        <button
                          type="button"
                          onClick={() => void cancel(checkin)}
                          disabled={sending}
                        >
                          ביטול
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
