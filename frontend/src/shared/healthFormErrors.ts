// What to say about each field of the health form the server refuses, or
// that's missing before sending. Shared by the form and the parent's page.
export type HealthFormField =
  | "answers"
  | "details"
  | "gender"
  | "signer_name"
  | "confirmed"
  | "signature"
  | "parent_email";

export const FIELD_ERRORS: Record<HealthFormField, string> = {
  answers: "יש לענות כן או לא על כל השאלות.",
  details:
    "הפירוט ארוך מדי או כולל תווים שאי אפשר להדפיס (עד 200 תווים, בעברית או באותיות לועזיות).",
  gender: "יש לבחור מין.",
  signer_name: "יש לכתוב שם מלא, באותיות עבריות או לועזיות.",
  confirmed: "יש לסמן את תיבת האישור.",
  signature: "יש לחתום בתיבת החתימה.",
  parent_email: "יש לכתוב כתובת אימייל תקינה של הורה.",
};

/** The messages for the fields a 400 names. */
export function fieldErrors(fields: string[]): string[] {
  return fields.map(
    (field) => FIELD_ERRORS[field as HealthFormField] ?? FIELD_ERRORS.answers,
  );
}
