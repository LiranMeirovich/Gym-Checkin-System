// Checking in, once the phone is linked and its health form is valid
// (design doc: "Check-in flow"). Opening the page records nothing: the
// customer taps "כניסה" to send the check-in, so an old tab opened at home
// can't check anyone in (requested change 7). The same tap follows linking,
// signing up and signing the form. If no plan or punch
// card covers the customer, the plan page shows the plans and the punch
// card with their prices; tapping one asks to confirm it, and confirming
// chooses it (or buys the card) and checks in, in the same request.
//
// The server decides everything: a refusal for the health form sends the
// page back to the form, a 401 back to the link form. Outside the opening
// hours nothing is recorded: the page says the gym is closed, when it
// opens again and shows the week's hours picture (requested change 6).
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { formatDay } from "../../shared/dates";
import {
  LAST_CARD_ENTRY,
  PLAN_NAMES,
  entriesLeftText,
  formatMonth,
  formatShekels,
  type Plan,
} from "../../shared/plans";
import { formatTime } from "../times";
import { nextOpeningText } from "../../shared/openingHours";
import { HoursPicture } from "../HoursPicture";
import { StatusBadge } from "../../shared/Status";
import { Brand } from "../../shared/Brand";
import { useBranding } from "../branding";
import { useHideTopBar } from "../Layout";
import styles from "./Phone.module.css";

type CheckedIn = Schemas["CheckedIn"];
type PlanRequired = Schemas["PlanRequired"];
type PlanOffer = Schemas["PlanOffer"];
type HealthFormStatus = Schemas["HealthFormStatus"];

type Answer =
  | { kind: "checked_in"; answer: CheckedIn }
  | { kind: "plan_required"; answer: PlanRequired }
  | { kind: "price_not_set" }
  | { kind: "gym_closed"; nextOpening: string | null }
  | { kind: "health_form_required"; status: HealthFormStatus }
  | { kind: "not_linked" };

async function sendCheckIn(plan: Plan | null): Promise<Answer> {
  const { data, error, response } = await api.POST("/api/check-in", {
    body: plan === null ? {} : { plan },
  });
  if (data) return { kind: "checked_in", answer: data };
  if (response.status === 401) return { kind: "not_linked" };
  if (response.status === 409 && error && "detail" in error) {
    switch (error.detail) {
      case "plan_required":
        return { kind: "plan_required", answer: error };
      case "price_not_set":
        return { kind: "price_not_set" };
      case "gym_closed":
        return { kind: "gym_closed", nextOpening: error.next_opening };
      case "health_form_required":
        return { kind: "health_form_required", status: error.health_form };
    }
  }
  throw new Error(`POST /api/check-in failed: ${response.status}`);
}

type Props = {
  firstName: string;
  // The last day of the customer's health form, shown with the check-in.
  formValidUntil: string | null;
  // The server says the form isn't valid after all (it expired, say).
  onHealthFormRequired: (status: HealthFormStatus) => void;
  // The phone's link is gone.
  onNotLinked: () => void;
};

export function CheckInStep({
  firstName,
  formValidUntil,
  onHealthFormRequired,
  onNotLinked,
}: Props) {
  const [priceGone, setPriceGone] = useState(false);
  const checkIn = useMutation({
    mutationFn: sendCheckIn,
    onSuccess: (result) => {
      if (result.kind === "health_form_required") {
        onHealthFormRequired(result.status);
      } else if (result.kind === "not_linked") {
        onNotLinked();
      } else if (result.kind === "price_not_set") {
        // Ask again: the answer has the plans with their current prices.
        setPriceGone(true);
        checkIn.mutate(null);
      }
    },
  });

  if (checkIn.isIdle) {
    return (
      <EnterPage firstName={firstName} onEnter={() => checkIn.mutate(null)} />
    );
  }
  if (checkIn.isError) {
    return (
      <>
        <h1 className={styles.heading}>שלום, {firstName}</h1>
        <p role="alert">אין חיבור לשרת.</p>
        <button
          type="button"
          className={styles.wide}
          onClick={() => checkIn.mutate(null)}
        >
          לנסות שוב
        </button>
      </>
    );
  }
  const result = checkIn.data;
  if (checkIn.isPending || result === undefined) {
    return <Waiting firstName={firstName} />;
  }
  if (result.kind === "checked_in") {
    return (
      <CheckedInPage
        firstName={firstName}
        answer={result.answer}
        formValidUntil={formValidUntil}
      />
    );
  }
  if (result.kind === "gym_closed") {
    return (
      <ClosedPage firstName={firstName} nextOpening={result.nextOpening} />
    );
  }
  if (result.kind === "plan_required") {
    return (
      <PlanPage
        firstName={firstName}
        answer={result.answer}
        priceGone={priceGone}
        onChoose={(plan) => {
          setPriceGone(false);
          checkIn.mutate(plan);
        }}
      />
    );
  }
  // The other answers hand over to CheckIn (the form, or the link form).
  return null;
}

