// The page a parent opens from the email (`/parent#<token>`): the health
// form their child filled in, read-only, and the parent's confirmation,
// name and signature. No login: the token in the link is the key. It sits
// after the "#", so the browser never sends it with the address; it goes
// to the server only in a request's body, and is never stored.
import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router";
import { api, type Schemas } from "../backend/client";
import { formatDay } from "../../shared/dates";
import { FIELD_ERRORS, fieldErrors } from "../../shared/healthFormErrors";
import {
  NoConnection,
  NO_CONNECTION_TRY_AGAIN,
} from "../../shared/NoConnection";
import { SignaturePad } from "../../shared/SignaturePad";
import form from "../../shared/HealthForm.module.css";
import phone from "./Phone.module.css";

type Page = Schemas["ParentFormPage"];

/** The form behind the link, or null when the link doesn't work. */
async function fetchForm(token: string): Promise<Page | null> {
  const { data, response } = await api.POST("/api/parent/form", {
    body: { token },
  });
  if (data) return data;
  // 422: a token too long to be one, from a mangled link.
  if (response.status === 404 || response.status === 422) return null;
  throw new Error(`POST /api/parent/form failed: ${response.status}`);
}

export function ParentSign() {
  const token = useLocation().hash.slice(1);
  // A new link opened in the same tab starts over.
  return <OpenedLink key={token} token={token} />;
}

function OpenedLink({ token }: { token: string }) {
  const [signedUntil, setSignedUntil] = useState<string | null>(null);
  const [dead, setDead] = useState(false);
  const { data, isPending, isError } = useQuery({
    queryKey: ["parent-form", token],
    queryFn: () => fetchForm(token),
    // Read once: a refresh while signing would only disturb the parent.
    staleTime: Infinity,
  });

  if (signedUntil !== null) {
    return (
      <div role="status">
        <h1 className={phone.heading}>תודה, ההצהרה נחתמה</h1>
        <p>
          היא בתוקף עד <bdi>{formatDay(signedUntil)}</bdi>. אפשר לסגור את הדף.
        </p>
      </div>
    );
  }
  if (isPending) return null;
  if (isError) return <NoConnection />;
  if (data === null || dead) return <LinkNotValid />;
  return (
    <SigningForm
      token={token}
      page={data}
      onSigned={setSignedUntil}
      onLinkNotValid={() => setDead(true)}
    />
  );
}

/** One message for every reason: the server never says which. */
function LinkNotValid() {
  return (
    <>
      <h1 className={phone.heading}>הקישור כבר לא בתוקף</h1>
      <p>
        ייתכן שההצהרה כבר נחתמה, או שנשלח קישור חדש יותר. אם לא חתמתם, חפשו את
        ההודעה האחרונה מחדר הכושר או פנו לצוות.
      </p>
    </>
  );
}

function SigningForm({
  token,
  page,
  onSigned,
  onLinkNotValid,
}: {
  token: string;
  page: Page;
  onSigned: (validUntil: string) => void;
  onLinkNotValid: () => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [signerName, setSignerName] = useState("");
  const [signature, setSignature] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    // The server checks everything again; this only saves a round trip.
    const missing: string[] = [];
    if (!confirmed) missing.push(FIELD_ERRORS.confirmed);
    if (!signerName.trim()) missing.push(FIELD_ERRORS.signer_name);
    if (!signature) missing.push(FIELD_ERRORS.signature);
    setErrors(missing);
    if (missing.length > 0 || !signature) return;

    setSending(true);
    try {
      const { data, error, response } = await api.POST("/api/parent/sign", {
        body: { token, signer_name: signerName, confirmed, signature },
      });
      if (data) onSigned(data.valid_until);
      else if (response.status === 404) onLinkNotValid();
      else if (response.status === 400 && error && "errors" in error) {
        setErrors(fieldErrors(Object.keys(error.errors)));
      } else setErrors(["משהו השתבש. נסו שוב בעוד רגע."]);
    } catch {
      setErrors([NO_CONNECTION_TRY_AGAIN]);
    } finally {
      setSending(false);
    }
  }

  return (
    <form onSubmit={submit} className={form.form} noValidate>
      <h1 className={form.title}>{page.title}</h1>
      <p className={phone.lead}>
        הטופס מולא על ידי {page.customer_name}. קראו את התשובות וחתמו בסוף הדף.
        אם משהו לא נכון, אל תחתמו ופנו לצוות חדר הכושר.
      </p>

      <dl className={form.person}>
        <dt>שם פרטי ושם משפחה</dt>
        <dd>{page.customer_name}</dd>
        <dt>תאריך לידה</dt>
        <dd>
          <bdi>{formatDay(page.date_of_birth)}</bdi>
        </dd>
        <dt>מספר טלפון</dt>
        <dd>
          <bdi>{page.phone}</bdi>
        </dd>
        <dt>מין</dt>
        <dd>{page.gender === "male" ? "זכר" : "נקבה"}</dd>
      </dl>
      <p className={form.small}>{page.wording_note}</p>

      <h2 className={form.part}>{page.part_a_title}</h2>
      {page.part_a_notes.map((note) => (
        <p key={note}>{note}</p>
      ))}
      <p>
        <strong>{page.questions_intro}</strong>
      </p>
      <ol className={form.questions}>
        {page.questions.map((question) => (
          <li key={question.text} className={form.question}>
            <div className={form.answered}>
              <span>{question.text}</span>
              <strong className={question.answer ? form.yes : undefined}>
                {question.answer ? "כן" : "לא"}
              </strong>
            </div>
            {question.details && (
              <p className={form.details}>פירוט: {question.details}</p>
            )}
          </li>
        ))}
      </ol>

      <h2 className={form.part}>{page.part_b_title}</h2>
      {page.declaration.map((paragraph) => (
        <p key={paragraph}>{paragraph}</p>
      ))}
      <p className={form.validUntil}>
        תוקף ההצהרה עד: <bdi>{formatDay(page.valid_until_if_signed)}</bdi>
      </p>

      <h2 className={form.part}>{page.guardian_title}</h2>
      <p>{page.guardian_consent}</p>

      <div className={form.signing}>
        <p>
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />{" "}
            קראתי את הטופס ואני מאשר/ת את ההצהרה וההסכמה.
          </label>
        </p>
        <p>
          <label htmlFor="signer-name">שם ההורה</label>
          <input
            id="signer-name"
            autoComplete="name"
            value={signerName}
            maxLength={100}
            onChange={(event) => setSignerName(event.target.value)}
          />
        </p>
        <SignaturePad label="חתימת הורה" onChange={setSignature} />
      </div>

      {errors.length > 0 && (
        <ul role="alert" className={form.errors}>
          {errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      <button type="submit" className={form.send} disabled={sending}>
        חתימה ושליחה
      </button>
    </form>
  );
}
