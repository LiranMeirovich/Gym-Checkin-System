// The health declaration (design doc: "Health form"; decision 0031): the
// official form's wording from the server, every question answered yes
// or no, a confirmation box, the signer's name and a finger-drawn
// signature. An under-18 (the server says when) answers the questions and
// gives a parent's email instead: the parent reads the form and signs it
// from the link they get. The declaration isn't shown then; it's the
// parent's to make.
//
// Shared by both builds: the customer's phone (public app) and the admin
// PC at the desk (decision 0031). Neither app's API client is imported
// here; each passes its own `load` and `submit`. The types below mirror
// both APIs' shapes, so if either API drifts, its caller stops
// type-checking.
import { useState, type FormEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { SignaturePad } from "./SignaturePad";
import { formatDay } from "./dates";
import {
  FIELD_ERRORS,
  fieldErrors,
  type HealthFormField,
} from "./healthFormErrors";
import { NoConnection, NO_CONNECTION_TRY_AGAIN } from "./NoConnection";
import styles from "./HealthForm.module.css";

export type HealthFormPage = {
  version: string;
  title: string;
  customer_name: string;
  date_of_birth: string;
  phone: string;
  wording_note: string;
  part_a_title: string;
  part_a_notes: string[];
  questions_intro: string;
  questions: { key: string; text: string; has_details: boolean }[];
  part_b_title: string;
  declaration: string[];
  guardian_title: string;
  guardian_consent: string | null;
  valid_until_if_signed: string;
};

type FormAnswers = {
  version: string;
  answers: Record<string, boolean>;
  details: Record<string, string>;
  gender: string;
};

/** A form an under-18 filled in, for a parent to sign. */
export type FormForParent = FormAnswers & { parent_email: string };

/** The filled-in form, as both APIs take it. */
export type FilledInForm = FormAnswers & {
  signer_name: string;
  confirmed: boolean;
  signature: string;
};

/** What became of a submit; the caller turns its API's answer into one. */
export type SubmitOutcome<Status> =
  | { outcome: "signed"; status: Status }
  // 409: the form changed while it was open; it's loaded again.
  | { outcome: "version_changed" }
  // 400: these fields break their rules.
  | { outcome: "invalid"; fields: HealthFormField[] }
  // Anything else, with the text to show.
  | { outcome: "refused"; message: string };

type Page = HealthFormPage;

type Props<Status> = {
  /** The TanStack Query key the form is cached under. */
  queryKey: readonly unknown[];
  /** Loads the current form; throws when it can't. */
  load: () => Promise<Page>;
  /** Sends the filled-in form; throws only when the server can't be reached. */
  submit: (form: FilledInForm) => Promise<SubmitOutcome<Status>>;
  /** Sends an under-18's form to a parent; throws like `submit`. */
  submitForParent: (form: FormForParent) => Promise<SubmitOutcome<Status>>;
  /** Shown under the parent's email field. */
  parentEmailNote?: ReactNode;
  /** Called with the new status once the form is saved. */
  onSigned: (status: Status) => void;
};

const VERSION_CHANGED = "הטופס עודכן בזמן שמילאתם אותו. יש למלא אותו מחדש.";

export function HealthForm<Status>({
  queryKey,
  load,
  submit,
  submitForParent,
  parentEmailNote,
  onSigned,
}: Props<Status>) {
  // Kept here, not in the form: a new version remounts the form, which
  // would drop the message saying why it's empty again.
  const [versionChanged, setVersionChanged] = useState(false);
  const {
    data: page,
    isPending,
    isError,
    refetch,
  } = useQuery({ queryKey, queryFn: load });

  if (isPending) return null;
  if (isError) return <NoConnection />;
  return (
    <>
      {versionChanged && <p role="alert">{VERSION_CHANGED}</p>}
      <FilledForm
        key={page.version}
        page={page}
        submit={submit}
        submitForParent={submitForParent}
        parentEmailNote={parentEmailNote}
        onSigned={onSigned}
        onVersionChanged={() => {
          setVersionChanged(true);
          void refetch();
        }}
      />
    </>
  );
}

function FilledForm<Status>({
  page,
  submit: send,
  submitForParent,
  parentEmailNote,
  onSigned,
  onVersionChanged,
}: {
  page: Page;
  submit: (form: FilledInForm) => Promise<SubmitOutcome<Status>>;
  submitForParent: (form: FormForParent) => Promise<SubmitOutcome<Status>>;
  parentEmailNote?: ReactNode;
  onSigned: (status: Status) => void;
  onVersionChanged: () => void;
}) {
  const [answers, setAnswers] = useState<Record<string, boolean>>({});
  const [details, setDetails] = useState<Record<string, string>>({});
  const [gender, setGender] = useState("");
  const [signerName, setSignerName] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [signature, setSignature] = useState<string | null>(null);
  const [parentEmail, setParentEmail] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [sending, setSending] = useState(false);

  // An under-18 asks a parent to sign by email.
  const askParent = page.guardian_consent !== null;
  const unanswered = page.questions.some((q) => !(q.key in answers));

  async function submit(event: FormEvent) {
    event.preventDefault();
    // The server checks everything again; this only saves a round trip.
    const missing: string[] = [];
    if (unanswered) missing.push(FIELD_ERRORS.answers);
    if (!gender) missing.push(FIELD_ERRORS.gender);
    if (askParent) {
      if (!parentEmail.trim()) missing.push(FIELD_ERRORS.parent_email);
    } else {
      if (!signerName.trim()) missing.push(FIELD_ERRORS.signer_name);
      if (!confirmed) missing.push(FIELD_ERRORS.confirmed);
      if (!signature) missing.push(FIELD_ERRORS.signature);
    }
    setErrors(missing);
    if (missing.length > 0) return;

    setSending(true);
    try {
      const filledIn = { version: page.version, answers, details, gender };
      const result = askParent
        ? await submitForParent({ ...filledIn, parent_email: parentEmail })
        : await send({
            ...filledIn,
            signer_name: signerName,
            confirmed,
            signature: signature ?? "",
          });
      switch (result.outcome) {
        case "signed":
          onSigned(result.status);
          return;
        case "version_changed":
          onVersionChanged();
          return;
        case "invalid":
          setErrors(fieldErrors(result.fields));
          return;
        case "refused":
          setErrors([result.message]);
          return;
      }
    } catch {
      setErrors([NO_CONNECTION_TRY_AGAIN]);
    } finally {
      setSending(false);
    }
  }

  return (
    <form onSubmit={submit} className={styles.form} noValidate>
      <h1 className={styles.title}>{page.title}</h1>

      <dl className={styles.person}>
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
      </dl>

      <fieldset className={styles.gender}>
        <legend>מין</legend>
        <div className={styles.answers}>
          <label>
            <input
              type="radio"
              name="gender"
              value="male"
              checked={gender === "male"}
              onChange={() => setGender("male")}
            />{" "}
            זכר
          </label>{" "}
          <label>
            <input
              type="radio"
              name="gender"
              value="female"
              checked={gender === "female"}
              onChange={() => setGender("female")}
            />{" "}
            נקבה
          </label>
        </div>
      </fieldset>
      <p className={styles.small}>{page.wording_note}</p>

      <h2 className={styles.part}>{page.part_a_title}</h2>
      {page.part_a_notes.map((note) => (
        <p key={note}>{note}</p>
      ))}
      <p>
        <strong>{page.questions_intro}</strong>
      </p>
      <ol className={styles.questions}>
        {page.questions.map((question) => (
          <li key={question.key} className={styles.question}>
            <fieldset>
              <legend>{question.text}</legend>
              <div className={styles.answers}>
                <label>
                  <input
                    type="radio"
                    name={question.key}
                    checked={answers[question.key] === true}
                    onChange={() =>
                      setAnswers((all) => ({ ...all, [question.key]: true }))
                    }
                  />{" "}
                  כן
                </label>{" "}
                <label>
                  <input
                    type="radio"
                    name={question.key}
                    checked={answers[question.key] === false}
                    onChange={() =>
                      setAnswers((all) => ({ ...all, [question.key]: false }))
                    }
                  />{" "}
                  לא
                </label>
              </div>
              {question.has_details && (
                <p className={styles.details}>
                  <label>
                    פירוט
                    <input
                      value={details[question.key] ?? ""}
                      maxLength={200}
                      onChange={(event) =>
                        setDetails((all) => ({
                          ...all,
                          [question.key]: event.target.value,
                        }))
                      }
                    />
                  </label>
                </p>
              )}
            </fieldset>
          </li>
        ))}
      </ol>

      {askParent ? (
        <div className={styles.signing}>
          <h2>חתימת הורה</h2>
          <p>
            מתחת לגיל 18 הורה חותם על ההצהרה. נשלח להורה קישור באימייל לקריאת
            הטופס ולחתימה. בינתיים אפשר להתאמן.
          </p>
          <p>
            <label htmlFor="parent-email">אימייל של הורה</label>
            <input
              id="parent-email"
              type="email"
              dir="ltr"
              value={parentEmail}
              maxLength={254}
              onChange={(event) => setParentEmail(event.target.value)}
            />
          </p>
          {parentEmailNote}
        </div>
      ) : (
        <>
          <h2 className={styles.part}>{page.part_b_title}</h2>
          {page.declaration.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
          <p className={styles.validUntil}>
            תוקף ההצהרה עד: <bdi>{formatDay(page.valid_until_if_signed)}</bdi>
          </p>

          <div className={styles.signing}>
            <p>
              <label>
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />{" "}
                קראתי את הטופס ואני מאשר/ת את ההצהרה.
              </label>
            </p>
            <p>
              <label htmlFor="signer-name">שם ושם משפחה</label>
              <input
                id="signer-name"
                autoComplete="name"
                value={signerName}
                maxLength={100}
                onChange={(event) => setSignerName(event.target.value)}
              />
            </p>
            <SignaturePad label="חתימה" onChange={setSignature} />
          </div>
        </>
      )}

      {errors.length > 0 && (
        <ul role="alert" className={styles.errors}>
          {errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      <button type="submit" className={styles.send} disabled={sending}>
        {askParent ? "שליחה להורה" : "שליחת הטופס"}
      </button>
    </form>
  );
}
