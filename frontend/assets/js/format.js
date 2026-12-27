export function esc(value = "") {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}
export function statusClass(value = "") { return String(value).toLowerCase().replace(/[^a-z0-9]+/g, "_"); }
export function statusLabel(value = "") { return String(value || "unknown").replaceAll("_", " ").toLowerCase(); }
export function statusBadge(value) { return `<span class="status ${statusClass(value)}">${esc(statusLabel(value))}</span>`; }
export function clamp(value, min = 0, max = 100) { return Math.min(max, Math.max(min, Number(value) || 0)); }
export function progress(value) { const pct = clamp(value); return `<div class="progress" aria-label="${pct}% complete"><span style="width:${pct}%"></span></div>`; }
export function relativeTime(value) {
  const time = Date.parse(value || ""); if (!Number.isFinite(time)) return "—";
  const seconds = Math.round((Date.now() - time) / 1000); const abs = Math.abs(seconds);
  if (abs < 60) return "just now";
  if (abs < 3600) return `${Math.round(abs / 60)}m ago`;
  if (abs < 86400) return `${Math.round(abs / 3600)}h ago`;
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(time));
}
export function dateTime(value) { const time = Date.parse(value || ""); return Number.isFinite(time) ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(time)) : "—"; }
export function elapsed(value, endValue = "") {
  const start = Date.parse(value || ""); const end = Date.parse(endValue || "") || Date.now();
  if (!Number.isFinite(start)) return "—";
  const seconds = Math.max(0, Math.round((end - start) / 1000));
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}
export function number(value) { return new Intl.NumberFormat().format(Number(value) || 0); }
export function safeUrl(value, base = location.origin) {
  try { const url = new URL(String(value || ""), base); return ["http:", "https:"].includes(url.protocol) ? url.href : ""; }
  catch { return ""; }
}
export function json(value) { return esc(JSON.stringify(value, null, 2)); }
export function formData(form) { return Object.fromEntries(new FormData(form).entries()); }
