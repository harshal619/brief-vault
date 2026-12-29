/** Mirrors the response models in app/routers/. Kept by hand — when a DTO
 *  changes on the backend, change it here in the same commit. */

export type MatterType = "litigation" | "non_litigation";
export type MatterStatus = "open" | "on_hold" | "closed";

export type ExtractionStatus =
  | "pending"
  | "indexed"
  | "not_searchable_scanned"
  | "failed";

export interface Matter {
  id: string;
  matter_number: string;
  short_title: string;
  matter_type: MatterType;
  status: MatterStatus;
  cnr: string | null;
  opened_date: string | null;
}

/** Every column of litigation_details. Mirrors LitigationFields in
 *  app/routers/schemas.py — change both in the same commit. */
export interface LitigationFields {
  hc_type?: string | null;
  hc_no?: string | null;
  hc_year?: string | null;
  stamp_no?: string | null;
  stamp_year?: string | null;
  sc_type?: string | null;
  sc_no?: string | null;
  diary_no?: string | null;
  matter_year?: string | null;
  territorial_bench?: string | null;
  district?: string | null;
  side?: "civil" | "criminal" | null;
  act?: string | null;
  party_role?: "petitioner" | "respondent" | null;
  petitioner?: string | null;
  respondent?: string | null;
  respondent_count?: number | null;
  opposing_advocates?: string | null;
  website_status?: string | null;
  website_status_as_on?: string | null;
  brief_note_status?: string | null;
  noc_status?: string | null;
  brief_return_ack?: string | null;
  is_scanned?: boolean | null;
  case_link?: string | null;
  advocate_on_record?: string | null;
  instructing_advocate?: string | null;
  is_counsel_matter?: boolean | null;
  counsel_details?: string | null;
  registered_mobile?: string | null;
}

export interface MatterDetail extends Matter {
  closed_date: string | null;
  related_matter_id: string | null;
  converted_from_matter_id: string | null;
  litigation: LitigationFields | null;
}

export interface MatterCreate {
  matter_number: string;
  short_title: string;
  matter_type?: MatterType;
  status?: MatterStatus;
  cnr?: string | null;
  opened_date?: string | null;
  related_matter_id?: string | null;
  converted_from_matter_id?: string | null;
  litigation?: LitigationFields | null;
}

export type MatterUpdate = Partial<MatterCreate>;

export interface Document {
  id: string;
  matter_id: string;
  section_name: string;
  file_name: string;
  current_version_id: string | null;
  created_at: string | null;
  // Denormalised from the current version so a list row can show size and
  // searchability without a request per document.
  version_number: number | null;
  size_bytes: number | null;
  mime_type: string | null;
  extraction_status: ExtractionStatus | null;
}

export type UserRole = "admin" | "attorney" | "staff";

export interface FirmUser {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string | null;
}

export interface Invitation {
  id: string;
  email: string;
  role: UserRole;
  expires_at: string;
  created_at: string | null;
}

export interface InviteCreated {
  invitation: Invitation;
  /** Shown once and never stored. The link is built from it here, against
   *  this app's own origin, so no deployment URL lives on the backend. */
  token: string;
}

export interface InvitePreview {
  firm_name: string;
  email: string;
  role: UserRole;
}

export interface Me {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
}

export interface DocumentVersion {
  id: string;
  version_number: number;
  mime_type: string;
  size_bytes: number;
  checksum: string | null;
  extraction_status: ExtractionStatus;
  uploaded_at: string | null;
}

export interface SearchHit {
  id: string;
  matter_id: string;
  file_name: string;
  section_name: string;
  /** why it matched — the UI shows this, because with OCR off a scanned
   *  brief can only ever match by name */
  matched: "name" | "content";
  score: number;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface RegisterResponse extends TokenResponse {
  tenant_id: string;
}
