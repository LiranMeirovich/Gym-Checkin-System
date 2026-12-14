// Every phone page: the gym's logo at the top, one narrow column below,
// over the install's background picture when it has one.
// Mobile first; on a wider screen the column just stays narrow.
// The check-in result shows the logo large itself, so it hides the top bar
// while it's on screen (useHideTopBar), and the logo shows once.
import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { Brand } from "../shared/Brand";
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
        <main className={styles.column}>{children}</main>
      </HideTopBar.Provider>
    </div>
  );
}
