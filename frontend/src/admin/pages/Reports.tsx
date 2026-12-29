// The monthly report, for the owner and managers (reports.manage; design
// doc: "Monthly report"). Opens on last month; the month list and the rows
// come from the server (app/core/reports.py), which also decides which
// months can be opened. No total row (the developer's call), as in the
// files. Generating runs on the server after it answers, so the screen asks
// again every few seconds until it's done.
// Delivery (app/core/report_delivery.py): the scheduled job emails the
// report to the manager; "Approve and send" emails the generation shown
// here to the recipients in Settings, and "Send again" resends a failed
// email. Both send after the server answers, polled the same way.
// Until the month is approved (`editable`, the server's call), each row's
// payment can be changed (ReportEditDialog); the server then generates the
// report again, and an edited row shows both amounts and why.
// Hiding the screen is never the protection: the server checks the
// permission on every route.

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { api, type Schemas } from "../backend/client";
import { formatDate, formatTime } from "../customers";
import { PageHead, Panel } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { usePolledQuery } from "../polling";
import { NoConnection } from "../../shared/NoConnection";
import { PLAN_NAMES, formatMonth, formatShekels } from "../../shared/plans";
import { DeliveryBadge, type Delivery } from "../reportDelivery";
import { ReportEditDialog } from "./ReportEditDialog";
import styles from "./Reports.module.css";

type Report = Schemas["ReportAnswer"];
type Row = Schemas["ReportRowAnswer"];
type Refused = Schemas["ReportRefused"];
type DeliveryRefused = Schemas["ReportDeliveryRefused"];
type Email = Schemas["ReportEmailAnswer"];

const MONTHS_KEY = ["reports"] as const;
function reportKey(month: string) {
  return ["reports", month] as const;
}

// While a generation runs or an email goes out.
const POLL_MS = 2000;

/** The server refused the screen: this role can't manage reports. */
class Forbidden extends Error {}

async function fetchMonths(): Promise<string[]> {
  const { data, response } = await api.GET("/api/reports");
  if (data) return data.months;
  if (response.status === 403) throw new Forbidden();
  throw new Error(`GET /api/reports failed: ${response.status}`);
}

const REFUSALS: Record<Refused["error"], string> = {
  month_not_finished: "אפשר להפיק דוח רק לחודש שהסתיים.",
  already_generating: "הדוח של החודש הזה כבר בהפקה.",
};
const DELIVERY_REFUSALS: Record<DeliveryRefused["error"], string> = {
  report_changed:
    "הדוח הופק מחדש בינתיים. בדקו את הגרסה החדשה לפני שמאשרים אותה.",
  report_outdated:
    "בוטלה כניסה מהחודש הזה, או שונו בו תשלום או מארח/ת של אורח, אחרי שהדוח הופק. יש להפיק את הדוח מחדש לפני האישור.",
  already_generating: "הדוח של החודש הזה בהפקה. חכו שתסתיים.",
  already_sending: "מייל של הדוח הזה נשלח ממש עכשיו. חכו רגע.",
  already_approved: "הדוח הזה כבר אושר.",
  no_recipients:
    "בהגדרות לא רשומים מקבלי דוח. הוסיפו אותם במסך ההגדרות ונסו שוב.",
  nothing_to_resend: "אין מייל שנכשל ושצריך לשלוח שוב.",
};
const FAILED =
  "הפקת הדוח לא הצליחה. אם קובץ הדוח פתוח ב־Excel, סגרו אותו ונסו שוב.";
const EDIT_NOT_IN_REPORT =
  "השינוי נשמר, אבל הפקת הדוח לא הצליחה והוא עדיין לא מופיע בו. לחצו על הפקה מחדש.";
const DOWNLOAD_FAILED = "הקובץ לא נמצא. הפיקו את הדוח מחדש.";
const NO_CONNECTION = "אין חיבור לשרת. נסו שוב.";

export function Reports() {
  const months = useQuery({
    queryKey: MONTHS_KEY,
    queryFn: fetchMonths,
    // No retries: a refusal won't change, and each request counts as
    // activity for the auto-lock.
    retry: false,
  });
  const [params, setParams] = useSearchParams();

  if (months.error instanceof Forbidden) {
    return (
      <>
        <PageHead title="דוח חודשי" />
        <p role="alert">הדוחות פתוחים למנהלים בלבד.</p>
      </>
    );
  }
  if (months.isPending) return <PageHead title="דוח חודשי" />;
  if (months.isError) {
    return (
      <>
        <PageHead title="דוח חודשי" />
        <NoConnection />
      </>
    );
  }

  const wanted = params.get("month");
  const month =
    wanted && months.data.includes(wanted) ? wanted : months.data[0];
  // The server always offers at least last month.
  if (month === undefined) return <PageHead title="דוח חודשי" />;
  return (
    <MonthReport
      key={month}
      month={month}
      months={months.data}
      onPick={(picked) => setParams({ month: picked })}
    />
  );
}

