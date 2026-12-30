import { pageHead, rawDetails, setBusy, stateMessage } from "../components/ui.js";
import { esc, formData, safeUrl, statusBadge } from "../format.js";
import { updateRoute } from "../router.js";

function evidenceHtml(evidence = {}) {
  const script = evidence.result?.script || {}; const rubric = script.rubric || {};
  const candidates = Array.isArray(script.candidate_scores) ? script.candidate_scores : [];
  if (!Object.keys(rubric).length && !candidates.length) return '<p class="muted">No generated quality evidence is available for this clip.</p>';
  return `<section style="margin-top:18px"><h3>Generated quality evidence</h3>
    ${Object.keys(rubric).length ? `<div class="platform-grid">${Object.entries(rubric).map(([name, score]) => `<div class="platform-health"><strong>${esc(name.replaceAll("_", " "))}</strong><span>${esc(score)}</span></div>`).join("")}</div>` : ""}
    ${candidates.length ? `<details style="margin-top:12px"><summary>Compare script candidates</summary><div class="table-wrap"><table><thead><tr><th>Candidate</th><th>Quality</th><th>Hook</th></tr></thead><tbody>${candidates.map((candidate, index) => `<tr><td>${esc(candidate.name || candidate.id || index + 1)}</td><td>${esc(candidate.quality_score ?? candidate.score ?? "—")}</td><td>${esc(candidate.hook_score ?? "—")}</td></tr>`).join("")}</tbody></table></div></details>` : ""}
  </section>`;
}

function reviewHtml(item, base, evidence = {}) {
  if (!item) return stateMessage("empty", "Nothing selected", "Choose an item from the review queue.");
  const video = safeUrl(item.s3_url, base); const thumb = safeUrl(item.thumb, base);
  return `<div class="panel-body"><div class="approval-review">
    <div class="media-frame">${video ? `<video controls preload="metadata" ${thumb ? `poster="${esc(thumb)}"` : ""}><source src="${esc(video)}"></video>` : thumb ? `<img src="${esc(thumb)}" alt="Preview for ${esc(item.title || "clip")}" width="360" height="640" loading="lazy">` : '<div class="empty-state">Preview unavailable</div>'}</div>
    <form id="approval-form"><div class="detail-top"><div><h2>${esc(item.title || "Untitled clip")}</h2><span class="mono subtle wrap">${esc(item.clip_id)}</span></div>${statusBadge(item.state)}</div>
      <p class="muted">${item.duration || 0}s · position ${item.position ?? "—"}</p>
      <label class="field" for="approval-title"><span>Title</span><input id="approval-title" name="title" value="${esc(item.title || "")}" maxlength="512"></label>
      <label class="field" for="approval-description" style="margin-top:14px"><span>Description</span><textarea id="approval-description" name="description" maxlength="2000">${esc(item.description || "")}</textarea></label>
      <label class="field" for="approval-tags" style="margin-top:14px"><span>Hashtags</span><input id="approval-tags" name="hashtags" value="${esc(Array.isArray(item.hashtags) ? item.hashtags.join(",") : item.hashtags || "")}" placeholder="facts, science"></label>
      ${evidenceHtml(evidence)}
      <fieldset style="margin-top:16px"><legend>Operator review</legend><div class="check-row"><label><input type="checkbox"> Hook is clear</label><label><input type="checkbox"> Captions are readable</label><label><input type="checkbox"> Media is accurate</label></div></fieldset>
      <div class="actions" style="margin-top:18px"><button class="button secondary" type="submit">Save metadata</button><button class="button" type="button" data-action="approve">Approve</button>${item.workflow_kind === "faceless" ? '<button class="button" type="button" data-action="publish-reel">Approve & publish reel</button>' : '<button class="button secondary" type="button" data-action="thumbnail">New AI thumbnail</button>'}<button class="button danger" type="button" data-action="reject">Reject</button><button class="button secondary" type="button" data-action="regenerate">Regenerate</button></div>
    </form>
  </div>${rawDetails(item)}</div>`;
}

