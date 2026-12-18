// The week's opening hours as a picture, on the Settings screen (owner and
// managers, settings.edit; requested change 6). The phone shows it on the
// "the gym is closed" screen and from its "שעות פתיחה" link. A new upload
// replaces the old one (logged by the server). The hours that decide when
// check-ins are refused are entered on the server, not here.

import { useState, type ChangeEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { formatDate, formatTime } from "../customers";
import { shrinkToJpeg } from "../images";
import { Panel } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import styles from "./HoursPicture.module.css";

type Picture = Schemas["HoursPicture"];

const PICTURE_KEY = ["opening-hours"] as const;

async function fetchPicture(): Promise<Picture> {
  const { data, response } = await api.GET("/api/opening-hours");
  if (data) return data;
  throw new Error(`GET /api/opening-hours failed: ${response.status}`);
}

export function HoursPicture() {
  const queryClient = useQueryClient();
  const picture = useQuery({
    queryKey: PICTURE_KEY,
    queryFn: fetchPicture,
    retry: false,
  });
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(
    null,
  );
  const [sending, setSending] = useState(false);

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target;
    const file = input.files?.[0];
    if (!file) return;
    setMessage(null);
    setSending(true);
    try {
      let image: string;
      try {
        image = await shrinkToJpeg(file);
      } catch {
        setMessage({
          ok: false,
          text: "אי אפשר לקרוא את הקובץ. יש לבחור תמונה (JPEG או PNG).",
        });
        return;
      }
      const { data, response } = await api.PUT("/api/opening-hours/picture", {
        body: { image },
      });
      if (data) {
        queryClient.setQueryData(PICTURE_KEY, data);
        setMessage({
          ok: true,
          text: "התמונה נשמרה. הטלפונים יציגו אותה מעכשיו.",
        });
      } else if (response.status === 400) {
        setMessage({
          ok: false,
          text: "התמונה לא התקבלה: קטנה, גדולה או לא ברורה מדי. נסו שוב.",
        });
      } else if (response.status === 403) {
        setMessage({ ok: false, text: "העלאת התמונה פתוחה למנהלים בלבד." });
      } else {
        setMessage({ ok: false, text: "השמירה נכשלה. נסו שוב." });
      }
    } catch {
      setMessage({ ok: false, text: NO_CONNECTION_TRY_AGAIN });
    } finally {
      setSending(false);
      // The same file can be chosen again after a failure.
      input.value = "";
    }
  }

  const uploadedAt = picture.data?.uploaded_at ?? null;
  return (
    <Panel title="תמונת שעות הפתיחה">
      {picture.isPending ? null : picture.isError ? (
        <p role="alert">{NO_CONNECTION_TRY_AGAIN}</p>
      ) : uploadedAt === null ? (
        <p className={ui.muted}>עוד לא הועלתה תמונה.</p>
      ) : (
        <figure className={styles.figure}>
          {/* The address changes with each upload, so the new one shows. */}
          <img
            src={`/api/opening-hours/picture?v=${encodeURIComponent(uploadedAt)}`}
            alt="שעות הפתיחה של השבוע"
            className={styles.picture}
          />
          <figcaption className={ui.muted}>
            {"הועלתה ב־"}
            <span dir="ltr">{`${formatDate(uploadedAt)} ${formatTime(uploadedAt)}`}</span>
          </figcaption>
        </figure>
      )}
      {message && <p role={message.ok ? "status" : "alert"}>{message.text}</p>}
      <div className={styles.upload}>
        <label htmlFor="hours-picture">
          {uploadedAt === null ? "העלאת תמונה" : "העלאת תמונה חדשה במקומה"}
        </label>
        <input
          id="hours-picture"
          type="file"
          accept="image/jpeg,image/png"
          disabled={sending}
          onChange={(event) => void upload(event)}
        />
        {sending && <span className={ui.muted}>שולח…</span>}
      </div>
      <p className={ui.note}>
        הטלפון מציג אותה כשחדר הכושר סגור ובקישור &quot;שעות פתיחה&quot;. השעות
        שלפיהן נחסמות כניסות נקבעות בשרת, ויש לעדכן אותן כך שיתאימו לתמונה.
      </p>
    </Panel>
  );
}
