import { activityRow, pageHead, stateMessage } from "../components/ui.js";
import { normalizeActivities } from "../activity.js";
import { esc, statusBadge } from "../format.js";

export async function renderOverview(ctx) {
  const root = ctx.root;
  root.innerHTML = `<section class="page">${pageHead("Operations overview", "Live work, review pressure, publishing, and system readiness in one scan.", '<a class="button" href="#/create?task=faceless">Create reel</a>')}${stateMessage("loading", "Loading operations", "Reading current work and health…")}</section>`;
  try {
    const [feed, failures, approvals, posts, health] = await Promise.all([
      ctx.api.get("/api/operations?status=active&limit=12"), ctx.api.get("/api/operations?status=failed&limit=50"),
      ctx.api.get("/api/approvals?state=AWAITING_APPROVAL&limit=50"), ctx.api.get("/api/posts"), ctx.api.get("/healthz"),
    ]);
    const operations = normalizeActivities(feed.items);
    const postItems = posts.items || [];
    const failed = failures.count || 0;
    const scheduled = postItems.filter((item) => item.status === "queued").length;
    const publishers = Object.entries(health.publishers || {});
    root.innerHTML = `<section class="page">
      ${pageHead("Operations overview", "Live work, review pressure, publishing, and system readiness in one scan.", '<a class="button" href="#/create?task=faceless">Create reel</a>')}
      <div class="metric-grid">
        <div class="metric"><span>Active operations</span><strong>${operations.length}</strong></div>
        <div class="metric attention"><span>Waiting for review</span><strong>${approvals.count || 0}</strong></div>
        <div class="metric"><span>Scheduled posts</span><strong>${scheduled}</strong></div>
        <div class="metric ${failed ? "attention" : ""}"><span>Needs recovery</span><strong>${failed}</strong></div>
      </div>
      <div class="overview-grid">
        <section class="panel flush"><div class="panel-head"><h2>Active work</h2><a href="#/jobs?status=active">View all jobs</a></div><div class="panel-body activity-list">${operations.length ? operations.map((item) => activityRow(item)).join("") : stateMessage("empty", "No active work", "Start a creation flow or inspect completed jobs.", '<a class="button secondary" href="#/create">Open Create</a>')}</div></section>
        <div class="stack">
          <section class="panel"><div class="panel-head"><h2>Publishing readiness</h2></div><div class="panel-body platform-grid">${publishers.map(([name, ready]) => `<div class="platform-health"><strong>${esc(name)}</strong>${statusBadge(ready ? "ready" : "not configured")}<small class="muted">${ready ? "Publisher available" : "Configure on the server"}</small></div>`).join("")}</div></section>
          <section class="panel"><div class="panel-head"><h2>Storage and environment</h2></div><div class="panel-body"><p><strong>${esc(health.storage || "unknown")}</strong> storage</p><p class="muted">Environment: ${esc(health.env || "unknown")}. ${health.faceless?.enabled ? "Faceless generation is enabled." : "Faceless generation is disabled."}</p><a href="#/system">Inspect system health</a></div></section>
        </div>
      </div>
    </section>`;
  } catch (error) {
    root.innerHTML = `<section class="page">${pageHead("Operations overview", "Live work, review pressure, publishing, and system readiness in one scan.")}${stateMessage("error", "Overview is unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`;
    root.querySelector("[data-retry]")?.addEventListener("click", () => renderOverview(ctx));
  }
}