function MonthReport({
  month,
  months,
  onPick,
}: {
  month: string;
  months: string[];
  onPick: (month: string) => void;
}) {
  const queryClient = useQueryClient();
  const report = usePolledQuery({
    queryKey: reportKey(month),
    fetch: async (headers) => {
      const { data, response } = await api.GET("/api/reports/{month}", {
        params: { path: { month } },
        headers,
      });
      if (data) return data;
      throw new Error(`GET /api/reports/${month} failed: ${response.status}`);
    },
    everyMs: (data) =>
      data?.generating || data?.delivery.sending ? POLL_MS : false,
  });
  // The generation the screen started, by the one it replaces: when the
  // server stops generating and still shows that one, it failed.
  const [waitingToReplace, setWaitingToReplace] = useState<
    string | null | undefined
  >(undefined);
  // That generation was started by an edit, not by the button.
  const [afterEdit, setAfterEdit] = useState(false);
  // The row whose payment is being changed, and the generation it was read
  // from, kept as they were when the dialog opened: if the report is
  // generated again meanwhile, the server refuses the save instead of
  // replacing a change this manager hasn't seen.
  const [editing, setEditing] = useState<{
    row: Row;
    reportId: number;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  // Approve and send, or Send again, waiting for the server's answer.
  const [delivering, setDelivering] = useState(false);

  const data = report.data;
  const failed =
    data !== undefined &&
    waitingToReplace !== undefined &&
    !data.generating &&
    data.generated_at === waitingToReplace;

  // Through the API client, not a plain link: a 401 (the screen locked
  // meanwhile) then goes to the lock screen instead of being saved as the
  // file.
  async function download(kind: "excel" | "pdf") {
    setError(null);
    try {
      const options = { params: { path: { month } }, parseAs: "blob" } as const;
      const { data: file, response } =
        kind === "excel"
          ? await api.GET("/api/reports/{month}/excel", options)
          : await api.GET("/api/reports/{month}/pdf", options);
      if (!file) {
        if (response.status !== 401) setError(DOWNLOAD_FAILED);
        return;
      }
      const disposition = response.headers.get("content-disposition") ?? "";
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch {
      setError(NO_CONNECTION);
    }
  }

  async function generate() {
    if (!data) return;
    setSending(true);
    setError(null);
    try {
      const { data: answer, error: refused } = await api.POST(
        "/api/reports/{month}/generate",
        { params: { path: { month } } },
      );
      if (answer) {
        setWaitingToReplace(data.generated_at);
        setAfterEdit(false);
        queryClient.setQueryData(reportKey(month), answer);
      } else if (refused && "error" in refused) {
        setError(REFUSALS[refused.error]);
      } else {
        setError(FAILED);
      }
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setSending(false);
    }
  }

  // Approve and send, or Send again, of the generation shown.
  async function deliver(action: "approve" | "resend") {
    const reportId = data?.delivery.report_id;
    if (reportId === null || reportId === undefined) return;
    setDelivering(true);
    setError(null);
    try {
      const options = {
        params: { path: { month } },
        body: { report_id: reportId },
      };
      const { data: answer, error: refused } =
        action === "approve"
          ? await api.POST("/api/reports/{month}/approve", options)
          : await api.POST("/api/reports/{month}/resend", options);
      if (answer) {
        queryClient.setQueryData(reportKey(month), answer);
      } else {
        setError(
          refused && "error" in refused
            ? DELIVERY_REFUSALS[refused.error]
            : NO_CONNECTION,
        );
        // Show what changed (a newer generation, an email going out).
        void queryClient.invalidateQueries({ queryKey: reportKey(month) });
      }
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setDelivering(false);
    }
  }

  const failure = afterEdit ? EDIT_NOT_IN_REPORT : FAILED;
  const generating = sending || data?.generating === true;
  const busy = generating || delivering || data?.delivery.sending === true;
  return (
    <>
      <PageHead
        title="דוח חודשי"
        actions={
          <>
            <label htmlFor="report-month" className={ui.muted}>
              חודש
            </label>
            <select
              id="report-month"
              value={month}
              onChange={(event) => onPick(event.target.value)}
            >
              {months.map((option) => (
                <option key={option} value={option}>
                  {formatMonth(option)}
                </option>
              ))}
            </select>
          </>
        }
      />
      {report.isPending ? null : report.isError || !data ? (
        <NoConnection />
      ) : (
        <>
          <Panel>
            <div className={ui.statusLine}>
              <span>
                <Status report={data} generating={generating} />
              </span>
            </div>
            {data.generated_at && <DeliveryStatus delivery={data.delivery} />}
            <div className={ui.buttons}>
              {data.generated_at && data.delivery.approval === null && (
                <button
                  type="button"
                  className={ui.primary}
                  disabled={busy}
                  onClick={() => void deliver("approve")}
                >
                  אישור ושליחה
                </button>
              )}
              {data.delivery.failed_email && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void deliver("resend")}
                >
                  שליחה חוזרת
                </button>
              )}
              <button
                type="button"
                className={ui.primary}
                disabled={busy}
                onClick={() => void generate()}
              >
                {data.generated_at ? "הפקה מחדש" : "הפקת הדוח"}
              </button>
              {data.files && !generating && (
                <>
                  <button
                    type="button"
                    className={styles.download}
                    onClick={() => void download("excel")}
                  >
                    הורדת Excel
                  </button>
                  <button
                    type="button"
                    className={styles.download}
                    onClick={() => void download("pdf")}
                  >
                    הורדת PDF
                  </button>
                </>
              )}
            </div>
            {(error ?? (failed ? failure : null)) && (
              <p role="alert" className={ui.note}>
                {error ?? failure}
              </p>
            )}
          </Panel>
          {data.generated_at && (
            <Rows
              report={data}
              busy={busy}
              onEdit={(row) => {
                const reportId = data.delivery.report_id;
                if (reportId !== null) setEditing({ row, reportId });
              }}
            />
          )}
          {editing && (
            <ReportEditDialog
              key={editing.row.customer_id}
              month={month}
              reportId={editing.reportId}
              row={editing.row}
              onSaved={(answer) => {
                setError(null);
                setWaitingToReplace(data.generated_at);
                setAfterEdit(true);
                queryClient.setQueryData(reportKey(month), answer);
              }}
              onRefused={() =>
                void queryClient.invalidateQueries({
                  queryKey: reportKey(month),
                })
              }
              onClose={() => setEditing(null)}
            />
          )}
        </>
      )}
    </>
  );
}

