// The special groups, on the Settings screen (owner and managers,
// settings.edit): their names, renaming one and adding one. Who is in a
// group is set on the customer's page.

import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, type Schemas } from "../backend/client";
import { GROUPS_KEY, useGroups } from "../groups";
import { Field, Panel } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import styles from "./Groups.module.css";

type Group = Schemas["GroupAnswer"];
type GroupList = Schemas["GroupList"];

const REFUSALS: Record<Schemas["GroupRefused"]["error"], string> = {
  invalid_name: "שם: 1 עד 50 תווים.",
  name_taken: "כבר יש אוכלוסייה בשם הזה.",
};
const FAILED = "השמירה נכשלה. נסו שוב.";

/** Sends a name; `null` when it was saved, else what went wrong. */
function useSaveName() {
  const queryClient = useQueryClient();
  return async (
    send: () => Promise<{ data?: GroupList; error?: unknown }>,
  ): Promise<string | null> => {
    try {
      const { data, error } = await send();
      if (data) {
        queryClient.setQueryData(GROUPS_KEY, data);
        // A renamed group shows on its customers' pages.
        void queryClient.invalidateQueries({ queryKey: ["customers"] });
        return null;
      }
      const code =
        error && typeof error === "object" && "error" in error
          ? (error.error as keyof typeof REFUSALS)
          : null;
      return (code && REFUSALS[code]) ?? FAILED;
    } catch {
      return NO_CONNECTION_TRY_AGAIN;
    }
  };
}

export function Groups() {
  const groups = useGroups();
  return (
    <Panel title="אוכלוסיות מיוחדות">
      {groups.isPending ? null : groups.isError ? (
        <p role="alert">{NO_CONNECTION_TRY_AGAIN}</p>
      ) : groups.data.groups.length === 0 ? (
        <p className={ui.muted}>עוד לא נוספו אוכלוסיות.</p>
      ) : (
        <ul className={styles.list}>
          {groups.data.groups.map((group) => (
            <li key={group.id}>
              <GroupRow group={group} />
            </li>
          ))}
        </ul>
      )}
      <AddGroup />
      <p className={ui.note}>שיוך לקוח לאוכלוסייה נעשה בכרטיס הלקוח.</p>
    </Panel>
  );
}

function GroupRow({ group }: { group: Group }) {
  const saveName = useSaveName();
  // The name being typed; `null` while it isn't being changed.
  const [name, setName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  if (name === null) {
    return (
      <div className={styles.row}>
        <span>{group.name}</span>
        <button
          type="button"
          className={ui.quiet}
          aria-label={`שינוי השם של ${group.name}`}
          onClick={() => setName(group.name)}
        >
          שינוי שם
        </button>
      </div>
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    const problem = await saveName(() =>
      api.PUT("/api/groups/{group_id}", {
        params: { path: { group_id: group.id } },
        body: { name: name ?? "" },
      }),
    );
    setSending(false);
    setError(problem);
    if (problem === null) setName(null);
  }

  const id = `group-${group.id}`;
  return (
    <form onSubmit={submit} autoComplete="off">
      <Field id={id} label="שם האוכלוסייה" error={error}>
        <div className={styles.row}>
          <input
            id={id}
            value={name}
            maxLength={50}
            onChange={(event) => setName(event.target.value)}
            required
          />
          <button type="submit" disabled={sending}>
            שמירה
          </button>
          <button
            type="button"
            className={ui.quiet}
            disabled={sending}
            onClick={() => {
              setName(null);
              setError(null);
            }}
          >
            ביטול
          </button>
        </div>
      </Field>
    </form>
  );
}

function AddGroup() {
  const saveName = useSaveName();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    const problem = await saveName(() =>
      api.POST("/api/groups", { body: { name } }),
    );
    setSending(false);
    setError(problem);
    if (problem === null) setName("");
  }

  return (
    <form onSubmit={submit} autoComplete="off">
      <Field id="new-group" label="הוספת אוכלוסייה" error={error}>
        <div className={styles.row}>
          <input
            id="new-group"
            value={name}
            maxLength={50}
            onChange={(event) => setName(event.target.value)}
            required
          />
          <button type="submit" disabled={sending}>
            הוספה
          </button>
        </div>
      </Field>
    </form>
  );
}
