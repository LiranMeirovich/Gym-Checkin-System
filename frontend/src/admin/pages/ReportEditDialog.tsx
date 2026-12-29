// Changing what one customer pays in a month's report, before it's approved
// (app/core/report_edits.py): the new amount and why, or back to the
// calculated amount. The reason goes out with the report, in its files'
// note column (app/core/report_files.py), so the dialog says so. The server
// checks everything and generates the report again; the Reports screen then
// waits for it, as for its own Regenerate.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, type Schemas } from "../backend/client";
import { Field } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { shekelsToAgorot } from "../prices";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import { formatMonth, formatShekels } from "../../shared/plans";
// The staff dialog's look, the same as the check-in's.
import dialog from "./CheckInDialog.module.css";
import styles from "./Reports.module.css";

type Report = Schemas["ReportAnswer"];
type Row = Schemas["ReportRowAnswer"];
type Refusal = Schemas["ReportEditRefused"]["error"];

const BAD_AMOUNT = "סכום בין ₪0 ל-₪10,000, עד שתי ספרות אחרי הנקודה";
const MAX_REASON = 200;

const REFUSALS: Record<Refusal, string> = {
  invalid_amount: BAD_AMOUNT,
  same_amount: "זה הסכום המחושב. הזינו סכום אחר.",
  invalid_reason: `צריך לכתוב סיבה, עד ${MAX_REASON} תווים`,
  report_approved: "הדוח של החודש הזה כבר אושר, ואי אפשר לשנות בו תשלומים.",
  report_changed: "הדוח הופק מחדש בינתיים. סגרו, בדקו את השורה ונסו שוב.",
  already_generating: "הדוח של החודש הזה בהפקה. סגרו ונסו שוב כשתסתיים.",
  already_sending: "מייל של הדוח הזה נשלח ממש עכשיו. סגרו ונסו שוב עוד רגע.",
  not_in_report: "הלקוח כבר לא מופיע בדוח של החודש הזה.",
  nothing_to_undo: "התשלום כבר חזר לסכום המחושב.",
};

export function ReportEditDialog({
  month,
  reportId,
  row,
  onSaved,
  onRefused,
  onClose,
}: {
  month: string;
  /** The generation the row was read from. */
  reportId: number;
  row: Row;
  /** Saved: the report is being generated again. */
  onSaved: (report: Report) => void;
  /** Refused because the report isn't as shown: read it again. */
  onRefused: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const edit = row.edit;
  const [amount, setAmount] = useState(
    edit ? String(row.payment_agorot / 100) : "",
  );
  const [reason, setReason] = useState(edit?.reason ?? "");
  const [amountError, setAmountError] = useState<string | null>(null);
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The report changed under the dialog: only closing it is left.
  const [outdated, setOutdated] = useState(false);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    // Development runs effects twice (see CheckInDialog).
    const element = ref.current;
    if (element && !element.open) element.showModal();
  }, []);
  const close = () => ref.current?.close();

  async function send(amount_agorot: number | null, why: string | null) {
    setSending(true);
    setError(null);
    try {
      const {
        data,
        error: refused,
        response,
      } = await api.POST("/api/reports/{month}/edits", {
        params: { path: { month } },
        body: {
          report_id: reportId,
          customer_id: row.customer_id,
          amount_agorot,
          reason: why,
        },
      });
      if (data) {
        onSaved(data);
        close();
        return;
      }
      if (!refused || !("error" in refused)) {
        setError("השמירה נכשלה. נסו שוב.");
        return;
      }
      const message = REFUSALS[refused.error];
      if (refused.error === "invalid_reason") setReasonError(message);
      else if (response.status === 400) setAmountError(message);
      else {
        setError(message);
        setOutdated(true);
        onRefused();
      }
    } catch {
      setError(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    const agorot = shekelsToAgorot(amount);
    const why = reason.trim();
    setAmountError(agorot === null ? BAD_AMOUNT : null);
    setReasonError(why === "" ? REFUSALS.invalid_reason : null);
    if (agorot !== null && why !== "") void send(agorot, why);
  }

  return (
    // Escape closes a modal dialog; onClose tells React.
    <dialog ref={ref} onClose={onClose} className={dialog.dialog}>
      <h2 className={dialog.title}>
        שינוי תשלום, {formatMonth(month)}
        <span className={dialog.who}>
          {row.first_name} {row.last_name}
        </span>
      </h2>
      <form onSubmit={save} autoComplete="off" noValidate>
        <div className={dialog.body}>
          <p>
            הסכום המחושב:{" "}
            <strong dir="ltr">
              {formatShekels(edit?.calculated_agorot ?? row.payment_agorot)}
            </strong>
          </p>
          <Field id="edit-amount" label="סכום חדש (₪)" error={amountError}>
            <input
              id="edit-amount"
              className={styles.amount}
              inputMode="decimal"
              dir="ltr"
              value={amount}
              disabled={outdated}
              onChange={(event) => setAmount(event.target.value)}
            />
          </Field>
          <Field id="edit-reason" label="סיבה" error={reasonError}>
            <textarea
              id="edit-reason"
              aria-describedby="edit-reason-sent"
              maxLength={MAX_REASON}
              value={reason}
              disabled={outdated}
              onChange={(event) => setReason(event.target.value)}
            />
            <span id="edit-reason-sent" className={ui.muted}>
              הסיבה נשלחת עם הדוח, בעמודה &quot;הערה&quot;. אל תכתבו בה מידע
              פרטי, ובמיוחד לא מידע רפואי.
            </span>
          </Field>
          {error && <p role="alert">{error}</p>}
          {!outdated && (
            <div className={ui.buttons}>
              <button type="submit" disabled={sending}>
                שמירה
              </button>
              {edit && (
                <button
                  type="button"
                  className={ui.quiet}
                  disabled={sending}
                  onClick={() => void send(null, null)}
                >
                  חזרה לסכום המחושב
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