/** The gym's logo, large, over the greeting: the top of the "כניסה" page, of
 * the wait after it and of the result. All three show it in the same place
 * and hide the top bar, so the page doesn't jump and the logo shows once. */
function Welcome({ firstName }: { firstName: string }) {
  const branding = useBranding();
  useHideTopBar();
  return (
    <div className={styles.welcome}>
      <Brand branding={branding} size="result" />
      <h1 className={styles.greeting}>שלום, {firstName}</h1>
    </div>
  );
}

/** Before anything is sent: the customer confirms they're at the gym. */
function EnterPage({
  firstName,
  onEnter,
}: {
  firstName: string;
  onEnter: () => void;
}) {
  return (
    <div className={styles.enterPage}>
      <Welcome firstName={firstName} />
      <p className={styles.enterLead}>לחצו כדי לאשר הגעה</p>
      <form
        className={styles.enterForm}
        onSubmit={(event) => {
          event.preventDefault();
          onEnter();
        }}
      >
        <button type="submit" className={styles.enter}>
          כניסה
        </button>
      </form>
    </div>
  );
}

/** A new check-in's mark: a white tick on a green disc. */
function CheckMark() {
  return (
    <svg className={styles.resultMark} viewBox="0 0 48 48" aria-hidden="true">
      <circle cx="24" cy="24" r="24" />
      <path d="M14 25l7 7 13-15" />
    </svg>
  );
}

/** A repeat's mark: a clock, amber, quieter than the tick. */
function ClockMark() {
  return (
    <svg className={styles.resultMark} viewBox="0 0 48 48" aria-hidden="true">
      <circle cx="24" cy="24" r="24" />
      <circle className={styles.clockFace} cx="24" cy="24" r="13" />
      <path d="M24 17v8l5 3" />
    </svg>
  );
}

/** While the check-in is on its way. */
function Waiting({ firstName }: { firstName: string }) {
  return (
    <div className={styles.enterPage}>
      <Welcome firstName={firstName} />
      <p className={styles.enterLead}>רושמים כניסה…</p>
    </div>
  );
}

function CheckedInPage({
  firstName,
  answer,
  formValidUntil,
}: {
  firstName: string;
  answer: CheckedIn;
  formValidUntil: string | null;
}) {
  const time = formatTime(answer.checked_in_at);
  const repeat = answer.outcome !== "checked_in";
  return (
    <>
      <div
        role="status"
        className={repeat ? styles.resultRepeat : styles.result}
      >
        <Welcome firstName={firstName} />
        {repeat ? (
          <>
            <p className={styles.resultWord}>
              <ClockMark />
              כבר נרשמת
            </p>
            <p className={styles.resultTime}>
              בשעה <bdi>{time}</bdi>. אין צורך להירשם שוב.
            </p>
          </>
        ) : (
          <>
            <p className={styles.resultWord}>
              <CheckMark />
              אימון טוב!
            </p>
            <p className={styles.resultTime}>
              הכניסה נרשמה בשעה <bdi>{time}</bdi>
            </p>
          </>
        )}
      </div>
      <ul className={styles.facts}>
        {answer.plan && (
          <li>
            <StatusBadge tone="ok">מסלול</StatusBadge>
            {planLine(answer.plan)}
          </li>
        )}
        {answer.punch_card && (
          <li>
            <StatusBadge tone="ok">כרטיסייה</StatusBadge>
            {answer.punch_card.entries_left === 0 ? (
              `${LAST_CARD_ENTRY}.`
            ) : (
              <>
                {entriesLeftText(answer.punch_card.entries_left)}, בתוקף עד{" "}
                <bdi>{formatDay(answer.punch_card.valid_until)}</bdi>
              </>
            )}
          </li>
        )}
        {formValidUntil && (
          <li>
            <StatusBadge tone="ok">הצהרת בריאות</StatusBadge>
            בתוקף עד <bdi>{formatDay(formValidUntil)}</bdi>
          </li>
        )}
      </ul>
    </>
  );
}

