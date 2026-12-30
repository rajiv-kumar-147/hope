"""Central settings. FREE-first: every external service is optional.

Local dev works with zero keys (SQLite + local disk + in-memory cache).
Prod (Render free) is enabled purely via env vars — see /.env.example.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hope/ project root:
# In repo: backend/app/core/config.py -> parents[3] is Hope/
# In Docker: /app/app/core/config.py -> parents[2] is /app
_parents = Path(__file__).resolve().parents
if len(_parents) >= 4 and (_parents[3] / "backend").is_dir():
    PROJECT_ROOT = _parents[3]
elif len(_parents) >= 3 and (_parents[2] / "app").is_dir():
    PROJECT_ROOT = _parents[2]
else:
    PROJECT_ROOT = _parents[3] if len(_parents) >= 4 else _parents[2]


def _abs_data_path(raw: str) -> str:
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    # Strip leading ./ or .\ so PROJECT_ROOT / "data/..." is clean on Win+Posix.
    cleaned = raw.lstrip("./").lstrip(".\\").lstrip("/\\")
    return str((PROJECT_ROOT / cleaned).resolve())


def _resolve_sqlite_url(url: str) -> str:
    prefix, _, rest = url.partition("sqlite+aiosqlite:///")
    if not rest or rest.startswith(":memory:"):
        return url
    path, sep, query = rest.partition("?")
    if Path(path).is_absolute():
        return url
    abs_path = Path(_abs_data_path(path)).as_posix()
    return f"{prefix}sqlite+aiosqlite:///{abs_path}{sep + query if sep else ''}"


def _resolve_db_url(url: str) -> str:
    if not isinstance(url, str):
        return url
    if url.startswith("sqlite"):
        return _resolve_sqlite_url(url)
    if url.startswith("postgres://") or url.startswith("postgresql://"):
        _, _, rest = url.partition("://")
        url = f"postgresql+asyncpg://{rest}"
    return (
        url.replace("sslmode=", "ssl=")
        .replace("&channel_binding=require", "")
        .replace("channel_binding=require&", "")
        .replace("channel_binding=require", "")
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    APP_NAME: str = "Hope"
    ENV: str = "dev"  # dev | prod
    SECRET_KEY: str = "dev-only-change-me"
    SKIP_SCHEDULER: bool = False  # set True in tests

    # --- Database: SQLite locally, Neon Postgres in prod ---
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/hope_dev.db"
    DEFAULT_USER_ID: str = "local"

    # --- Trending (all have free tiers) ---
    TMDB_API_KEY: str = ""
    TMDB_LANGUAGE: str = "en-US"
    TMDB_REGION: str = "IN"
    YOUTUBE_API_KEY: str = ""
    YOUTUBE_REGION: str = "IN"
    YT_SEARCH_ENABLED: bool = True  # search.list costs 100 quota units; disable if quota is tight

    # --- Cache (Upstash Redis free, else in-memory fallback) ---
    UPSTASH_REDIS_REST_URL: str = ""
    UPSTASH_REDIS_REST_TOKEN: str = ""

    # --- Storage (Cloudflare R2 free 10GB, else local disk) ---
    STORAGE_BACKEND: str = "auto"  # auto | local | r2
    R2_ENDPOINT: str = ""
    R2_ACCESS_KEY: str = ""
    R2_SECRET_KEY: str = ""
    R2_BUCKET: str = "hope"
    R2_PUBLIC_BASE_URL: str = ""  # e.g. https://pub-xxx.r2.dev
    LOCAL_STORAGE_DIR: str = "./data/media"
    # Retention: free disk without breaking /ai continue or queued platforms.
    RETENTION_ENABLED: bool = True
    RETENTION_INTERVAL_MINUTES: int = 60
    RETENTION_CLIP_GRACE_HOURS: int = 6
    RETENTION_ORPHAN_HOURS: int = 48

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _anchor_db(cls, v: str) -> str:
        return _resolve_db_url(v) if isinstance(v, str) else v

    @field_validator("LOCAL_STORAGE_DIR", mode="before")
    @classmethod
    def _anchor_storage(cls, v: str) -> str:
        return _abs_data_path(v) if isinstance(v, str) else v

    # --- Telegram: own bot/channel (Bot API, free) ---
    TELEGRAM_BOT_TOKEN: str = ""
    TG_MOVIE_CHANNEL: str = ""  # @yourchannel or numeric id; files forwarded here
    # Control bot: only these Telegram user ids may run commands/approve clips.
    TELEGRAM_ADMIN_IDS: str = ""  # comma-separated numeric ids
    TELEGRAM_CONTROL_ENABLED: bool = True  # long-poll getUpdates in the app process

    # --- Approval workflow defaults ---
    REQUIRE_APPROVAL: bool = True  # real publishes require an APPROVED clip
    DEFAULT_PLATFORM: str = "facebook"
    DEFAULT_CLIP_COUNT: int = 3
    DEFAULT_CLIP_MIN: int = 20
    DEFAULT_CLIP_MAX: int = 35
    DEFAULT_SUBTITLE_LANG: str = "hinglish"
    DEFAULT_SERIES: str = ""
    FULL_CLIP_URL: str = ""  # optional default full-clip link for captions
    # Movie -> full parts -> reels. A selected movie is cut into 10-15 min
    # parts, each part is uploaded first, and a short reel is made from it
    # with the uploaded part URL in the end card and caption.
    MOVIE_CLIP_COUNT: int = 3
    MOVIE_CLIP_MIN: int = 600
    MOVIE_CLIP_MAX: int = 900
    MOVIE_REEL_SECONDS: int = 35
    MOVIE_REELS_ENABLED: bool = True
    MOVIE_AUTO_UPLOAD: bool = True
    MOVIE_REEL_END_CARD_SECONDS: float = 3.0

    # --- LLM (FREE tiers, enhance prompts/captions; template fallback if blank) ---
    GEMINI_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    # --- Stock video (Pexels free; skipped if blank) ---
    PEXELS_API_KEY: str = ""

    # --- Faceless AI reels: script -> images -> voice -> music -> ffmpeg ---
    FACELESS_ENABLED: bool = True
    FACELESS_DEFAULT_NICHE: str = "mind-blowing facts"
    FACELESS_SCENES: int = 6
    FACELESS_TARGET_SECONDS: int = 35
    FACELESS_SPEED: float = 1.0  # default playback speed; feedback can override
    FACELESS_SFW: bool = True  # strict no-nudity prompts on image providers
    FACELESS_MAX_DAILY: int = 10
    # Variety / virality. The angle bank is local; ideation adds one cheap
    # LLM call and the similarity gate rejects recycled hooks.
    FACELESS_IDEATION_ENABLED: bool = True
    FACELESS_IDEATION_CANDIDATES: int = 8
    FACELESS_SCRIPT_CANDIDATES: int = 2
    FACELESS_SCRIPT_DOCTOR_ENABLED: bool = True
    FACELESS_SCRIPT_DOCTOR_TEMPERATURE: float = 0.2
    FACELESS_PROMPT_VERSION: str = "script-doctor-v1"
    FACELESS_LEARNING_MIN_RESULTS: int = 8
    FACELESS_RECENT_MEMORY: int = 30
    FACELESS_ANGLE_COOLDOWN_DAYS: int = 30
    FACELESS_REJECTED_ANGLE_DAYS: int = 45
    FACELESS_DEDUPE_THRESHOLD: float = 0.55
    FACELESS_DEDUPE_RETRIES: int = 2
    FACELESS_SCRIPT_TEMPERATURE: float = 0.75
    FACELESS_IDEATION_TEMPERATURE: float = 0.85
    FACELESS_TOP_P: float = 0.95
    FACELESS_PRESENCE_PENALTY: float = 0.3
    FACELESS_TREND_FUSION: bool = True
    FACELESS_WIDTH: int = 720
    FACELESS_HEIGHT: int = 1280
    FACELESS_FPS: int = 30
    FACELESS_CAPTION_FONT: str = "DejaVu Sans"
    FACELESS_HINDI_CAPTION_FONT: str = "Nirmala UI"
    SCRIPT_PROVIDERS: str = "nova,upstage,groq,cohere,nvidia,mistral,gemini"
    # Only stock + colour card are safe out of the box: stability image
    # endpoints are retired (410), leonardo keys are out of tokens, piapi
    # returns 500 and replicate has no credit. pollinations is opt-in only
    # (it ignores SFW prompts and watermarks).
    IMAGE_PROVIDERS: str = "unsplash,pexels"
    # Text-to-video: best paid model first, free stock/ffmpeg last.
    VIDEO_PROVIDERS: str = "kling,piapi,replicate,pexels,slideshow"
    VIDEO_TIMEOUT_SECONDS: int = 600
    VIDEO_POLL_SECONDS: float = 6.0
    KLING_MODE: str = "pro"
    KLING_MODEL: str = "kling-v2-6"
    KLING_MODEL_FALLBACKS: str = ""
    PIAPI_KLING_VERSION: str = "2.6"
    REPLICATE_VIDEO_MODEL: str = "minimax/video-01"
    REPLICATE_VIDEO_FALLBACKS: str = ""
    TTS_PROVIDERS: str = "elevenlabs,sarvam,deepgram"
    MUSIC_ENABLED: bool = False
    MUSIC_VOLUME: float = 0.10

    # Script + agent LLMs (all optional; first configured provider wins)
    NVIDIA_API_KEY: str = ""
    NOVA_API_KEY: str = ""
    COHERE_API_KEY: str = ""
    CEREBRAS_API_KEY: str = ""
    # NVIDIA NIM (OpenAI-compatible). qwen answered a full script prompt on
    # every probed key (70-85s, clean JSON, zero lint); nano-omni is slower
    # and sometimes returns empty content while still in reasoning. The
    # adapter triples max_tokens and falls through the chain.
    NVIDIA_SCRIPT_MODEL: str = "qwen/qwen4-35b-a3b"
    NVIDIA_SCRIPT_MODEL_FALLBACKS: str = (
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning,"
        "nvidia/nemotron-3.5-super-vl-120b-a12b")
    # Amazon Nova (api.nova.amazon.com). No response_format support; JSON is
    # requested in the prompt and cleaned. lite is fast/default, pro falls back.
    NOVA_SCRIPT_MODEL: str = "nova-2-lite-v1"
    NOVA_SCRIPT_MODEL_FALLBACKS: str = "nova-pro-v1,nova-micro-v1"
    GROQ_SCRIPT_MODEL: str = "openai/gpt-oss-120b"
    GEMINI_SCRIPT_MODEL: str = "gemini-2.0-flash"
    # Movie -> clips/reels AI thumbnail picker: one small vision call picks the
    # best frame from a numbered contact sheet and writes a short cover hook.
    # The final thumbnail is always rendered locally by FFmpeg (never a grid).
    CLIP_AI_THUMBNAILS: bool = True
    THUMBNAIL_VISION_PROVIDERS: str = "gemini,nova"
    THUMBNAIL_VISION_MODEL: str = "gemini-3.5-flash-lite"
    THUMBNAIL_VISION_MODEL_FALLBACKS: str = (
        "gemini-3.5-flash,gemini-3.1-flash-lite,gemini-flash-lite-latest")
    THUMBNAIL_VISION_NOVA_MODEL: str = "nova-2-lite-v1"
    THUMBNAIL_VISION_NOVA_MODEL_FALLBACKS: str = "nova-pro-v1"
    THUMBNAIL_VISION_GROQ_MODEL: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    COHERE_SCRIPT_MODEL: str = "command-r-plus-08-2024"
    CEREBRAS_SCRIPT_MODEL: str = "gpt-oss-120b"
    MISTRAL_API_KEY: str = ""
    MISTRAL_SCRIPT_MODEL: str = "mistral-small-latest"
    UPSTAGE_SCRIPT_MODEL: str = "solar-mini4"

    # Images
    STABILITY_API_KEY: str = ""
    LEONARDO_API_KEY: str = ""
    LEONARDO_MODEL_ID: str = ""  # required for Leonardo; blank = skip
    PIAPI_API_KEY: str = ""
    # PiAPI image generation uses Flux through the unified /task endpoint.
    # (Midjourney on PiAPI is unreliable: PPU accounts return 500 or freeze
    # their MJ credits; Flux1-schnell completes in ~30s on the same keys.)
    PIAPI_IMAGE_MODEL: str = "Qubico/flux1-schnell"
    PIAPI_IMAGE_TIMEOUT_SECONDS: int = 180
    KLING_API_KEY: str = ""  # AK:SK pair for the direct Kling API
    UNSPLASH_ACCESS_KEY: str = ""
    REPLICATE_API_TOKEN: str = ""

    # Voice. Best/free-tier-compatible voices first. Library voices such as
    # Rachel require a paid plan (ElevenLabs returns 402), so they must not be
    # the default. The voice/model chains let a free key fall through instead
    # of producing a silent reel.
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_VOICE_ID: str = "EXAVITQu4vr4xnSDxMaL"  # Sarah (premade/free)
    ELEVENLABS_VOICE_FALLBACKS: str = (
        "JBFqnCBsd6RMkjVDRZzb,CwhRBWXzGAHq8TQ4Fs17,"
        "FGY2WhTYpPnrIDTdsKH5,IKne3meq5aSn9XLyUdCD")
    # Paid Creator/Pro/PAYG keys get this library voice + the newest model
    # first. Free keys cannot use library voices (HTTP 402), so they get the
    # premade voice chain above instead.
    ELEVENLABS_PREMIUM_VOICE_ID: str = "jUrIrhDMRD2stVP0y1yj"
    ELEVENLABS_PREMIUM_MODEL: str = "eleven_v3"
    ELEVENLABS_MODEL: str = "eleven_multilingual_v2"
    ELEVENLABS_MODEL_FALLBACKS: str = "eleven_turbo_v2_5,eleven_flash_v2_5"
    SARVAM_API_KEY: str = ""
    # Deepgram Aura TTS (16 valid pool keys; fast, clean English voice).
    DEEPGRAM_API_KEY: str = ""
    DEEPGRAM_TTS_MODEL: str = "aura-asteria-en"
    DEEPGRAM_TTS_MODEL_FALLBACKS: str = "aura-luna-en,aura-orion-en"
    # bulbul:v3 is the current model; v2 is deprecated but kept as a
    # fallback. Speakers differ per model, so the chain below includes
    # both v3 and v2 voices and each is tried against each model.
    SARVAM_SPEAKER: str = "priya"  # bulbul:v3 female Hindi
    SARVAM_SPEAKER_FALLBACKS: str = (
        "ritu,neha,kavya,shreya,anushka,manisha")
    SARVAM_MODEL: str = "bulbul:v3"
    SARVAM_MODEL_FALLBACKS: str = "bulbul:v2"
    # Safety: never ship a silent reel silently. If every voice provider
    # fails, fail the job with a clear error unless this is explicitly on.
    TTS_ALLOW_SILENCE: bool = False
    TTS_MIN_MEAN_VOLUME_DB: float = -45.0

    # Captions / dedupe / ops (optional)
    ASSEMBLYAI_API_KEY: str = ""
    VOYAGE_API_KEY: str = ""
    UPSTAGE_API_KEY: str = ""
    WEATHERAPI_KEY: str = ""
    STRIPE_SECRET_KEY: str = ""
    SENDGRID_API_KEY: str = ""

    # --- Optional read-only external credential database ---
    # A separate database from DATABASE_URL. Keys are selected by priority
    # and rotated on auth/rate-limit/server errors. Blank = use .env keys only.
    CREDENTIALS_DATABASE_URL: str = ""
    CREDENTIALS_TABLE: str = ""
    CREDENTIALS_SCHEMA: str = ""
    CREDENTIALS_PROVIDER_COLUMN: str = ""
    CREDENTIALS_KEY_COLUMN: str = ""
    CREDENTIALS_PRIORITY_COLUMN: str = ""
    CREDENTIALS_PRIORITY_DESC: bool = True
    CREDENTIALS_STATUS_COLUMN: str = ""
    # Only used when Status is an enum/int instead of active/disabled text.
    # Example for APIHunter-style APIKeys: 1 / -99,0,6,7
    CREDENTIALS_ACTIVE_STATUSES: str = ""
    CREDENTIALS_INACTIVE_STATUSES: str = ""
    CREDENTIALS_COOLDOWN_COLUMN: str = ""
    CREDENTIALS_EXPIRES_COLUMN: str = ""
    CREDENTIALS_LABEL_COLUMN: str = ""
    # Plan tags and remaining credits. This credential DB stores ElevenLabs
    # free/payg/starter/creator/growing_business in AccountTier and balances
    # such as "9,999 chars" in Balance. Paid keys are then tried first and
    # get the premium voice/model chain.
    CREDENTIALS_TIER_COLUMN: str = "AccountTier"
    CREDENTIALS_BALANCE_COLUMN: str = "Balance"
    CREDENTIALS_CACHE_SECONDS: int = 600
    CREDENTIALS_COOLDOWN_SECONDS: int = 300
    # Reel generation bypasses the cache once before its first provider call.
    # The pool performs a cheap DB fingerprint query and reloads rows only
    # when membership changed, so newly-added premium keys are not skipped.
    CREDENTIALS_REFRESH_BEFORE_GENERATION: bool = True
    CREDENTIALS_REFRESH_TIMEOUT_SECONDS: int = 15
    # When every key fails, pull the pool once more (rate-limited) in case
    # fresh keys were added. Set seconds to 0 to allow unlimited retries.
    CREDENTIALS_REFRESH_ON_EXHAUSTION: bool = True
    CREDENTIALS_FORCE_REFRESH_SECONDS: int = 600
    # JSON object mapping DB provider labels to canonical names.
    # Example: {"100": "groq", "200": "stability"}
    CREDENTIALS_PROVIDER_MAP: str = "{}"
    # Only these provider families are loaded from the external credential DB.
    # The production APIKeys table also contains unrelated Stripe, SSH,
    # SendGrid, AWS IAM and Facebook tokens; loading or counting those as
    # generation keys is misleading and can route a publisher request to a
    # leaked user token. Empty string keeps the legacy "load everything"
    # behavior.
    CREDENTIALS_PROVIDER_ALLOWLIST: str = (
        "nvidia,nova,gemini,groq,cohere,cerebras,stability,leonardo,piapi,"
        "unsplash,replicate,elevenlabs,sarvam,deepgram,assemblyai,voyage,"
        "upstage,mistral,weatherapi,pexels,tmdb,kling,openrouter")
    # Periodic, read-only validation of the keys Hope actually uses. State is
    # local (never written back to the scanner DB). Invalid 401/403 keys are
    # quarantined in-process; 429/5xx failures get a short cooldown.
    CREDENTIALS_VALIDATION_ENABLED: bool = True
    # Provider validation may make tiny inference calls (NVIDIA/Nova). Keep
    # automatic probing off; real generation already proves whether a key
    # works and rotates failures. Validation remains available on demand.
    CREDENTIALS_VALIDATION_SCHEDULE_ENABLED: bool = False
    CREDENTIALS_VALIDATION_INTERVAL_MINUTES: int = 10
    CREDENTIALS_VALIDATION_BATCH_SIZE: int = 200
    CREDENTIALS_VALIDATION_CONCURRENCY: int = 6
    CREDENTIALS_VALIDATION_TIMEOUT_SECONDS: int = 20
    CREDENTIALS_VALIDATION_RECHECK_HOURS: int = 6
    CREDENTIALS_VALIDATION_STATUSES: str = "1"
    # Blank -> <LOCAL_STORAGE_DIR>/.state/credential_validation.json, which
    # lives on the persistent media volume in production.
    CREDENTIALS_VALIDATION_STATE_PATH: str = ""

    # --- Publisher tokens (all optional; no tokens = clean not_configured) ---
    FACEBOOK_PAGE_ID: str = ""
    FACEBOOK_PAGE_TOKEN: str = ""
    FACEBOOK_REELS: bool = True
    FACEBOOK_REELS_FALLBACK: bool = False
    FACEBOOK_LONG_VIDEO_SECONDS: int = 90
    INSTAGRAM_USER_ID: str = ""
    INSTAGRAM_ACCESS_TOKEN: str = ""
    YOUTUBE_ACCESS_TOKEN: str = ""
    TIKTOK_ACCESS_TOKEN: str = ""
    # --- Telegram: user session for friend's bot (Telethon, free) ---
    TG_API_ID: int = 0  # from https://my.telegram.org
    TG_API_HASH: str = ""
    TELEGRAM_SESSION_STRING: str = ""  # from: python -m app.infrastructure.movies.login_session
    FRIEND_BOT_USERNAME: str = ""  # e.g. @FriendsMovieBot (default target)
    FRIEND_REPLY_TIMEOUT: int = 25  # <= Render free 30s request timeout
    FRIEND_FILE_TIMEOUT: int = 180
    FRIEND_IDLE_GAP: int = 6  # seconds of silence = end of bot's reply burst


@lru_cache
def get_settings() -> Settings:
    return Settings()
