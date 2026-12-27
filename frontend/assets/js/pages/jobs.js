import { activitySignature, normalizeActivities, normalizeActivity, normalizeTransitions, timelineFor } from "../activity.js";
import { activityRow, pageHead, rawDetails, stateMessage } from "../components/ui.js";
import { dateTime, elapsed, esc, progress, safeUrl, statusBadge } from "../format.js";
import { updateRoute } from "../router.js";

function detailHtml(item, detail, base) {
  const timeline = timelineFor(item);
  const transitions = normalizeTransitions(detail.transitions);
  const provider = typeof detail.provider === "object" ? Object.entries(detail.provider).map(([key, value]) => `${key}: ${Array.isArray(value) ? value.join(", ") : value}`).join(" · ") : detail.provider;
  const result = detail.result || {}; const script = result.script || {}; const refresh = result.credential_refresh || {};
  const video = safeUrl(result.video_url, base); const thumbnail = safeUrl(result.thumbnail, base);
  const candidates = Array.isArray(script.candidate_scores) ? script.candidate_scores : [];
  return `<div class="panel-body">
    <div class="detail-top"><div><small class="muted">${esc(item.subkind || item.kind)}</small><h2>${esc(item.title)}</h2></div>${statusBadge(item.status)}</div>
    <p class="mono subtle wrap">${esc(item.id)}</p>${progress(item.progress)}
    <p><strong>${item.progress}%</strong> · ${esc(item.checkpoint)}</p>
    <p><span class="muted">Elapsed</span><br>${elapsed(item.createdAt, item.terminal ? item.updatedAt : "")}</p>
    ${item.error ? `<div class="error-box"><strong>Operation failed</strong><p>${esc(item.error)}</p><span>Review the provider configuration, then retry if available.</span></div>` : ""}
    ${provider ? `<p><span class="muted">Provider</span><br>${esc(provider)}</p>` : ""}
    ${Object.keys(refresh).length ? `<p><span class="muted">Credential pool refresh</span><br>${refresh.refreshed ? "Refreshed before provider selection" : `Not refreshed${refresh.reason ? `: ${esc(refresh.reason)}` : ""}`}</p>` : ""}
    ${script.quality_score != null ? `<p><span class="muted">Selected script quality</span><br><strong>${esc(script.quality_score)}</strong>${script.hook_score != null ? ` · hook ${esc(script.hook_score)}` : ""}${script.candidate_rank ? ` · candidate rank ${esc(script.candidate_rank)}` : ""}</p>` : ""}
    ${candidates.length ? `<details><summary>Script candidate comparison</summary><div class="table-wrap"><table><thead><tr><th>Candidate</th><th>Quality</th><th>Hook</th></tr></thead><tbody>${candidates.map((candidate, index) => `<tr><td>${esc(candidate.name || candidate.id || index + 1)}</td><td>${esc(candidate.quality_score ?? candidate.score ?? "—")}</td><td>${esc(candidate.hook_score ?? "—")}</td></tr>`).join("")}</tbody></table></div></details>` : ""}
    ${video || thumbnail ? `<div class="actions" style="margin:14px 0">${video ? `<a class="button secondary compact" href="${esc(video)}" target="_blank" rel="noopener">Open generated video</a>` : ""}${thumbnail ? `<a class="button secondary compact" href="${esc(thumbnail)}" target="_blank" rel="noopener">Open thumbnail</a>` : ""}</div>` : ""}
    <div class="timeline" aria-label="Operation stages">${timeline.map((step) => `<div class="timeline-item ${step.state}">${esc(step.label)}</div>`).join("")}</div>
    ${transitions.length ? `<details class="raw-output"><summary>State transitions</summary><div class="table-wrap"><table><thead><tr><th>From</th><th>To</th><th>Reason</th><th>When</th></tr></thead><tbody>${transitions.map((entry) => `<tr><td>${esc(entry.from || "—")}</td><td>${esc(entry.to || "—")}</td><td>${esc(entry.reason || "—")}</td><td>${esc(dateTime(entry.at))}</td></tr>`).join("")}</tbody></table></div></details>` : ""}
    <div class="actions">
      ${item.allowedActions.includes("review") ? '<a class="button" href="#/approvals">Review output</a>' : ""}
      ${item.allowedActions.includes("retry") ? '<button class="button secondary" type="button" data-retry-operation>Retry operation</button>' : ""}
    </div>
    ${rawDetails(detail)}
  </div>`;
}

function detailSignature(detail) {
  const item = normalizeActivity(detail);
  const transitions = normalizeTransitions(detail?.transitions);
  return [activitySignature([item]), transitions.map((entry) => `${entry.from}>${entry.to}:${entry.at}`).join(",")].join("|");
}

