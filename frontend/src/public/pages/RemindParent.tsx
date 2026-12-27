// An under-18 whose parent hasn't signed the health form 2 days after the
// email went out: before checking in, they confirm or correct the address
// and the link goes out again. The server says when (`/api/me`), and asks
// again 2 days later if there's still no signature.
import { useState, type FormEvent } from "react";
import { api } from "../backend/client";
import { ParentEmailNote } from "../ParentEmailNote";
import { FIELD_ERRORS } from "../../shared/healthFormErrors";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import styles from "./Phone.module.css";

type Props = {
  firstName: string;
  /** Where the last email went. */
  address: string;
  /** Sent (or no longer needed): on to checking in. */
  onDone: () => void;
  onNotLinked: () => void;
};

export function RemindParent({
  firstName,
  address,
  onDone,
  onNotLinked,
}: Props) {
  const [email, setEmail] = useState(address);
  const [message, setMessage] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setMessage(null);
    try {
      const { response } = await api.POST(
        "/api/health-form/for-parent/resend",
        { body: { parent_email: email } },
      );
      if (response.ok) onDone();
      else if (response.status === 401) onNotLinked();
      else if (response.status === 400) setMessage(FIELD_ERRORS.parent_email);
      else setMessage("משהו השתבש. נסו שוב בעוד רגע.");
    } catch {
      setMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <p className={styles.lead}>שלום, {firstName}</p>
      <h1 className={styles.heading}>ההורה עדיין לא חתם</h1>
      <form onSubmit={submit} className={styles.panel} noValidate>
        <p>
          הצהרת הבריאות שלך מחכה לחתימת הורה. בדקו שהכתובת נכונה, ונשלח את
          הקישור שוב. אחר כך ממשיכים לכניסה.
        </p>
        {message && <p role="alert">{message}</p>}
        <p className={styles.field}>
          <label htmlFor="parent-email">אימייל של הורה</label>
          <input
            id="parent-email"
            type="email"
            dir="ltr"
            value={email}
            maxLength={254}
            onChange={(event) => setEmail(event.target.value)}
          />
        </p>
        <ParentEmailNote />
        <button type="submit" className={styles.wide} disabled={sending}>
          שליחה שוב והמשך
        </button>
      </form>
    </>
  );
}
