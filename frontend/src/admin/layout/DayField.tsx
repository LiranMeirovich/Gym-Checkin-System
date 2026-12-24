// A day, typed or picked from a calendar with shortcuts, shown as
// 17.12.2026 on every computer (the browser's own date field follows each
// computer's regional settings). The field is Mantine's DateInput.
//
// Only this field uses Mantine, and it's kept from touching anything else:
// - Mantine's global styles aren't imported, only those of the parts used
//   here; the colours come from our theme (DayField.module.css).
// - It would add <style> tags, which our content security policy blocks
//   (decision 0050). They're switched off, and the variables they'd hold
//   come from default-css-variables.css.
import { useRef } from "react";
import { DirectionProvider, MantineProvider } from "@mantine/core";
import "@mantine/core/styles/default-css-variables.css";
import "@mantine/core/styles/UnstyledButton.css";
import "@mantine/core/styles/Input.css";
import "@mantine/core/styles/Popover.css";
import { DateInput } from "@mantine/dates";
import "@mantine/dates/styles.css";
import "dayjs/locale/he";
import { formatDate } from "../customers";
import styles from "./DayField.module.css";

/** Whether `value` is a "YYYY-MM-DD" day that exists. */
export function isRealDay(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

/** "17.12.2026", "1/2/2026" or "17122026" → "YYYY-MM-DD"; null until it's
 * a whole day that exists, so nothing changes halfway through typing. */
function readTyped(text: string): string | null {
  const parts =
    /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/.exec(text.trim()) ??
    /^(\d{2})(\d{2})(\d{4})$/.exec(text.trim());
  if (!parts) return null;
  const [, day = "", month = "", year = ""] = parts;
  const iso = `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
  return isRealDay(iso) ? iso : null;
}

export function DayField({
  label,
  value,
  min,
  max,
  presets,
  onPick,
}: {
  label: string;
  /** Days are "YYYY-MM-DD"; `min` and `max` can be picked too. */
  value: string;
  min: string;
  max: string;
  /** Shortcuts beside the calendar. */
  presets: { value: string; label: string }[];
  /** Called only with a day from `min` to `max`. */
  onPick: (day: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <DirectionProvider>
      <MantineProvider
        forceColorScheme="light"
        withCssVariables={false}
        withGlobalClasses={false}
      >
        <DateInput
          ref={input}
          aria-label={label}
          className={styles.field}
          classNames={{
            input: styles.input,
            presetButton: styles.preset,
            calendarHeaderControl: styles.control,
            calendarHeaderLevel: styles.control,
            day: styles.control,
            monthsListControl: styles.control,
            yearsListControl: styles.control,
          }}
          value={value}
          onChange={(day) => {
            if (day) onPick(day);
          }}
          valueFormat={formatDate}
          dateParser={readTyped}
          minDate={min}
          maxDate={max}
          presets={presets}
          locale="he"
          firstDayOfWeek={0}
          // No day in red: here that means something is wrong.
          weekendDays={[]}
          hideOutsideDates
          inputMode="numeric"
          maxLength={10}
          popoverProps={{
            // Inside the field, so the dropdown gets its colours.
            withinPortal: false,
            // Picking a day leaves the field, so the next click selects
            // the date again.
            onClose: () => input.current?.blur(),
          }}
          ariaLabels={{
            previousMonth: "החודש הקודם",
            nextMonth: "החודש הבא",
            previousYear: "השנה הקודמת",
            nextYear: "השנה הבאה",
            previousDecade: "העשור הקודם",
            nextDecade: "העשור הבא",
            monthLevelControl: "בחירת חודש",
            yearLevelControl: "בחירת שנה",
          }}
          // Typing replaces the day that's shown; Enter closes the calendar.
          onFocus={(event) => event.currentTarget.select()}
          onKeyDown={(event) => {
            if (event.key === "Enter") event.currentTarget.blur();
          }}
        />
      </MantineProvider>
    </DirectionProvider>
  );
}