export async function renderApprovals(ctx) {
  const root = ctx.root; const selectedId = ctx.route.params.get("clip");
  root.innerHTML = `<section class="page">${pageHead("Approvals", "Review media and metadata before any real publish leaves Hope.")}${stateMessage("loading", "Loading review queue", "Reading pending approvals…")}</section>`;
  try {
    const data = await ctx.api.get("/api/approvals?state=AWAITING_APPROVAL&limit=100"); const items = data.items || []; const selected = items.find((item) => item.clip_id === selectedId) || items[0];
    let evidence = {};
    if (selected?.workflow_job_id) {
      try { evidence = await ctx.api.get(`/api/operations/workflow/${encodeURIComponent(selected.workflow_job_id)}`); } catch { evidence = {}; }
    }
    root.innerHTML = `<section class="page">${pageHead("Approvals", "Review media and metadata before any real publish leaves Hope.", `<span class="status awaiting_approval">${items.length} waiting</span>`)}
      <div class="approval-workbench"><section class="panel flush"><div class="panel-head"><h2>Review queue</h2><span class="key-hint"><kbd>J</kbd>/<kbd>K</kbd> move</span></div><div class="approval-queue">${items.length ? items.map((item) => `<button class="approval-item" type="button" data-clip="${esc(item.clip_id)}" ${item.clip_id === selected?.clip_id ? 'aria-current="true"' : ""}><strong>${esc(item.title || "Untitled clip")}</strong><span>${statusBadge(item.state)}</span><small class="muted">${item.duration || 0}s · ${esc(item.workflow_job_id || "standalone")}</small></button>`).join("") : stateMessage("empty", "Review queue is clear", "New generated clips will appear here.", '<a class="button secondary" href="#/create">Create media</a>')}</div></section>
      <section class="panel" id="approval-review">${reviewHtml(selected, ctx.base(), evidence)}</section></div></section>`;
    const select = (id) => updateRoute("approvals", ctx.route.params, { clip: id }, { replace: false });
    root.querySelectorAll("[data-clip]").forEach((button) => button.addEventListener("click", () => select(button.dataset.clip)));
    if (!selected) return;
    root.querySelector("#approval-form")?.addEventListener("submit", async (event) => { event.preventDefault(); const button = event.submitter; setBusy(button, true, "Saving…"); try { await ctx.api.post(`/api/clips/${selected.clip_id}/edit`, formData(event.currentTarget)); ctx.toast("Metadata saved."); } catch (error) { ctx.toast(error.message, true); } finally { setBusy(button, false); } });
    root.querySelectorAll("[data-action]").forEach((button) => button.addEventListener("click", async () => {
      const action = button.dataset.action; let body = {};
      if (action === "publish-reel") {
        if (!window.confirm("Approve this reel and publish it externally to its workflow platform now?")) return;
        setBusy(button, true, "Publishing…");
        try { await ctx.api.post(`/api/faceless/reels/${selected.workflow_job_id}/publish`); ctx.toast("Reel approved and sent to publishing."); await renderApprovals(ctx); }
        catch (error) { ctx.toast(error.message, true); setBusy(button, false); }
        return;
      }
      if (action === "reject") { const reason = window.prompt("Reason for rejection (kept with the review):", "Needs revision"); if (reason === null) return; body = { reason }; }
      if (action === "thumbnail") {
        setBusy(button, true, "Choosing frame…");
        try { await ctx.api.post(`/api/clips/${selected.clip_id}/thumbnail`); ctx.toast("New AI thumbnail ready."); await renderApprovals(ctx); }
        catch (error) { ctx.toast(error.message, true); setBusy(button, false); }
        return;
      }
      if (action === "regenerate") body = { strategy: "scene", subtitles: true, subtitle_lang: "hinglish" };
      setBusy(button, true, action === "approve" ? "Approving…" : "Working…");
      try { await ctx.api.post(`/api/clips/${selected.clip_id}/${action}`, body); ctx.toast(action === "approve" ? "Clip approved." : action === "reject" ? "Clip rejected." : "Regeneration started."); await renderApprovals(ctx); }
      catch (error) { ctx.toast(error.message, true); setBusy(button, false); }
    }));
    const controls = [...root.querySelectorAll("[data-clip]")]; let index = Math.max(0, controls.findIndex((button) => button.dataset.clip === selected.clip_id));
    ctx.keyHandler = (event) => { if (["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) return; if (event.key.toLowerCase() === "j") index = Math.min(controls.length - 1, index + 1); else if (event.key.toLowerCase() === "k") index = Math.max(0, index - 1); else return; event.preventDefault(); controls[index]?.focus(); select(controls[index]?.dataset.clip); };
  } catch (error) { root.innerHTML = `<section class="page">${pageHead("Approvals", "Review media and metadata before publishing.")}${stateMessage("error", "Approvals are unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`; root.querySelector("[data-retry]")?.addEventListener("click", () => renderApprovals(ctx)); }
}
