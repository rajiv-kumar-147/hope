import { createApiClient } from "./api.js";
import { PollingManager } from "./polling.js";
import { parseRoute } from "./router.js";
import { createStore } from "./state.js";
import { navHtml, NAV } from "./components/ui.js";
import { esc } from "./format.js";
import { renderOverview } from "./pages/overview.js";
import { renderCreate } from "./pages/create.js";
import { renderJobs } from "./pages/jobs.js";
import { renderApprovals } from "./pages/approvals.js";
import { renderLibrary } from "./pages/library.js";
import { renderStorage } from "./pages/storage.js";
import { renderPublishing } from "./pages/publishing.js";
import { renderAnalytics } from "./pages/analytics.js";
import { renderSystem } from "./pages/system.js";

const root = document.querySelector("#workspace"); const apiInput = document.querySelector("#api-base");
try { apiInput.value = localStorage.getItem("hope_api") || location.origin; } catch { apiInput.value = location.origin; }
const base = () => String(apiInput.value || location.origin).replace(/\/+$/, "");
const store = createStore({ connection: "connecting", route: parseRoute() });
const setConnection = (connection) => store.set({ connection });
store.subscribe(({ connection }) => document.querySelectorAll(".connection").forEach((element) => { element.className = `connection ${connection}`; element.lastChild.textContent = connection === "online" ? "Connected" : connection === "offline" ? "Offline" : "Connecting"; }));
const api = createApiClient({ getBase: base, onConnection: setConnection }); const polling = new PollingManager();
const renderers = { overview: renderOverview, create: renderCreate, jobs: renderJobs, approvals: renderApprovals, library: renderLibrary, storage: renderStorage, publishing: renderPublishing, analytics: renderAnalytics, system: renderSystem };
let cleanup = []; let keyHandler = null;
const announce = (message) => { document.querySelector("#live-region").textContent = ""; requestAnimationFrame(() => { document.querySelector("#live-region").textContent = message; }); };
const toast = (message, error = false) => { const region = document.querySelector("#toast-region"); const item = document.createElement("div"); item.className = "toast"; item.setAttribute("role", error ? "alert" : "status"); item.textContent = message; region.replaceChildren(item); setTimeout(() => item.remove(), 5000); };
function setNavOpen(open, { restore = false } = {}) {
  const sidebar = document.querySelector(".sidebar"); const main = document.querySelector(".app-main"); const button = document.querySelector("#nav-toggle");
  document.body.classList.toggle("nav-open", open); button.setAttribute("aria-expanded", String(open));
  if (open) { main.inert = true; sidebar.querySelector(".nav-link")?.focus(); }
  else { main.inert = false; if (restore) button.focus(); }
}

async function render() {
  cleanup.forEach((fn) => fn()); cleanup = []; polling.stopAll(); keyHandler = null;
  const route = parseRoute(); store.set({ route }); document.querySelector("#primary-nav").innerHTML = navHtml(route.page);
  const label = NAV.find(([id]) => id === route.page)?.[1] || "Overview"; document.querySelector("#breadcrumbs").innerHTML = `<strong>${label}</strong>`; document.title = `${label} · Hope`;
  setNavOpen(false);
  const ctx = { root, route, api, base, announce, toast, watch: (...args) => { const stop = polling.watch(...args); cleanup.push(stop); return stop; }, get keyHandler() { return keyHandler; }, set keyHandler(value) { keyHandler = value; } };
  try { await renderers[route.page](ctx); } catch (error) { root.innerHTML = `<section class="page"><div class="error-state"><strong>This view could not be rendered</strong><p>${esc(error.message || error)}</p><button class="button secondary" type="button" data-reload>Reload Hope</button></div></section>`; root.querySelector("[data-reload]")?.addEventListener("click", () => location.reload()); }
  root.querySelectorAll("input:not([autocomplete])").forEach((input) => input.setAttribute("autocomplete", "off"));
  root.focus({ preventScroll: true });
}

apiInput.addEventListener("change", () => { try { localStorage.setItem("hope_api", apiInput.value); } catch {} render(); });
document.querySelector("#refresh-view").addEventListener("click", render);
document.querySelector("#nav-toggle").addEventListener("click", () => setNavOpen(!document.body.classList.contains("nav-open")));
document.addEventListener("click", (event) => { if (document.body.classList.contains("nav-open") && !event.target.closest(".sidebar") && !event.target.closest("#nav-toggle")) setNavOpen(false); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && document.body.classList.contains("nav-open")) { setNavOpen(false, { restore: true }); return; } if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) { const search = document.querySelector("#job-search"); if (search) { event.preventDefault(); search.focus(); } } keyHandler?.(event); });
window.addEventListener("hashchange", render); window.addEventListener("online", () => { setConnection("online"); render(); }); window.addEventListener("offline", () => setConnection("offline"));
if (!location.hash) history.replaceState(null, "", "#/overview"); render();
