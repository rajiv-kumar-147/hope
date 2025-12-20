"""Pure domain entities. No imports from infrastructure — see myidea.md §4.2."""

from dataclasses import dataclass, field


@dataclass
class TrendItem:
    id: str
    source: str  # "tmdb" | "youtube"
    kind: str  # "movie" | "tv" | "video"
    title: str
    overview: str = ""
    poster: str = ""
    year: str = ""
    url: str = ""
    score: int = 0
    raw: dict = field(default_factory=dict)


@dataclass
class FriendOption:
    """One selectable option from the friend bot's reply burst."""

    key: str  # "{msg_id}:{row}:{col}" | "{msg_id}:line:{i}" | "{msg_id}:file"
    label: str
    kind: str  # "button" | "text" | "file"
    message_id: int = 0
    row: int = 0
    col: int = 0
    line: int = 0


@dataclass
class ChannelFile:
    message_id: int
    file_id: str
    file_name: str
    mime: str = ""
    size: int = 0
    date: int = 0


@dataclass
class PromptDraft:
    suggestion: str = ""
    keywords: list = field(default_factory=list)


@dataclass
class EnhancedPrompt:
    enhanced: str = ""
    shot_list: list = field(default_factory=list)
    viral_keywords: list = field(default_factory=list)
    provider: str = "template"  # gemini | groq | template


@dataclass
class ClipWindow:
    start: float = 0.0
    end: float = 0.0
    score: float = 0.0
    label: str = ""
