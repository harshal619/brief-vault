import { api } from "./client";
import type {
  Document,
  DocumentVersion,
  Matter,
  MatterCreate,
  MatterDetail,
  MatterUpdate,
  FirmUser,
  Invitation,
  InviteCreated,
  InvitePreview,
  Me,
  RegisterResponse,
  SearchHit,
  TokenResponse,
} from "./types";

export const auth = {
  login: (email: string, password: string) =>
    api<TokenResponse>("/v1/auth/login", { body: { email, password } }),

  register: (body: {
    firm_name: string;
    full_name: string;
    email: string;
    password: string;
  }) => api<RegisterResponse>("/v1/auth/register", { body }),

  me: () => api<Me>("/v1/auth/me"),
};

export const matters = {
  list: (opts: { q?: string; limit?: number; offset?: number } = {}) => {
    const p = new URLSearchParams({
      limit: String(opts.limit ?? 50),
      offset: String(opts.offset ?? 0),
    });
    // Substring match on the title or the Brief No. — lawyers search by
    // fragments, which is what the trigram index is there for.
    if (opts.q) p.set("q", opts.q);
    return api<Matter[]>(`/v1/matters?${p}`);
  },

  get: (id: string) => api<MatterDetail>(`/v1/matters/${id}`),

  create: (body: MatterCreate) => api<MatterDetail>("/v1/matters", { body }),

  /** PATCH, not PUT: sending one corrected field must not wipe the other
   *  thirty-nine. Only send what changed. */
  update: (id: string, body: MatterUpdate) =>
    api<MatterDetail>(`/v1/matters/${id}`, { method: "PATCH", body }),

  /** Default sections for the type, plus any custom ones already used on
   *  this brief — the backend unions them, so a category a lawyer typed in
   *  never disappears. */
  sections: (id: string) => api<string[]>(`/v1/matters/${id}/sections`),
};

export const documents = {
  list: (matterId: string, section?: string, limit = 50) => {
    const q = new URLSearchParams({ matter_id: matterId, limit: String(limit) });
    if (section) q.set("section_name", section);
    return api<Document[]>(`/v1/documents?${q}`);
  },

  get: (id: string) => api<Document>(`/v1/documents/${id}`),

  versions: (id: string) => api<DocumentVersion[]>(`/v1/documents/${id}/versions`),

  /** Mints a short-lived presigned URL after the permission check. The URL
   *  is usable until it expires, so it is fetched when the user asks for
   *  it, never eagerly for a whole list. */
  downloadUrl: (id: string, opts: { version?: number; inline?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (opts.version) q.set("version", String(opts.version));
    // inline lets the preview pane render the file in place. The flag is
    // signed into the URL by the backend, not readable off the query
    // string by whoever receives the link.
    if (opts.inline) q.set("inline", "true");
    const s = q.toString();
    return api<{ url: string }>(`/v1/documents/${id}/download${s ? `?${s}` : ""}`);
  },

  upload: (args: {
    matterId: string;
    sectionName: string;
    file: File;
    documentId?: string;
  }) => {
    const form = new FormData();
    form.set("matter_id", args.matterId);
    form.set("section_name", args.sectionName);
    form.set("file", args.file);
    // Supplying this adds a VERSION to an existing document rather than
    // creating a second one. Re-upload never overwrites.
    if (args.documentId) form.set("document_id", args.documentId);
    return api<Document>("/v1/documents", { form });
  },

  remove: (id: string) => api<void>(`/v1/documents/${id}`, { method: "DELETE" }),

  search: (q: string, matterId?: string) => {
    const p = new URLSearchParams({ q });
    if (matterId) p.set("matter_id", matterId);
    return api<SearchHit[]>(`/v1/documents/search?${p}`);
  },
};

export const people = {
  /** Colleagues. Not admin-only: reads are flat inside a firm. */
  list: () => api<FirmUser[]>("/v1/users"),
};

export const invitations = {
  list: () => api<Invitation[]>("/v1/invitations"),

  create: (email: string, role: FirmUser["role"]) =>
    api<InviteCreated>("/v1/invitations", { body: { email, role } }),

  revoke: (id: string) => api<void>(`/v1/invitations/${id}`, { method: "DELETE" }),

  /** Both of these run with no session — the invitee has no account yet.
   *  The tenant comes from the signature on the token, not from us. */
  preview: (token: string) =>
    api<InvitePreview>(`/v1/invitations/accept?token=${encodeURIComponent(token)}`),

  accept: (body: { token: string; full_name: string; password: string }) =>
    api<{ access_token: string }>("/v1/invitations/accept", { body }),
};
