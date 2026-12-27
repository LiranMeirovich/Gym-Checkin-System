// Under a parent's email field: whose email the parent should look for (its
// sender is the gym's name) and that it may land in spam.
import { useBranding } from "./branding";

export function ParentEmailNote() {
  const gymName = useBranding()?.gym_name;
  return (
    <p>
      {gymName ? (
        <>
          אמרו להורה לחפש מייל מאת <bdi>{gymName}</bdi>, גם בתיקיית הספאם.
        </>
      ) : (
        "אמרו להורה לחפש את המייל גם בתיקיית הספאם."
      )}
    </p>
  );
}
