/* Thin typed wrapper around fetch for the School Register API. */

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Row = Record<string, any>;

const TOKEN_KEY = "pcl.register.token";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

let onUnauthorised: (() => void) | null = null;

export function setUnauthorisedHandler(fn: (() => void) | null) {
  onUnauthorised = fn;
}

export const token = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (t: string) => sessionStorage.setItem(TOKEN_KEY, t),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

type Params = Record<string, string | number | boolean | null | undefined>;

export function qs(params?: Params): string {
  if (!params) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

function messageFrom(status: number, body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      return d
        .map((e: Row) => {
          const loc = Array.isArray(e.loc) ? e.loc.filter((x: unknown) => x !== "body").join(".") : "";
          return loc ? `${loc}: ${e.msg}` : e.msg;
        })
        .join("; ");
    }
    if (d && typeof d === "object" && "message" in d) return String((d as Row).message);
  }
  if (status === 403) return "You do not have permission for this action.";
  if (status === 404) return "Not found, or outside your access scope.";
  return `Request failed (${status})`;
}

async function request<T>(method: string, path: string, opts: { params?: Params; body?: unknown; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const t = token.get();
  if (t) headers.Authorization = `Bearer ${t}`;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(`/api${path}${qs(opts.params)}`, { method, headers, body });
  const isJson = res.headers.get("content-type")?.includes("application/json");
  const data = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    if (res.status === 401 && t && onUnauthorised) onUnauthorised();
    throw new ApiError(res.status, messageFrom(res.status, data), data);
  }
  return data as T;
}

export const api = {
  get: <T = Row>(path: string, params?: Params) => request<T>("GET", path, { params }),
  post: <T = Row>(path: string, body?: unknown, params?: Params) => request<T>("POST", path, { body: body ?? {}, params }),
  patch: <T = Row>(path: string, body: unknown) => request<T>("PATCH", path, { body }),
  del: <T = Row>(path: string) => request<T>("DELETE", path),
  upload: <T = Row>(path: string, form: FormData) => request<T>("POST", path, { form }),
};

/** Fetch an authenticated binary resource and hand it to the browser as a download. */
export async function download(path: string, params?: Params, fallbackName = "download"): Promise<void> {
  const headers: Record<string, string> = {};
  const t = token.get();
  if (t) headers.Authorization = `Bearer ${t}`;
  const res = await fetch(`/api${path}${qs(params)}`, { headers });
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* binary error */
    }
    throw new ApiError(res.status, messageFrom(res.status, body), body);
  }
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(cd);
  const name = match ? match[1] : fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Fetch an authenticated resource as an object URL (e.g. QR SVG, photo). */
export async function objectUrl(path: string): Promise<string> {
  const headers: Record<string, string> = {};
  const t = token.get();
  if (t) headers.Authorization = `Bearer ${t}`;
  const res = await fetch(`/api${path}`, { headers });
  if (!res.ok) throw new ApiError(res.status, messageFrom(res.status, null));
  return URL.createObjectURL(await res.blob());
}
