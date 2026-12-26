# Hope — Implementation Status

Updated: 2026-12-11 (reel variety and no-repeat memory deployed)

## 1. Repository baseline

- Framework: FastAPI (`backend/app/main.py`), async SQLAlchemy, APScheduler worker in-process.
- Control bot: Telegram long-poll worker started in the same process (`workers/telegram_poller.py`).
- Frontend: single-file dashboard (`frontend/index.html`) served at `/`.
- Storage: R2/S3 if configured, otherwise local `data/media` served at `/media`.
- Database: Neon Postgres in production, SQLite locally; schema is created with `Base.metadata.create_all`.
- Tests: `pytest backend/tests -q` (uses `.venv`) → see latest run below.
- Platform: Windows dev, Docker/Render deployment.

## 2. Implemented features

| Area | Status | Files |
|---|---|---|
| Trending (TMDB + YouTube, cache) | Implemented + tested | `api/v1/trending.py`, `usecases/trending.py` |
| Sources / upload | Implemented + tested | `api/v1/sources.py`, `usecases/sources.py` |
| Telegram friend-bot search + download (Telethon) | Implemented + tested (network mocked) | `usecases/telegram_fetch.py`, `movies/telethon_big.py` |
| Telegram Bot API send message/video | Implemented | `movies/telegram_bot.py`, `infrastructure/telegram/control_bot.py` |
| Prompt enhance (Gemini → Groq → template) | Implemented + tested | `usecases/prompts.py`, `infrastructure/llm/*` |
| Video generation | Implemented + tested | `usecases/videos.py`, `infrastructure/generators/*` |
| Clip generation (ffmpeg, strategies) | Implemented + tested | `usecases/clips.py`, `infrastructure/clippers/*` |
| Hinglish / English / Hindi subtitles | Implemented + manually verified | `infrastructure/subtitles/groq_whisper.py` |
| End-card overlay ("full clip in caption") | Implemented + manually verified | `infrastructure/clippers/ffmpeg_clipper.py` |
| Packaging (title/description/hashtags) | Implemented + tested | `usecases/packaging.py`, `infrastructure/packaging/*` |
| Publishing (FB/IG/YT/TikTok/TG) + scheduler | Implemented + tested | `usecases/publish.py`, `infrastructure/publishers/*` |
| Analytics | Implemented + tested | `usecases/analytics.py` |
| Facebook Page live publish | Verified manually | `infrastructure/publishers/facebook.py` |
| Telegram control commands | Implemented | `application/usecases/telegram_control.py` |
| Telegram search → confirm → clip → review → publish → next | Implemented | `application/usecases/telegram_control.py` |
| Persistent job + clip approval state machines | Implemented + tested | `usecases/workflow.py` |
| Telegram inline approval (Approve/Reject/Edit/Regenerate/Skip) | Implemented | `application/usecases/telegram_control.py` |
| Publishing approval gate | Implemented + tested | `usecases/publish.py` |
| Duplicate-upload prevention (`PublishRecord`) | Implemented | `usecases/publish.py` |
| Auto part numbering (next/reset/lock/release) | Implemented + tested | `usecases/series.py` |
| Restart-safe approval queue / stale-job recovery | Implemented | `workers/jobs_runner.py` |
| Web approval API + dashboard controls | Implemented | `api/v1/approvals.py`, `frontend/index.html` |

## 3. Test status

Command:

