import { activityRow, pageHead, stateMessage } from "../components/ui.js";
import { activitySignature, normalizeActivities } from "../activity.js";
import { esc, statusBadge } from "../format.js";

const DESCRIPTION = "Live work, review pressure, publishing, and system readiness in one scan.";
const ACTION = '<a class="button" href="#/create?task=faceless">Create reel</a>';

async function loadSnapshot(ctx) {
  const [feed, failures, approvals, posts, health] = await Promise.all([
    ctx.api.get("/api/operations?status=active&limit=12"), ctx.api.get("/api/operations?status=failed&limit=50"),
    ctx.api.get("/api/approvals?state=AWAITING_APPROVAL&limit=50"), ctx.api.get("/api/posts"), ctx.api.get("/healthz"),
  ]);
  return {
    operations: normalizeActivities(feed.items),
    failed: failures.count || 0,
    approvals: approvals.count || 0,
    scheduled: (posts.items || []).filter((item) => item.status === "queued").length,
    publishers: Object.entries(health.publishers || {}),
    storage: health.storage || "unknown",
    env: health.env || "unknown",
    facelessEnabled: Boolean(health.faceless?.enabled),
  };
}

function metricsHtml(snapshot) {
  return `<div class="metric"><span>Active operations</span><strong>${snapshot.operations.length}</strong></div>
    <div class="metric attention"><span>Waiting for review</span><strong>${snapshot.approvals}</strong></div>
    <div class="metric"><span>Scheduled posts</span><strong>${snapshot.scheduled}</strong></div>
    <div class="metric ${snapshot.failed ? "attention" : ""}"><span>Needs recovery</span><strong>${snapshot.failed}</strong></div>`;
}

function activeHtml(snapshot) {
  return snapshot.operations.length
    ? snapshot.operations.map((item) => activityRow(item)).join("")
    : stateMessage("empty", "No active work", "Start a creation flow or inspect completed jobs.", '<a class="button secondary" href="#/create">Open Create</a>');
}

function publishersHtml(snapshot) {
  return snapshot.publishers.map(([name, ready]) => `<div class="platform-health"><strong>${esc(name)}</strong>${statusBadge(ready ? "ready" : "not configured")}<small class="muted">${ready ? "Publisher available" : "Configure on the server"}</small></div>`).join("");
}

function signature(snapshot) {
  return [
    activitySignature(snapshot.operations), snapshot.failed, snapshot.approvals, snapshot.scheduled,
    snapshot.storage, snapshot.env, snapshot.facelessEnabled,
    snapshot.publishers.map(([name, ready]) => `${name}:${ready}`).join(","),
  ].join("|");
}

export async function renderOverview(ctx) {
  const root = ctx.root;
  root.innerHTML = `<section class="page">${pageHead("Operations overview", DESCRIPTION, ACTION)}${stateMessage("loading", "Loading operations", "Reading current work and health…")}</section>`;
  try {
    let snapshot = await loadSnapshot(ctx);
    let latest = signature(snapshot);
    root.innerHTML = `<section class="page">
      ${pageHead("Operations overview", DESCRIPTION, ACTION)}
      <div class="metric-grid" id="overview-metrics">${metricsHtml(snapshot)}</div>
      <div class="overview-grid">
        <section class="panel flush"><div class="panel-head"><h2>Active work</h2><a href="#/jobs?status=active">View all jobs</a></div><div id="overview-active" class="panel-body activity-list">${activeHtml(snapshot)}</div></section>
        <div class="stack">
          <section class="panel"><div class="panel-head"><h2>Publishing readiness</h2></div><div id="overview-publishers" class="panel-body platform-grid">${publishersHtml(snapshot)}</div></section>
          <section class="panel"><div class="panel-head"><h2>Storage and environment</h2></div><div class="panel-body"><p><strong>${esc(snapshot.storage)}</strong> storage</p><p class="muted">Environment: ${esc(snapshot.env)}. ${snapshot.facelessEnabled ? "Faceless generation is enabled." : "Faceless generation is disabled."}</p><a href="#/storage">Manage storage</a> · <a href="#/system">Inspect system health</a></div></section>
        </div>
      </div>
    </section>`;
    ctx.watch("overview:feed", () => loadSnapshot(ctx), (next, error) => {
      if (error || !next) return;
      const metrics = root.querySelector("#overview-metrics"); if (!metrics) return;
      const current = signature(next);
      if (current === latest) return;
      latest = current;
      snapshot = next;
      metrics.innerHTML = metricsHtml(snapshot);
      root.querySelector("#overview-active").innerHTML = activeHtml(snapshot);
      root.querySelector("#overview-publishers").innerHTML = publishersHtml(snapshot);
      ctx.announce(`Overview updated: ${snapshot.operations.length} active, ${snapshot.approvals} awaiting review, ${snapshot.failed} needing recovery.`);
    }, { interval: 8000 });
  } catch (error) {
    root.innerHTML = `<section class="page">${pageHead("Operations overview", DESCRIPTION)}${stateMessage("error", "Overview is unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`;
    root.querySelector("[data-retry]")?.addEventListener("click", () => renderOverview(ctx));
  }
}
