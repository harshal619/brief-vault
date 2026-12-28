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

export interface MatterCreate {
  matter_number: string;
  short_title: string;
  matter_type?: MatterType;
  cnr?: string | null;
  opened_date?: string | null;
}

export interface Document {
  id: string;
  matter_id: string;
  section_name: string;
  file_name: string;
  current_version_id: string | null;
  created_at: string | null;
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
