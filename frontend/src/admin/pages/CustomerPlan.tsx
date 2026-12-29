// The Plan section of a customer's page: what covers this month (a plan,
// or an active punch card), the manager's choice for a month with no plan,
// changing or clearing this month's choice, every choice so far, and every
// punch card bought. The price comes from the server; the forms only send
// the plan and which month or choice they showed. A card is bought only at
// a check-in, never here, and nothing is chosen while one is active
// (decision 0042). An active card may be the customer's own or one shared
// with them; on the buyer's page the manager shares it with a partner
// (decision 0057, CardPartner). A card comes before this month's plan:
// a partner linked during a single-entry month uses the card.
// A guest's host (decision 0074) shows beside the plan and in the history,
// where the owner and managers change it (GuestHostDialog).
import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, type Schemas } from "../backend/client";
import { formatDate, planKey, type Customer } from "../customers";
import { can } from "../roles";
import { PLAN_NAMES, formatMonth, formatShekels, type Plan } from "../prices";
import { entriesLeftText } from "../../shared/plans";
import { useSession } from "../session";
import {
  NoConnection,
  NO_CONNECTION_TRY_AGAIN,
} from "../../shared/NoConnection";
import ui from "../layout/ui.module.css";
import { StatusBadge } from "../../shared/Status";
import styles from "./CustomerPlan.module.css";
import { CardPartner } from "./CardPartner";
import { GuestHostDialog } from "./GuestHostDialog";

type PlanStatus = Schemas["PlanStatus"];
type PlanChoice = Schemas["PlanChoiceRow"];
type PlanOption = Schemas["PlanOption"];
type PunchCard = Schemas["PunchCardRow"];

const PRICE_NOT_SET = "המחיר למסלול הזה לא נקבע. יש להזין אותו במסך המחירים.";
const CUSTOMER_INACTIVE = "הלקוח לא פעיל. יש להפעיל אותו מחדש קודם.";
const PUNCH_CARD_ACTIVE =
  "ללקוח יש כרטיסייה פעילה. אי אפשר לבחור או לשנות מסלול עד שהיא נגמרת.";

const REFUSALS: Record<string, string> = {
  month_not_choosable: "החודש התחלף מאז שהדף נפתח. רעננו את הדף.",
  price_not_set: PRICE_NOT_SET,
  month_covered: "לחודש הזה כבר יש מסלול.",
  punch_card_active: PUNCH_CARD_ACTIVE,
  customer_inactive: CUSTOMER_INACTIVE,
};

const CORRECTION_REFUSALS: Record<string, string> = {
  not_correctable: "אפשר לשנות רק מסלול שהתחיל בחודש הנוכחי.",
  price_not_set: PRICE_NOT_SET,
  no_change: "זה כבר המסלול והמחיר של החודש.",
  choice_replaced: "המסלול כבר שונה מאז שהדף נפתח. מוצג המצב העדכני.",
  month_covered: "המסלול החדש חופף לחודש שכבר יש לו מסלול.",
  punch_card_active: PUNCH_CARD_ACTIVE,
  customer_inactive: CUSTOMER_INACTIVE,
};

// Refusals after which the page was out of date: show what's there now.
const STALE = new Set([
  "month_covered",
  "choice_replaced",
  "punch_card_active",
  // Single entry, for a customer who joined a special group since.
  "not_a_choice",
]);

export async function fetchPlan(id: number): Promise<PlanStatus> {
  const { data, response } = await api.GET(
    "/api/customers/{customer_id}/plan",
    {
      params: { path: { customer_id: id } },
    },
  );
  if (data) return data;
  throw new Error(`GET /api/customers/${id}/plan failed: ${response.status}`);
}