function Status({
  report,
  generating,
}: {
  report: Report;
  generating: boolean;
}) {
  if (generating) return <>הדוח בהפקה…</>;
  if (!report.generated_at) {
    return <span className={ui.muted}>הדוח לחודש הזה עדיין לא הופק.</span>;
  }
  return (
    <>
      הופק ב־
      <span dir="ltr">
        {formatDate(report.generated_at)} {formatTime(report.generated_at)}
      </span>
      {report.generated_by ? ` על ידי ${report.generated_by}` : " אוטומטית"}
    </>
  );
}

/** The report's emails and approval, one line each, under its badge. */
function DeliveryStatus({ delivery }: { delivery: Delivery }) {
  const { manager_email, approval, recipients_email } = delivery;
  return (
    <div className={styles.delivery}>
      <div className={styles.badgeLine}>
        <DeliveryBadge delivery={delivery} />
      </div>
      <ul className={styles.steps}>
        <li>
          {manager_email === null ? (
            <span className={ui.muted}>לא נשלח במייל למנהל.</span>
          ) : manager_email.recipients.length === 0 ? (
            <>
              לא נשלח למנהל <When email={manager_email} />: בהגדרות לא רשום
              אימייל המנהל.
            </>
          ) : (
            <EmailLine
              email={manager_email}
              sent="נשלח למנהל"
              failed="השליחה למנהל נכשלה"
            />
          )}
        </li>
        {approval && (
          <li>
            אושר ב־
            <span dir="ltr">
              {formatDate(approval.at)} {formatTime(approval.at)}
            </span>{" "}
            על ידי {approval.by}
          </li>
        )}
        {recipients_email && (
          <li>
            <EmailLine
              email={recipients_email}
              sent="נשלח לנמענים"
              failed="השליחה לנמענים נכשלה"
            />
          </li>
        )}
      </ul>
    </div>
  );
}

