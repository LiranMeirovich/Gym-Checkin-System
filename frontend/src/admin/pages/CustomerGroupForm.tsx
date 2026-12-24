// The customer's special group, on their page (owner and managers,
// customers.set_group): at most one, or none. It decides the prices they're
// offered from now on; a plan or card they already have keeps its price.

import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../backend/client";
import { customerKey, planKey, type Customer } from "../customers";
import { useGroups } from "../groups";
import { Field } from "../layout/ui";
import ui from "../layout/ui.module.css";
import { NO_CONNECTION_TRY_AGAIN } from "../../shared/NoConnection";
import styles from "./CustomerPage.module.css";

export function CustomerGroupForm({ customer }: { customer: Customer }) {
  const queryClient = useQueryClient();
  const groups = useGroups();
  const stored = customer.group === null ? "" : String(customer.group.id);
  const [value, setValue] = useState(stored);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      const { data, response } = await api.PUT(
        "/api/customers/{customer_id}/group",
        {
          params: { path: { customer_id: customer.id } },
          body: { group_id: value === "" ? null : Number(value) },
        },
      );
      if (data) {
        // The plans on offer, and their prices, follow the group.
        void queryClient.invalidateQueries({ queryKey: planKey(customer.id) });
        queryClient.setQueryData(customerKey(data.id), data);
      } else if (response.status === 409) {
        setError("הלקוח לא פעיל. יש להפעיל אותו מחדש קודם.");
      } else {
        setError("השמירה נכשלה. נסו שוב.");
      }
    } catch {
      setError(NO_CONNECTION_TRY_AGAIN);
    } finally {
      setSending(false);
    }
  }

  if (groups.isPending) return null;
  if (groups.isError) return <p role="alert">{NO_CONNECTION_TRY_AGAIN}</p>;
  return (
    <form onSubmit={submit}>
      <Field id="customer-group" label="שיוך לאוכלוסייה מיוחדת" error={error}>
        <div className={styles.inline}>
          <select
            id="customer-group"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          >
            <option value="">ללא</option>
            {groups.data.groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name}
              </option>
            ))}
          </select>
          <button type="submit" disabled={sending || value === stored}>
            שמירה
          </button>
        </div>
      </Field>
      <p className={ui.note}>
        קובע את המחירים מעכשיו. מסלול או כרטיסייה שכבר נקנו שומרים על המחיר
        שלהם.
      </p>
    </form>
  );
}
