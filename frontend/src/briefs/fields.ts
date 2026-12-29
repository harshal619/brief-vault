/** The brief form, declared rather than hand-written.
 *
 * Forty fields in six groups, matching the design. Declaring them keeps the
 * grouping, the column spans and the litigation-only rule in one readable
 * place instead of spread across forty blocks of JSX.
 *
 * `litigation: true` on a group means two things: its values live in the
 * nested `litigation` object, and the whole group disappears for a
 * non-litigation brief. That is `matter_type` and the litigation_details
 * extension table, made visible — a contract review is never asked for a
 * Petitioner.
 */

export type FieldKind =
  | "text"
  | "date"
  | "number"
  | "url"
  | "tel"
  | "checkbox"
  | "select";

export interface FieldDef {
  name: string;
  label: string;
  kind?: FieldKind;
  /** grid columns out of 4 */
  span?: number;
  options?: string[];
  hint?: string;
  required?: boolean;
  maxLength?: number;
  placeholder?: string;
}

export interface GroupDef {
  title: string;
  intro?: string;
  /** values belong to the nested litigation object, and the group is
   *  hidden for non-litigation briefs */
  litigation?: boolean;
  fields: FieldDef[];
}

export const GROUPS: GroupDef[] = [
  {
    title: "Brief",
    intro:
      "Everything below this card is optional — fill it in now or as the matter develops.",
    fields: [
      {
        name: "matter_number",
        label: "Brief No.",
        required: true,
        span: 2,
        maxLength: 64,
        placeholder: "971240",
        hint: "Your firm's own reference, exactly as you write it elsewhere.",
      },
      { name: "opened_date", label: "Brief date", kind: "date", span: 2 },
      {
        name: "short_title",
        label: "Short title",
        required: true,
        span: 3,
        maxLength: 500,
        placeholder: "Writ Petition — Sangh v. State",
      },
      {
        name: "status",
        label: "Status",
        kind: "select",
        span: 1,
        options: ["open", "on_hold", "closed"],
      },
    ],
  },
  {
    title: "Court",
    litigation: true,
    fields: [
      { name: "hc_type", label: "High Court type", span: 2, maxLength: 200 },
      { name: "hc_no", label: "H.C. No.", maxLength: 64 },
      { name: "hc_year", label: "H.C. year", maxLength: 64, placeholder: "2026" },
      { name: "stamp_no", label: "Stamp No.", maxLength: 64 },
      { name: "stamp_year", label: "Stamp year", maxLength: 64 },
      { name: "sc_type", label: "S.C. type", maxLength: 200 },
      { name: "sc_no", label: "S.C. No.", maxLength: 64 },
      { name: "diary_no", label: "Diary No.", maxLength: 64 },
      { name: "matter_year", label: "Matter year", maxLength: 64 },
      {
        name: "side",
        label: "Side",
        kind: "select",
        options: ["civil", "criminal"],
      },
      { name: "act", label: "Act", maxLength: 200 },
      {
        name: "cnr",
        label: "CNR",
        span: 2,
        maxLength: 64,
        placeholder: "MHAU01-001234-2026",
        hint: "Printed on any order or filing receipt. It is what will connect this brief to the court record once the sync is switched on.",
      },
      { name: "territorial_bench", label: "Territorial bench", maxLength: 200 },
      { name: "district", label: "District", maxLength: 200 },
    ],
  },
  {
    title: "Parties",
    litigation: true,
    fields: [
      {
        name: "party_role",
        label: "P / R",
        kind: "select",
        options: ["petitioner", "respondent"],
        hint: "Which side you appear for.",
      },
      { name: "petitioner", label: "Petitioner", span: 3, maxLength: 1000 },
      { name: "respondent", label: "Respondent", span: 3, maxLength: 1000 },
      { name: "respondent_count", label: "No. of respondents", kind: "number" },
      {
        name: "opposing_advocates",
        label: "Opposing advocates",
        span: 4,
        maxLength: 1000,
      },
    ],
  },
  {
    title: "Status & filing",
    litigation: true,
    fields: [
      {
        name: "website_status",
        label: "Website status",
        span: 2,
        maxLength: 200,
        placeholder: "PRE-ADMISSION",
      },
      { name: "website_status_as_on", label: "As on", kind: "date" },
      { name: "brief_note_status", label: "Brief note status", maxLength: 200 },
      { name: "noc_status", label: "NOC status", maxLength: 200 },
      { name: "brief_return_ack", label: "Brief return ack.", maxLength: 200 },
      { name: "case_link", label: "Case link", kind: "url", span: 2, maxLength: 2000 },
      {
        name: "is_scanned",
        label: "Physical brief has been scanned in",
        kind: "checkbox",
        span: 4,
      },
    ],
  },
  {
    title: "People",
    intro:
      "Everyone in the firm can see every brief. These record who is working on it, not who may open it.",
    litigation: true,
    fields: [
      { name: "advocate_on_record", label: "Advocate on record", span: 2, maxLength: 200 },
      {
        name: "instructing_advocate",
        label: "Instructing advocate / person",
        span: 2,
        maxLength: 200,
      },
      {
        name: "registered_mobile",
        label: "Registered mobile",
        kind: "tel",
        span: 2,
        maxLength: 32,
        hint: "For court SMS, not the client's main contact.",
      },
      { name: "counsel_details", label: "Counsel details", span: 2, maxLength: 1000 },
      {
        name: "is_counsel_matter",
        label: "This is a counsel matter",
        kind: "checkbox",
        span: 4,
      },
    ],
  },
];

/** Field names that live on the matter itself rather than in the nested
 *  litigation object, even though they sit in a litigation-only group. */
export const MATTER_LEVEL = new Set([
  "matter_number",
  "short_title",
  "status",
  "opened_date",
  "cnr",
  "matter_type",
]);
