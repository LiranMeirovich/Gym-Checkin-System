// The health form on the customer's phone: the shared form
// (src/shared/HealthForm.tsx) wired to the public API. An under-18's goes
// to a parent by email to sign; the child carries on to check in.
import {
  HealthForm as SharedHealthForm,
  type FilledInForm,
  type FormForParent,
  type HealthFormPage,
  type SubmitOutcome,
} from "../../shared/HealthForm";
import type { HealthFormField } from "../../shared/healthFormErrors";
import { api, type Schemas } from "../backend/client";
import { ParentEmailNote } from "../ParentEmailNote";

type Status = Schemas["HealthFormStatus"];

const QUERY_KEY = ["health-form"] as const;

async function load(): Promise<HealthFormPage> {
  const { data, response } = await api.GET("/api/health-form");
  if (data) return data;
  throw new Error(`GET /api/health-form failed: ${response.status}`);
}

async function submit(form: FilledInForm): Promise<SubmitOutcome<Status>> {
  return outcomeOf(await api.POST("/api/health-form", { body: form }));
}

async function submitForParent(
  form: FormForParent,
): Promise<SubmitOutcome<Status>> {
  return outcomeOf(
    await api.POST("/api/health-form/for-parent", { body: form }),
  );
}

function outcomeOf({
  data,
  error,
  response,
}: {
  data?: Status;
  error?: unknown;
  response: Response;
}): SubmitOutcome<Status> {
  if (data) return { outcome: "signed", status: data };
  if (response.status === 409) return { outcome: "version_changed" };
  if (response.status === 400) {
    const { errors } = error as Schemas["HealthFormRefused"];
    return {
      outcome: "invalid",
      fields: Object.keys(errors) as HealthFormField[],
    };
  }
  return { outcome: "refused", message: "משהו השתבש. נסו שוב בעוד רגע." };
}

type Props = {
  /** Called with the new status once the form is saved. */
  onSigned: (status: Status) => void;
};

export function HealthForm({ onSigned }: Props) {
  return (
    <SharedHealthForm
      queryKey={QUERY_KEY}
      load={load}
      submit={submit}
      submitForParent={submitForParent}
      parentEmailNote={<ParentEmailNote />}
      onSigned={onSigned}
    />
  );
}