```
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

- Baseline before workflow: 38 passed.
- After workflow: 36 passed at first run; 2 publish tests updated for the gate.
- Final (2026-11-07): **61 passed** (133.88s).
- New `backend/tests/test_workflow.py`: series numbering, state transitions,
  idempotent approval, Telegram auth + update dedup.
- New `backend/tests/test_credentials.py`: priority, rotation, cooldown,
  auto-detection, provider mapping, fallback, secret-free status.

## 4. Operational notes

- Real uploads require an APPROVED clip. `dry_run` bypasses the gate.
- `TELEGRAM_ADMIN_IDS` must be set or the control bot denies everyone.
- `TELEGRAM_CONTROL_ENABLED=False` or `SKIP_SCHEDULER=True` disables polling.
- Stale jobs in `DOWNLOADING/PROCESSING/PUBLISHING` older than 10 min are marked
  `FAILED` on scheduler startup; `/retry` resumes them.
- Facebook Graph may return a relative `permalink_url`; packaging normalizes it.
- Telegram Bot API upload limit is ~50 MB; full movies use Telethon.
- Friend-bot movie source is third-party; only publish content you own or are
  authorized to publish.
- Supabase was paused earlier; Facebook direct upload works without it,
  Instagram/YouTube need public storage.
- `TELEGRAM_BOT_TOKEN` belongs to the control bot (`@hoperajiv1bot`); the friend
  bot is `@MVHuntbot`.
- Authorized Telegram user id: `7906030548` (Devil09099).

## 5. Required configuration

```
TELEGRAM_BOT_TOKEN=          # control bot @hoperajiv1bot
TELEGRAM_ADMIN_IDS=7906030548
TELEGRAM_CONTROL_ENABLED=True
TG_API_ID / TG_API_HASH / TELEGRAM_SESSION_STRING
FRIEND_BOT_USERNAME=@MVHuntbot
DATABASE_URL=postgresql+asyncpg://...
FACEBOOK_PAGE_ID / FACEBOOK_PAGE_TOKEN
GROQ_API_KEY
REQUIRE_APPROVAL=True
DEFAULT_PLATFORM=facebook
DEFAULT_CLIP_MIN=20 / DEFAULT_CLIP_MAX=35 / DEFAULT_CLIP_COUNT=3
DEFAULT_SUBTITLE_LANG=hinglish
DEFAULT_SERIES=              # blank = derive from movie title
FULL_CLIP_URL=
```

## 6. Remaining work

1. Manual end-to-end run through the Telegram bot (search → approve → live FB post).
2. Deploy the new schema to Neon (`create_all` runs on startup) and set the new env vars.
3. Optionally rotate `render.env` secrets and move them to Render env vars only.
4. Instagram/YouTube remain blocked until public storage (Supabase/R2) is active.
5. AI-generated-content label deferred by the owner.

## 7. Faceless AI reels (2026-11-06)

New pipeline: `frontend section 9` -> `POST /api/faceless/reels` -> background
`FacelessReelUseCase.run` -> script -> images -> voice -> music -> ffmpeg reel
-> `MasterVideo` + `Clip` + `ClipApproval (AWAITING_APPROVAL)`.

- API: `POST /api/faceless/reels`, `GET /api/faceless/reels`,
  `GET /api/faceless/reels/{id}`, `POST .../retry`, `POST .../publish`.
- Auto-trend: free Google Trends RSS (`infrastructure/trends/google_trends.py`);
  movie TMDB/YouTube trends are only a fallback. Seeds are inspiration only.
- Script: Groq (default `openai/gpt-oss-120b`, JSON mode + old-model retry)
  -> Gemini -> Cohere -> Cerebras -> deterministic template.
- Images: Stability -> Leonardo -> Pollinations (free/keyless, rate-limited)
  -> Unsplash -> Pexels -> PiAPI (Midjourney grid) -> ffmpeg color cards.
- Voice: ElevenLabs -> Sarvam; if neither key exists, silent scenes timed to
  the caption so the reel still renders.
- Music: Stability Stable Audio 2.0 (optional; `MUSIC_ENABLED=False` by
  default because audio credits are expensive).
- Reel: 720x1280 @30fps default (`FACELESS_*`), post caption = short
  `on_screen` text (not full narration), full voiceover in the audio.
- Reuses the existing approval gate + Facebook publisher. `auto_publish` is an
  explicit opt-in stored in the job payload.
- Live verification: Groq script + Stability images + ElevenLabs voice
  (Vikram, en-IN) + optional music produced a 720x1280 H.264/AAC reel
  (58.7s, 1.75 MB, 4 scenes) and reached `AWAITING_CLIP_APPROVAL`; frames
  were inspected and captions were clean. Voice mean volume -22 dB.
- Keyless Pollinations and color-card fallbacks still work.

Known gaps:
1. Leonardo API tokens are limited (key 3 has 3 credits; key 2 has 2);
   Stability is the primary image provider (388 credits at setup).
2. Gemini is blank (the old key was reported as leaked); Groq + Cohere cover
   script generation.
3. PiAPI is configured but produces Midjourney grids; it stays last.
4. Music is disabled by default; enabling Stable Audio 2 costs ~47 credits
   per 12s.
5. Daily cap (`FACELESS_MAX_DAILY`, default 10) is enforced per user.
6. Tests: `pytest backend/tests -q` -> 46 passed (3 new faceless tests).
7. Key status: Groq key 3 works (keys 1-2 return 401); Cohere works;
   ElevenLabs Creator has 167,895 chars; Stability has ~341 credits; both
   Unsplash keys work; Leonardo key 3 has 3 credits/key 2 has 2; PiAPI is
   valid. Cerebras keys authenticate for `/models` but chat returns 402
   (no credits). AssemblyAI/Replicate/Voyage keys are validated and stored
   for future fallbacks but are not used by the faceless path yet.

## 8. External credential pool (2026-11-07)

Optional read-only key source, kept separate from `DATABASE_URL`.

- New module: `backend/app/infrastructure/credentials/store.py` +
  `runtime.py`. Blank `CREDENTIALS_DATABASE_URL` disables it and normal
  `.env` keys are used.
- Schema is configurable (`CREDENTIALS_TABLE`, `CREDENTIALS_*_COLUMN`).
  If table/columns are blank, a table containing a provider-like column and
  a key/token-like column is auto-detected.
- Selection is by `priority` (highest first; direction configurable).
  `401/403/429/5xx` and rate-limit/quota errors put the key in an in-memory
  cooldown and retry the next key. The fallback `.env` key is tried last.
- Enum/int status schemas are supported via `CREDENTIALS_ACTIVE_STATUSES`
  and `CREDENTIALS_INACTIVE_STATUSES` (e.g. `1` active; `-99,0,6,7` skipped).
  An existing DB cooldown column (e.g. `CooldownUntilUtc`) is honored.
- The database is only read. Cooldowns/health are in memory, so the external
  DB can be a read-only replica/user.
- Wired into Groq/Gemini/Cohere/Cerebras script calls (with rotation), Groq
  chat, packager, TMDB, Stability/Leonardo/PiAPI/Unsplash/Pexels, ElevenLabs,
  Sarvam, music, and clip subtitles.
- `/healthz` now reports credential pool `enabled`, table, per-provider usable
  counts, cooldowns, and error type. Key values are never exposed.
- Tests: `backend/tests/test_credentials.py` covers priority, rotation on 401,
  cooldown, auto-detection, provider label mapping, disabled fallback,
  secret-free status, and APIHunter-style `APIKeys` status/cooldown columns.
  Full suite: 62 passed.
- point this at the `UnsecuredAPIKeys.WebAPI` service or any leaked-key
  pool. Use only a database you own/are authorized to read.

## 9. Reel variety and no-repeat memory (2026-12-11)

`/reel` no longer uses a fixed default sentence and no longer repeats a topic.

- New angle bank: `backend/app/application/usecases/reel_angles.py` with 72
  curated angles across 9 pillars (motivation, discipline, finance, health,
  relationships, career, confidence, habits, facts) plus 60 custom variants
  per arbitrary topic. Each angle carries a specific promise, archetype,
  emotion, and audience, and is localised in English, Hindi, and Hinglish.
- New memory: `backend/app/application/usecases/reel_ideas.py` and the
  `reel_ideas` table. Used angles cool down for 30 days; rejected angles for
  45 days. `/reels` lists recent ideas with title, provider, and status.
- `/reel` and `/ai reel ...` now show an angle card with **Generate** and
  **Another angle** buttons. `/reel trending` samples across every pillar.
  The card shows the angle, pillar, hook type, language, length, and end-card
  state before anything runs.
- Writer: two-stage ideation (`infrastructure/ai/script_writer.py`) asks for
  8 scored executions of the chosen angle, picks the best, and applies a
  Jaccard token/trigram similarity gate against recent titles, hooks, and
  angles (0.55 threshold, 2 retries). LLM sampling uses higher temperature,
  top-p, and presence penalty.
- Fallback: if every LLM key fails, the local template uses randomised title,
  hook, context, mechanism, proof, action, payoff, and caption pools instead
  of one deterministic script, so consecutive reels still differ.
- Reject feedback is stored and reused by the rebuild flow; a rebuild picks
  the next unused angle instead of the rejected one.
- Tests: `test_faceless.py::test_ten_reel_requests_get_ten_distinct_angles`
  and `test_ten_template_fallbacks_stay_distinct` prove 10 consecutive
  requests produce 10 different angles and 10 different title/hook pairs even
  with every LLM key dead. `test_workflow.py` covers the angle card, reroll,
  and idea memory lifecycle.
- Deployed as `a780737`; `reel_ideas` created on startup and `/healthz`
  returns 200.
