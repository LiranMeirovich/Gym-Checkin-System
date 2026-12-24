// The home screen: what's happening at the gym now (design doc: "Admin:
// dashboard"). Each list comes from its own route so other screens can
// reuse it; the instructor at the desk is the one watching it, and spots a
// check-in or sign-up that doesn't match who's in the gym. The manager also
// sees the health forms waiting for their review (decision 0041), and where
// last month's report stands (generated, emailed, approved, sent; red when
// an email failed) and when the last backup was made (red after 2 days
// without one; the server decides).
//
// The check-ins are split into a morning and an evening tab by the opening
// hours, by the server's rule; a day without both shifts is one list.
// The owner and managers can also look at an earlier day's check-ins. A
// row is amber while the customer's form still waits for a parent's
// signature, whatever day it's from.
//
// Each list refreshes itself: today's check-ins every 15 seconds, the rest
// every minute (they change a few times a day). Only the timed refreshes
// are background refreshes (`usePolledQuery`), so a dashboard left open
// still locks on time; they wait while the window is hidden.
import { useId, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { Link, useSearchParams } from "react-router";
import { NoConnection } from "../../shared/NoConnection";
import { StatusBadge } from "../../shared/Status";
import { formatMonth } from "../../shared/plans";
import { api, type Schemas } from "../backend/client";
import { formatDate, formatPhone, formatTime } from "../customers";
import { DayField, isRealDay } from "../layout/DayField";
import { PageHead } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { usePolledQuery } from "../polling";
import { DeliveryBadge } from "../reportDelivery";
import { can } from "../roles";
import { useSession } from "../session";
import styles from "./Dashboard.module.css";

const CHECKINS_EVERY_MS = 15_000;
const LISTS_EVERY_MS = 60_000;
// The server refuses an earlier day (FIRST_DAY in app/core/checkins.py).
const FIRST_DAY = "2000-01-01";

type CustomerName = Schemas["CustomerName"];
type DayCheckIn = Schemas["DayCheckIn"];
type Shift = Schemas["Shift"];

const SHIFTS: { shift: Shift; name: string }[] = [
  { shift: "morning", name: "בוקר" },
  { shift: "evening", name: "ערב" },
];

/** A list route's answer, picked out of its JSON; anything else throws. */
async function listOf<Answer, Row>(
  path: string,
  request: Promise<{ data?: Answer; response: Response }>,
  pick: (answer: Answer) => Row[],
): Promise<Row[]> {
  const { data, response } = await request;
  if (data) return pick(data);
  throw new Error(`GET ${path} failed: ${response.status}`);
}

export function Dashboard() {
  const session = useSession();
  const reviews = can(session, "health_forms.accept");
  const reports = can(session, "reports.manage");
  const backups = can(session, "backups.manage");
  return (
    <>
      <PageHead title={`שלום, ${session.staff.display_name}`} />
      <div className={styles.grid}>
        <div className={styles.main}>
          <Checkins />
        </div>
        <div className={styles.side}>
          {reports && <ReportCard />}
          {backups && <BackupCard />}
          {reviews && <FormsToReview />}
          <LatestCustomers />
        </div>
      </div>
    </>
  );
}

/** A panel whose list loads and refreshes on its own. Keeps showing the
 * last answer if a refresh fails; says so only when there's nothing to
 * show. */
function ListPanel<T>({
  title,
  actions,
  query,
  empty,
  count = (rows) => rows.length,
  children,
}: {
  title: ReactNode;
  /** Controls at the end of the heading's row. */
  actions?: ReactNode;
  query: { data: T[] | undefined; isPending: boolean; isError: boolean };
  empty: string;
  /** The heading's number: every row unless the list says otherwise. */
  count?: (rows: T[]) => number;
  children: (rows: T[]) => ReactNode;
}) {
  const { data, isPending, isError } = query;
  const shown = data ? count(data) : 0;
  return (
    <section className={ui.panel}>
      <div className={styles.head}>
        <h2 className={styles.title}>
          {title}
          {shown > 0 && <span className={styles.count}>{shown}</span>}
        </h2>
        {actions}
      </div>
      {data ? (
        data.length === 0 ? (
          <p className={ui.muted}>{empty}</p>
        ) : (
          children(data)
        )
      ) : isPending ? null : isError ? (
        <NoConnection />
      ) : null}
    </section>
  );
}

function CustomerLink({ customer }: { customer: CustomerName }) {
  return (
    <Link className={ui.rowLink} to={`/customers/${customer.id}`}>
      {customer.first_name} {customer.last_name}
    </Link>
  );
}

/** Who came in today, for every role, refreshing on its own. The owner and
 * managers can also pick an earlier day, kept in the address (`?day=`) so
 * coming back from a customer's page returns to it. The server decides who
 * may (`checkins.view_past`) and what today is. */
function Checkins() {
  const session = useSession();
  const [params, setParams] = useSearchParams();
  const mayPick = can(session, "checkins.view_past");
  const picked = mayPick ? readDay(params.get("day")) : undefined;

  const todays = usePolledQuery({
    queryKey: ["dashboard", "checkins-today"],
    fetch: async (headers) => {
      const { data, response } = await api.GET("/api/checkins/today", {
        headers,
      });
      if (data) return data;
      throw new Error(`GET /api/checkins/today failed: ${response.status}`);
    },
    // Paused only while an earlier day is on screen. A `?day=` of today or
    // later shows today, so it keeps refreshing.
    everyMs: (data) =>
      data && picked && picked < data.day ? false : CHECKINS_EVERY_MS,
  });
  const today = todays.data?.day;
  // A day that isn't before today (an old or edited link) shows today.
  const pastDay =
    picked && (today === undefined || picked < today) ? picked : undefined;
  const past = useQuery({
    queryKey: ["dashboard", "checkins", pastDay],
    queryFn: async () => {
      const { data, response } = await api.GET("/api/checkins", {
        params: { query: { day: pastDay ?? "" } },
      });
      if (data) return data;
      throw new Error(`GET /api/checkins failed: ${response.status}`);
    },
    enabled: pastDay !== undefined,
  });
  const query = pastDay ? past : todays;
  const currentShift = query.data?.current_shift;

  return (
    <ListPanel
      title={pastDay ? `כניסות ב-${formatDate(pastDay)}` : "כניסות היום"}
      actions={
        mayPick &&
        today && (
          <DayPicker
            day={pastDay ?? today}
            today={today}
            onPick={(day) => {
              setParams(day === today ? {} : { day }, { replace: true });
              // Today's list was paused: don't wait for the next refresh.
              if (day === today) void todays.refetch();
            }}
          />
        )
      }
      query={{
        data: query.data?.checkins,
        isPending: query.isPending,
        isError: query.isError,
      }}
      empty={pastDay ? "לא היו כניסות ביום הזה." : "עוד אין כניסות היום."}
      // Cancelled check-ins stay in the list, marked, but don't count.
      count={countIn}
    >
      {(checkins) =>
        currentShift ? (
          // A new day or shift starts over on the server's tab.
          <ShiftTabs
            key={`${query.data?.day} ${currentShift}`}
            checkins={checkins}
            opensOn={currentShift}
          />
        ) : (
          <CheckinTable checkins={checkins} />
        )
      }
    </ListPanel>
  );
}

/** How many of the check-ins count: the cancelled ones don't. */
function countIn(checkins: DayCheckIn[]): number {
  return checkins.filter((checkin) => !checkin.cancelled_at).length;
}

/** The day's check-ins under a tab for each shift. The server says which
 * shift each belongs to and which tab to open on; a tapped tab stays until
 * the shift changes or the screen is left. */
function ShiftTabs({
  checkins,
  opensOn,
}: {
  checkins: DayCheckIn[];
  opensOn: Shift;
}) {
  const [shown, setShown] = useState(opensOn);
  const id = useId();
  const inShift = (shift: Shift) =>
    checkins.filter((checkin) => checkin.shift === shift);
  const rows = inShift(shown);
  return (
    <>
      <div role="tablist" aria-label="משמרת" className={styles.tabs}>
        {SHIFTS.map(({ shift, name }) => (
          <button
            key={shift}
            id={`${id}-${shift}`}
            type="button"
            role="tab"
            aria-selected={shift === shown}
            aria-controls={`${id}-list`}
            // Tab reaches the open tab; the arrow keys move to the other.
            tabIndex={shift === shown ? 0 : -1}
            className={styles.tab}
            onClick={() => setShown(shift)}
            onKeyDown={(event) => {
              if (event.key !== "ArrowLeft" && event.key !== "ArrowRight")
                return;
              const other = shift === "morning" ? "evening" : "morning";
              setShown(other);
              document.getElementById(`${id}-${other}`)?.focus();
            }}
          >
            {name}
            <span className={styles.count}>{countIn(inShift(shift))}</span>
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${id}-list`} aria-labelledby={`${id}-${shown}`}>
        {rows.length === 0 ? (
          <p className={ui.muted}>אין כניסות במשמרת הזו.</p>
        ) : (
          <CheckinTable checkins={rows} />
        )}
      </div>
    </>
  );
}

function CheckinTable({ checkins }: { checkins: DayCheckIn[] }) {
  return (
    <div className={ui.flushTable}>
      <table>
        <thead>
          <tr>
            <th>שעה</th>
            <th>לקוח</th>
          </tr>
        </thead>
        <tbody>
          {checkins.map((checkin) => (
            <tr
              key={checkin.id}
              className={
                checkin.parent_signature_missing ? styles.unsigned : undefined
              }
            >
              <td className={styles.time}>
                {formatTime(checkin.checked_in_at)}
              </td>
              <td>
                <CustomerLink customer={checkin.customer} />
                {checkin.cancelled_at && (
                  <>
                    {" "}
                    <StatusBadge tone="stop">בוטלה</StatusBadge>
                  </>
                )}
                {checkin.parent_signature_missing && (
                  <span className={styles.unsignedNote}>חתימת הורה דרושה</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The address's day, if it's a real date the server would take; anything
 * else is ignored. */
function readDay(value: string | null): string | undefined {
  return value && isRealDay(value) && value >= FIRST_DAY ? value : undefined;
}

function daysBefore(day: string, days: number): string {
  return dayjs(day).subtract(days, "day").format("YYYY-MM-DD");
}

/** The day on screen, and the way back to today. */
function DayPicker({
  day,
  today,
  onPick,
}: {
  day: string;
  today: string;
  onPick: (day: string) => void;
}) {
  return (
    <div className={styles.dayPicker}>
      {day !== today && (
        <button type="button" onClick={() => onPick(today)}>
          היום
        </button>
      )}
      <DayField
        label="כניסות בתאריך"
        value={day}
        min={FIRST_DAY}
        max={today}
        presets={[
          { value: daysBefore(today, 1), label: "אתמול" },
          { value: daysBefore(today, 2), label: "שלשום" },
        ]}
        onPick={onPick}
      />
    </div>
  );
}

/** Forms with a "yes" the manager hasn't reviewed: they let the customer
 * in meanwhile. On the customer's page the manager opens the form, then
 * accepts it or adds a doctor's note; either takes it off this list. */
function FormsToReview() {
  const path = "/api/health-forms/needing-note";
  const query = usePolledQuery({
    queryKey: ["dashboard", "forms-to-review"],
    fetch: (headers) =>
      listOf(path, api.GET(path, { headers }), (answer) => answer.forms),
    everyMs: LISTS_EVERY_MS,
  });
  return (
    <ListPanel
      title="הצהרות לבדיקה"
      query={query}
      empty="אין הצהרות שממתינות לבדיקה."
    >
      {(forms) => (
        <>
          <p className={ui.muted}>
            סומן &quot;כן&quot; באחת השאלות. בכרטיס הלקוח אפשר לאשר את ההצהרה או
            להוסיף אישור רפואי.
          </p>
          <ul className={styles.list}>
            {forms.map((entry) => (
              <li key={entry.customer.id} className={styles.row}>
                <CustomerLink customer={entry.customer} />
                <span className={styles.detail}>
                  <span className={ui.muted}>
                    נחתמה {formatDate(entry.signed_on)}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </ListPanel>
  );
}

/** Last month's report: the server says which month and where it stands.
 * Opens the Reports screen on that month. */
function ReportCard() {
  const query = usePolledQuery({
    queryKey: ["dashboard", "report"],
    fetch: async (headers) => {
      const { data, response } = await api.GET("/api/reports/latest", {
        headers,
      });
      if (data) return data;
      throw new Error(`GET /api/reports/latest failed: ${response.status}`);
    },
    everyMs: LISTS_EVERY_MS,
  });
  const { data } = query;
  return (
    <section className={ui.panel}>
      <h2 className={styles.title}>
        דוח חודשי{data && ` · ${formatMonth(data.month)}`}
      </h2>
      {data ? (
        <div className={styles.row}>
          <DeliveryBadge delivery={data.delivery} />
          <Link className={ui.rowLink} to={`/reports?month=${data.month}`}>
            למסך הדוחות
          </Link>
        </div>
      ) : query.isPending ? null : query.isError ? (
        <NoConnection />
      ) : null}
    </section>
  );
}

/** When the newest backup was made; red when there's none, or none for 2
 * days. Backups are made by the server on their own. */
function BackupCard() {
  const query = usePolledQuery({
    queryKey: ["dashboard", "backup"],
    fetch: async (headers) => {
      const { data, response } = await api.GET("/api/backups/latest", {
        headers,
      });
      if (data) return data;
      throw new Error(`GET /api/backups/latest failed: ${response.status}`);
    },
    everyMs: LISTS_EVERY_MS,
  });
  const { data } = query;
  return (
    <section className={ui.panel}>
      <h2 className={styles.title}>גיבויים</h2>
      {data ? (
        !data.configured ? (
          <p className={ui.muted}>הגיבויים לא מוגדרים.</p>
        ) : (
          <div className={styles.row}>
            <span>
              {data.last_backup_at ? (
                <>
                  גיבוי אחרון:{" "}
                  <span dir="ltr" className={styles.time}>
                    {formatDate(data.last_backup_at)}{" "}
                    {formatTime(data.last_backup_at)}
                  </span>
                </>
              ) : (
                "עוד אין גיבוי."
              )}
            </span>
            {data.overdue && (
              <StatusBadge tone="stop">אין גיבוי ביומיים האחרונים</StatusBadge>
            )}
          </div>
        )
      ) : query.isPending ? null : query.isError ? (
        <NoConnection />
      ) : null}
    </section>
  );
}

function LatestCustomers() {
  const path = "/api/customers/latest";
  const query = usePolledQuery({
    queryKey: ["dashboard", "latest-customers"],
    fetch: (headers) =>
      listOf(path, api.GET(path, { headers }), (answer) => answer.customers),
    everyMs: LISTS_EVERY_MS,
  });
  return (
    <ListPanel title="לקוחות חדשים" query={query} empty="עדיין אין לקוחות.">
      {(customers) => (
        <ul className={styles.list}>
          {customers.map((customer) => (
            <li key={customer.id} className={styles.row}>
              <CustomerLink customer={customer} />
              <span className={styles.detail}>
                <span dir="ltr" className={ui.muted}>
                  {formatPhone(customer.phone)}
                </span>
                <span className={ui.muted}>
                  {formatDate(customer.created_at)}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </ListPanel>
  );
}
