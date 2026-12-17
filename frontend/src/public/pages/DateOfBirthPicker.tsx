// The date of birth on the phone's sign-up form: one button that opens a
// sheet of our own, so every phone shows the same thing instead of its own
// date picker. The sheet always goes year, then month, then day (people
// picking the parts out of order ended up with the wrong date), and closes
// on the day. Tapping the button again starts over at the year.
//
// The form gets "YYYY-MM-DD" once a day is picked, "" until then. Starting
// over doesn't clear it: the date changes only when a new day is picked, so
// closing the sheet halfway keeps the old one. Whether the date is
// believable (not in the future, not over 120 years ago) is the server's
// rule; this only offers days that exist.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { todayInIsrael } from "../times";
import styles from "./DateOfBirthPicker.module.css";

type Part = "year" | "month" | "day";
type Picks = Record<Part, number | null>;

const ORDER: Part[] = ["year", "month", "day"];
const PART_NAMES: Record<Part, string> = {
  year: "שנה",
  month: "חודש",
  day: "יום",
};
const MONTHS = [
  "ינואר",
  "פברואר",
  "מרץ",
  "אפריל",
  "מאי",
  "יוני",
  "יולי",
  "אוגוסט",
  "ספטמבר",
  "אוקטובר",
  "נובמבר",
  "דצמבר",
];
// The server's limit (MAX_AGE_YEARS in app/core/customers.py).
const YEARS_BACK = 120;

/** The month's last day (the year and month are always picked first). */
function daysIn(month: number | null, year: number | null): number {
  if (month === null) return 31;
  // Day 0 of the next month is this month's last day.
  return new Date(Date.UTC(year ?? 2000, month, 0)).getUTCDate();
}

function fromIso(value: string): Picks {
  const [year, month, day] = value ? value.split("-").map(Number) : [];
  return { year: year ?? null, month: month ?? null, day: day ?? null };
}

const pad = (n: number) => String(n).padStart(2, "0");

function toIso({ day, month, year }: Picks): string {
  if (day === null || month === null || year === null) return "";
  return `${year}-${pad(month)}-${pad(day)}`;
}

/** "YYYY-MM-DD" as the button shows it: "17.03.1990". */
function asShown(value: string): string {
  const { day, month, year } = fromIso(value);
  return `${pad(day ?? 0)}.${pad(month ?? 0)}.${year}`;
}

function shown(part: Part, value: number): string {
  return part === "month" ? (MONTHS[value - 1] ?? "") : String(value);
}

export function DateOfBirthPicker({
  id,
  legend,
  value,
  onChange,
  error,
}: {
  id: string;
  legend: string;
  value: string;
  onChange: (value: string) => void;
  error?: ReactNode;
}) {
  // What's picked so far in the open sheet. It starts from the form's date,
  // so starting over shows the old picks highlighted.
  const [draft, setDraft] = useState(() => fromIso(value));
  const [step, setStep] = useState<Part | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const errorId = `${id}-error`;

  const thisYear = Number(todayInIsrael().slice(0, 4));
  const options: Record<Part, number[]> = {
    year: Array.from({ length: YEARS_BACK + 1 }, (_, i) => thisYear - i),
    month: Array.from({ length: 12 }, (_, i) => i + 1),
    day: Array.from({ length: 31 }, (_, i) => i + 1),
  };
  const lastDay = daysIn(draft.month, draft.year);
  const stepIndex = step ? ORDER.indexOf(step) : 0;
  // The parts already picked on this pass, for the sheet's header.
  const done = ORDER.slice(0, stepIndex).map((p) =>
    shown(p, draft[p] as number),
  );

  function open() {
    setDraft(fromIso(value));
    setStep("year");
    // Development runs effects twice; opening an open dialog throws.
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }

  function pick(part: Part, n: number) {
    const next = { ...draft, [part]: n };
    // A new year or month can make the old day impossible (31, then
    // April): it goes back to empty.
    if (next.day !== null && next.day > daysIn(next.month, next.year)) {
      next.day = null;
    }
    setDraft(next);
    if (part === "day") {
      onChange(toIso(next));
      dialog.current?.close();
    } else {
      setStep(ORDER[ORDER.indexOf(part) + 1] ?? null);
    }
  }

  // The picked option (or the first one) gets the focus, and the year list
  // opens scrolled to the picked year.
  useEffect(() => {
    if (!step) return;
    const target =
      panel.current?.querySelector<HTMLButtonElement>(
        '[aria-pressed="true"]',
      ) ?? panel.current?.querySelector<HTMLButtonElement>("button:enabled");
    if (!target || !panel.current) return;
    target.focus({ preventScroll: true });
    // Only the list scrolls; scrollIntoView would move the page behind too.
    panel.current.scrollTop =
      target.offsetTop - (panel.current.clientHeight - target.offsetHeight) / 2;
  }, [step]);

  return (
    <fieldset className={styles.field}>
      <legend>{legend}</legend>
      <button
        type="button"
        id={id}
        className={styles.box}
        onClick={open}
        aria-haspopup="dialog"
        aria-label={value ? `${legend}: ${asShown(value)}` : legend}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
      >
        {value ? (
          <span dir="ltr">{asShown(value)}</span>
        ) : (
          <span className={styles.placeholder}>{legend}</span>
        )}
      </button>
      {error && (
        <span id={errorId} role="alert" className={styles.error}>
          {error}
        </span>
      )}

      {/* Escape closes a modal dialog; a tap outside the sheet (on the
          dialog's own backdrop) closes it too. The form's date stays. */}
      <dialog
        ref={dialog}
        className={styles.sheet}
        aria-label={legend}
        // The close event comes a moment after closing; by then the button
        // may have opened the sheet again.
        onClose={() => {
          if (!dialog.current?.open) setStep(null);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
      >
        <div className={styles.inner}>
          <div className={styles.header}>
            {stepIndex > 0 && (
              <button
                type="button"
                className={styles.back}
                onClick={() => setStep(ORDER[stepIndex - 1] ?? null)}
              >
                חזרה
              </button>
            )}
            <div className={styles.title}>
              <span className={styles.stepName}>
                {step && PART_NAMES[step]}
              </span>
              {done.length > 0 && (
                <span className={styles.sofar}>{done.join(" · ")}</span>
              )}
            </div>
            <button
              type="button"
              className={styles.close}
              aria-label="סגירה"
              onClick={() => dialog.current?.close()}
            >
              ✕
            </button>
          </div>
          {step && (
            <div
              ref={panel}
              role="group"
              aria-label={PART_NAMES[step]}
              className={styles.panel}
            >
              <div className={styles.grid} data-part={step}>
                {options[step].map((n) => (
                  <button
                    key={n}
                    type="button"
                    className={styles.option}
                    aria-pressed={draft[step] === n}
                    disabled={step === "day" && n > lastDay}
                    onClick={() => pick(step, n)}
                  >
                    {shown(step, n)}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </dialog>
    </fieldset>
  );
}
