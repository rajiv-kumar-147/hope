export const PAGES = ["overview", "create", "jobs", "approvals", "library", "storage", "publishing", "analytics", "system"];

export function parseRoute(hash = location.hash) {
  const raw = String(hash || "#/overview").replace(/^#/, "");
  const [pathname, query = ""] = raw.split("?");
  const page = PAGES.includes(pathname.replace(/^\//, "")) ? pathname.replace(/^\//, "") : "overview";
  return { page, params: new URLSearchParams(query) };
}

export function href(page, params = {}) {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  });
  return `#/${PAGES.includes(page) ? page : "overview"}${query.size ? `?${query}` : ""}`;
}

export function updateRoute(page, current, patch = {}, { replace = false } = {}) {
  const params = Object.fromEntries(current || []);
  Object.entries(patch).forEach(([key, value]) => value === "" || value == null ? delete params[key] : params[key] = value);
  const target = href(page, params);
  if (replace) history.replaceState(null, "", target); else location.hash = target;
}
