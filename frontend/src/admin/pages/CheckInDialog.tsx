// Manual check-in at the desk (design doc: "Manual check-in"; decisions
// 0004, 0017, 0032), from the customer list and the customer's page.
//
// The dialog shows only what check-in needs (decision 0023): the name,
// whether the health form is valid, and this month's plan or the active
// punch card. It reads them from GET .../health-form and GET .../plan;
// POST .../check-in decides again on the server, in the same order as the
// phone. An active card pays with an entry, whoever checks in. With no plan
// and no card, the manager picks a plan or sells a card; an instructor's
// check-in records single entry (decisions 0017, 0042), except for a special
// group's member: they have no single entry, so every role picks. When the
// check-in will record a new single entry, an optional field takes the
// host's name, for a guest without a phone (decision 0074). No valid
// health form, no check-in (decision 0004).
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, type Schemas } from "../backend/client";
import {
  CUSTOMER_LIST_KEY,
  checkinsKey,
  formatDate,
  formatTime,
  healthFormKey,
  planKey,
} from "../customers";
import { can } from "../roles";
import { PLAN_NAMES, formatMonth, formatShekels, type Plan } from "../prices";
import { LAST_CARD_ENTRY, entriesLeftText } from "../../shared/plans";
import { nextOpeningText } from "../../shared/openingHours";
import { useSession } from "../session";
import { fetchStatus } from "./CustomerHealthForm";
import { describe, fetchPlan } from "./CustomerPlan";
import {
  NoConnection,
  NO_CONNECTION_TRY_AGAIN,
} from "../../shared/NoConnection";
import { Field } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { StatusBadge } from "../../shared/Status";
import styles from "./CheckInDialog.module.css";

type CheckedIn = Schemas["CheckedIn"];
type PlanOption = Schemas["PlanOption"];

const PRICE_NOT_SET = "המחיר לא נקבע. יש להזין אותו במסך המחירים.";

// app/core/guest_hosts.py has the same limit.
const HOST_NAME_MAX_LENGTH = 60;

type Props = {
  customerId: number;
  name: string;
  /** The page's main button (the customer page); a quiet one in a list. */
  primary?: boolean;
};

/** A "Check in" button that opens the dialog. */
export function CheckInButton({ customerId, name, primary = false }: Props) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className={primary ? ui.primary : undefined}
        onClick={() => setOpen(true)}
      >
        רישום כניסה
      </button>
      {open && (
        <CheckInDialog
          customerId={customerId}
          name={name}
          onClose={() => {
            setOpen(false);
            // The list's last visit is refreshed only once the dialog
            // closes: the dialog sits in the list's row, and a refreshed
            // list can drop that row (a "came in" filter, another page),
            // taking the dialog and its answer with it.
            void queryClient.invalidateQueries({ queryKey: CUSTOMER_LIST_KEY });
          }}
        />
      )}
    </>
  );
}

