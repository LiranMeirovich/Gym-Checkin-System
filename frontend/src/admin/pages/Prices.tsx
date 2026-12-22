// The price table: what's in effect this month, upcoming changes and the
// full history, for all staff: the regular prices, and the ones every special
// group pays. The manager also gets the change form. Hiding
// the form is never the protection: the server checks `prices.edit`.
import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { formatDate } from "../customers";
import { can } from "../roles";
import {
  GROUP_PLANS,
  PLANS,
  formatMonth,
  formatShekels,
  priceField,
  priceName,
  priceRowName,
  shekelsToAgorot,
  type Plan,
} from "../prices";
import { useSession } from "../session";
import { Field, PageHead } from "../layout/ui";
import ui from "../layout/ui.module.css";
import styles from "./Prices.module.css";
import {
  NoConnection,
  NO_CONNECTION_TRY_AGAIN,
} from "../../shared/NoConnection";

const PRICES_KEY = ["prices"] as const;

type Overview = Schemas["PriceOverview"];

async function fetchPrices() {
  const { data, response } = await api.GET("/api/prices");
  if (data) return data;
  throw new Error(`GET /api/prices failed: ${response.status}`);
}

export function Prices() {
  const session = useSession();
  const { data, isPending, isError } = useQuery({
    queryKey: PRICES_KEY,
    queryFn: fetchPrices,
  });

  return (
    <>
      <PageHead title="מחירון" />
      {isPending ? null : isError ? (
        <NoConnection />
      ) : (
        <>
          <Current overview={data} />
          <Rows
            title="שינויים עתידיים"
            rows={data.upcoming}
            empty="אין שינויים מתוכננים."
          />
          {can(session, "prices.edit") && <ChangeForm overview={data} />}
          <Rows
            title="היסטוריה"
            rows={data.history}
            empty="עדיין אין מחירים."
          />
        </>
      )}
    </>
  );
}

