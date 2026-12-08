// Dates and times as the customer pages show them. Plan names, prices and
// months are shared with the admin app (src/shared/plans.ts).

/** A timestamp from the API as the time in Israel, "14:05". */
export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("he-IL", {
    timeZone: "Asia/Jerusalem",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Today in Israel as "YYYY-MM-DD", a date input's format (en-CA writes
 * dates that way). */
export function todayInIsrael(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Jerusalem" });
}
