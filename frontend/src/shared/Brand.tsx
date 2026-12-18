// The gym's logo, or its name when the install has no logo file (decision
// 0034). Each app fetches GET /api/branding through its own client and
// passes the answer in: shared code imports neither app.
import styles from "./Brand.module.css";

export type Branding = {
  gym_name: string | null;
  has_logo: boolean;
  has_background: boolean;
};

// Served by both apps from the install's git-ignored branding/ folder.
const LOGO_ADDRESS = "/branding/logo";

/** `size`: "header" in a top bar (the admin app's), "phoneHeader" in the
 * phone pages' top bar, "hero" at the top of a page, "result" over the
 * phone's check-in result. */
export function Brand({
  branding,
  size,
}: {
  branding: Branding | undefined;
  size: "header" | "phoneHeader" | "hero" | "result";
}) {
  // While the answer is on its way, keep the space so nothing jumps.
  if (!branding) return <span className={styles[size]} aria-hidden="true" />;
  const name = branding.gym_name ?? "";
  if (branding.has_logo) {
    // The name is read once: from the text beside the logo when it's
    // there (the admin header), otherwise from the logo (a generic name
    // before setup).
    const nameBeside = size === "header" && name !== "";
    return (
      <span className={`${styles.brand} ${styles[size]}`}>
        <img
          className={styles.logo}
          src={LOGO_ADDRESS}
          alt={nameBeside ? "" : name || "הלוגו של חדר הכושר"}
        />
        {nameBeside && <span className={styles.name}>{name}</span>}
      </span>
    );
  }
  return (
    <span className={`${styles.brand} ${styles[size]}`}>
      <span className={styles.wordmark}>{name}</span>
    </span>
  );
}
