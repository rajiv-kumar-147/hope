import { pageHead, stateMessage } from "../components/ui.js";
import { esc, statusBadge } from "../format.js";

function flattenCredentials(data = {}) {
  return Object.entries(data.providers || {}).map(([name, count]) => ({
    name, ready: Number(count) > 0, count: Number(count) || 0,
  }));
}

export async function renderSystem(ctx) {
  const root = ctx.root; root.innerHTML = `<section class="page">${pageHead("System", "Inspect backend, providers, storage, retention, and publisher readiness. Secret values are never shown.")}${stateMessage("loading", "Checking system", "Reading operational health…")}</section>`;
  try {
    const [health, ops, workflows] = await Promise.all([ctx.api.get("/healthz"), ctx.api.get("/api/ops/status"), ctx.api.get("/api/workflows?limit=20")]);
    const providers = [["Script", health.faceless?.script], ["Images", health.faceless?.images], ["Voice", health.faceless?.voice], ["Music", health.faceless?.music]];
    root.innerHTML = `<section class="page">${pageHead("System", "Inspect backend, providers, storage, retention, and publisher readiness. Secret values are never shown.")}
      <div class="metric-grid"><div class="metric"><span>Backend</span><strong style="font-size:18px">${health.ok ? "Operational" : "Unavailable"}</strong></div><div class="metric"><span>Environment</span><strong style="font-size:18px">${esc(health.env || "unknown")}</strong></div><div class="metric"><span>Storage</span><strong style="font-size:18px">${esc(health.storage || "unknown")}</strong></div><div class="metric"><span>Retention</span><strong style="font-size:18px">${ops.retention?.enabled ? "Enabled" : "Disabled"}</strong></div></div>
      <div class="overview-grid">
        <section class="panel"><div class="panel-head"><h2>Generation providers</h2></div><div class="panel-body platform-grid">${providers.map(([name, ready]) => `<div class="platform-health"><strong>${name}</strong>${statusBadge(ready ? "ready" : "not configured")}<small class="muted">${ready ? "At least one provider or fallback is available" : "Configure on the server"}</small></div>`).join("")}</div></section>
        <section class="panel"><div class="panel-head"><h2>Publishers</h2></div><div class="panel-body platform-grid">${Object.entries(health.publishers || {}).map(([name, ready]) => `<div class="platform-health"><strong>${esc(name)}</strong>${statusBadge(ready ? "ready" : "not configured")}</div>`).join("")}</div></section>
      </div>
      <div class="overview-grid">
        <section class="panel"><div class="panel-head"><h2>Credential pool status</h2></div><div class="panel-body">${flattenCredentials(ops.credentials).length ? `<div class="platform-grid">${flattenCredentials(ops.credentials).map((entry) => `<div class="platform-health"><strong>${esc(entry.name)}</strong>${statusBadge(entry.ready ? "available" : "unavailable")}<small class="muted">${entry.count} usable credential${entry.count === 1 ? "" : "s"}</small></div>`).join("")}</div>` : '<p class="muted">No credential pool providers were reported. Environment credentials may still be in use.</p>'}<p class="muted">Only provider counts are shown. Tokens, database metadata, and secret values are excluded.</p></div></section>
        <section class="panel"><div class="panel-head"><h2>Retention policy</h2></div><div class="panel-body"><dl><dt class="muted">Sweep interval</dt><dd>${ops.retention?.interval_minutes ?? "—"} minutes</dd><dt class="muted">Clip grace period</dt><dd>${ops.retention?.clip_grace_hours ?? "—"} hours</dd><dt class="muted">Orphan threshold</dt><dd>${ops.retention?.orphan_hours ?? "—"} hours</dd></dl></div></section>
      </div>
      <section class="panel flush" style="margin-top:14px"><div class="panel-head"><h2>Recent workflow records</h2><span class="muted">${workflows.count || 0} shown</span></div><div class="panel-body">${workflows.items?.length ? `<div class="table-wrap"><table><thead><tr><th>Workflow</th><th>State</th><th>Platform</th><th>Clips</th></tr></thead><tbody>${workflows.items.map((item) => `<tr><td><strong>${esc(item.movie || "Untitled")}</strong><br><small class="mono subtle">${esc(item.job_id)}</small></td><td>${statusBadge(item.state)}</td><td>${esc(item.platform || "—")}</td><td>${item.clips || 0}</td></tr>`).join("")}</tbody></table></div>` : stateMessage("empty", "No workflows recorded", "Workflow records appear after media generation begins.")}</div></section>
    </section>`;
  } catch (error) { root.innerHTML = `<section class="page">${pageHead("System", "Backend and provider readiness.")}${stateMessage("error", "System status is unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`; root.querySelector("[data-retry]")?.addEventListener("click", () => renderSystem(ctx)); }
}
