import { esc, progress, relativeTime, statusBadge } from "../format.js";
import { href } from "../router.js";

const icons = {
  overview: "<path d='M3 3h7v7H3zM14 3h7v4h-7zM14 11h7v10h-7zM3 14h7v7H3z'/>",
  create: "<path d='M12 5v14M5 12h14'/>", jobs: "<path d='M4 7h16v12H4zM8 7V4h8v3'/>",
  approvals: "<path d='m5 12 4 4L19 6'/>", library: "<path d='M4 5h6l2 2h8v12H4z'/>", storage: "<path d='M4 5h16v5H4zM4 14h16v5H4zM8 7.5h.01M8 16.5h.01'/>",
  publishing: "<path d='M12 19V5m-5 5 5-5 5 5M5 19h14'/>", analytics: "<path d='M4 19V9m6 10V5m6 14v-7m4 7H2'/>",
  system: "<circle cx='12' cy='12' r='3'/><path d='M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1Z'/>",
};
export const NAV = [
  ["overview", "Overview"], ["create", "Create"], ["jobs", "Jobs"], ["approvals", "Approvals"],
  ["library", "Library"], ["storage", "Storage"], ["publishing", "Publishing"], ["analytics", "Analytics"], ["system", "System"],
];
export function navHtml(active) {
  return NAV.map(([id, label]) => `<a class="nav-link" href="${href(id)}" ${id === active ? 'aria-current="page"' : ""}><svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">${icons[id]}</svg>${label}</a>`).join("");
}
export function pageHead(title, description, actions = "") {
  return `<div class="page-head"><div><h1>${esc(title)}</h1><p>${esc(description)}</p></div>${actions ? `<div class="actions">${actions}</div>` : ""}</div>`;
}
export function stateMessage(type, title, detail, action = "") {
  return `<div class="${type}-state"><strong>${esc(title)}</strong><p>${esc(detail)}</p>${action}</div>`;
}
export function activityRow(item, selected = false) {
  return `<a class="activity-row" href="${href("jobs", { status: "all", kind: item.kind, id: item.id })}" ${selected ? 'aria-current="true"' : ""}>
    <span class="activity-title"><strong>${esc(item.title)}</strong><small>${esc(item.kind)}:${esc(item.id)}</small></span>
    ${statusBadge(item.status)}
    <span><small class="muted">${esc(item.checkpoint)}</small>${progress(item.progress)}</span>
    <small class="muted">${relativeTime(item.updatedAt)}</small>
  </a>`;
}
export function rawDetails(value, label = "Developer details") {
  return `<details class="raw-output"><summary>${esc(label)}</summary><pre>${esc(JSON.stringify(value, null, 2))}</pre></details>`;
}
export function setBusy(button, busy, label = "Working…") {
  if (!button) return;
  if (busy) { button.dataset.label = button.textContent; button.textContent = label; button.disabled = true; }
  else { button.textContent = button.dataset.label || button.textContent; button.disabled = false; }
}
