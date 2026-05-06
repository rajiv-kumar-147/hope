"""VideoGeneratorFactory — FREE priority, pluggable paid later.

"auto": Pexels stock if PEXELS_API_KEY set and it returns a clip,
else FreeSlideshow (ffmpeg if present, else honest stub).
Explicit "pexels"/"slideshow" honoured; unknown names fall back to auto.
Paid providers (runway/luma/...) slot in here later as +1 file.
"""

import tempfile
from pathlib import Path

from app.infrastructure.generators import free_slideshow, pexels_stock


class VideoGeneratorFactory:
    def __init__(self, pexels_key: str = "") -> None:
        self._pexels_key = pexels_key

    async def generate(self, *, title: str, query: str = "", poster_url: str = "",
                       duration: int = 10, ratio: str = "9:16",
                       provider: str = "auto") -> dict:
        provider = (provider or "auto").lower()
        if provider in ("auto", "pexels") and self._pexels_key:
            dest = str(Path(tempfile.mkdtemp(prefix="hope_pex_")) / "stock.mp4")
            got = await pexels_stock.fetch_clip(query or title, self._pexels_key, dest)
            if got:
                return {"path": got, "real": True, "renderer": "pexels"}
            if provider == "pexels":
                pass  # fall through to slideshow so pipeline never breaks
        out = str(Path(tempfile.mkdtemp(prefix="hope_gen_")) / "master.mp4")
        slide = await free_slideshow.render(title, poster_url, duration, ratio, out)
        return {"path": slide["path"], "real": slide["real"],
                "renderer": slide["renderer"], "provider": "slideshow"}


def build_video_factory() -> VideoGeneratorFactory:
    from app.core.config import get_settings

    return VideoGeneratorFactory(get_settings().PEXELS_API_KEY)