export function CustomerPlan({ customer }: { customer: Customer }) {
  const session = useSession();
  // Kept here, not in the forms: a refusal can refresh the section and
  // swap the form, and the message must outlive that.
  const [message, setMessage] = useState<string | null>(null);
  const { data, isPending, isError } = useQuery({
    queryKey: planKey(customer.id),
    queryFn: () => fetchPlan(customer.id),
  });

  if (isPending) return null;
  if (isError) {
    return (
      <section className={ui.panel}>
        <h2>מסלול</h2>
        <NoConnection />
      </section>
    );
  }
  const canChoose = customer.active && can(session, "plans.choose");
  const canCorrect = customer.active && can(session, "plans.correct");
  const covering = data.covering;
  const card = data.punch_card;
  const ownCard = card !== null && card.buyer.id === customer.id;
  const canShare =
    customer.active && ownCard && can(session, "punch_cards.share");
  return (
    <section className={ui.panel}>
      <h2>מסלול לחודש {formatMonth(data.current_month)}</h2>
      {message && <p role="alert">{message}</p>}
      <div className={ui.statusLine}>
        {card ? (
          <>
            <StatusBadge tone="ok">
              {ownCard ? "כרטיסייה" : "כרטיסייה משותפת"}
            </StatusBadge>
            <strong>
              {entriesLeftText(card.entries_left)}, עד{" "}
              {formatDate(card.valid_until)}
            </strong>
            {ownCard ? (
              <span className={ui.muted}>
                {formatShekels(card.price_agorot)}, נקנתה ב־
                {formatDate(card.bought_at)}
                {card.partner && (
                  <>
                    , משותפת עם <PersonLink person={card.partner} />
                  </>
                )}
              </span>
            ) : (
              <span className={ui.muted}>
                הכרטיסייה של <PersonLink person={card.buyer} />
              </span>
            )}
          </>
        ) : covering ? (
          <>
            <StatusBadge tone="ok">יש מסלול</StatusBadge>
            <strong>{describe(covering)}</strong>
            {covering.host_name && (
              <span className={ui.muted}>
                אורח של <bdi>{covering.host_name}</bdi>
              </span>
            )}
          </>
        ) : (
          <>
            <StatusBadge tone="warn">אין מסלול</StatusBadge>
            <span className={ui.muted}>אין מסלול לחודש הזה.</span>
          </>
        )}
      </div>
      {canShare && card && (
        <CardPartner
          // Another card starts a fresh picker.
          key={card.id}
          customerId={customer.id}
          card={card}
          onMessage={setMessage}
        />
      )}
      {canChoose && !covering && !card && (
        <ChooseForm
          customerId={customer.id}
          month={data.current_month}
          options={data.options}
          onMessage={setMessage}
        />
      )}
      {canCorrect &&
        covering &&
        !card &&
        (data.correctable ? (
          <CorrectForm
            // A new covering choice starts a fresh form.
            key={covering.id}
            customerId={customer.id}
            choice={covering}
            options={data.options}
            onMessage={setMessage}
          />
        ) : (
          <p className={ui.note}>
            המסלול התחיל ב־{formatMonth(covering.start_month)}, ולכן אי אפשר
            לשנות אותו.
          </p>
        ))}
      <History
        customer={customer}
        choices={data.history}
        canEditHost={can(session, "plans.correct")}
      />
      <Cards cards={data.punch_cards} />
    </section>
  );
}

/** A link to another customer's page, by name. */
function PersonLink({ person }: { person: Schemas["CustomerName"] }) {
  return (
    <Link to={`/customers/${person.id}`}>
      {person.first_name} {person.last_name}
    </Link>
  );
}

/** "חופשי חודשי, ₪250". */
export function describe(choice: PlanChoice): string {
  if (choice.plan === null || choice.unit_price_agorot === null) {
    return "ללא מסלול";
  }
  const price = formatShekels(choice.unit_price_agorot);
  switch (choice.plan) {
    case "single_entry":
      return `${PLAN_NAMES.single_entry}, ${price} לכל כניסה`;
    case "monthly":
      return `${PLAN_NAMES.monthly}, ${price}`;
  }
}

type Answer = {
  data?: PlanStatus;
  error?: { error?: string } | object;
};

/** Sends a plan request and handles the answer the same way for every form:
 * new status into the cache, or a refusal message. Returns whether it
 * saved. */
