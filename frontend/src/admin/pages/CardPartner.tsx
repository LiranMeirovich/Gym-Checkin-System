// Sharing the customer's active punch card with one partner (decision
// 0057): on the buyer's page, the manager or owner picks a partner from a
// search, or removes one who hasn't used the card yet. Who may be linked is
// the server's call; this only shows its answer.
import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { formatPhone, planKey } from "../customers";
import { Field } from "../layout/ui";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import ui from "../layout/ui.module.css";
import styles from "./CustomerPlan.module.css";

type PunchCard = Schemas["PunchCardRow"];
type Person = Schemas["CustomerName"];

const REFUSALS: Record<string, string> = {
  card_not_active: "הכרטיסייה כבר לא פעילה: נגמרו הכניסות או שפג תוקפה.",
  card_has_partner: "לכרטיסייה כבר יש שותף. מוצג המצב העדכני.",
  partner_is_buyer: "אי אפשר לשתף את הכרטיסייה עם מי שקנה אותה.",
  partner_inactive: "הלקוח שנבחר לא פעיל.",
  partner_has_card: "ללקוח שנבחר כבר יש כרטיסייה פעילה, משלו או משותפת.",
  partner_has_monthly: "ללקוח שנבחר יש מסלול חופשי חודשי החודש.",
  no_partner: "לכרטיסייה כבר אין שותף. מוצג המצב העדכני.",
  partner_used_card:
    "השותף כבר נכנס עם הכרטיסייה, ולכן אי אפשר להסיר אותו. מוצג המצב העדכני.",
};

// Refusals after which the page was out of date: show what's there now.
const STALE = new Set(["card_has_partner", "no_partner", "partner_used_card"]);

/** Shown under the buyer's active card, to staff who may share it. */
export function CardPartner({
  customerId,
  card,
  onMessage,
}: {
  customerId: number;
  card: PunchCard;
  onMessage: (message: string | null) => void;
}) {
  const queryClient = useQueryClient();
  const [picking, setPicking] = useState(false);
  const [confirmingRemoval, setConfirmingRemoval] = useState(false);
  const [sending, setSending] = useState(false);

  async function save(
    send: () => Promise<{ data?: Schemas["PlanStatus"]; error?: object }>,
    // The other customer whose page shows the card too.
    partnerId: number,
  ): Promise<boolean> {
    setSending(true);
    onMessage(null);
    try {
      const { data, error } = await send();
      void queryClient.invalidateQueries({ queryKey: planKey(partnerId) });
      if (data) {
        queryClient.setQueryData(planKey(customerId), data);
        setPicking(false);
        setConfirmingRemoval(false);
        return true;
      }
      const code =
        error && "error" in error && typeof error.error === "string"
          ? error.error
          : undefined;
      onMessage((code && REFUSALS[code]) || "השמירה נכשלה. נסו שוב.");
      if (code && STALE.has(code)) {
        void queryClient.invalidateQueries({ queryKey: planKey(customerId) });
      }
    } catch {
      onMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
    return false;
  }

  function link(partner: Person) {
    return save(
      () =>
        api.POST("/api/punch-cards/{card_id}/partner", {
          params: { path: { card_id: card.id } },
          body: { customer_id: partner.id },
        }),
      partner.id,
    );
  }

  function remove(partner: Person) {
    return save(
      () =>
        api.POST("/api/punch-cards/{card_id}/partner/removal", {
          params: { path: { card_id: card.id } },
        }),
      partner.id,
    );
  }

  const partner = card.partner;
  if (partner) {
    if (!card.partner_removable) {
      return (
        <p className={ui.note}>
          השותף כבר נכנס עם הכרטיסייה, ולכן השיתוף קבוע עד שהיא נגמרת.
        </p>
      );
    }
    return confirmingRemoval ? (
      <div className={ui.buttons}>
        <span>
          להסיר את {partner.first_name} {partner.last_name} מהכרטיסייה?
        </span>
        <button
          type="button"
          className={styles.danger}
          disabled={sending}
          onClick={() => void remove(partner)}
        >
          כן, להסיר
        </button>
        <button type="button" onClick={() => setConfirmingRemoval(false)}>
          לא
        </button>
      </div>
    ) : (
      <div className={ui.buttons}>
        <button type="button" onClick={() => setConfirmingRemoval(true)}>
          הסרת השותף
        </button>
        <span className={ui.muted}>
          אפשר להסיר רק לפני שהשותף נכנס עם הכרטיסייה.
        </span>
      </div>
    );
  }
  if (!picking) {
    return (
      <div className={ui.buttons}>
        <button type="button" onClick={() => setPicking(true)}>
          שיתוף הכרטיסייה עם שותף
        </button>
      </div>
    );
  }
  return (
    <PartnerPicker
      buyerId={customerId}
      sending={sending}
      onPick={link}
      onCancel={() => setPicking(false)}
    />
  );
}

/** A search over active customers, then "share with X?" for the one
 * picked. */
function PartnerPicker({
  buyerId,
  sending,
  onPick,
  onCancel,
}: {
  buyerId: number;
  sending: boolean;
  // Whether it was linked; a refusal goes back to the results.
  onPick: (partner: Person) => Promise<boolean>;
  onCancel: () => void;
}) {
  const [text, setText] = useState("");
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState<Person | null>(null);
  const found = useQuery({
    queryKey: ["customers", "partner-search", search],
    queryFn: async () => {
      const { data, response } = await api.GET("/api/customers", {
        params: { query: { q: search } },
      });
      if (data) return data;
      throw new Error(`GET /api/customers failed: ${response.status}`);
    },
    enabled: search !== "",
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setChosen(null);
    setSearch(text.trim());
  }

  if (chosen) {
    return (
      <div className={ui.buttons}>
        <span>
          לשתף את הכרטיסייה עם {chosen.first_name} {chosen.last_name}? הכניסות
          שלו ייספרו מהכרטיסייה.
        </span>
        <button
          type="button"
          className={ui.primary}
          disabled={sending}
          onClick={() =>
            void onPick(chosen).then((linked) => {
              if (!linked) setChosen(null);
            })
          }
        >
          כן, לשתף
        </button>
        <button type="button" onClick={() => setChosen(null)}>
          לא
        </button>
      </div>
    );
  }

  const rows = (found.data?.customers ?? []).filter((c) => c.id !== buyerId);
  return (
    <div className={ui.subsection}>
      <form onSubmit={submit} className={ui.form}>
        <Field id="partner-search" label="חיפוש שותף (שם או טלפון)">
          <input
            id="partner-search"
            type="search"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </Field>
        <div className={ui.buttons}>
          <button type="submit" disabled={text.trim() === ""}>
            חיפוש
          </button>
          <button type="button" onClick={onCancel}>
            ביטול
          </button>
        </div>
      </form>
      {found.isError && <p role="alert">{NO_CONNECTION_TRY_AGAIN}</p>}
      {found.isSuccess && rows.length === 0 && (
        <p className={ui.muted}>לא נמצאו לקוחות.</p>
      )}
      {rows.length > 0 && (
        <div className={ui.flushTable}>
          <table>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>
                    {row.first_name} {row.last_name}
                  </td>
                  <td>
                    <span dir="ltr">{formatPhone(row.phone)}</span>
                  </td>
                  <td>
                    <button type="button" onClick={() => setChosen(row)}>
                      בחירה
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
