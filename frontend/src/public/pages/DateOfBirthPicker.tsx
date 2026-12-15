// The date of birth on the phone's sign-up form: three boxes (day, month,
// year) that open one sheet of our own, so every phone shows the same
// thing instead of its own date picker. Tapping a box opens the sheet on
// that part; each pick moves on to the next empty part, and the sheet
// closes once all three are chosen.
//
// The form gets "YYYY-MM-DD" once all three are picked, "" until then.
// Whether the date is believable (not in the future, not over 120 years
// ago) is the server's rule; this only offers days that exist.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { todayInIsrael } from "../times";
import styles from "./DateOfBirthPicker.module.css";

type Part = "day" | "month" | "year";
type Picks = Record<Part, number | null>;

const ORDER: Part[] = ["day", "month", "year"];
const PART_NAMES: Record<Part, string> = {
  day: "יום",
  month: "חודש",
  year: "שנה",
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

/** The month's last day; 31 before a month is picked, 29 for February
 * before a year is. */
function daysIn(month: number | null, year: number | null): number {
  if (month === null) return 31;
  // Day 0 of the next month is this month's last day; 2000 was a leap year.
  return new Date(Date.UTC(year ?? 2000, month, 0)).getUTCDate();
}

function fromIso(value: string): Picks {
  const [year, month, day] = value ? value.split("-").map(Number) : [];
  return { day: day ?? null, month: month ?? null, year: year ?? null };
}

function toIso({ day, month, year }: Picks): string {
  if (day === null || month === null || year === null) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${year}-${pad(month)}-${pad(day)}`;
}

function shown(part: Part, value: number): string {
  return part === "month" ? (MONTHS[value - 1] ?? "") : String(value);
}

/** A box's or tab's name for screen readers: "חודש: דצמבר", or "חודש". */
function labelFor(part: Part, value: number | null): string {
  return value === null
    ? PART_NAMES[part]
    : `${PART_NAMES[part]}: ${shown(part, value)}`;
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
  const [picks, setPicks] = useState(() => fromIso(value));
  const [step, setStep] = useState<Part | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const errorId = `${id}-error`;

  const thisYear = Number(todayInIsrael().slice(0, 4));
  const options: Record<Part, number[]> = {
    day: Array.from({ length: 31 }, (_, i) => i + 1),
    month: Array.from({ length: 12 }, (_, i) => i + 1),
    year: Array.from({ length: YEARS_BACK + 1 }, (_, i) => thisYear - i),
  };
  const lastDay = daysIn(picks.month, picks.year);

  function open(part: Part) {
    setStep(part);
    // Development runs effects twice; opening an open dialog throws.
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }

  function pick(part: Part, n: number) {
    const next = { ...picks, [part]: n };
    // A new month or year can make the picked day impossible (31, then
    // April): the day goes back to empty and is asked for again.
    if (next.day !== null && next.day > daysIn(next.month, next.year)) {
      next.day = null;
    }
    setPicks(next);
    onChange(toIso(next));
    const empty = ORDER.find((p) => next[p] === null);
    if (empty) setStep(empty);
    else dialog.current?.close();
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
      <div className={styles.boxes}>
        {ORDER.map((part) => {
          const picked = picks[part];
          return (
            <button
              key={part}
              type="button"
              id={part === "day" ? id : undefined}
              className={styles.box}
              data-part={part}
              onClick={() => open(part)}
              aria-haspopup="dialog"
              aria-label={labelFor(part, picked)}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? errorId : undefined}
            >
              {picked === null ? (
                <span className={styles.placeholder}>{PART_NAMES[part]}</span>
              ) : (
                shown(part, picked)
              )}
            </button>
          );
        })}
      </div>
      {error && (
        <span id={errorId} role="alert" className={styles.error}>
          {error}
        </span>
      )}

      {/* Escape closes a modal dialog; a tap outside the sheet (on the
          dialog's own backdrop) closes it too. What was picked stays. */}
      <dialog
        ref={dialog}
        className={styles.sheet}
        aria-label={legend}
        // The close event comes a moment after closing; by then a box may
        // have opened the sheet again.
        onClose={() => {
          if (!dialog.current?.open) setStep(null);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
      >
        <div className={styles.inner}>
          <div className={styles.header}>
            {/* Plain buttons, not ARIA tabs: the tabs pattern promises
                arrow keys, and these are simply three ways to go back. */}
            <div className={styles.tabs}>
              {ORDER.map((part) => (
                <button
                  key={part}
                  type="button"
                  id={`${id}-tab-${part}`}
                  aria-current={step === part ? "step" : undefined}
                  aria-label={labelFor(part, picks[part])}
                  className={styles.tab}
                  onClick={() => setStep(part)}
                >
                  <span className={styles.tabName}>{PART_NAMES[part]}</span>
                  <span className={styles.tabValue}>
                    {picks[part] === null ? "–" : shown(part, picks[part])}
                  </span>
                </button>
              ))}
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
                    aria-pressed={picks[step] === n}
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