function useSave(
  customerId: number,
  refusals: Record<string, string>,
  onMessage: (message: string | null) => void,
) {
  const queryClient = useQueryClient();
  const [sending, setSending] = useState(false);

  async function save(send: () => Promise<Answer>): Promise<boolean> {
    setSending(true);
    onMessage(null);
    try {
      const { data, error } = await send();
      if (data) {
        queryClient.setQueryData(planKey(customerId), data);
        return true;
      }
      const code =
        error && "error" in error && typeof error.error === "string"
          ? error.error
          : undefined;
      onMessage((code && refusals[code]) || "השמירה נכשלה. נסו שוב.");
      if (code && STALE.has(code)) {
        void queryClient.invalidateQueries({ queryKey: planKey(customerId) });
      }
    } catch {
      onMessage(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
    return false;
  }

  return { save, sending };
}

function ChooseForm({
  customerId,
  month,
  options,
  onMessage,
}: {
  customerId: number;
  month: string;
  options: PlanOption[];
  onMessage: (message: string | null) => void;
}) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const { save, sending } = useSave(customerId, REFUSALS, onMessage);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!plan) return;
    await save(() =>
      api.POST("/api/customers/{customer_id}/plan", {
        params: { path: { customer_id: customerId } },
        body: { plan, month },
      }),
    );
  }

  return (
    <form onSubmit={submit}>
      <PlanOptions
        legend={`בחירת מסלול לחודש ${formatMonth(month)}`}
        options={options}
        plan={plan}
        onChange={setPlan}
      />
      <button type="submit" disabled={sending || !plan}>
        שמירת המסלול
      </button>
    </form>
  );
}

function CorrectForm({
  customerId,
  choice,
  options,
  onMessage,
}: {
  customerId: number;
  choice: PlanChoice;
  options: PlanOption[];
  onMessage: (message: string | null) => void;
}) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [confirmingClear, setConfirmingClear] = useState(false);
  const { save, sending } = useSave(customerId, CORRECTION_REFUSALS, onMessage);

  function correct(to: Plan | null) {
    return save(() =>
      api.POST("/api/customers/{customer_id}/plan/corrections", {
        params: { path: { customer_id: customerId } },
        body: { replaces_id: choice.id, plan: to },
      }),
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (plan) await correct(plan);
  }

  return (
    <form onSubmit={submit} className={ui.subsection}>
      <PlanOptions
        legend="שינוי המסלול"
        options={options}
        plan={plan}
        onChange={setPlan}
      />
      {confirmingClear ? (
        <div className={ui.buttons}>
          <span>לבטל את המסלול? החודשים שהוא מכסה יישארו בלי מסלול.</span>
          <button
            type="button"
            className={styles.danger}
            disabled={sending}
            onClick={() => void correct(null)}
          >
            כן, לבטל
          </button>
          <button type="button" onClick={() => setConfirmingClear(false)}>
            לא
          </button>
        </div>
      ) : (
        <div className={ui.buttons}>
          <button type="submit" disabled={sending || !plan}>
            שינוי המסלול
          </button>
          <button
            type="button"
            disabled={sending}
            onClick={() => setConfirmingClear(true)}
          >
            ביטול המסלול
          </button>
        </div>
      )}
    </form>
  );
}

