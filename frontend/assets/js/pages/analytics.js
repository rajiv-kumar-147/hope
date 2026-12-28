import { pageHead, rawDetails, setBusy, stateMessage } from "../components/ui.js";
import { dateTime, esc, formData, number, safeUrl } from "../format.js";

const DESCRIPTION = "Read observed platform performance and quality-learning evidence without performance promises.";

function facebookPanel(fb) {
  if (!fb) return "";
  const page = fb.page || {};
  const rec = fb.recommendation || {};
  const videos = fb.videos || [];
  if (!fb.has_data) {
    return `<section class="panel" style="margin-top:14px"><div class="panel-head"><h2>Facebook Insights</h2><button class="button secondary" type="button" data-fb-sync>Sync from Facebook</button></div><div class="panel-body">${fb.configured ? stateMessage("empty", "No Facebook insights synced yet", "Click Sync from Facebook to pull Page metrics and per-video views from the Graph API.") : stateMessage("empty", "Facebook Insights not configured", "Set FACEBOOK_PAGE_ID and FACEBOOK_PAGE_TOKEN in the environment, then sync.")}</div></section>`;
  }
  const daily = page.daily || {};
  const periodViews = Number(page.period_views || 0);
  const periodVideoViews = Number(page.period_video_views || 0);
  const engagementRate = periodViews > 0 ? ((Number(page.period_engagements || 0) / periodViews) * 100).toFixed(1) : "0.0";
  const rows = videos.map((video, index) => {
    const link = safeUrl(video.permalink_url);
    const title = link ? `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(video.title)}</a>` : esc(video.title);
    return `<tr><td>${index + 1}</td><td>${title}<br><small class="mono subtle">${esc(video.created_time ? dateTime(video.created_time) : "")}</small></td><td><strong>${number(video.views)}</strong></td><td>${number(video.likes)}</td><td>${number(video.comments)}</td><td>${number(video.play_count)}</td><td>${video.avg_watch_seconds ? `${Number(video.avg_watch_seconds).toFixed(1)}s` : "—"}</td></tr>`;
  }).join("");
  const watchDays = Array.isArray(daily.video_views) && daily.video_views.length
    ? `<p class="muted">Daily Page video views (${Number(page.period_days || 7)}d): ${daily.video_views.map((point) => `${esc(point.date)}: <strong>${number(point.value)}</strong>`).join(" · ")}</p>` : "";
  return `<section class="panel" style="margin-top:14px">
    <div class="panel-head"><h2>Facebook Insights · ${esc(page.page_name || page.page_id || "Page")}</h2><div class="toolbar"><span class="muted">Synced ${esc(dateTime(page.fetched_at))}</span><button class="button secondary" type="button" data-fb-sync>Sync from Facebook</button></div></div>
    <div class="panel-body">
      ${page.note ? `<p class="notice">${esc(page.note)}</p>` : ""}
      <div class="metric-grid">
        <div class="metric"><span>Page followers</span><strong>${number(page.followers)}</strong></div>
        <div class="metric"><span>Page fans</span><strong>${number(page.fans)}</strong></div>
        <div class="metric"><span>${number(page.period_days || 7)}-day views</span><strong>${number(periodViews)}</strong></div>
        <div class="metric"><span>${number(page.period_days || 7)}-day video views</span><strong>${number(periodVideoViews)}</strong></div>
        <div class="metric"><span>Period engagements</span><strong>${number(page.period_engagements)}</strong></div>
        <div class="metric"><span>Engagement / view</span><strong>${engagementRate}%</strong></div>
        <div class="metric"><span>New follows</span><strong>${number(page.period_new_follows)}</strong></div>
        <div class="metric"><span>Videos tracked</span><strong>${number(page.video_count)}</strong></div>
        <div class="metric"><span>Lifetime video views</span><strong>${number(page.total_video_views)}</strong></div>
      </div>
      ${watchDays}
      <div class="overview-grid" style="margin-top:14px">
        <section class="panel"><div class="panel-head"><h2>Next reel suggestion</h2><span class="muted">${esc(rec.evidence || "")}</span></div><div class="panel-body">${rec.available ? `<p><strong>${esc(rec.title)}</strong></p><p class="muted">Suggested hook direction: ${esc(rec.suggested_hook || "—")}</p><ul>${(rec.reasons || []).map((reason) => `<li>${esc(reason)}</li>`).join("")}</ul><p class="notice">${esc(rec.message)}</p><a class="button" href="#/create?task=faceless">Create next reel</a>` : `<p>${esc(rec.message || "Not enough evidence yet.")}</p>`}</div></section>
        <section class="panel"><div class="panel-head"><h2>Top Facebook videos</h2><span class="muted">Ranked by observed views</span></div><div class="panel-body table-wrap">${rows ? `<table><thead><tr><th>#</th><th>Video</th><th>Views</th><th>Likes</th><th>Comments</th><th>Plays</th><th>Avg watch</th></tr></thead><tbody>${rows}</tbody></table>` : stateMessage("empty", "No videos returned", "Sync again after the Page has published videos.")}</div></section>
      </div>
    </div>
  </section>`;
}

export async function renderAnalytics(ctx) {
  const root = ctx.root;
  root.innerHTML = `<section class="page">${pageHead("Analytics", DESCRIPTION)}${stateMessage("loading", "Loading analytics", "Aggregating latest snapshots…")}</section>`;
  try {
    const data = await ctx.api.get("/api/analytics");
    const totals = data.totals || {};
    const snapshots = data.snapshots || [];
    const learning = data.reel_learning || {};
    const byPlatform = {};
    snapshots.forEach((row) => {
      const entry = byPlatform[row.platform] ||= { views: 0, engagement: 0 };
      entry.views += Number(row.views || 0);
      entry.engagement += Number(row.likes || 0) + Number(row.comments || 0) + Number(row.shares || 0);
    });
    const maxViews = Math.max(1, ...Object.values(byPlatform).map((item) => item.views));
    root.innerHTML = `<section class="page">${pageHead("Analytics", DESCRIPTION)}
      <div class="metric-grid"><div class="metric"><span>Views</span><strong>${number(totals.views)}</strong></div><div class="metric"><span>Likes</span><strong>${number(totals.likes)}</strong></div><div class="metric"><span>Comments</span><strong>${number(totals.comments)}</strong></div><div class="metric"><span>Shares</span><strong>${number(totals.shares)}</strong></div></div>
      ${facebookPanel(data.facebook_insights)}
      <div class="overview-grid">
        <section class="panel"><div class="panel-head"><h2>Observed views by platform</h2><span class="muted">Latest snapshot per post</span></div><div class="panel-body analytics-bars">${Object.keys(byPlatform).length ? Object.entries(byPlatform).map(([platform, values]) => `<div class="analytics-bar"><strong>${esc(platform)}</strong><div class="bar-track" aria-label="${number(values.views)} views"><span style="width:${Math.round(values.views / maxViews * 100)}%"></span></div><span>${number(values.views)}</span></div>`).join("") : stateMessage("empty", "No platform evidence yet", "Publish a post and refresh its metrics to populate this view.")}</div></section>
        <section class="panel"><div class="panel-head"><h2>Quality-score learning</h2></div><div class="panel-body">${learning.enabled ? `<p><strong>${learning.mature_results} mature results</strong> meet the ${learning.minimum_results}-result evidence threshold.</p><dl><dt class="muted">Observed quality/performance correlation</dt><dd>${learning.spearman ?? "Not available"}</dd><dt class="muted">Best observed hook formula</dt><dd>${esc(learning.best_hook_formula || "Not enough evidence")}</dd><dt class="muted">Exploration choice</dt><dd>${esc(learning.selected_archetype || "Not enough evidence")}</dd></dl><p class="notice">These are platform-normalized observations, not a view or virality guarantee.</p>` : `<p><strong>Learning is waiting for evidence.</strong></p><p class="muted">${learning.mature_results || 0} of ${learning.minimum_results || 8} mature results are available. Hope will not infer a winner before the threshold is met.</p>`}</div></section>
      </div>
      <section class="panel" style="margin-top:14px"><div class="panel-head"><h2>Refresh a published post</h2></div><div class="panel-body"><form id="refresh-analytics" class="toolbar"><label>Post ID<input name="post_id" required></label><button class="button secondary" type="submit">Refresh metrics</button></form><div id="analytics-output"></div></div></section>
      ${rawDetails(data, "Analytics response")}
    </section>`;
    root.querySelectorAll("[data-fb-sync]").forEach((button) => {
      button.addEventListener("click", async () => {
        setBusy(button, true, "Syncing…");
        try {
          await ctx.api.post("/api/analytics/facebook/sync", {}, { timeout: 60000 });
          ctx.toast("Facebook insights synced.");
          await renderAnalytics(ctx);
        } catch (error) {
          ctx.toast(`Facebook sync failed: ${error.message}`, true);
          setBusy(button, false);
        }
      });
    });
    root.querySelector("#refresh-analytics").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const button = event.submitter;
      setBusy(button, true, "Refreshing…");
      try {
        const result = await ctx.api.post("/api/analytics/refresh", formData(form));
        root.querySelector("#analytics-output").innerHTML = `<div class="notice" style="margin-top:14px"><strong>Metrics refreshed</strong><p>${number(result.views)} views · ${number(result.likes)} likes · ${number(result.comments)} comments · ${number(result.shares)} shares</p></div>`;
        ctx.toast("Analytics refreshed.");
      } catch (error) {
        root.querySelector("#analytics-output").innerHTML = `<div class="error-state"><strong>Metrics were not refreshed</strong><p>${esc(error.message)}</p><span>Confirm the post is published and the platform is configured.</span></div>`;
      } finally {
        setBusy(button, false);
      }
    });
  } catch (error) {
    root.innerHTML = `<section class="page">${pageHead("Analytics", DESCRIPTION)}${stateMessage("error", "Analytics are unavailable", error.message, '<button class="button secondary" data-retry>Try again</button>')}</section>`;
    root.querySelector("[data-retry]")?.addEventListener("click", () => renderAnalytics(ctx));
  }
}
