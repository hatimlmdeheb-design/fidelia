export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function csrf(): string | undefined {
  return document.cookie.split("; ").find((c) => c.startsWith("fid_csrf="))?.split("=")[1];
}

let businessId: string | null = localStorage.getItem("fid_business") || null;
export function setBusinessId(id: string | null) {
  businessId = id;
  if (id) localStorage.setItem("fid_business", id);
  else localStorage.removeItem("fid_business");
}

type Opts = { method?: string; body?: unknown; headers?: Record<string, string>; form?: FormData; raw?: boolean };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  const method = opts.method || (opts.body || opts.form ? "POST" : "GET");
  const headers: Record<string, string> = { ...(opts.headers || {}) };
  if (method !== "GET") {
    const t = csrf();
    if (t) headers["X-CSRF-Token"] = t;
  }
  if (businessId) headers["X-Business-Id"] = businessId;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { method, headers, body, credentials: "include" });
  } catch {
    throw new ApiError(0, "network", "No hay conexión con el servidor. Revisa tu conexión a internet.");
  }
  if (opts.raw) {
    if (!res.ok) throw new ApiError(res.status, "http_error", "No se pudo descargar el archivo");
    return res as unknown as T;
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const e = data?.error || {};
    if (res.status === 401 && !path.startsWith("/auth/login") && !location.pathname.startsWith("/login")) {
      window.dispatchEvent(new CustomEvent("fid:unauthorized"));
    }
    throw new ApiError(res.status, e.code || "error", e.message || "Ha ocurrido un error inesperado", e.details);
  }
  return data as T;
}

export async function download(path: string, filename: string) {
  const res = await api<Response>(path, { raw: true });
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
