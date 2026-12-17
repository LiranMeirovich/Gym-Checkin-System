// The week's opening hours, as the picture staff uploaded (requested
// change 6), on the "closed" screen and behind the "שעות פתיחה" link.
import styles from "./HoursPicture.module.css";

export const HOURS_PICTURE_ADDRESS = "/api/opening-hours/picture";

export function HoursPicture() {
  return (
    <img
      src={HOURS_PICTURE_ADDRESS}
      alt="שעות הפתיחה של השבוע"
      className={styles.picture}
    />
  );
}
