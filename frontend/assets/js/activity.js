const TERMINAL = new Set(["done", "completed", "failed", "cancelled", "dead", "published"]);
export function normalizeActivity(raw = {}) {
  const status = String(raw.status || "unknown");
  return {
    id: String(raw.id || ""), kind: String(raw.kind || "job"), subkind: String(raw.subkind || ""),
    status, stage: String(raw.stage || status), progress: Math.min(100, Math.max(0, Number(raw.progress) || 0)),
    title: String(raw.title || raw.subkind || "Untitled operation"), checkpoint: String(raw.checkpoint || raw.stage || status),
    provider: raw.provider || "", platform: String(raw.platform || ""), error: String(raw.error || ""),
    createdAt: String(raw.created_at || ""), updatedAt: String(raw.updated_at || raw.created_at || ""),
    terminal: raw.terminal ?? TERMINAL.has(status.toLowerCase()), statusGroup: String(raw.status_group || ""), allowedActions: Array.isArray(raw.allowed_actions) ? raw.allowed_actions : [],
    raw,
  };
}
export function normalizeActivities(items = []) { return items.map(normalizeActivity).filter((item) => item.id); }

const FACELESS_STAGES = ["credentials", "trends", "script", "images", "voice", "music", "render", "awaiting_approval"];
const WORKFLOW_STAGES = ["queued", "downloading", "processing", "clips_generated", "awaiting_clip_approval", "publishing", "completed"];
export function timelineFor(operation = {}) {
  const current = String(operation.stage || operation.status || "").toLowerCase();
  const stages = operation.subkind === "faceless" ? FACELESS_STAGES : WORKFLOW_STAGES;
  const currentIndex = Math.max(0, stages.findIndex((stage) => current.includes(stage) || stage.includes(current)));
  return stages.map((stage, index) => ({
    id: stage, label: stage.replaceAll("_", " "),
    state: operation.error && index === currentIndex ? "failed" : index < currentIndex ? "complete" : index === currentIndex ? "current" : "pending",
  }));
}

export function activitySignature(items = []) {
  return (Array.isArray(items) ? items : [])
    .map((item) => [item.id, item.kind, item.status, item.progress, item.checkpoint].join(":"))
    .join("|");
}

export function normalizeTransitions(items = []) {
  return (Array.isArray(items) ? items : [])
    .map((item) => ({
      from: String(item?.from || ""), to: String(item?.to || ""),
      reason: String(item?.reason || ""), at: String(item?.at || ""),
    }))
    .filter((item) => item.to || item.reason || item.at);
}