/** Outside the opening hours: nothing was recorded. */
function ClosedPage({
  firstName,
  nextOpening,
}: {
  firstName: string;
  nextOpening: string | null;
}) {
  const branding = useBranding();
  return (
    <>
      <p className={styles.lead}>שלום, {firstName}</p>
      <h1 className={styles.heading}>חדר הכושר סגור עכשיו</h1>
      <div role="alert" className={styles.closed}>
        <p>אפשר לרשום כניסה רק בשעות הפתיחה.</p>
        {nextOpening && (
          <p className={styles.closedNext}>
            נפתח שוב {nextOpeningText(nextOpening)}
          </p>
        )}
      </div>
      {branding?.has_hours_picture && <HoursPicture />}
    </>
  );
}

/** What covers this month, in one line. */
function planLine(plan: Schemas["CoveringPlan"]): string {
  switch (plan.plan) {
    case "monthly":
      return `מסלול חודשי ל־${formatMonth(plan.start_month)}.`;
    case "single_entry":
      return `כניסה חד פעמית: כל כניסה החודש נספרת בנפרד.`;
  }
}

function PlanPage({
  firstName,
  answer,
  priceGone,
  onChoose,
}: {
  firstName: string;
  answer: PlanRequired;
  priceGone: boolean;
  onChoose: (plan: Plan) => void;
}) {
  // The option tapped, waiting for Confirm; nothing is sent until then.
  const [tapped, setTapped] = useState<PlanOffer | null>(null);
  const month = formatMonth(answer.month);
  const anyPrice = answer.options.some((o) => o.price_agorot !== null);
  if (tapped !== null && tapped.price_agorot !== null) {
    return (
      <>
        <p className={styles.lead}>שלום, {firstName}</p>
        <h1 className={styles.heading}>אישור הבחירה</h1>
        <div className={styles.panel}>
          <p className={styles.planName}>{PLAN_NAMES[tapped.plan]}</p>
          <p className={styles.planPrice}>
            {priceText(tapped, tapped.price_agorot, answer.month)}
          </p>
        </div>
        <form
          className={styles.confirm}
          onSubmit={(event) => {
            event.preventDefault();
            onChoose(tapped.plan);
          }}
        >
          <button type="submit" className={styles.wide}>
            אישור
          </button>
          <button
            type="button"
            className={styles.wide}
            onClick={() => setTapped(null)}
          >
            חזרה
          </button>
        </form>
      </>
    );
  }
  return (
    <>
      <p className={styles.lead}>שלום, {firstName}</p>
      <h1 className={styles.heading}>בחירת מסלול ל־{month}</h1>
      {priceGone && <p role="alert">המחיר של המסלול שנבחר השתנה. בחרו שוב.</p>}
      {anyPrice ? (
        <p>
          זו הכניסה הראשונה החודש. בחירת מסלול רושמת את הכניסה, והמסלול נקבע
          לחודש הזה. לשינוי אחר כך יש לפנות למנהל/ת.
        </p>
      ) : (
        <p role="alert">
          אי אפשר לבחור מסלול כרגע. פנו לצוות בדלפק, והם ירשמו את הכניסה.
        </p>
      )}
      <ul className={styles.plans}>
        {answer.options.map((option) => (
          <li key={option.plan}>
            <button
              type="button"
              className={styles.plan}
              disabled={option.price_agorot === null}
              onClick={() => setTapped(option)}
            >
              <span className={styles.planName}>{PLAN_NAMES[option.plan]}</span>
              <span className={styles.planPrice}>
                {option.price_agorot === null
                  ? "המחיר עדיין לא נקבע"
                  : priceText(option, option.price_agorot, answer.month)}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}

/** "₪250 לחודש 11/2026", and so on. The card's size and last day come
 * with its offer, from the server. */
function priceText(offer: PlanOffer, agorot: number, month: string): string {
  const price = formatShekels(agorot);
  switch (offer.plan) {
    case "monthly":
      return `${price} לחודש ${formatMonth(month)}`;
    case "single_entry":
      return `${price} לכל כניסה החודש`;
    case "punch_card":
      return offer.entries === null || offer.valid_until === null
        ? price
        : `${price} ל־${offer.entries} כניסות, בתוקף עד ${formatDay(offer.valid_until)}`;
  }
}