function PlanOptions({
  legend,
  options,
  plan,
  onChange,
}: {
  legend: string;
  options: PlanOption[];
  plan: Plan | null;
  onChange: (plan: Plan) => void;
}) {
  return (
    <fieldset>
      <legend>{legend}</legend>
      <div className={ui.choices}>
        {options.map((option) => (
          <label key={option.plan} className={ui.choice}>
            <input
              type="radio"
              name="plan"
              value={option.plan}
              checked={plan === option.plan}
              disabled={option.amount_agorot === null}
              onChange={() => onChange(option.plan)}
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
  );
}

function Cards({ cards }: { cards: PunchCard[] }) {
  if (cards.length === 0) return null;
  return (
    <div className={ui.subsection}>
      <h3>כרטיסיות</h3>
      <div className={ui.flushTable}>
        <table>
          <thead>
            <tr>
              <th>נקנתה</th>
              <th>בתוקף עד</th>
              <th>כניסות</th>
              <th>מחיר</th>
              <th>נקנתה על ידי</th>
            </tr>
          </thead>
          <tbody>
            {cards.map((card) => (
              <tr key={card.id}>
                <td>{formatDate(card.bought_at)}</td>
                <td>{formatDate(card.valid_until)}</td>
                <td>
                  <span dir="ltr">
                    {card.entries_used}/{card.entries}
                  </span>
                </td>
                <td>{formatShekels(card.price_agorot)}</td>
                <td>
                  {card.bought_by === "customer"
                    ? "הלקוח"
                    : (card.staff_name ?? "צוות")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Whether a history row is in force, was replaced, or is a "no plan" row. */
function state(choice: PlanChoice): string {
  if (choice.plan === null) return "ביטול מסלול";
  if (choice.replaced_by_id !== null) return "הוחלף";
  return "בתוקף";
}

function History({
  customer,
  choices,
  canEditHost,
}: {
  customer: Customer;
  choices: PlanChoice[];
  canEditHost: boolean;
}) {
  const queryClient = useQueryClient();
  // The single entry whose host is being changed.
  const [editing, setEditing] = useState<PlanChoice | null>(null);
  const [saved, setSaved] = useState(false);
  const [regenerate, setRegenerate] = useState<string | null>(null);
  if (choices.length === 0) return null;
  return (
    <div className={ui.subsection}>
      <h3>היסטוריית מסלולים</h3>
      {saved && <p role="status">השינוי נשמר.</p>}
      {regenerate && (
        <p role="alert">
          הדוח של {formatMonth(regenerate)} כבר הוכן: יש להכין אותו מחדש לפני
          השליחה.
        </p>
      )}
      {editing && (
        <GuestHostDialog
          customerId={customer.id}
          name={`${customer.first_name} ${customer.last_name}`}
          choice={editing}
          onSaved={(answer) => {
            queryClient.setQueryData(planKey(customer.id), answer.plan);
            setSaved(true);
            setRegenerate(answer.report_to_regenerate);
          }}
          onRefused={() =>
            void queryClient.invalidateQueries({
              queryKey: planKey(customer.id),
            })
          }
          onClose={() => setEditing(null)}
        />
      )}
      <div className={ui.flushTable}>
        <table>
          <thead>
            <tr>
              <th>חודשים</th>
              <th>מסלול</th>
              <th>מחיר</th>
              <th>מצב</th>
              <th>נבחר על ידי</th>
              <th>תאריך</th>
            </tr>
          </thead>
          <tbody>
            {choices.map((choice) => (
              <tr key={choice.id}>
                <td>
                  {formatMonth(choice.start_month)}
                  {choice.end_month !== choice.start_month &&
                    ` עד ${formatMonth(choice.end_month)}`}
                </td>
                <td>
                  {choice.plan === null ? "ללא מסלול" : PLAN_NAMES[choice.plan]}
                  {choice.host_name && (
                    <div className={ui.muted}>
                      אורח של <bdi>{choice.host_name}</bdi>
                    </div>
                  )}
                  {canEditHost && choice.host_editable && (
                    <button
                      type="button"
                      className={styles.hostButton}
                      onClick={() => {
                        setSaved(false);
                        setRegenerate(null);
                        setEditing(choice);
                      }}
                    >
                      {choice.host_name === null
                        ? "הוספת מארח/ת"
                        : "עריכת מארח/ת"}
                    </button>
                  )}
                </td>
                <td>
                  {choice.unit_price_agorot === null
                    ? "—"
                    : formatShekels(choice.unit_price_agorot)}
                </td>
                <td>{state(choice)}</td>
                <td>
                  {choice.chosen_by === "customer"
                    ? "הלקוח"
                    : (choice.staff_name ?? "צוות")}
                </td>
                <td>{formatDate(choice.chosen_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
