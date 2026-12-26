"""ClipperFactory — picks strategy, exposes one generate() surface."""

from app.infrastructure.clippers import ffmpeg_clipper
from app.infrastructure.clippers.strategies import (
    AiHighlightStrategy,
    EnergyStrategy,
    SceneDetectStrategy,
    SequentialStrategy,
    ViralHookStrategy,
)


class ClipperFactory:
    def __init__(self, enhancer=None) -> None:
        self._enhancer = enhancer

    async def pick_windows(self, *, duration: float, clip_len: float,
                           count: int, strategy: str = "auto",
                           context: str = "", start_at: float = 0.0,
                           source_path: str = ""):
        strategy = (strategy or "auto").lower()
        if strategy in ("sequential", "sequence"):
            return SequentialStrategy().pick(
                duration, clip_len, count, start_at=start_at), "sequential"
        if strategy in ("energy", "viral_energy", "loud"):
            wins = await EnergyStrategy().pick(
                duration, clip_len, count, source_path=source_path)
            return wins, "energy"
        if strategy in ("auto", "ai", "ai_highlight"):
            wins = await AiHighlightStrategy(self._enhancer).pick(
                duration, clip_len, count, context)
            return wins, "ai_highlight"
        if strategy in ("scene", "scene_detect"):
            return SceneDetectStrategy().pick(duration, clip_len, count), "scene"
        return ViralHookStrategy().pick(duration, clip_len, count), "viral_hook"


def build_clipper_factory() -> ClipperFactory:
    try:
        from app.infrastructure.llm.factory import build_enhancer

        return ClipperFactory(build_enhancer())
    except Exception:
        return ClipperFactory(None)
