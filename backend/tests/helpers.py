"""Shared helpers for API tests."""

import time


def generate_video(client, **payload) -> str:
    """Create a video and wait for the queued background job.

    ``POST /api/videos/generate`` is intentionally asynchronous: paid models
    can outlive nginx's 60s timeout. Poll ``/api/videos/jobs/{id}`` until the
    in-process worker finishes and return the master-video id.
    """
    body = client.post("/api/videos/generate", json=payload).json()
    assert body.get("success") is True, body
    job = body["data"]
    deadline = time.time() + 120
    while time.time() < deadline:
        polled = client.get(f"/api/videos/jobs/{job['id']}").json()
        data = polled.get("data") or {}
        if data.get("status") in ("done", "stub"):
            result = data.get("result") or {}
            assert result.get("master_video_id"), data
            return result["master_video_id"]
        if data.get("status") == "failed":
            raise AssertionError(data.get("error") or "video generation failed")
        time.sleep(0.5)
    raise AssertionError(f"video job {job['id']} did not finish in time")
