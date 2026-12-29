/**
 * The only place that talks to the API.
 *
 * Every endpoint is under /v1 except /health and /ready. The backend
 * returns errors as {detail: "..."} with a status that already carries the
 * meaning — 404 for another firm's resource, 409 for a duplicate Brief No.,
 * 503 when the aggregator is unreachable — so the message is safe to show
 * and the status is what the caller branches on.
 */

const BASE = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000";

// Bearer tokens in localStorage are the pragmatic fit for a backend that
// issues them, but they are readable by any script that gets injected.
// An httpOnly cookie would be safer and would mean CSRF handling on the
// backend. Tracked as a gap; the 12-hour expiry is the only mitigation
// today, and there is no revocation.
const TOKEN_KEY = "lawit.token";

/** A presigned URL from S3 is absolute; the local dev storage mints a
 *  path on this same API. Both reach the caller through here so no
 *  component has to know which backend is configured. */
export function absoluteUrl(url: string): string {
  return url.startsWith("http") ? url : `${BASE}${url}`;
}

export const token = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export class ApiError extends Error {
  // Assigned explicitly rather than as a parameter property: the template
  // sets erasableSyntaxOnly, so TS-only syntax that emits code is out.
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }

  /** The brief, document or matter is not visible to this firm — which
   *  includes "it belongs to someone else". Deliberately indistinguishable. */
  get notFound() {
    return this.status === 404;
  }
  get conflict() {
    return this.status === 409;
  }
  get unauthorised() {
    return this.status === 401;
  }
}

type Options = {
  method?: string;
  body?: unknown;
  /** multipart upload; body is passed through untouched */
  form?: FormData;
};

export async function api<T>(path: string, opts: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const t = token.get();
  if (t) headers.Authorization = `Bearer ${t}`;

  let body: BodyInit | undefined;
  if (opts.form) {
    body = opts.form; // let the browser set the multipart boundary
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: opts.method ?? (body ? "POST" : "GET"),
      headers,
      body,
    });
  } catch {
    // Network-level failure: the API is down or CORS blocked it. Say so
    // plainly rather than letting a TypeError reach a component.
    throw new ApiError(0, "Could not reach the server.");
  }

  if (res.status === 401) {
    // The token is gone or expired. Clear it so the router sends them to
    // sign-in rather than looping on a dead token.
    token.clear();
    throw new ApiError(401, "Your session has expired. Sign in again.");
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") detail = data.detail;
      else if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
        // FastAPI validation errors arrive as a list of per-field objects.
        detail = data.detail[0].msg;
      }
    } catch {
      /* no JSON body; the generic message stands */
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}
