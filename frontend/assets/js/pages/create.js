import { pageHead, rawDetails, setBusy, stateMessage } from "../components/ui.js";
import { esc, formData, progress, safeUrl, statusBadge } from "../format.js";
import { href, updateRoute } from "../router.js";

const TASKS = [["faceless", "Faceless reel"], ["clips", "Clips from video"], ["telegram", "Telegram fetch"], ["video", "AI video"]];
const field = (id, label, control) => `<label class="field" for="${id}"><span>${label}</span>${control}</label>`;

function layout(task, body) {
  return `<section class="page">${pageHead("Create", "Start with the output you need. Hope keeps generation progress visible after you leave this view.")}
    <div class="create-layout"><nav class="task-tabs" aria-label="Creation tasks">${TASKS.map(([id, label]) => `<a href="${href("create", { task: id })}" ${id === task ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav><div>${body}</div></div></section>`;
}
function outputPanel(title = "Result") { return `<section class="panel" style="margin-top:14px"><div class="panel-head"><h2>${title}</h2></div><div id="create-output" class="panel-body"><div class="empty-state">Results and progress will appear here.</div></div></section>`; }

async function faceless(ctx) {
  ctx.root.innerHTML = layout("faceless", `<form id="faceless-form" class="panel"><div class="panel-head"><h2>Generate a faceless reel</h2></div><div class="panel-body form-grid">
    ${field("fr-niche", "Niche", '<input id="fr-niche" name="niche" value="mind-blowing science facts" required>')}
    ${field("fr-topic", "Topic (optional)", '<input id="fr-topic" name="topic" placeholder="Choose automatically from trends">')}
    ${field("fr-language", "Language", '<select id="fr-language" name="language"><option value="en">English</option><option value="hi">Hindi</option><option value="hinglish">Hinglish</option></select>')}
    ${field("fr-platform", "Publishing platform", '<select id="fr-platform" name="platform"><option>facebook</option><option>youtube</option><option>instagram</option></select>')}
    ${field("fr-scenes", "Scenes", '<input id="fr-scenes" name="scenes" type="number" min="3" max="10" value="6" required>')}
    ${field("fr-seconds", "Target seconds", '<input id="fr-seconds" name="seconds" type="number" min="15" max="90" value="35" required>')}
    ${field("fr-series", "Series key (optional)", '<input id="fr-series" name="series">')}
    ${field("fr-full", "Full video URL (optional)", '<input id="fr-full" name="full_url" type="url" placeholder="https://…">')}
    ${field("fr-seeds", "Extra trend seeds (optional)", '<input id="fr-seeds" name="seeds" placeholder="Seed one, seed two">')}
    <fieldset class="wide"><legend>Automation</legend><div class="check-row"><label><input name="auto_trend" type="checkbox" checked> Use trend seeds</label><label><input name="auto_publish" type="checkbox"> Publish automatically after render</label></div><p class="muted">Automatic publishing sends externally after generation. Leave it off to review first.</p></fieldset>
    <div class="wide actions"><button class="button" type="submit">Generate reel</button><a class="button secondary" href="#/jobs?status=active">View active jobs</a></div>
  </div></form>${outputPanel("Live generation progress")}`);
  ctx.root.querySelector("#faceless-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = event.submitter; setBusy(button, true, "Starting…"); const data = formData(event.currentTarget);
    const body = { ...data, scenes: Number(data.scenes), seconds: Number(data.seconds), seeds: String(data.seeds || "").split(",").map((item) => item.trim()).filter(Boolean), auto_trend: Boolean(data.auto_trend), auto_publish: Boolean(data.auto_publish) };
    try {
      const result = await ctx.api.post("/api/faceless/reels", body); ctx.toast("Reel generation started.");
      const output = ctx.root.querySelector("#create-output");
      const paint = (job) => { output.innerHTML = `<div class="detail-top"><div><h3>${esc(job.movie_title || body.topic || body.niche)}</h3><span class="mono subtle">${esc(job.job_id)}</span></div>${statusBadge(job.state)}</div><p><strong>${job.progress || 0}%</strong> · ${esc(job.stage || "queued")}</p>${progress(job.progress)}${job.error ? `<div class="error-box" style="margin-top:12px">${esc(job.error)}</div>` : ""}<div class="actions" style="margin-top:14px"><a class="button secondary" href="${href("jobs", { status: "all", kind: "workflow", id: job.job_id })}">Inspect job</a></div>${rawDetails(job)}`; };
      const facelessSignature = (job) => [job?.state, job?.progress, job?.stage, job?.error, job?.movie_title].join("|");
      const initial = { ...result, progress: 0, stage: "queued", movie_title: body.topic || body.niche };
      let lastSignature = facelessSignature(initial);
      paint(initial);
      ctx.watch(`faceless:${result.job_id}`, () => ctx.api.get(`/api/faceless/reels/${result.job_id}`), (job, error) => {
        if (error) return ctx.announce(`Progress update failed. ${error.message}`);
        if (!output.isConnected) return;
        const signature = facelessSignature(job);
        if (signature === lastSignature) return;
        lastSignature = signature; paint(job);
        ctx.announce(`${job.progress || 0}% ${job.stage || job.state || "queued"}`);
      }, { interval: 3000, terminal: (job) => ["AWAITING_CLIP_APPROVAL", "COMPLETED", "FAILED", "CANCELLED"].includes(job?.state) });
    } catch (error) { ctx.toast(error.message, true); ctx.root.querySelector("#create-output").innerHTML = `<div class="error-state"><strong>Reel did not start</strong><p>${esc(error.message)}</p><span>Your form values are preserved. Fix the issue and try again.</span></div>`; }
    finally { setBusy(button, false); }
  });
}

async function clips(ctx) {
  ctx.root.innerHTML = layout("clips", `<form id="clips-form" class="panel"><div class="panel-head"><h2>Cut clips from a video</h2></div><div class="panel-body form-grid">
    ${field("clip-master", "Master video or Telegram source ID", '<input id="clip-master" name="master_video_id" required>')}
    ${field("clip-count", "Clip count", '<input id="clip-count" name="count" type="number" min="1" max="10" value="3" required>')}
    ${field("clip-duration", "Length in seconds", '<input id="clip-duration" name="duration" type="number" min="3" max="600" value="15" required>')}
    ${field("clip-ratio", "Aspect ratio", '<select id="clip-ratio" name="ratio"><option>9:16</option><option>16:9</option><option>1:1</option></select>')}
    ${field("clip-strategy", "Selection strategy", '<select id="clip-strategy" name="strategy"><option>auto</option><option>viral_hook</option><option>scene</option><option>ai</option></select>')}
    ${field("clip-language", "Subtitle language", '<select id="clip-language" name="subtitle_lang"><option value="hinglish">Hinglish</option><option value="hi">Hindi</option><option value="en">English</option><option value="none">No subtitles</option></select>')}
    ${field("clip-thumb", "Thumbnail hook (optional)", '<input id="clip-thumb" name="thumbnail_text" placeholder="Wait for the ending">')}
    ${field("clip-outro", "Outro text (optional)", '<input id="clip-outro" name="outro_text">')}
    <div class="wide actions"><button class="button" type="submit">Generate clips</button><a class="button secondary" href="#/library?mode=telegram">Fetch from Telegram</a></div>
  </div></form>${outputPanel("Generated clips")}`);
  ctx.root.querySelector("#clip-ratio").addEventListener("change", (event) => { if (event.target.value === "16:9") ctx.root.querySelector("#clip-duration").value = 600; });
  ctx.root.querySelector("#clips-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = event.submitter; setBusy(button, true, "Generating…"); const data = formData(event.currentTarget); const duration = Number(data.duration);
    try {
      const job = await ctx.api.post("/api/clips/generate", { ...data, count: Number(data.count), min_len: duration, max_len: duration, subtitles: data.subtitle_lang !== "none", subtitle_lang: data.subtitle_lang === "none" ? "hinglish" : data.subtitle_lang }, { timeout: 600000 });
      const result = await ctx.api.get(`/api/clips?master_video_id=${encodeURIComponent(data.master_video_id)}`); const output = ctx.root.querySelector("#create-output");
      output.innerHTML = (result.items || []).length ? `<div class="results-grid">${result.items.map((clip) => { const thumb = safeUrl(clip.thumb, ctx.base()); return `<article class="media-card">${thumb ? `<div class="thumb"><img src="${esc(thumb)}" alt="" width="640" height="360" loading="lazy"></div>` : ""}<div class="content"><h3>${esc(clip.title || "Untitled clip")}</h3><p class="muted">${clip.start}s–${clip.end}s · quality ${clip.score || 0}</p><div class="actions"><a class="button secondary compact" href="${href("library", { clip: clip.id })}">Package clip</a></div></div></article>`; }).join("")}</div>${rawDetails(job)}` : stateMessage("empty", "No clips were returned", "Inspect the generation response below.") + rawDetails(job);
      ctx.toast("Clip generation finished.");
    } catch (error) { ctx.root.querySelector("#create-output").innerHTML = `<div class="error-state"><strong>Clips were not generated</strong><p>${esc(error.message)}</p><span>Check the source ID and try again.</span></div>`; }
    finally { setBusy(button, false); }
  });
}

async function telegram(ctx) {
  ctx.root.innerHTML = layout("telegram", `<div class="panel"><div class="panel-head"><h2>Fetch from Telegram</h2></div><div class="panel-body">
    <form id="telegram-search" class="form-grid">${field("tg-query", "Movie or search query", '<input id="tg-query" name="query" required>')}${field("tg-bot", "Friend bot (optional)", '<input id="tg-bot" name="bot" placeholder="@FriendsMovieBot">')}<div class="wide actions"><button class="button" type="submit">Search bot</button></div></form>
    <hr style="border:0;border-top:1px solid var(--line-soft);margin:24px 0">
    <form id="telegram-file" class="form-grid">${field("tg-file", "Channel file ID", '<input id="tg-file" name="file_id" required>')}${field("tg-title", "Title (optional)", '<input id="tg-title" name="title">')}<div class="wide actions"><button class="button secondary" type="submit">Fetch file ID</button></div></form>
  </div></div>${outputPanel("Telegram result")}`);
  const output = ctx.root.querySelector("#create-output");
  const watchJob = (job) => {
    let lastSignature = "";
    ctx.watch(`telegram:${job.id}`, () => ctx.api.get(`/api/jobs/${job.id}`), (value, error) => {
      if (error) return ctx.announce(`Telegram progress unavailable. ${error.message}`);
      if (!output.isConnected) return;
      const signature = [value?.status, value?.progress, value?.checkpoint, value?.error, value?.result?.source_id].join("|");
      if (signature === lastSignature) return;
      lastSignature = signature;
      output.innerHTML = `<div class="detail-top"><h3>${esc(value.checkpoint || value.type)}</h3>${statusBadge(value.status)}</div><p><strong>${value.progress || 0}%</strong></p>${progress(value.progress)}${value.error ? `<div class="error-box">${esc(value.error)}</div>` : ""}${value.result?.source_id ? `<p class="notice">Source ID: <span class="mono">${esc(value.result.source_id)}</span> <a href="${href("create", { task: "clips", source: value.result.source_id })}">Create clips</a></p>` : ""}${rawDetails(value)}`;
    }, { interval: 1000, terminal: (value) => ["done", "failed", "cancelled"].includes(value?.status) });
  };
  ctx.root.querySelector("#telegram-search").addEventListener("submit", async (event) => { event.preventDefault(); const button = event.submitter; setBusy(button, true, "Searching…"); try { const job = await ctx.api.post("/api/telegram/friend/search", formData(event.currentTarget)); const options = job.result?.options || []; output.innerHTML = `<h3>Select a result</h3><div class="actions">${options.slice(0, 20).map((option) => `<button class="button secondary" type="button" data-option="${esc(option.key)}">${esc(option.label)}</button>`).join("") || '<p class="muted">No options found.</p>'}</div>${rawDetails(job)}`; output.querySelectorAll("[data-option]").forEach((control) => control.addEventListener("click", async () => { try { const selected = await ctx.api.post("/api/telegram/friend/select", { job_id: job.id, option_key: control.dataset.option }, { timeout: 600000 }); watchJob(selected); } catch (error) { ctx.toast(error.message, true); } })); } catch (error) { output.innerHTML = `<div class="error-state"><strong>Search failed</strong><p>${esc(error.message)}</p></div>`; } finally { setBusy(button, false); } });
  ctx.root.querySelector("#telegram-file").addEventListener("submit", async (event) => { event.preventDefault(); const button = event.submitter; setBusy(button, true, "Fetching…"); try { const job = await ctx.api.post("/api/telegram/channel/fetch", formData(event.currentTarget), { timeout: 600000 }); watchJob(job); } catch (error) { output.innerHTML = `<div class="error-state"><strong>Fetch failed</strong><p>${esc(error.message)}</p></div>`; } finally { setBusy(button, false); } });
}

async function video(ctx) {
  ctx.root.innerHTML = layout("video", `<div class="panel"><div class="panel-head"><h2>Build an AI video prompt</h2></div><div class="panel-body">
    <form id="trend-form" class="form-grid">${field("trend-query", "Trend search", '<input id="trend-query" name="q" required>')}${field("trend-region", "Region", '<input id="trend-region" name="region" value="IN" maxlength="8">')}<div class="wide actions"><button class="button secondary" type="submit">Search trends</button><button class="button secondary" type="button" id="load-trends">Load trending</button></div></form><div id="trend-results" class="results-grid" style="margin-top:14px"></div>
    <form id="prompt-form" class="form-grid" style="margin-top:24px">${field("prompt-raw", "Prompt", '<textarea id="prompt-raw" name="raw" required></textarea>')}${field("prompt-context", "Trend context", '<textarea id="prompt-context" name="trend_context"></textarea>')}${field("prompt-style", "Style", '<input id="prompt-style" name="style" value="Cinematic">')}${field("prompt-ratio", "Aspect ratio", '<select id="prompt-ratio" name="ratio"><option>9:16</option><option>16:9</option><option>1:1</option></select>')}<div class="wide actions"><button class="button" type="submit">Enhance prompt</button></div></form>
    <form id="video-form" class="form-grid" style="margin-top:24px">${field("video-prompt", "Prompt ID", '<input id="video-prompt" name="prompt_id" required>')}${field("video-provider", "Provider", '<select id="video-provider" name="provider"><option>auto</option><option>slideshow</option><option>pexels</option></select>')}${field("video-duration", "Duration", '<input id="video-duration" name="duration" type="number" min="5" max="30" value="10">')}<div class="actions" style="align-self:end"><button class="button" type="submit">Generate video</button></div></form>
  </div></div>${outputPanel("Prompt and video output")}`);
  const results = ctx.root.querySelector("#trend-results"); const output = ctx.root.querySelector("#create-output"); let trends = [];
  const paintTrends = (items) => { trends = items; results.innerHTML = items.map((item, index) => `<article class="media-card"><div class="content"><h3>${esc(item.title)}</h3><p class="muted">${esc(item.source || "catalog")} · score ${item.score ?? "—"}</p><button class="button secondary compact" type="button" data-trend="${index}">Use trend</button></div></article>`).join("") || stateMessage("empty", "No trends found", "Try another search."); results.querySelectorAll("[data-trend]").forEach((button) => button.addEventListener("click", async () => { const item = trends[Number(button.dataset.trend)]; try { const data = await ctx.api.post("/api/prompts/from-trend", { trend: { id: item.id || "", title: item.title || "", overview: item.overview || "", source: item.source || "" }, style: ctx.root.querySelector("#prompt-style").value, ratio: ctx.root.querySelector("#prompt-ratio").value }); ctx.root.querySelector("#prompt-raw").value = data.suggestion || data.prompt?.enhanced || item.title; ctx.root.querySelector("#prompt-context").value = JSON.stringify(item); ctx.root.querySelector("#video-prompt").value = data.prompt?.id || ""; output.innerHTML = rawDetails(data, "Prompt details"); } catch (error) { ctx.toast(error.message, true); } })); };
  const getTrends = async (path) => { results.innerHTML = stateMessage("loading", "Loading trends", "Searching catalog…"); try { const data = await ctx.api.get(path); paintTrends(data.items || []); } catch (error) { results.innerHTML = stateMessage("error", "Trends unavailable", error.message); } };
  ctx.root.querySelector("#trend-form").addEventListener("submit", (event) => { event.preventDefault(); const data = formData(event.currentTarget); getTrends(`/api/search?q=${encodeURIComponent(data.q)}&region=${encodeURIComponent(data.region)}`); });
  ctx.root.querySelector("#load-trends").addEventListener("click", () => getTrends(`/api/trending?region=${encodeURIComponent(ctx.root.querySelector("#trend-region").value)}&limit=8`));
  ctx.root.querySelector("#prompt-form").addEventListener("submit", async (event) => { event.preventDefault(); const button = event.submitter; setBusy(button, true, "Enhancing…"); try { const data = await ctx.api.post("/api/prompts/enhance", formData(event.currentTarget)); ctx.root.querySelector("#video-prompt").value = data.prompt?.id || ""; ctx.root.querySelector("#prompt-raw").value = data.enhanced || event.currentTarget.raw.value; output.innerHTML = rawDetails(data, "Enhanced prompt"); } catch (error) { ctx.toast(error.message, true); } finally { setBusy(button, false); } });
  ctx.root.querySelector("#video-form").addEventListener("submit", async (event) => { event.preventDefault(); const button = event.submitter; setBusy(button, true, "Queuing…"); try { const data = formData(event.currentTarget); data.duration = Number(data.duration); data.ratio = ctx.root.querySelector("#prompt-ratio").value; const job = await ctx.api.post("/api/videos/generate", data); let lastSignature = ""; ctx.watch(`video:${job.id}`, () => ctx.api.get(`/api/videos/jobs/${job.id}`), (value, error) => { if (error) return ctx.announce(error.message); if (!output.isConnected) return; const signature = [value?.status, value?.progress, value?.checkpoint, value?.error, value?.result?.master_video_id].join("|"); if (signature === lastSignature) return; lastSignature = signature; output.innerHTML = `<div class="detail-top"><h3>Video generation</h3>${statusBadge(value.status)}</div>${progress(value.progress)}<p>${esc(value.checkpoint || value.status)}</p>${value.result?.master_video_id ? `<p class="notice">Master video ID: <span class="mono">${esc(value.result.master_video_id)}</span></p>` : ""}${rawDetails(value)}`; }, { interval: 5000, terminal: (value) => ["done", "failed", "cancelled"].includes(value?.status) }); } catch (error) { ctx.toast(error.message, true); } finally { setBusy(button, false); } });
}

export async function renderCreate(ctx) {
  const task = ctx.route.params.get("task") || "faceless";
  if (task === "clips") { await clips(ctx); const source = ctx.route.params.get("source"); if (source) ctx.root.querySelector("#clip-master").value = source; }
  else if (task === "telegram") await telegram(ctx);
  else if (task === "video") await video(ctx);
  else await faceless(ctx);
}
