"""Clip window strategies (Strategy pattern, myidea.md §4.3).

V1 is metadata-only (no faster-whisper/PySceneDetect deps on free tier):
- ViralHookStrategy: opening windows first (retention hook theory).
- SceneDetectStrategy: evenly spaced windows (stand-in for real scene
  detection; swap in PySceneDetect later behind the same interface).
- AiHighlightStrategy: LLM scores each 15s window when keys exist,
  else deterministic middle-peak fallback. Never raises.
"""

from app.domain.entities import ClipWindow


def _windows(duration: float, clip_len: float) -> list[ClipWindow]:
    duration = max(clip_len, float(duration or 0))
    out: list[ClipWindow] = []
    t = 0.0
    while t + clip_len <= duration + 1e-6:
        out.append(ClipWindow(start=round(t, 2), end=round(t + clip_len, 2)))
        t += clip_len
    if not out:
        out.append(ClipWindow(start=0.0, end=round(duration, 2)))
    return out


class ViralHookStrategy:
    name = "viral_hook"

    def pick(self, duration: float, clip_len: float, count: int) -> list[ClipWindow]:
        wins = _windows(duration, clip_len)
        for i, w in enumerate(wins):
            w.score = max(0.0, 95.0 - i * 8.0)  # hook decay
            w.label = "hook" if i == 0 else f"moment-{i + 1}"
        return wins[: max(1, count)]


class SceneDetectStrategy:
    name = "scene"

    def pick(self, duration: float, clip_len: float, count: int) -> list[ClipWindow]:
        wins = _windows(duration, clip_len)
        n = max(1, count)
        if len(wins) <= n:
            picked = wins
        else:
            step = len(wins) / n  # even spacing = scene-change proxy
            picked = [wins[int(i * step)] for i in range(n)]
        for i, w in enumerate(picked):
            w.score = 80.0 - i * 2.0
            w.label = f"scene-{i + 1}"
        return picked


class AiHighlightStrategy:
    name = "ai_highlight"

    def __init__(self, enhancer=None) -> None:
        self._enhancer = enhancer

    async def pick(self, duration: float, clip_len: float, count: int,
                   context: str = "") -> list[ClipWindow]:
        wins = _windows(duration, clip_len)
        n = max(1, min(count, len(wins)))
        scores: list[float] | None = None
        if self._enhancer is not None and context:
            try:
                got = await self._enhancer.enhance(
                    f"Score these {len(wins)} {clip_len:.0f}s windows for viral "
                    f"potential (hook, emotion, punch), reply with {len(wins)} "
                    f"numbers 0-100 comma-separated. Context: {context[:400]}",
                    "", "Cinematic")
                nums = [float(x) for x in
                        __import__("re").findall(r"\d+(?:\.\d+)?", got["enhanced"])]
                if len(nums) >= len(wins):
                    scores = nums[: len(wins)]
            except Exception:
                scores = None
        if scores is None:  # deterministic middle-peak fallback
            mid = (len(wins) - 1) / 2
            scores = [max(0.0, 88.0 - abs(i - mid) * 10.0) for i in range(len(wins))]
        for w, s in zip(wins, scores):
            w.score = round(max(0.0, min(100.0, s)), 1)
            w.label = "ai-pick"
        return sorted(wins, key=lambda w: w.score, reverse=True)[:n]