function EmailLine({
  email,
  sent,
  failed,
}: {
  email: Email;
  sent: string;
  failed: string;
}) {
  return (
    <>
      {email.sent ? sent : failed} <When email={email} />{" "}
      <span dir="ltr" className={ui.muted}>
        ({email.recipients.join(", ")})
      </span>
    </>
  );
}

function When({ email }: { email: Email }) {
  return (
    <>
      ב־
      <span dir="ltr">
        {formatDate(email.at)} {formatTime(email.at)}
      </span>
      {email.by ? ` על ידי ${email.by}` : " אוטומטית"}
    </>
  );
}

function Rows({
  report,
  busy,
  onEdit,
}: {
  report: Report;
  /** Generating or sending: the server would refuse an edit. */
  busy: boolean;
  onEdit: (row: Row) => void;
}) {
  if (report.rows.length === 0) {
    return (
      <div className={ui.tablePanel}>
        <p className={ui.empty}>אין בחודש הזה לקוחות עם מנוי או כרטיסייה.</p>
      </div>
    );
  }
  return (
    <div className={ui.tablePanel}>
      <table>
        <thead>
          <tr>
            <th>שם פרטי</th>
            <th>שם משפחה</th>
            <th>מנוי</th>
            <th>תשלום</th>
            <th>סיום מנוי</th>
            {report.editable && <th aria-label="שינוי תשלום" />}
          </tr>
        </thead>
        {sections(report.rows).map(({ group, rows }) => (
          <tbody key={group ?? ""}>
            {group !== null && (
              <tr>
                <th
                  colSpan={report.editable ? 6 : 5}
                  scope="rowgroup"
                  className={styles.group}
                >
                  {group}
                </th>
              </tr>
            )}
            {rows.map((row) => (
              <tr key={row.customer_id}>
                <td>{row.first_name}</td>
                <td>{row.last_name}</td>
                <td>
                  {planNames(row)}
                  {/* The files say it in the note (``note`` in
                      app/core/report_files.py): change both together. */}
                  {row.host && (
                    <span className={styles.host}>
                      אורח של <bdi>{row.host}</bdi>
                    </span>
                  )}
                </td>
                <td>
                  <Payment row={row} />
                </td>
                <td>
                  {row.ends_on && (
                    <span dir="ltr">{formatDate(row.ends_on)}</span>
                  )}
                </td>
                {report.editable && (
                  <td className={ui.rowAction}>
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`עריכת התשלום של ${row.first_name} ${row.last_name}`}
                      onClick={() => onEdit(row)}
                    >
                      עריכה
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}

/** What the customer pays. If a manager changed it, also the calculated
 * amount, the reason and who; the recipients' files have only the reason. */
function Payment({ row }: { row: Row }) {
  const { edit } = row;
  if (edit === null) {
    return <span dir="ltr">{formatShekels(row.payment_agorot)}</span>;
  }
  return (
    <>
      <strong dir="ltr">{formatShekels(row.payment_agorot)}</strong>{" "}
      <s className={styles.calculated}>
        <span dir="ltr">{formatShekels(edit.calculated_agorot)}</span>
      </s>
      <span className={styles.edit}>
        {edit.reason} (שונה על ידי {edit.by})
      </span>
      {edit.calculated_changed && (
        <span className={styles.changed}>
          הסכום המחושב השתנה מאז השינוי. בדקו שהתשלום עדיין נכון.
        </span>
      )}
    </>
  );
}

/** The rows split where the special group changes. The server sorts them:
 * customers in no group (`null`) first, then each group's. */
function sections(rows: Row[]): { group: string | null; rows: Row[] }[] {
  const result: { group: string | null; rows: Row[] }[] = [];
  for (const row of rows) {
    const last = result.at(-1);
    if (last && last.group === row.group) last.rows.push(row);
    else result.push({ group: row.group, rows: [row] });
  }
  return result;
}

/** The row's plans in order, a shared card naming its buyer: "כניסה חד פעמית
 * + כרטיסייה (משותפת עם מאיה כץ)". The same wording as the files
 * (``plan_names`` in app/core/report_files.py): change both together. */
function planNames(row: Row): string {
  return row.plans
    .map((plan, index) => {
      const buyer = row.shared_card_of[index];
      return buyer
        ? `${PLAN_NAMES[plan]} (משותפת עם ${buyer})`
        : PLAN_NAMES[plan];
    })
    .join(" + ");
}
