// Every phone page: the gym's logo at the top, one narrow column below,
// over the install's background picture when it has one.
// Mobile first; on a wider screen the column just stays narrow.
// The "כניסה" page and the check-in result show the logo large themselves,
// so they hide the top bar while they're on screen (useHideTopBar), and the
// logo shows once.
// When staff have uploaded a picture of the week's opening hours, a
// "שעות פתיחה" link under the page shows it in place of the page, which
// stays mounted behind it, so coming back doesn't check in again.
import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { Brand } from "../shared/Brand";
import { HoursPicture } from "./HoursPicture";
import { useBranding } from "./branding";
import styles from "./Layout.module.css";

const HideTopBar = createContext<(hidden: boolean) => void>(() => {});

/** Hides the top bar while the calling component is on screen. */
export function useHideTopBar() {
  const setHidden = useContext(HideTopBar);
  useEffect(() => {
    setHidden(true);
    return () => setHidden(false);
  }, [setHidden]);
}

export function Layout({ children }: { children: ReactNode }) {
  const branding = useBranding();
  const [topBarHidden, setTopBarHidden] = useState(false);
  const [hoursOpen, setHoursOpen] = useState(false);
  const hasHours = branding?.has_hours_picture ?? false;
  return (
    <div
      className={
        branding?.has_background
          ? `${styles.screen} ${styles.withBackground}`
          : styles.screen
      }
    >
      {!topBarHidden && (
        <header className={styles.top}>
          <Brand branding={branding} size="phoneHeader" />
        </header>
      )}
      <HideTopBar.Provider value={setTopBarHidden}>
        <main className={styles.column}>
          {hasHours && hoursOpen && (
            <>
              <h1 className={styles.hoursHeading}>שעות הפתיחה</h1>
              <HoursPicture />
              <button
                type="button"
                className={styles.hoursBack}
                onClick={() => setHoursOpen(false)}
              >
                חזרה
              </button>
            </>
          )}
          <div hidden={hasHours && hoursOpen}>{children}</div>
          {hasHours && !hoursOpen && (
            <p className={styles.hoursLink}>
              <button type="button" onClick={() => setHoursOpen(true)}>
                שעות פתיחה
              </button>
            </p>
          )}
        </main>
      </HideTopBar.Provider>
    </div>
  );
}
