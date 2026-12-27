import assert from "node:assert/strict";
import test from "node:test";

import { activitySignature, normalizeActivity, normalizeTransitions, timelineFor } from "../assets/js/activity.js";
import { PollingManager } from "../assets/js/polling.js";
import { href, parseRoute } from "../assets/js/router.js";

test("router preserves page and detail state", () => {
  const target = href("jobs", { status: "failed", kind: "workflow", id: "abc" });
  assert.equal(target, "#/jobs?status=failed&kind=workflow&id=abc");
  const route = parseRoute(target);
  assert.equal(route.page, "jobs");
  assert.equal(route.params.get("id"), "abc");
});

test("router falls back to overview", () => {
  assert.equal(parseRoute("#/missing").page, "overview");
});

test("activity normalization clamps progress and terminal state", () => {
  const item = normalizeActivity({ id: "one", kind: "job", status: "done", progress: 120 });
  assert.equal(item.progress, 100);
  assert.equal(item.terminal, true);
});

test("faceless timeline marks prior stages complete", () => {
  const timeline = timelineFor({ subkind: "faceless", stage: "voice", status: "PROCESSING" });
  assert.equal(timeline.find((step) => step.id === "voice").state, "current");
  assert.equal(timeline.find((step) => step.id === "images").state, "complete");
  assert.equal(timeline.find((step) => step.id === "render").state, "pending");
});

test("polling deduplicates keys and stops on terminal data", async () => {
  const listeners = {};
  const documentRef = {
    hidden: false,
    addEventListener(name, listener) { listeners[name] = listener; },
    removeEventListener() {},
  };
  const manager = new PollingManager({ documentRef });
  let firstCalls = 0; let secondCalls = 0;
  manager.watch("job:1", async () => { firstCalls += 1; return { terminal: false }; }, () => {}, { interval: 5 });
  manager.watch("job:1", async () => { secondCalls += 1; return { terminal: true }; }, () => {}, { interval: 5 });
  await new Promise((resolve) => setTimeout(resolve, 25));
  assert.equal(firstCalls, 0);
  assert.equal(secondCalls, 1);
  assert.equal(manager.tasks.size, 0);
  manager.destroy();
});

test("polling pauses while hidden and resumes immediately", async () => {
  const listeners = {};
  const documentRef = {
    hidden: true,
    addEventListener(name, listener) { listeners[name] = listener; },
    removeEventListener() {},
  };
  const manager = new PollingManager({ documentRef });
  let calls = 0;
  manager.watch("job:2", async () => { calls += 1; return { terminal: true }; }, () => {});
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(calls, 0);
  documentRef.hidden = false;
  listeners.visibilitychange();
  await new Promise((resolve) => setTimeout(resolve, 15));
  assert.equal(calls, 1);
  manager.destroy();
});

test("activity signature changes only when visible state changes", () => {
  const base = { id: "one", kind: "job", status: "running", progress: 40, checkpoint: "downloading" };
  const first = activitySignature([base]);
  assert.equal(first, activitySignature([{ ...base }]));
  assert.notEqual(first, activitySignature([{ ...base, progress: 41 }]));
  assert.notEqual(first, activitySignature([{ ...base, checkpoint: "clipping" }]));
  assert.notEqual(first, activitySignature([{ ...base, status: "done" }]));
});

test("transition history drops empty rows and keeps fields", () => {
  const rows = normalizeTransitions([
    { from: "QUEUED", to: "PROCESSING", reason: "started", at: "2026-12-27T10:00:00" },
    { to: "", reason: "", at: "" },
    null,
  ]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].from, "QUEUED");
  assert.equal(rows[0].to, "PROCESSING");
  assert.equal(rows[0].reason, "started");
});