export async function renderJobs(ctx) {
  const root = ctx.root; const route = ctx.route; const status = route.params.get("status") || "active";
  root.innerHTML = `<section class="page">${pageHead("Jobs", "Inspect exact checkpoints, failures, providers, and generated output without losing list context.")}${stateMessage("loading", "Loading jobs", "Normalizing current activity…")}</section>`;
  try {
    const feed = await ctx.api.get(`/api/operations?status=${encodeURIComponent(status)}&limit=100`);
    let items = normalizeActivities(feed.items); const selectedId = route.params.get("id"); const selectedKind = route.params.get("kind");
    let detail = null; let selected = items.find((item) => item.id === selectedId && item.kind === selectedKind);
    if (selectedId && selectedKind) { detail = await ctx.api.get(`/api/operations/${encodeURIComponent(selectedKind)}/${encodeURIComponent(selectedId)}`); selected ||= normalizeActivity(detail); }
    root.innerHTML = `<section class="page">
      ${pageHead("Jobs", "Inspect exact checkpoints, failures, providers, and generated output without losing list context.")}
      <div class="toolbar panel-body panel" style="margin-bottom:14px">
        <label>Status<select id="job-status"><option value="active" ${status === "active" ? "selected" : ""}>Active</option><option value="attention" ${status === "attention" ? "selected" : ""}>Needs attention</option><option value="all" ${status === "all" ? "selected" : ""}>All</option><option value="failed" ${status === "failed" ? "selected" : ""}>Failed</option><option value="completed" ${status === "completed" ? "selected" : ""}>Completed</option></select></label>
        <label>Search<input id="job-search" name="job_search" type="search" placeholder="Title or ID" autocomplete="off"></label><span class="muted" id="job-count">${items.length} operations</span>
      </div>
      <div class="split-workbench">
        <section class="panel flush"><div class="panel-head"><h2>Activity</h2></div><div id="job-list" class="panel-body activity-list">${items.length ? items.map((item) => activityRow(item, item.id === selectedId)).join("") : stateMessage("empty", "No matching operations", "Change the status filter or start a new job.", '<a class="button secondary" href="#/create">Open Create</a>')}</div></section>
        <aside class="panel detail-panel" aria-label="Job detail">${selected && detail ? detailHtml(selected, detail, ctx.base()) : stateMessage("empty", "Select an operation", "Choose a row to inspect its timeline and next actions.")}</aside>
      </div>
    </section>`;
    root.querySelector("#job-status")?.addEventListener("change", (event) => updateRoute("jobs", route.params, { status: event.target.value, id: "", kind: "" }));
    const search = root.querySelector("#job-search");
    const filter = () => { const query = search?.value.trim().toLowerCase() || ""; let count = 0; root.querySelectorAll(".activity-row").forEach((row) => { const shown = !query || row.textContent.toLowerCase().includes(query); row.hidden = !shown; if (shown) count++; }); const counter = root.querySelector("#job-count"); if (counter) counter.textContent = `${count} operations`; };
    search?.addEventListener("input", filter);
    root.querySelector("[data-retry-operation]")?.addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try {
        if (selected.subkind !== "faceless") throw new Error("Retry is only available for faceless workflow jobs.");
        await ctx.api.post(`/api/faceless/reels/${encodeURIComponent(selected.id)}/retry`); ctx.toast("Retry queued."); renderJobs(ctx);
      } catch (error) { ctx.toast(error.message, true); event.currentTarget.disabled = false; }
    });
    let listSignature = activitySignature(items);
    ctx.watch(`jobs:list:${status}`, async () => normalizeActivities((await ctx.api.get(`/api/operations?status=${encodeURIComponent(status)}&limit=100`)).items), (next, error) => {
      if (error || !next) return;
      const sig = activitySignature(next);
      if (sig === listSignature) return;
      listSignature = sig; items = next;
      const list = root.querySelector("#job-list"); if (!list) return;
      list.innerHTML = next.length ? next.map((item) => activityRow(item, item.id === selectedId)).join("") : stateMessage("empty", "No matching operations", "Change the status filter or start a new job.", '<a class="button secondary" href="#/create">Open Create</a>');
      filter();
    }, { interval: 5000, terminal: (list) => status !== "active" && status !== "attention" && (list.length === 0 || list.every((item) => item.terminal)) });
    if (selected && !selected.terminal) {
      let lastDetail = detailSignature(detail);
      ctx.watch(`detail:${selected.kind}:${selected.id}`, () => ctx.api.get(`/api/operations/${selected.kind}/${selected.id}`), (value, error) => {
        if (error) return ctx.announce(`Job refresh failed. ${error.message}`);
        const sig = detailSignature(value);
        if (sig === lastDetail) return;
        lastDetail = sig;
        const latest = normalizeActivity(value); const panel = root.querySelector(".detail-panel"); if (panel) panel.innerHTML = detailHtml(latest, value, ctx.base());
        ctx.announce(`${latest.title}: ${latest.progress}% ${latest.checkpoint}`);
      }, { terminal: (value) => Boolean(value?.terminal) });
    }
  } catch (error) {
    root.innerHTML = `<section class="page">${pageHead("Jobs", "Inspect exact checkpoints and recovery actions.")}${stateMessage("error", "Jobs are unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`;
    root.querySelector("[data-retry]")?.addEventListener("click", () => renderJobs(ctx));
  }
}
