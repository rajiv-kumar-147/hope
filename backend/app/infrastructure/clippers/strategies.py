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


class SequentialStrategy:
    name = "sequential"

    def pick(self, duration: float, clip_len: float, count: int,
             start_at: float = 0.0) -> list[ClipWindow]:
        duration = max(1.0, float(duration or 0))
        clip_len = max(3.0, float(clip_len or 0))
        t = max(0.0, float(start_at or 0))
        out: list[ClipWindow] = []
        while t < duration - 1e-6 and len(out) < max(1, count):
            end = min(duration, t + clip_len)
            if end - t < 3.0:
                break
            out.append(ClipWindow(start=round(t, 2), end=round(end, 2),
                                  score=70.0, label=f"sequence-{len(out) + 1}"))
            t = end
        return out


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


class EnergyStrategy:
    """Pick the loudest scene window (action/dialogue = retention hook).

    Movie parts have no transcript on the free tier, so audio energy is the
    cheapest reliable proxy for "something is happening". The first and last
    few percent are skipped so credits/outros never become the reel.
    """

    name = "energy"

    async def pick(self, duration: float, clip_len: float, count: int,
                   source_path: str = "") -> list[ClipWindow]:
        import asyncio

        from app.infrastructure.clippers import ffmpeg_clipper

        duration = max(float(clip_len or 0), float(duration or 0))
        clip_len = max(3.0, float(clip_len or 0))
        n = max(1, int(count or 1))
        if not source_path or duration <= clip_len + 1:
            wins = _windows(duration, clip_len)
            return wins[:n]

        lo = min(duration * 0.08, max(0.0, duration - clip_len))
        hi = max(lo, min(duration - clip_len, duration * 0.96 - clip_len))
        steps = max(12, n * 5)
        if hi <= lo:
            starts = [round(lo, 2)]
        else:
            starts = sorted({
                round(lo + (hi - lo) * i / max(1, steps - 1), 2)
                for i in range(steps)})

        scored: list[tuple[float, float]] = []
        for start in starts:
            try:
                db = await asyncio.to_thread(
                    ffmpeg_clipper.window_mean_volume,
                    source_path, start, clip_len)
            except Exception:
                db = -99.0
            scored.append((float(db), start))
        scored.sort(key=lambda item: item[0], reverse=True)

        picked: list[ClipWindow] = []
        for db, start in scored:
            if any(abs(start - w.start) < clip_len * 0.8 for w in picked):
                continue
            picked.append(ClipWindow(
                start=round(start, 2),
                end=round(min(duration, start + clip_len), 2),
                score=round(max(0.0, min(100.0, 100.0 + db)), 1),
                label="energy-hook" if not picked else f"energy-{len(picked) + 1}"))
            if len(picked) >= n:
                break
        if picked:
            return picked
        wins = _windows(duration, clip_len)
        return wins[:n]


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
