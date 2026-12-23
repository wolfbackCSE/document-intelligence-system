let key = null;
try { key = sessionStorage.getItem("docint-key"); } catch { /* storage may be blocked */ }

export const hasKey = () => key !== null;
export function setKey(k) {
  key = k;
  try { k === null ? sessionStorage.removeItem("docint-key") : sessionStorage.setItem("docint-key", k); } catch { /* ignore */ }
}

export class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

async function raw(path, opts = {}) {
  let r;
  try {
    r = await fetch("/api" + path, { ...opts, headers: { "X-API-Key": key || "", ...(opts.headers || {}) } });
  } catch {
    throw new ApiError(0, "offline", "The server cannot be reached. Check that it is running.");
  }
  if (!r.ok) {
    const e = (await r.json().catch(() => ({})));
    if (r.status === 401) window.dispatchEvent(new Event("docint-signout"));
    // an upload where every file was refused still carries per-file results
    if (e.documents) return new Response(JSON.stringify(e));
    throw new ApiError(r.status, e.error?.code, e.error?.message || `Request failed (${r.status}).`);
  }
  return r;
}

export const get = async (p) => (await raw(p)).json();
export const blob = async (p) => (await raw(p)).blob();
export const send = async (method, p, body) => {
  const r = await raw(p, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  return r.status === 204 ? null : r.json();
};
export const upload = async (files, allowDuplicate) => {
  const f = new FormData();
  for (const x of files) f.append("files", x);
  if (allowDuplicate) f.append("allow_duplicate", "1");
  return (await raw("/documents", { method: "POST", body: f })).json();
};
export async function download(path, name) {
  const url = URL.createObjectURL(await blob(path));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