function Current({ overview }: { overview: Overview }) {
  function cell(plan: Plan, forGroups: boolean) {
    if (forGroups && !GROUP_PLANS.includes(plan)) return <NoGroupPrice />;
    const price = overview.current.find(
      (c) => c.plan === plan && c.for_groups === forGroups,
    );
    if (price?.amount_agorot == null || !price.valid_from_month) {
      return <span className={styles.notSet}>לא נקבע</span>;
    }
    return (
      <>
        <span className={styles.amount}>
          <span dir="ltr">{formatShekels(price.amount_agorot)}</span>
        </span>
        <span className={styles.since}>
          מ-<span dir="ltr">{formatMonth(price.valid_from_month)}</span>
        </span>
      </>
    );
  }

  return (
    <>
      <h2 className={ui.sectionTitle}>
        המחירים החודש (
        <span dir="ltr">{formatMonth(overview.current_month)}</span>)
      </h2>
      <div className={ui.tablePanel}>
        <table className={styles.current}>
          <thead>
            <tr>
              <th>תוכנית</th>
              <th>מחיר רגיל</th>
              <th>אוכלוסיות מיוחדות</th>
            </tr>
          </thead>
          <tbody>
            {PLANS.map((plan) => (
              <tr key={plan}>
                <th scope="row">
                  {priceRowName(plan, overview.punch_card_entries)}
                </th>
                <td>{cell(plan, false)}</td>
                <td>{cell(plan, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** Special groups have no single entry, so there's no price to show. */
function NoGroupPrice() {
  return <span className={ui.muted}>אין</span>;
}

function Rows({
  title,
  rows,
  empty,
}: {
  title: string;
  rows: Schemas["PriceRow"][];
  empty: string;
}) {
  return (
    <>
      <h2 className={ui.sectionTitle}>{title}</h2>
      {rows.length === 0 ? (
        <div className={ui.tablePanel}>
          <p className={ui.empty}>{empty}</p>
        </div>
      ) : (
        <div className={ui.tablePanel}>
          <table>
            <thead>
              <tr>
                <th>תוכנית</th>
                <th>מחיר</th>
                <th>בתוקף מ-</th>
                <th>הוזן בתאריך</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>{priceName(row.plan, row.for_groups)}</td>
                  <td>
                    <span dir="ltr">{formatShekels(row.amount_agorot)}</span>
                  </td>
                  <td>
                    <span dir="ltr">{formatMonth(row.valid_from_month)}</span>
                  </td>
                  <td>
                    <span dir="ltr">{formatDate(row.created_at)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function ChangeForm({ overview }: { overview: Overview }) {
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(overview.current_month);
  // Only the prices typed in are sent; an empty box leaves that price alone.
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Set<string>>(new Set());
  const [formError, setFormError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    setOutcome(null);

    const prices: Schemas["PriceChange"][] = [];
    const notAmounts = new Set<string>();
    // A price's field is the API's name for it in a refusal.
    for (const for_groups of [false, true]) {
      for (const plan of for_groups ? GROUP_PLANS : PLANS) {
        const field = priceField(plan, for_groups);
        const text = amounts[field]?.trim();
        if (!text) continue;
        const amount_agorot = shekelsToAgorot(text);
        if (amount_agorot === null) notAmounts.add(field);
        else prices.push({ plan, amount_agorot, for_groups });
      }
    }
    setErrors(notAmounts);
    if (notAmounts.size > 0) return;
    if (prices.length === 0) {
      setFormError("לא הוזן אף מחיר.");
      return;
    }

    setSending(true);
    try {
      const { data, error, response } = await api.POST("/api/prices", {
        body: { valid_from_month: month, prices },
      });
      if (data) {
        queryClient.setQueryData(PRICES_KEY, data);
        setAmounts({});
        // An amount already in effect for that month adds no row.
        setOutcome(
          data.history.length > overview.history.length
            ? "נשמר."
            : "לא נוסף דבר: המחירים האלה כבר בתוקף באותו חודש.",
        );
      } else if (response.status === 400 && error && "errors" in error) {
        setErrors(new Set(Object.keys(error.errors)));
      } else {
        setFormError("השמירה נכשלה. נסו שוב.");
      }
    } catch {
      // No answer at all; everything typed stays, to send again.
      setFormError(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  function amountBox(plan: Plan, forGroups: boolean) {
    const field = priceField(plan, forGroups);
    return (
      <>
        <input
          className={styles.amountInput}
          aria-label={priceName(plan, forGroups)}
          inputMode="decimal"
          dir="ltr"
          value={amounts[field] ?? ""}
          onChange={(event) =>
            setAmounts({ ...amounts, [field]: event.target.value })
          }
        />
        {errors.has(field) && (
          <span role="alert">
            סכום בין ₪0.01 ל-₪10,000, עד שתי ספרות אחרי הנקודה
          </span>
        )}
      </>
    );
  }

  return (
    <>
      <h2 className={ui.sectionTitle}>שינוי מחירים</h2>
      <form className={ui.panel} onSubmit={submit} autoComplete="off">
        <p className={ui.muted}>
          מחיר חדש חל מהחודש שנבחר ואילך, ושינויים עתידיים שכבר נקבעו נשארים.
          לקוחות שכבר בחרו תוכנית שומרים על המחיר שבחרו בו.
        </p>
        {formError && <p role="alert">{formError}</p>}
        {outcome && <p role="status">{outcome}</p>}
        <Field
          id="valid_from_month"
          label="בתוקף מחודש"
          error={
            errors.has("valid_from_month") &&
            "החודש הנוכחי או עד 24 חודשים קדימה"
          }
        >
          <input
            id="valid_from_month"
            className={styles.month}
            type="month"
            dir="ltr"
            value={month}
            min={overview.current_month}
            onChange={(event) => setMonth(event.target.value)}
            required
          />
        </Field>
        <table className={styles.changes}>
          <thead>
            <tr>
              <th>תוכנית</th>
              <th>מחיר רגיל (₪)</th>
              <th>אוכלוסיות מיוחדות (₪)</th>
            </tr>
          </thead>
          <tbody>
            {PLANS.map((plan) => (
              <tr key={plan}>
                <th scope="row">
                  {priceRowName(plan, overview.punch_card_entries)}
                </th>
                <td>{amountBox(plan, false)}</td>
                <td>
                  {GROUP_PLANS.includes(plan) ? (
                    amountBox(plan, true)
                  ) : (
                    <NoGroupPrice />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p>
          <button type="submit" disabled={sending}>
            שמירה
          </button>
        </p>
      </form>
    </>
  );
}
