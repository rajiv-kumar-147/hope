"""VideoGeneratorFactory — best paid provider first, then free fallbacks.

Order comes from ``VIDEO_PROVIDERS`` (default:
``kling,piapi,replicate,pexels,slideshow``). Paid providers are tried only
when a key exists; a failed/exhausted provider returns ``None`` and the next
one runs. The slideshow always remains as the last resort so a reel/master
video is still produced when every paid account is out of credits.
"""

import tempfile
from pathlib import Path

from app.infrastructure.generators import free_slideshow, pexels_stock
from app.infrastructure.generators.paid_video import PAID_PROVIDERS


class VideoGeneratorFactory:
    def __init__(self, pexels_key: str = "", providers: str = "",
                 settings=None) -> None:
        self._pexels_key = pexels_key
        self._providers = providers
        self._settings = settings

    def _provider_names(self, requested: str) -> list[str]:
        if requested and requested not in ("auto", "default"):
            return [requested]
        raw = self._providers
        if not raw and self._settings is not None:
            raw = getattr(self._settings, "VIDEO_PROVIDERS", "")
        if not raw:
            raw = "kling,piapi,replicate,pexels,slideshow"
        return [p.strip().lower() for p in raw.split(",") if p.strip()]

    async def generate(self, *, title: str, query: str = "", poster_url: str = "",
                       duration: int = 10, ratio: str = "9:16",
                       provider: str = "auto") -> dict:
        requested = (provider or "auto").lower()
        prompt = (query or title or "cinematic scene").strip()[:1800]
        work = Path(tempfile.mkdtemp(prefix="hope_gen_"))
        names = self._provider_names(requested)
        tried: list[str] = []
        for name in names:
            if name in ("slideshow", "free"):
                break
            tried.append(name)
            try:
                if name == "pexels":
                    if not self._pexels_key:
                        continue
                    dest = str(work / "stock.mp4")
                    got_path = await pexels_stock.fetch_clip(
                        query or title, self._pexels_key, dest)
                    if got_path:
                        return {"path": got_path, "real": True,
                                "renderer": "pexels", "provider": "pexels",
                                "tried": tried}
                    continue
                fn = PAID_PROVIDERS.get(name)
                if fn is None:
                    continue
                dest = str(work / f"{name}.mp4")
                got = await fn(prompt, dest, duration=duration, ratio=ratio)
                if got:
                    got["tried"] = tried
                    return got
            except Exception:
                continue
        out = str(work / "master.mp4")
        slide = await free_slideshow.render(title, poster_url, duration, ratio, out)
        return {"path": slide["path"], "real": slide["real"],
                "renderer": slide["renderer"], "provider": "slideshow",
                "tried": tried}


def build_video_factory() -> VideoGeneratorFactory:
    from app.core.config import get_settings

    s = get_settings()
    return VideoGeneratorFactory(
        s.PEXELS_API_KEY, providers=s.VIDEO_PROVIDERS, settings=s)
