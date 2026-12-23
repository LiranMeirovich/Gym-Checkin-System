// A customer's existing paper punch card (requested change 8, temporary):
// while the manager has it turned on in Settings, any staff member enters
// one as a free punch card with the entries it has left; the manager or
// owner cancels one entered by mistake. Whether it may be entered is the
// server's call; this shows its answer, and what's known beforehand.
import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { planKey } from "../customers";
import { Field } from "../layout/ui";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import ui from "../layout/ui.module.css";
import styles from "./CustomerPlan.module.css";

type PlanStatus = Schemas["PlanStatus"];

const HAS_MONTHLY =
  "ללקוח יש מסלול חופשי חודשי החודש. כדי להזין כרטיסיית נייר, מנהל/ת צריכים קודם לבטל את המסלול.";

const REFUSALS: Record<string, string> = {
  turned_off: "קליטת כרטיסיות הנייר כובתה בהגדרות.",
  customer_inactive: "הלקוח לא פעיל. יש להפעיל אותו מחדש קודם.",
  punch_card_active: "ללקוח כבר יש כרטיסייה פעילה. מוצג המצב העדכני.",
  has_monthly: HAS_MONTHLY,
  not_from_paper: "אפשר לבטל רק כרטיסייה שהוזנה מכרטיסיית נייר.",
  already_cancelled: "הכרטיסייה כבר בוטלה. מוצג המצב העדכני.",
};

/** Sends a paper card request: the new status into the cache, or a refusal
 * message and a refresh, since any refusal means the page was out of date.
 * Returns whether it saved. */
function useSave(
  customerId: number,
  onMessage: (message: string | null) => void,
) {
  const queryClient = useQueryClient();
  const [sending, setSending] = useState(false);

  async function save(
    send: () => Promise<{ data?: PlanStatus; error?: object }>,
  ): Promise<boolean> {
    setSending(true);
    onMessage(null);
    try {
      const { data, error } = await send();
      if (data) {
        queryClient.setQueryData(planKey(customerId), data);
        return true;
      }
      const code =
        error && "error" in error && typeof error.error === "string"
          ? error.error
          : undefined;
      onMessage((code && REFUSALS[code]) || "השמירה נכשלה. נסו שוב.");
      if (code) {
        void queryClient.invalidateQueries({ queryKey: planKey(customerId) });
      }
    } catch {
      onMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
    return false;
  }

  return { save, sending };
}

/** "כניסה אחת", "6 כניסות". */
function entriesText(count: number): string {
  return count === 1 ? "כניסה אחת" : `${count} כניסות`;
}

/** Shown while no card counts for the customer. */
export function EnterPaperCard({
  customerId,
  status,
  onMessage,
}: {
  customerId: number;
  status: PlanStatus;
  onMessage: (message: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  // The number waiting for the confirm step.
  const [confirming, setConfirming] = useState<number | null>(null);
  const { save, sending } = useSave(customerId, onMessage);
  // The most a paper card can have left: a card's size, from the server.
  const most =
    status.check_in_options.find((option) => option.plan === "punch_card")
      ?.entries ?? null;

  function close() {
    setOpen(false);
    setText("");
    setError(null);
    setConfirming(null);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = text.trim();
    const entries = /^\d{1,3}$/.test(trimmed) ? Number(trimmed) : 0;
    if (entries < 1 || (most !== null && entries > most)) {
      setError(
        most === null ? "מספר שלם, 1 או יותר." : `מספר שלם בין 1 ל־${most}.`,
      );
      return;
    }
    setError(null);
    setConfirming(entries);
  }

  async function create(entries: number) {
    await save(() =>
      api.POST("/api/customers/{customer_id}/paper-cards", {
        params: { path: { customer_id: customerId } },
        body: { entries },
      }),
    );
    close();
  }

  if (!open) {
    return (
      <div className={ui.buttons}>
        <button type="button" onClick={() => setOpen(true)}>
          הזנת כרטיסיית נייר
        </button>
      </div>
    );
  }
  if (status.covering?.plan === "monthly") {
    return (
      <div className={ui.subsection}>
        <p>{HAS_MONTHLY}</p>
        <button type="button" onClick={close}>
          סגירה
        </button>
      </div>
    );
  }
  if (confirming !== null) {
    return (
      <div className={ui.buttons}>
        <span>ליצור כרטיסייה עם {entriesText(confirming)}?</span>
        <button
          type="button"
          className={ui.primary}
          disabled={sending}
          onClick={() => void create(confirming)}
        >
          כן, ליצור
        </button>
        <button
          type="button"
          disabled={sending}
          onClick={() => setConfirming(null)}
        >
          לא
        </button>
      </div>
    );
  }
  return (
    <form onSubmit={submit} className={ui.subsection}>
      <Field
        id="paper-card-entries"
        label="כמה כניסות נשארו בכרטיסיית הנייר?"
        error={error}
      >
        <input
          id="paper-card-entries"
          className={styles.entries}
          inputMode="numeric"
          autoComplete="off"
          autoFocus
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      {status.covering?.plan === "single_entry" && (
        <p className={ui.note}>
          החודש נבחרה כניסה חד פעמית. הכרטיסייה תשלם על הכניסות מעכשיו, והכניסות
          שכבר נרשמו יישארו חד פעמיות, אלא אם מנהל/ת יבטלו קודם את המסלול.
        </p>
      )}
      <div className={ui.buttons}>
        <button type="submit" disabled={text.trim() === ""}>
          המשך
        </button>
        <button type="button" onClick={close}>
          ביטול
        </button>
      </div>
    </form>
  );
}

/** Shown under the customer's own active card when it came from paper, to
 * staff who may cancel it. */
export function CancelPaperCard({
  customerId,
  card,
  onMessage,
}: {
  customerId: number;
  card: Schemas["PunchCardRow"];
  onMessage: (message: string | null) => void;
}) {
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const { save, sending } = useSave(customerId, onMessage);

  async function cancel() {
    const saved = await save(() =>
      api.POST("/api/customers/{customer_id}/paper-cards/{card_id}/cancel", {
        params: { path: { customer_id: customerId, card_id: card.id } },
      }),
    );
    if (saved && card.partner) {
      // Their page showed the card too.
      void queryClient.invalidateQueries({
        queryKey: planKey(card.partner.id),
      });
    }
    setConfirming(false);
  }

  if (!confirming) {
    return (
      <div className={ui.buttons}>
        <button type="button" onClick={() => setConfirming(true)}>
          ביטול הכרטיסייה
        </button>
      </div>
    );
  }
  return (
    <div className={ui.buttons}>
      <span>
        לבטל את הכרטיסייה? היא תפסיק לשלם על כניסות
        {card.partner && ", גם של השותף"}. כניסות שכבר נרשמו בה יישארו.
      </span>
      <button
        type="button"
        className={styles.danger}
        disabled={sending}
        onClick={() => void cancel()}
      >
        כן, לבטל
      </button>
      <button type="button" onClick={() => setConfirming(false)}>
        לא
      </button>
    </div>
  );
}