function CheckInDialog({
  customerId,
  name,
  onClose,
}: Props & { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    // Development runs effects twice (StrictMode); opening an open dialog
    // throws in some browsers. No cleanup: closing fires onClose, which
    // would unmount the dialog right after the second run opened it.
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  const close = () => ref.current?.close();

  return (
    // Escape closes a modal dialog; onClose tells React.
    <dialog ref={ref} onClose={onClose} className={styles.dialog}>
      <h2 className={styles.title}>
        רישום כניסה
        <span className={styles.who}>{name}</span>
      </h2>
      <div className={styles.body}>
        <CheckInBody customerId={customerId} close={close} />
      </div>
      <div className={styles.footer}>
        <button type="button" onClick={close}>
          סגירה
        </button>
      </div>
    </dialog>
  );
}

/** `close`: the links close the dialog as they go, since one may lead to
 * the page that's already open (the customer's own page). */
function CheckInBody({
  customerId,
  close,
}: {
  customerId: number;
  close: () => void;
}) {
  const session = useSession();
  const queryClient = useQueryClient();
  const manager = can(session, "plans.choose");
  const health = useQuery({
    queryKey: healthFormKey(customerId),
    queryFn: () => fetchStatus(customerId),
  });
  const plan = useQuery({
    queryKey: planKey(customerId),
    queryFn: () => fetchPlan(customerId),
  });
  const [picked, setPicked] = useState<Plan | null>(null);
  const [host, setHost] = useState("");
  const [result, setResult] = useState<CheckedIn | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  if (health.isPending || plan.isPending) return null;
  if (health.isError || plan.isError) {
    return <NoConnection />;
  }

  const singleEntry = plan.data.check_in_options.find(
    (option) => option.plan === "single_entry",
  );
  // A special group's member isn't offered single entry, so an instructor
  // picks for them too. The server checks it again.
  const picks = manager || singleEntry === undefined;

  // This check-in records a new single entry, so it may name a host.
  const newSingleEntry =
    !plan.data.covering &&
    !plan.data.punch_card &&
    (picks ? picked === "single_entry" : true);
  const hostField = newSingleEntry && (
    <Field id="host-name" label="אורח של (לא חובה)">
      <input
        id="host-name"
        autoComplete="off"
        maxLength={HOST_NAME_MAX_LENGTH}
        value={host}
        onChange={(event) => setHost(event.target.value)}
        // The dialog opens with the cursor here, in an optional field:
        // Enter still confirms, as it does on the button.
        onKeyDown={(event) => {
          if (event.key === "Enter" && !sending) void checkIn();
        }}
      />
    </Field>
  );

  async function checkIn() {
    setMessage(null);
    setSending(true);
    try {
      const { data, error, response } = await api.POST(
        "/api/customers/{customer_id}/check-in",
        {
          params: { path: { customer_id: customerId } },
          body: {
            ...(picks && picked && { plan: picked }),
            ...(newSingleEntry && host.trim() && { host_name: host.trim() }),
          },
        },
      );
      if (data) {
        setResult(data);
        // A check-in can choose this month's plan (single entry, or the
        // manager's pick). The list's last visit waits for the dialog to
        // close (CheckInButton).
        // A card's entries change with every check-in.
        void queryClient.invalidateQueries({ queryKey: planKey(customerId) });
        void queryClient.invalidateQueries({
          queryKey: checkinsKey(customerId),
        });
        return;
      }
      if (response.status === 409 && error && "error" in error) {
        switch (error.error) {
          case "health_form_required":
            // Shown in place of the button: the form's status changed.
            queryClient.setQueryData(
              healthFormKey(customerId),
              error.health_form,
            );
            return;
          case "plan_required":
            // Since the dialog opened a plan was cleared, or the customer
            // joined a special group: pick from what's offered now.
            setPicked(null);
            void queryClient.invalidateQueries({
              queryKey: planKey(customerId),
            });
            setMessage("אין מסלול לחודש הזה. יש לבחור מסלול.");
            return;
          case "gym_closed":
            // Outside the opening hours: nobody can check in, the manager
            // included (requested change 6).
            setMessage(
              error.next_opening === null
                ? "חדר הכושר סגור עכשיו. אין כניסות מחוץ לשעות הפתיחה."
                : `חדר הכושר סגור עכשיו. אין כניסות מחוץ לשעות הפתיחה. נפתח שוב ${nextOpeningText(error.next_opening)}.`,
            );
            return;
          case "price_not_set":
            setMessage(PRICE_NOT_SET);
            return;
          case "customer_inactive":
            setMessage("הלקוח לא פעיל. יש להפעיל אותו מחדש קודם.");
            return;
        }
      }
      setMessage(
        response.status === 403
          ? "אין הרשאה לבחור מסלול."
          : "הרישום נכשל. נסו שוב.",
      );
    } catch {
      setMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  if (result) {
    const at = formatTime(result.checked_in_at);
    return (
      <p role="status" className={styles.result}>
        <strong className={styles.resultTime}>{at}</strong>
        {result.outcome === "checked_in"
          ? "הכניסה נרשמה."
          : "הלקוח כבר נרשם לפני פחות מ-4 שעות. לא נרשמה כניסה נוספת."}
        {result.plan && ` מסלול: ${PLAN_NAMES[result.plan.plan]}.`}
        {result.punch_card &&
          (result.punch_card.entries_left === 0
            ? ` ${LAST_CARD_ENTRY}.`
            : ` כרטיסייה: ${entriesLeftText(result.punch_card.entries_left)}, עד ${formatDate(result.punch_card.valid_until)}.`)}
      </p>
    );
  }

  // The server says whether the form lets the customer in (decision 0041:
  // one waiting for the manager's review does).
  const formValid = health.data.allows_check_in;
  // Only staff who review forms are ever sent "waiting for review".
  const waiting = health.data.state === "needs_doctor_note";
  const covering = plan.data.covering;
  const card = plan.data.punch_card;

  let action: ReactNode;
  if (!formValid) {
    action = (
      <p role="alert">
        אין כניסה בלי הצהרת בריאות בתוקף.{" "}
        <Link to={`/customers/${customerId}/health-form`} onClick={close}>
          מילוי ההצהרה כאן, במחשב
        </Link>
      </p>
    );
  } else if (covering || card) {
    action = <CheckInSubmit sending={sending} onClick={checkIn} />;
  } else if (picks) {
    action = (
      <PlanPicker
        options={plan.data.check_in_options}
        picked={picked}
        onPick={setPicked}
        sending={sending}
        onSubmit={checkIn}
      >
        {hostField}
      </PlanPicker>
    );
  } else if (singleEntry.amount_agorot === null) {
    action = <p role="alert">{PRICE_NOT_SET}</p>;
  } else {
    action = (
      <>
        <p>
          אין מסלול לחודש הזה: תירשם {PLAN_NAMES.single_entry} (
          {formatShekels(singleEntry.amount_agorot)}).
        </p>
        {hostField}
        <CheckInSubmit sending={sending} onClick={checkIn} />
      </>
    );
  }

  return (
    <>
      <dl className={styles.summary}>
        <dt>הצהרת בריאות</dt>
        <dd>
          {waiting ? (
            <StatusBadge tone="warn">ממתינה לבדיקה</StatusBadge>
          ) : (
            <StatusBadge tone={formValid ? "ok" : "stop"}>
              {formValid ? "בתוקף" : "לא בתוקף"}
            </StatusBadge>
          )}
        </dd>
        <dt>מסלול לחודש {formatMonth(plan.data.current_month)}</dt>
        <dd>
          {/* A card pays before the month's plan (decision 0057). */}
          {card ? (
            <>
              <StatusBadge tone="ok">כרטיסייה</StatusBadge>{" "}
              {entriesLeftText(card.entries_left)}, עד{" "}
              {formatDate(card.valid_until)}
            </>
          ) : covering ? (
            describe(covering)
          ) : (
            <StatusBadge tone="warn">אין</StatusBadge>
          )}
        </dd>
      </dl>
      {message && <p role="alert">{message}</p>}
      {action}
    </>
  );
}

function CheckInSubmit({
  sending,
  disabled = false,
  onClick,
}: {
  sending: boolean;
  disabled?: boolean;
  onClick: () => Promise<void>;
}) {
  return (
    <button
      type="button"
      className={`${ui.primary} ${styles.confirm}`}
      disabled={sending || disabled}
      onClick={() => void onClick()}
    >
      אישור כניסה
    </button>
  );
}

/** The staff member's pick for a month with no plan: a plan, or a punch card,
 * at its price. One without a price can't be picked. `children` go between
 * the options and the button. */
function PlanPicker({
  options,
  picked,
  onPick,
  sending,
  onSubmit,
  children,
}: {
  options: PlanOption[];
  picked: Plan | null;
  onPick: (plan: Plan) => void;
  sending: boolean;
  onSubmit: () => Promise<void>;
  children?: ReactNode;
}) {
  return (
    <>
      <fieldset>
        <legend>אין מסלול לחודש הזה. בחירת מסלול:</legend>
        <div className={ui.choices}>
          {options.map((option) => (
            <label key={option.plan} className={ui.choice}>
              <input
                type="radio"
                name="check-in-plan"
                checked={picked === option.plan}
                disabled={option.amount_agorot === null}
                onChange={() => onPick(option.plan)}
              />
              {PLAN_NAMES[option.plan]}
              <span className={ui.choicePrice}>
                {option.amount_agorot === null
                  ? "המחיר לא נקבע"
                  : formatShekels(option.amount_agorot)}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      {children}
      <CheckInSubmit
        sending={sending}
        disabled={picked === null}
        onClick={onSubmit}
      />
    </>
  );
}
