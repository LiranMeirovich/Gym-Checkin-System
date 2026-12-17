// The gym's next opening, as the phone's "closed" screen and the desk's
// check-in dialog say it (requested change 6). The server sends it in the
// gym's local time ("2027-01-04T06:00:00+02:00"), so it's read as written,
// without a timezone.

const WEEKDAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"];

/** The local date "YYYY-MM-DD" of a day `offset` days from `today`. */
function isoDay(today: Date, offset: number): string {
  const day = new Date(today);
  day.setDate(day.getDate() + offset);
  const month = String(day.getMonth() + 1).padStart(2, "0");
  const date = String(day.getDate()).padStart(2, "0");
  return `${day.getFullYear()}-${month}-${date}`;
}

/** "היום ב־16:00", "מחר ב־06:00" or "ביום ראשון, 3.1, ב־06:00". */
export function nextOpeningText(
  nextOpening: string,
  today: Date = new Date(),
): string {
  const date = nextOpening.slice(0, 10);
  const time = nextOpening.slice(11, 16);
  if (date === isoDay(today, 0)) return `היום ב־${time}`;
  if (date === isoDay(today, 1)) return `מחר ב־${time}`;
  const year = Number(date.slice(0, 4));
  const month = Number(date.slice(5, 7));
  const day = Number(date.slice(8, 10));
  // Noon, so no timezone can move it to another day.
  const weekday = WEEKDAYS[new Date(year, month - 1, day, 12).getDay()] ?? "";
  return `ביום ${weekday}, ${day}.${month}, ב־${time}`;
}
