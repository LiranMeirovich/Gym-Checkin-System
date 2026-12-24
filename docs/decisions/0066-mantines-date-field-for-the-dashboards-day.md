# 0066. Mantine's date field picks the dashboard's day, and only that field uses Mantine

- Status: Accepted
- Date: 2026-12-20

## Context
The owner and managers can look at an earlier day's check-ins on the dashboard, so it needs a date field that can be typed in or picked from. The browser's own date field follows each computer's regional settings: on the developer's PC it showed "17-Dec-2026", and a page can't change that. The gym's screens should look the same on every computer, and the developer wanted shortcuts such as "אתמול" and "שלשום".

The constraints: the shared look is our own plain CSS (decision 0034), and the content security policy allows styles only from our own files (decision 0050), while component libraries often add `<style>` tags at runtime.

## Options
- **The browser's date field**: no code, but its format depends on each computer's settings. Rejected by the developer for that reason.
- **The phone's date-of-birth picker** (year, then month, then day): already ours, but built for birthdays, with no typing. Not taken.
- **Our own text field with the browser's calendar behind a button**: built and tried; numbers everywhere and no dependency, but a plainer calendar, no shortcuts, and typing and checks to maintain. The developer preferred Mantine's.
- **Mantine's date components** (`@mantine/dates`): a Hebrew, right-to-left calendar with presets. Four more packages, a larger admin build, and global styles and `<style>` tags to keep out.

## Decision
- **Mantine's `DateInput`**, the typed version of its date picker with the same calendar and presets, wrapped in one component: `frontend/src/admin/layout/DayField.tsx`. It picks one day, not a range.
- **Only `DayField` imports Mantine.** The rest of the app keeps our own CSS and components; using more of Mantine is a new decision.
- **No global styles.** It imports only the style files of the parts it uses, never `@mantine/core/styles.css` or `global.css`, which would restyle every staff screen. Colours, corners and font come from our theme's tokens (`DayField.module.css`).
- **The security policy stays as it is.** `withCssVariables={false}` and `withGlobalClasses={false}` switch the `<style>` tags off; the variables come from `default-css-variables.css`.
- **Our own reading of typed dates** (`17.12.2026`, `17/12/2026`, `17122026`): nothing changes until the whole date is in. The server still checks the day and the permission.

## Consequences
- The day looks the same on every computer, and other staff screens can use `DayField`. The activity log's filters and the desk's date-of-birth fields still use the browser's field.
- The admin script grew from 436 KB to 611 KB (183 KB compressed). The phone build is unchanged.
- `@mantine/core`, `@mantine/dates` and `@mantine/hooks` must be updated together, to the same version, and the dashboard's calendar checked by eye afterwards: our `base.css` table and button styles reach into it, and `DayField.module.css` undoes them.
- Using another Mantine part inside `DayField` means importing its style file too, and checking the browser console for security policy errors.
