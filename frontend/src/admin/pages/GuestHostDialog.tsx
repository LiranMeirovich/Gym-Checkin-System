// Naming, changing or removing the host of a guest on single entry, for the
// owner and managers, until that month's report is approved (decision 0074;
// app/core/guest_host_edits.py decides). Opened from the customer page's
// plan history. The name is free text and goes out with the report.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, type Schemas } from "../backend/client";
import { Field } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { formatMonth } from "../prices";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
// The staff dialog's look, the same as the check-in's.
import dialog from "./CheckInDialog.module.css";

type Refusal = Schemas["GuestHostRefused"]["error"];

// app/core/guest_hosts.py has the same limit.
export const HOST_NAME_MAX_LENGTH = 60;

const REFUSALS: Record<Refusal, string> = {
  report_approved: "הדוח של החודש הזה כבר אושר, ואי אפשר לשנות בו את המארח/ת.",
  choice_replaced: "המסלול כבר שונה מאז שהדף נפתח. סגרו ונסו שוב.",
  not_single_entry: "רק לכניסה חד פעמית יש מארח/ת.",
};

export function GuestHostDialog({
  customerId,
  name,
  choice,
  onSaved,
  onRefused,
  onClose,
}: {
  customerId: number;
  /** The guest's own name. */
  name: string;
  choice: Schemas["PlanChoiceRow"];
  onSaved: (saved: Schemas["GuestHostSaved"]) => void;
  /** Refused because the page is out of date: read it again. */
  onRefused: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [host, setHost] = useState(choice.host_name ?? "");
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The page changed under the dialog: only closing it is left.
  const [outdated, setOutdated] = useState(false);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    // Development runs effects twice (see CheckInDialog).
    const element = ref.current;
    if (element && !element.open) element.showModal();
  }, []);
  const close = () => ref.current?.close();

  async function send(host_name: string | null) {
    setSending(true);
    setError(null);
    try {
      const { data, error: refused } = await api.POST(
        "/api/customers/{customer_id}/plan/host",
        {
          params: { path: { customer_id: customerId } },
          body: { choice_id: choice.id, host_name },
        },
      );
      if (data) {
        onSaved(data);
        close();
      } else if (refused && "error" in refused) {
        setError(REFUSALS[refused.error]);
        setOutdated(true);
        onRefused();
      } else {
        setError("השמירה נכשלה. נסו שוב.");
      }
    } catch {
      setError(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    const typed = host.trim();
    setMissing(typed === "");
    if (typed !== "") void send(typed);
  }

  return (
    // Escape closes a modal dialog; onClose tells React.
    <dialog ref={ref} onClose={onClose} className={dialog.dialog}>
      <h2 className={dialog.title}>
        כניסת אורח, {formatMonth(choice.start_month)}
        <span className={dialog.who}>{name}</span>
      </h2>
      <form onSubmit={save} autoComplete="off" noValidate>
        <div className={dialog.body}>
          <Field
            id="guest-host"
            label="אורח של"
            error={missing && "יש למלא את שם המארח/ת."}
          >
            <input
              id="guest-host"
              maxLength={HOST_NAME_MAX_LENGTH}
              value={host}
              disabled={outdated}
              onChange={(event) => setHost(event.target.value)}
            />
          </Field>
          {error && <p role="alert">{error}</p>}
          {!outdated && (
            <div className={ui.buttons}>
              <button type="submit" disabled={sending}>
                שמירה
              </button>
              {choice.host_name !== null && (
                <button
                  type="button"
                  className={ui.quiet}
                  disabled={sending}
                  onClick={() => void send(null)}
                >
                  הסרת המארח/ת
                </button>
              )}
            </div>
          )}
        </div>
        <div className={dialog.footer}>
          <button type="button" onClick={close}>
            {outdated ? "סגירה" : "ביטול"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
