import { pageHead, rawDetails, setBusy, stateMessage } from "../components/ui.js";
import { dateTime, esc, number, safeUrl } from "../format.js";

const PAGE_LIMIT = 100;
const CATEGORY_OPTIONS = [
  ["movies", "Movies & sources"],
  ["clips", "Clips & reels"],
  ["videos", "Generated videos"],
  ["thumbnails", "Thumbnails"],
  ["orphans", "Unused files"],
];

function formatBytes(value) {
  const bytes = Math.max(0, Number(value) || 0);
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ["KB", "MB", "GB", "TB", "PB"];
  let size = bytes / 1024;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) { size /= 1024; index += 1; }
  const digits = size >= 100 ? 0 : size >= 10 ? 1 : 2;
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(size)} ${units[index]}`;
}

function plural(count, word) { return `${number(count)} ${word}${Number(count) === 1 ? "" : "s"}`; }

function categoryLabel(key) {
  return CATEGORY_OPTIONS.find(([value]) => value === key)?.[1] || key || "All files";
}

function prettyList(value) {
  const entries = Object.entries(value || {});
  return entries.length ? entries.map(([key, count]) => `${key.replaceAll("_", " ")}: ${number(count)}`).join(", ") : "none";
}

function assetStatusNote(asset) {
  if (asset.blocked_reason) return `<small class="storage-blocked">In use: ${esc(asset.blocked_reason)}</small>`;
  if (asset.is_orphan) return '<small class="muted">Not referenced by any record</small>';
  return "";
}

function assetRefs(asset) {
  return (asset.refs || []).slice(0, 3).map((ref) => `<span class="status">${esc(ref.kind)}${ref.role === "thumbnail" ? " thumb" : ""}</span>`).join(" ");
}

export async function renderStorage(ctx) {
  const root = ctx.root;
  const state = {
    kind: ctx.route.params.get("kind") || "",
    q: ctx.route.params.get("q") || "",
    sort: ctx.route.params.get("sort") || "size",
    assets: [],
    selected: new Set(),
    summary: null,
    retention: null,
    totalAssets: 0,
    totalMatching: 0,
    offset: 0,
    force: false,
    loading: false,
  };
  let searchTimer = null;
  let requestToken = 0;

  root.innerHTML = `<section class="page">${pageHead("Storage", "Inspect what is using space, delete movies, clips, and videos, and clean up unused files.", '<button class="button secondary" type="button" id="storage-refresh">Refresh</button><a class="button secondary" href="#/library">Open Library</a>')}${stateMessage("loading", "Loading storage", "Measuring stored media and checking references.")}</section>`;

  function renderSummary() {
    const host = root.querySelector("#storage-summary");
    if (!host || !state.summary) return;
    const summary = state.summary;
    const disk = summary.disk || {};
    const diskHtml = disk.total
      ? `<div class="metric"><span>Disk free</span><strong>${esc(formatBytes(disk.free))}</strong><small class="muted">of ${esc(formatBytes(disk.total))} • ${esc(summary.backend || "local")}</small></div>`
      : `<div class="metric"><span>Backend</span><strong style="font-size:20px">${esc(summary.backend || "local")}</strong><small class="muted">Remote object storage</small></div>`;
    host.innerHTML = `
      <div class="metric"><span>Total storage</span><strong>${esc(formatBytes(summary.total_bytes))}</strong><small class="muted">${esc(plural(summary.total_files || 0, "file"))} stored</small></div>
      <div class="metric"><span>Managed media</span><strong>${esc(formatBytes(summary.managed_bytes))}</strong><small class="muted">${esc(plural(state.totalAssets, "tracked file"))}</small></div>
      <div class="metric ${summary.orphan_bytes > 0 ? "attention" : ""}"><span>Unused files</span><strong>${esc(formatBytes(summary.orphan_bytes))}</strong><small class="muted">Safe to clean up</small></div>
      ${diskHtml}`;
  }

  function renderCategories() {
    const host = root.querySelector("#storage-categories");
    if (!host || !state.summary) return;
    const categories = state.summary.categories || [];
    const largest = Math.max(1, ...categories.map((row) => Number(row.bytes) || 0));
    host.innerHTML = categories.map((row) => {
      const pct = Math.max(0, Math.min(100, ((Number(row.bytes) || 0) / largest) * 100));
      const active = state.kind === row.key;
      return `<button type="button" class="storage-cat" data-kind="${esc(row.key)}" aria-pressed="${active}">
        <span class="storage-cat-head"><strong>${esc(row.label)}</strong><span>${esc(formatBytes(row.bytes))}</span></span>
        <span class="bar-track" aria-hidden="true"><span style="width:${pct.toFixed(1)}%"></span></span>
        <small class="muted">${esc(plural(row.files, "file"))}</small>
      </button>`;
    }).join("");
  }

  function rowHtml(asset) {
    const selected = state.selected.has(asset.url);
    const blocked = !asset.deletable;
    const disabled = blocked && !state.force;
    const label = blocked && state.force ? "Force delete" : "Delete";
    const preview = asset.previewable
      ? `<a class="button secondary compact" href="${esc(safeUrl(asset.url, ctx.base()))}" target="_blank" rel="noopener">Open</a>`
      : "";
    return `<tr class="${blocked ? "storage-row-blocked" : ""}">
      <td><input type="checkbox" data-select="${esc(asset.url)}" ${selected ? "checked" : ""} aria-label="Select ${esc(asset.title || asset.name)}"></td>
      <td><strong>${esc(asset.title || asset.name)}</strong><br><small class="mono subtle wrap">${esc(asset.name)}</small> ${assetRefs(asset)} ${assetStatusNote(asset)}</td>
      <td>${esc(asset.category_label || asset.category)}</td>
      <td title="${esc(number(asset.size_bytes))} bytes">${esc(formatBytes(asset.size_bytes))}</td>
      <td>${esc(dateTime(asset.modified_at))}</td>
      <td><div class="actions">${preview}<button class="button danger compact" type="button" data-delete="${esc(asset.url)}" ${disabled ? "disabled" : ""} title="${esc(disabled ? asset.blocked_reason : "Delete this stored file")}">${esc(label)}</button></div></td>
    </tr>`;
  }

  function renderList() {
    const count = root.querySelector("#storage-count");
    const body = root.querySelector("#storage-rows");
    const bulkCount = root.querySelector("#storage-selected-count");
    const bulkButton = root.querySelector("#storage-bulk-delete");
    const selectAll = root.querySelector("#storage-select-all");
    const loadMore = root.querySelector("#storage-load-more");
    if (!body) return;
    const selectedOnPage = state.assets.filter((asset) => state.selected.has(asset.url)).length;
    if (count) count.textContent = `${number(state.assets.length)} of ${number(state.totalMatching)} shown • ${categoryLabel(state.kind)}`;
    if (bulkCount) bulkCount.textContent = `${plural(state.selected.size, "file")} selected`;
    if (bulkButton) bulkButton.disabled = state.selected.size === 0;
    if (selectAll) {
      selectAll.checked = state.assets.length > 0 && selectedOnPage === state.assets.length;
      selectAll.indeterminate = selectedOnPage > 0 && selectedOnPage < state.assets.length;
    }
    if (!state.assets.length) {
      body.innerHTML = `<tr><td colspan="6">${stateMessage("empty", "No stored files match", state.q ? "Try a different search or category." : "Media appears here after you generate or upload movies, clips, and videos.")}</td></tr>`;
    } else {
      body.innerHTML = state.assets.map(rowHtml).join("");
    }
    if (loadMore) loadMore.hidden = state.assets.length >= state.totalMatching;
  }

  function showResult(html, error = false) {
    const host = root.querySelector("#storage-action-result");
    if (host) host.innerHTML = `<div class="${error ? "error-box" : "notice"}" style="margin-top:12px">${html}</div>`;
  }

  async function loadInventory({ reset = false } = {}) {
    if (reset) { state.offset = 0; state.selected.clear(); }
    const token = ++requestToken;
    const params = new URLSearchParams();
    if (state.kind) params.set("kind", state.kind);
    if (state.q) params.set("q", state.q);
    params.set("sort", state.sort);
    params.set("limit", String(PAGE_LIMIT));
    params.set("offset", String(state.offset));
    try {
      const data = await ctx.api.get(`/api/storage?${params.toString()}`);
      if (token !== requestToken) return;
      state.summary = data.summary || {};
      state.retention = data.retention || {};
      state.totalAssets = Number(data.total_assets) || 0;
      state.totalMatching = Number(data.total_matching) || 0;
      state.assets = reset || state.offset === 0 ? (data.assets || []) : [...state.assets, ...(data.assets || [])];
      state.offset = Number(data.offset || 0) + (data.assets || []).length;
      renderSummary();
      renderCategories();
      renderList();
    } catch (error) {
      if (token !== requestToken) return;
      const body = root.querySelector("#storage-rows");
      if (body) body.innerHTML = `<tr><td colspan="6">${stateMessage("error", "Storage inventory is unavailable", error.message, '<button class="button secondary" type="button" data-storage-retry>Try again</button>')}</td></tr>`;
      ctx.toast(error.message, true);
    }
  }

  async function deleteOne(url) {
    const asset = state.assets.find((item) => item.url === url);
    if (!asset) return;
    const blocked = !asset.deletable;
    const warning = blocked ? "\n\nThis file is marked in use. Force deleting can break active work." : "";
    if (!window.confirm(`Delete "${asset.title || asset.name}" (${formatBytes(asset.size_bytes)})?\n\nThe stored file is removed and cannot be recovered.${warning}`)) return;
    try {
      const result = await ctx.api.post("/api/storage/delete", { url, force: blocked && state.force });
      showResult(`Deleted <strong>${esc(asset.title || asset.name)}</strong> • freed ${esc(formatBytes(result.bytes_freed || 0))}.`);
      ctx.toast(`Deleted ${formatBytes(result.bytes_freed || 0)}.`);
      ctx.announce("Stored file deleted.");
      await loadInventory({ reset: true });
    } catch (error) {
      showResult(`<strong>Delete failed</strong><br>${esc(error.message)}`, true);
      ctx.toast(error.message, true);
    }
  }

  async function deleteSelected() {
    const urls = [...state.selected];
    if (!urls.length) return;
    const warning = state.force ? "\n\nForce delete is enabled: files still in use can be removed and active work may break." : "";
    if (!window.confirm(`Delete ${plural(urls.length, "selected file")}?\n\nThe stored files are removed and cannot be recovered.${warning}`)) return;
    const button = root.querySelector("#storage-bulk-delete");
    setBusy(button, true, "Deleting…");
    try {
      const result = await ctx.api.post("/api/storage/bulk-delete", { urls, force: state.force });
      const errors = result.errors || [];
      const errorHtml = errors.length
        ? `<ul>${errors.map((item) => `<li><span class="mono wrap">${esc(item.url)}</span> — ${esc(item.error)}</li>`).join("")}</ul>`
        : "";
      showResult(`Deleted ${esc(plural(result.deleted || 0, "file"))} • freed ${esc(formatBytes(result.bytes_freed || 0))}.${errorHtml}`, errors.length > 0);
      ctx.toast(`Deleted ${plural(result.deleted || 0, "file")} (${formatBytes(result.bytes_freed || 0)}).`, errors.length > 0);
      ctx.announce("Selected files deleted.");
      await loadInventory({ reset: true });
    } catch (error) {
      showResult(`<strong>Bulk delete failed</strong><br>${esc(error.message)}`, true);
      ctx.toast(error.message, true);
    } finally { setBusy(button, false); }
  }

  function cleanupMessage(out) {
    if (out.dry_run === false && out.clips && out.sources) {
      return `Purged ${esc(plural(out.sources.purged || 0, "source movie"))}, ${esc(plural(out.clips.purged || 0, "published clip"))}, and ${esc(plural(out.orphans?.purged || 0, "unused file"))} • freed ${esc(formatBytes(out.bytes_freed || 0))}.`;
    }
    if (out.clips && out.sources) {
      return `Retention would purge ${esc(plural(out.sources.purged || 0, "source movie"))} and ${esc(plural(out.clips.purged || 0, "published clip"))}, freeing about ${esc(formatBytes(out.bytes_freed || 0))}.`;
    }
    const verb = out.dry_run ? "Would remove" : "Removed";
    const suffix = out.dry_run ? `, freeing about ${esc(formatBytes(out.bytes_freed || out.bytes || 0))}` : `, freeing ${esc(formatBytes(out.bytes_freed || out.bytes || 0))}`;
    const skipped = out.reasons ? `<br><small class="muted">Skipped: ${esc(prettyList(out.reasons))}</small>` : "";
    return `${verb} ${esc(plural(out.purged || 0, "unused file"))}${suffix}.${skipped}`;
  }

  async function runCleanup(action, button) {
    const preview = action.endsWith("preview");
    if (!preview) {
      const message = action === "orphan-run"
        ? "Delete unused files older than the threshold? Referenced movies, clips, and videos stay untouched."
        : "Run the retention sweep? It only removes fully clipped sources and published clips that pass every safety check.";
      if (!window.confirm(message)) return;
    }
    setBusy(button, true, preview ? "Checking…" : "Cleaning…");
    try {
      let result;
      if (action.startsWith("orphan")) {
        const hours = Math.max(1, Number(root.querySelector("#orphan-hours")?.value) || 48);
        result = await ctx.api.post("/api/storage/cleanup", { dry_run: preview, older_than_hours: hours });
      } else {
        result = await ctx.api.post("/api/storage/retention", { dry_run: preview });
      }
      const title = action.startsWith("orphan") ? (preview ? "Unused file preview" : "Unused files cleaned") : (preview ? "Retention preview" : "Retention sweep complete");
      const skipped = [
        ...(result.sources?.reasons ? [`Sources skipped — ${prettyList(result.sources.reasons)}`] : []),
        ...(result.clips?.reasons ? [`Clips skipped — ${prettyList(result.clips.reasons)}`] : []),
      ].join("<br>");
      root.querySelector("#storage-cleanup-result").innerHTML = `<div class="notice"><strong>${esc(title)}</strong><p>${cleanupMessage(result)}</p>${skipped ? `<small class="muted">${skipped}</small>` : ""}</div>${rawDetails(result, "Cleanup details")}`;
      ctx.toast(preview ? "Preview ready." : "Storage cleanup finished.");
      ctx.announce(title);
      if (!preview) await loadInventory({ reset: true });
    } catch (error) {
      root.querySelector("#storage-cleanup-result").innerHTML = `<div class="error-box"><strong>Cleanup failed</strong><br>${esc(error.message)}</div>`;
      ctx.toast(error.message, true);
    } finally { setBusy(button, false); }
  }

  try {
    // Build the shell first so filters keep focus while results refresh.
    const categories = CATEGORY_OPTIONS.map(([key, label]) => `<option value="${key}" ${state.kind === key ? "selected" : ""}>${esc(label)}</option>`).join("");
    root.innerHTML = `<section class="page">
      ${pageHead("Storage", "Inspect what is using space, delete movies, clips, and videos, and clean up unused files.", '<button class="button secondary" type="button" id="storage-refresh">Refresh</button><a class="button secondary" href="#/library">Open Library</a>')}
      <div id="storage-summary" class="metric-grid"></div>
      <section class="panel" style="margin-top:14px">
        <div class="panel-head"><h2>Storage by type</h2><span class="muted">Select a category to filter the table</span></div>
        <div class="panel-body"><div id="storage-categories" class="storage-cats"></div></div>
      </section>
      <div class="overview-grid" style="margin-top:14px">
        <section class="panel flush">
          <div class="panel-head"><h2>Stored files</h2><span id="storage-count" class="muted">Loading…</span></div>
          <div class="panel-body toolbar storage-toolbar">
            <label class="field" for="storage-search"><span>Search</span><input id="storage-search" type="search" placeholder="Title, filename, URL…" value="${esc(state.q)}"></label>
            <label class="field" for="storage-kind"><span>Type</span><select id="storage-kind"><option value="">All files</option>${categories}</select></label>
            <label class="field" for="storage-sort"><span>Sort</span><select id="storage-sort">
              <option value="size" ${state.sort === "size" ? "selected" : ""}>Largest first</option>
              <option value="date" ${state.sort === "date" ? "selected" : ""}>Newest first</option>
              <option value="oldest" ${state.sort === "oldest" ? "selected" : ""}>Oldest first</option>
              <option value="name" ${state.sort === "name" ? "selected" : ""}>Name</option>
            </select></label>
          </div>
          <div class="panel-body storage-bulk">
            <span id="storage-selected-count" class="muted">0 files selected</span>
            <label class="inline-check"><input type="checkbox" id="storage-force"> Allow deleting in-use files</label>
            <button type="button" class="button danger compact" id="storage-bulk-delete" disabled>Delete selected</button>
          </div>
          <div id="storage-action-result" class="panel-body" style="padding-top:0"></div>
          <div class="table-wrap">
            <table class="storage-table">
              <thead><tr><th><input type="checkbox" id="storage-select-all" aria-label="Select all loaded files"></th><th>File</th><th>Type</th><th>Size</th><th>Modified</th><th>Actions</th></tr></thead>
              <tbody id="storage-rows"><tr><td colspan="6">${stateMessage("loading", "Loading files", "Reading storage inventory…")}</td></tr></tbody>
            </table>
          </div>
          <div class="panel-body storage-more"><button type="button" class="button secondary" id="storage-load-more" hidden>Load more files</button></div>
        </section>
        <section class="panel">
          <div class="panel-head"><h2>Cleanup &amp; retention</h2></div>
          <div class="panel-body">
            <p class="muted" id="storage-retention-note">Checking retention policy…</p>
            <div class="storage-cleanup-actions">
              <label class="field" for="orphan-hours"><span>Unused file age threshold (hours)</span><input id="orphan-hours" type="number" min="1" max="8760" value="48"></label>
              <div class="actions">
                <button type="button" class="button secondary compact" data-cleanup="orphan-preview">Preview unused files</button>
                <button type="button" class="button danger compact" data-cleanup="orphan-run">Delete unused files</button>
              </div>
              <div class="actions">
                <button type="button" class="button secondary compact" data-cleanup="retention-preview">Preview retention sweep</button>
                <button type="button" class="button danger compact" data-cleanup="retention-run">Run retention sweep</button>
              </div>
            </div>
            <p class="muted" style="margin-top:12px">Retention only removes source movies after they are fully clipped and published clips after every platform is safely done. Active workflows, queued posts, and uploading clips are skipped automatically.</p>
            <div id="storage-cleanup-result"></div>
          </div>
        </section>
      </div>
    </section>`;

    const refreshButton = root.querySelector("#storage-refresh");
    refreshButton.addEventListener("click", () => loadInventory({ reset: true }));

    const searchInput = root.querySelector("#storage-search");
    searchInput.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { state.q = searchInput.value.trim(); loadInventory({ reset: true }); }, 300);
    });
    const kindSelect = root.querySelector("#storage-kind");
    kindSelect.addEventListener("change", () => { state.kind = kindSelect.value; loadInventory({ reset: true }); });
    const sortSelect = root.querySelector("#storage-sort");
    sortSelect.addEventListener("change", () => { state.sort = sortSelect.value; loadInventory({ reset: true }); });

    root.querySelector("#storage-categories").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-kind]");
      if (!button) return;
      const kind = button.dataset.kind || "";
      state.kind = state.kind === kind ? "" : kind;
      kindSelect.value = state.kind;
      loadInventory({ reset: true });
    });

    const forceBox = root.querySelector("#storage-force");
    forceBox.addEventListener("change", () => { state.force = forceBox.checked; renderList(); });
    root.querySelector("#storage-select-all").addEventListener("change", (event) => {
      const checked = event.target.checked;
      state.assets.forEach((asset) => { if (checked) state.selected.add(asset.url); else state.selected.delete(asset.url); });
      renderList();
    });
    root.querySelector("#storage-bulk-delete").addEventListener("click", deleteSelected);
    root.querySelector("#storage-load-more").addEventListener("click", () => loadInventory({ reset: false }));

    const rows = root.querySelector("#storage-rows");
    rows.addEventListener("change", (event) => {
      const box = event.target.closest("input[data-select]");
      if (!box) return;
      if (box.checked) state.selected.add(box.dataset.select); else state.selected.delete(box.dataset.select);
      renderList();
    });
    rows.addEventListener("click", (event) => {
      const retry = event.target.closest("[data-storage-retry]");
      if (retry) { loadInventory({ reset: true }); return; }
      const button = event.target.closest("button[data-delete]");
      if (button) deleteOne(button.dataset.delete);
    });

    root.querySelector(".storage-cleanup-actions").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-cleanup]");
      if (button) runCleanup(button.dataset.cleanup, button);
    });

    await loadInventory({ reset: true });
    const retention = state.retention || {};
    const note = root.querySelector("#storage-retention-note");
    if (note && state.retention) {
      note.textContent = `Automatic retention is ${retention.enabled ? "enabled" : "disabled"} • clip grace period ${retention.clip_grace_hours ?? "—"}h • unused file threshold ${retention.orphan_hours ?? "—"}h`;
      const hours = root.querySelector("#orphan-hours");
      if (hours && retention.orphan_hours) hours.value = String(retention.orphan_hours);
    }
  } catch (error) {
    root.innerHTML = `<section class="page">${pageHead("Storage", "Inspect and clean up stored media.")}${stateMessage("error", "Storage is unavailable", error.message, '<button class="button secondary" type="button" data-storage-root-retry>Try again</button>')}</section>`;
    root.querySelector("[data-storage-root-retry]")?.addEventListener("click", () => renderStorage(ctx));
  }
}
