# MyIdea.md — Auto Viral Clips & AI Video Factory for Social Media

> Version: 1.2 | Status: Production-Level Blueprint (100% FREE-FIRST) | Project Name: `Hope`
> Goal: One platform where user can (1) pick ANY movie/video via Telegram Movie Bot OR discover trending content and clip it, (2) search trending FIRST, then write prompt from trend, then generate new AI video with FREE AI, (3) then auto-cut into viral clips and auto-upload to Facebook / Instagram / YouTube / TikTok with headings, captions, hashtags.
> Constraint: Use MAXIMUM free services (Render free, Neon/Supabase free DB, Upstash free Redis, Gemini/Groq free LLM, Cloudflare R2 free storage). Workflow must stay flawless despite free limits (sleep, RAM, timeout).

---

## 1. Vision & Problem Statement

### Vision
Create a single dashboard: **Search / Select / Generate → Clip → Publish → Grow**.

### Problems Solved
1. Creators waste hours finding trending movies, cutting clips manually in Premiere/CapCut, writing captions, uploading one-by-one.
2. Prompt-to-video tools (Sora, Runway, Pika, Luma) are disconnected from publishing workflow.
3. No automation for titles, hashtags, best posting time, multi-platform upload.

### Product Promise
User does in 3 clicks what now takes 3 hours:
`Choose Source → AI Clips It → Auto Publishes Everywhere With Viral Packaging`

---

## 2. Two Core Entry Features (As Requested)

### Feature A: Movie / Video Selector + Trending Search + Telegram Movie Bot
User has 3 ways to start:

**A1. Manual Select:**
- Input: Movie name, YouTube URL, local file upload, TMDB ID
- System fetches metadata: title, poster, overview, year, cast, trailer video file
- If user uploads file: store in R2 free / local storage, extract metadata with `ffprobe`

**A1b. Telegram Movie Bot Connector (FREE movie source - YOUR requirement):**
- User connects own Telegram Bot via `TELEGRAM_BOT_TOKEN` (from @BotFather, 100% free, no quota)
- Flow: Trending found (e.g. "Kalki 2898") → Backend sends `/search Kalki 2898` to configured movie channel/bot → Bot returns file_id / magnet → Download via Telegram Bot API `getFile` or via `Telethon/Pyrogram` user session for large files (>20MB Bot API limit, up to 2GB with user session)
- Implementation: `TelegramMovieAdapter` with Strategy: `BotApiStrategy (<20MB fast)` + `TelethonStrategy (up to 2GB, needs API_ID/API_HASH free)` 
- Caching: Once downloaded, save to R2 free + save `telegram_file_id` in DB for instant re-use (no re-download). Telegram file_id reuse = zero bandwidth next time.
- Fallback: If bot has no movie, auto-fallback to trailer (TMDB/YouTube) + Pexels stock so pipeline NEVER breaks.
- UI: Button `[Fetch via Telegram]` on each trending card + status: `Searching bot... Downloading 45%... Ready`
- IMPORTANT: Only connect bot/channel YOU own or have rights to. See Legal Section 10.

**A2. Trending Discovery Engine (all FREE APIs):**
- Sources:
  - TMDB Trending API (`/trending/movie/week`, `/trending/tv/week`)
  - YouTube Data API v3 `mostPopular` + `search` by region/category
  - Google Trends / Reddit r/movies hot (optional V2)
  - TikTok / IG Reels scraping via Apify (optional V2)
- UI: Search bar + filters (Region, Language, Genre, Platform, Last 24h/7d) + Trending cards with score
- Virality Score (0-100): `0.4*views_velocity + 0.3*social_mentions + 0.2*trailer_completion + 0.1*novelty`
- Output: User clicks `Use This` → becomes Active Source for clipping pipeline.

### Feature B: Trending → Prompt → AI Video Generator (Trend-to-Video)
This is NOT standalone prompt. Flow is always: **Search Trending FIRST → Write Prompt FROM trend → Generate Video.**

**B1. Search Trending Before Prompt (mandatory step):**
- Same Trending Discovery Engine as Feature A (TMDB Trending, YouTube mostPopular, Google Trends / Reddit V2)
- User searches/filters trend (e.g. "trending horror AI", "Avengers AI remake viral")
- User clicks `Create AI Version` / `Use Trend for Prompt` on any trending card
- System auto-prefills prompt context: `{trend_title, trend_overview, trend_keywords, why_viral}`

**B2. Write Prompt From Trend:**
- Input: raw prompt + auto-attached trend context + style preset (Cinematic, Anime, Realistic, Horror, Comedy) + duration (5s/10s/15s/30s/60s) + aspect ratio (16:9, 9:16, 1:1)
- Example: Trend = "Wednesday Addams dance viral" → User prompt = "gothic girl dancing in school, viral TikTok style" → Enhanced with trend keywords
- AI Enhancement: LLM rewrites short prompt + trend data into director-level detailed prompt (camera, lighting, motion, mood, viral hook, hashtags to target)
- User can: `Regenerate Prompt`, `Use Trending Title As Inspiration`, `Auto-Add Viral Keywords`

**B3. Generate Video (FREE-FIRST, pluggable):**
- Generation via `VideoGeneratorFactory` with FREE priority:
  - FREE V1 (default): `FreeSlideshowGenerator` (moviepy + Pexels free video + TTS free gTTS) = 0 cost, works offline, perfect for Render free RAM. + `HuggingFaceFreeGenerator` (Stable Video Diffusion Spaces, Pollinations.ai) + `PexelsStockGenerator`
  - PAID Upgrade (optional later): Runway / Luma / Pika / Sora — just add 1 file, no core change
- Free LLM for enhance: Gemini 1.5 Flash FREE tier (15 RPM) primary, Groq Llama-3-70b FREE fallback. OpenAI only if user adds key later.
- Output: Full video saved as `MasterVideo` with link `trend_id -> prompt_id -> video_id` for analytics (which trend gave best video)
- Free limits handling: max 30s, 720p on free to avoid Render OOM/timeout. Queue 1 video at a time.

> Both A and B converge to ONE pipeline: `MasterVideo → Smart Clipper → Publisher`
> Difference: A = clip EXISTING movie/video. B = search trend → prompt → generate NEW AI video → then clip.

---

## 3. End-to-End User Flow

### Flow A: Trending -> Telegram Movie -> Clips -> Publish (FREE)
```
1. LOGIN
2. TAB [Pick Movie/Video | Trending] -> search trending (TMDB/YouTube FREE) -> PREVIEW poster/trailer
3. CLICK [Fetch via Telegram] -> backend searches your movie bot/channel -> downloads (Bot API <20MB else Telethon) -> caches file_id + saves to R2 free -> READY
   - If bot has no file -> auto-fallback to trailer/Pexels so flow never stops
4. CLICK [Generate Clips] -> Choose length/count (max 5 on free)/style, 720p to fit Render free
5. BACKGROUND DB-JOB with resume (Downloading % -> Transcribing -> Scoring -> Clipping -> Captioning)
6. REVIEW CLIPS -> PUBLISH -> ANALYTICS
```

### Flow B: Trending → Prompt → Generate Video → Clips → Publish (CORRECTED)
```
1. LOGIN
2. TAB [Create with AI Prompt] → STEP 1: Search Trending FIRST (same engine, filter by niche/region)
3. CLICK [Use Trend for Prompt] on trending card → trend context auto-attached
4. STEP 2: Write Prompt (raw + trend keywords auto-suggested) → CLICK [Enhance Prompt with AI]
5. PREVIEW Enhanced Prompt → Choose provider/duration/ratio → CLICK [Generate Video]
6. BACKGROUND JOB (Generating → Transcribing → Scoring → Clipping → Captioning via WebSocket %)
7. REVIEW MASTER VIDEO + CLIPS GRID (play, edit caption, delete, approve)
8. CLICK [Publish] → Select platforms [FB, IG Reels, YT Shorts, TikTok] + Schedule Now / Best Time / Custom
9. AUTO UPLOAD with trend-optimized Title + Description + Hashtags + Cover
10. ANALYTICS: which trend → which prompt → which clip went viral
```

---

## 4. Production-Level System Architecture (FREE-FIRST but Extensible)

We use **Modular Monolith + Clean Architecture in SINGLE Render Free service** first (no separate paid worker). Same code can split to microservices later when you scale/earn.

### 4.1 High-Level Diagram (Free flawless)

```
[Cloudflare Pages / Vercel FREE Frontend] ──REST/WS──> [Render FREE Web Service: FastAPI + Worker in 1 process]
                                        │
                                        v
                               [Service/Domain Layer]
                                /       |        \
                    TrendService  ClipService  PublishService  AIService + TelegramMovieService
                                        │
                                        v
                        [DB Queue (Postgres table `jobs`) + Upstash Redis FREE for cache]
                         (no Celery+paid Redis needed for V1 to stay free & flawless)
                                        │
                                        v
        [Neon FREE Postgres (3GB, no expiry) + Cloudflare R2 FREE 10GB S3 + Telegram file_id cache]
                                         │
                                         v
                              [FB/IG/YT/TikTok FREE APIs + Telegram Bot FREE API]
```

Why this for free flawless:
- Render FREE sleeps after 15min + 512MB RAM + 30s request timeout → we use: BackgroundTasks + DB polling (no long request), chunked FFmpeg (720p, <50MB), UptimeRobot FREE ping every 5min to keep alive, resumable jobs (`jobs.progress` saved in DB so restart continues).
- No paid Celery worker: `APScheduler + FastAPI BackgroundTasks` reading `jobs` table = zero extra cost.
- Upstash Redis FREE only for trending cache (30min TTL) to save YouTube quota, NOT required for core flow — if Redis down, fallback to Postgres cache.

### 4.2 Layers (Clean Architecture)

1. `presentation/` - API routes, DTOs, auth, validation. No business logic.
2. `application/` - UseCases: `SearchTrendingUseCase`, `CreatePromptFromTrendUseCase`, `EnhancePromptUseCase`, `GenerateVideoUseCase`, `CreateClipsUseCase`, `PublishClipsUseCase`, `SchedulePostUseCase`.
3. `domain/` - Pure entities: `Video`, `Clip`, `PlatformPost`, `Prompt`, `Trend`, `User`. Interfaces only.
4. `infrastructure/` - Concrete adapters: `TmdbAdapter (free key)`, `YoutubeAdapter (free 10k quota)`, `TelegramMovieAdapter (BotApi + Telethon, free)`, `GeminiAdapter (free) + GroqAdapter (free)`, `FreeSlideshowGenerator + HuggingFaceFreeGenerator`, `FacebookUploader`, `FfmpegClipper (720p free-optimized)`, `PostgresRepo (Neon free)`, `R2Storage (S3-compatible free)`.

> Rule: `presentation → application → domain ← infrastructure`. Domain never imports infrastructure. This lets you add new features/platforms without breaking old code.

### 4.3 Design Patterns Used (Why Easy to Extend)

1. **Strategy Pattern:** `IClipStrategy` → `ViralHookStrategy`, `SceneDetectStrategy`, `AiHighlightStrategy`. Switch clipping logic per content type.
2. **Factory + Adapter Pattern:** `VideoGeneratorFactory.create("runway")`, `UploaderFactory.create("instagram")`. Add new provider = add 1 new class, 0 changes to core.
3. **Observer / Event-Driven:** `JobStatusPublisher` → WebSocket + Email notify on `ClipDone`, `UploadFailed`.
4. **Repository Pattern:** `IVideoRepository`, `IClipRepository`. Change DB (SQLite → Postgres → Supabase) without touching services.
5. **Queue + Worker (Producer-Consumer):** Long FFmpeg / upload jobs never block API. Scalable with more workers.
6. **Plugin System for Platforms:** Each platform is a plugin folder with `manifest.json {name, auth_type, limits, aspect_ratios}` + `uploader.py`. Drop-in new platform.
7. **Template Method for Publishing:** `BasePublisher.publish()` defines steps: `auth → validate → upload → add caption → schedule → confirm`. Subclasses only override specifics.

---

## 5. Detailed Module Spec

### Module 1: Auth & User
- OAuth 2.0 Google + Meta Login
- Connect Social Accounts: store `platform_tokens` encrypted (Fernet/AES)
- Roles: `admin, creator, viewer`
- Table: `users(id, email, name, plan_free/pro, created_at)`

### Module 2: Source & Trending + Telegram
- APIs: TMDB FREE key (1000 req/day), YouTube Data API v3 FREE (10k units/day = ~100 trending fetches)
- Cache trending 30 min in Upstash Redis FREE (10k cmds/day) with Postgres fallback (`trends_cache` table) so quota never exhausts
- Telegram: `TELEGRAM_BOT_TOKEN` (BotFather free) + `TG_API_ID/TG_API_HASH` (my.telegram.org free) + `TG_MOVIE_CHANNEL_ID` (your own channel). Endpoints: `POST /api/telegram/search {query}`, `POST /api/telegram/download {file_id}`, `GET /api/telegram/status/{job_id}`
- Endpoints:
  - `GET /api/trending?region=IN&genre=action&limit=20`
  - `GET /api/search?q=avengers`
  - `POST /api/sources {type: movie|youtube|upload|telegram|ai_generated, ref_id, url, telegram_file_id}`
- Table: `sources(id, user_id, type, title, metadata_json, video_url, telegram_file_id TEXT NULL, thumbnail, virality_score)`

### Module 3: Trend -> Prompt Builder + Video Gen (CORRECTED)
- Step 1 - Trend attach: `POST /api/prompts/from-trend` with trend_id, returns prefilled suggestion + keywords
- Step 2 - Enhance: `POST /api/prompts/enhance` with raw_prompt, trend_id, style, returns enhanced_prompt + shot_list + viral_keywords
- Step 3 - Generate: `POST /api/videos/generate` with prompt_id, trend_id, provider, duration, ratio, returns job_id
- Poll: `GET /api/jobs/{job_id}`
- Table: `trends_cache(id, source, title, metadata_json, score, fetched_at)` + `prompts(id, user_id, trend_id NULL, raw, enhanced, style, ratio)` + `master_videos(id, source_id NULL, trend_id NULL, prompt_id NULL, s3_url TEXT, duration INT, status TEXT)`

### Module 4: Smart Clipper (Core Value, FREE-optimized for Render 512MB)
Pipeline steps in worker (single Render process, resumable via `jobs.progress`):
1. **Download/Load:** Telegram `getFile`/Telethon (free, resume) > `yt-dlp` for YouTube > trailer > R2 read. Max 200MB input, auto-downscale to 720p first to fit RAM.
2. **Transcribe FREE:** `faster-whisper` tiny/base local (no API cost) → SRT. OpenAI Whisper API only if key added later.
3. **Scene Detect light:** PySceneDetect fast mode + face detect optional OFF on free (saves RAM). 9:16 crop = center-crop fallback, face-track ON only in paid mode.
4. **Score Moments FREE:** Groq Llama-3-8b free / Gemini Flash free scores each 15s window for `hook, emotion, punch` → top N. No GPT-4 cost.
5. **Cut:** FFmpeg: `-ss -t -vf "scale=720:-1, crop, subtitles"` → 720x1280 for Reels/Shorts (<25MB for IG free upload limit), chunked 1 clip at a time, delete source chunks immediately to save disk (Render free 512MB disk).
6. **Enhance:** Auto subtitles (static style, not karaoke to save CPU), hook text first 3s, loudness normalize, thumbnail jpg 1280x720
- Output: `clips(id, master_video_id, start, end, s3_url, thumbnail, score, status: draft/approved/published)`
- Endpoint: `POST /api/clips/generate {master_video_id, count (max 5 on free), min_len, max_len, auto_subtitle:true}`
- Flawless rule: Every step updates `jobs {progress, checkpoint}` → if Render sleeps/restarts, job resumes from checkpoint, not from 0.

### Module 5: Auto Packaging (Title / Caption / Hashtags) - FREE LLM
- LLM input: transcript + movie metadata + platform. Provider order: Gemini 1.5 Flash FREE → Groq FREE → OpenAI (only if key present). Factory auto-fallbacks if 429/quota.
- Output JSON: `{title (<=100 chars, hook), description, hashtags[8-12], cta, best_post_time}`
- Example: Title: `Avengers ENDGAME Deleted Scene That Broke The Internet 😱 #shorts`
- Editable in UI before publish. `PUT /api/clips/{id} {title, description, hashtags}`

### Module 6: Multi-Platform Publisher + Scheduler
- `Uploader Interface`: `authenticate(), upload(video, caption), schedule(time), get_status()`
- Implementations:
  - `FacebookUploader`: Graph API `/{page-id}/videos`
  - `InstagramUploader`: Graph API 2-step container → publish (Reels only 9:16)
  - `YoutubeUploader`: YouTube Data API `videos.insert` with `categoryId, privacyStatus`
  - `TikTokUploader`: TikTok Content Posting API (V2)
- Scheduler: Celery Beat + `scheduled_posts(id, clip_id, platform, run_at, status, external_id, error_log)`
- Retry: exponential backoff 3x, dead-letter queue for failures
- Endpoint: `POST /api/publish {clip_ids[], platforms[], schedule_type: now|best|custom, run_at}`

### Module 7: Analytics & Dashboard
- Webhooks/polling to fetch views/likes per post
- Table: `analytics(post_id, views, likes, comments, shares, fetched_at)`
- UI charts: best clip, best platform, best time

---

## 6. Tech Stack (100% FREE for V1 - flawless on free limits)

| Layer | FREE Choice (V1) | Free Limit + Flawless Fix | Paid Upgrade Later (no rewrite) |
|---|---|---|---|
| Frontend | Vercel FREE / Cloudflare Pages FREE (Next.js) | 100GB bandwidth free, enough. | Same code to Pro |
| Backend API + Worker | Render FREE Web Service (1x 512MB, FastAPI + APScheduler in 1 process) | Sleeps 15min, 30s timeout → UptimeRobot FREE ping every 5min + DB jobs with resume + chunk 720p | Render Starter $7/mo = no sleep |
| DB | Neon FREE Postgres (3GB, no expiry) primary. Alt: Supabase FREE (500MB) | Render Postgres free expires → DON'T use Render DB for prod. Neon never sleeps. | Neon Scale / Supabase Pro |
| Cache/Throttle | Upstash Redis FREE (10k req/day) | Only for trending cache. Fallback to `trends_cache` table if down. | Upstash pay |
| Storage | Cloudflare R2 FREE 10GB + Telegram file_id cache (unlimited reuse, 2GB/file) | R2 free egress zero. Delete raw masters after clips to save space. | R2 paid / S3 |
| Movie source | Telegram Bot API FREE + Telethon (user session) + TMDB FREE + YouTube FREE quota | Bot API 20MB limit → Telethon for big files. Cache file_id. | Premium DC |
| Transcribe | faster-whisper local FREE | tiny model = 75MB RAM, fits Render free | OpenAI Whisper API |
| LLM captions | Gemini 1.5 Flash FREE (15 RPM) → Groq Llama3 FREE fallback | Queue + retry on 429, cache results | GPT-4o-mini |
| Video Gen | moviepy slideshow + Pexels FREE video + gTTS FREE + HF Spaces FREE | 720p/30s max on free | Runway/Luma key |
| Video cut | FFmpeg 6.x static + PySceneDetect light + yt-dlp | 1 clip at a time, 720p, cleanup /tmp | Bigger worker |
| Auth/Tokens | JWT + Fernet (in-code, free) + Google/Meta OAuth free | Tokens encrypted in Neon | Clerk/Auth0 |
| Scheduler | APScheduler + Postgres `scheduled_posts` (no Celery/paid Beat needed) | Poll every 60s, Render Cron FREE as backup | Celery + Redis |
| Monitoring | Sentry FREE (5k events) + UptimeRobot FREE (50 monitors) + Render logs | Enough for V1 | Grafana |

`.env.example (FREE ONLY)`:
```
DATABASE_URL=postgresql://...neon.tech/hope
UPSTASH_REDIS_URL=...
R2_ENDPOINT=...r2.cloudflarestorage.com R2_KEY=... R2_SECRET=... R2_BUCKET=hope
TMDB_API_KEY=free TMDB
YOUTUBE_API_KEY=free quota
GEMINI_API_KEY=free AI Studio
GROQ_API_KEY=free Groq
TELEGRAM_BOT_TOKEN=from @BotFather
TG_API_ID=... TG_API_HASH=... TG_MOVIE_CHANNEL_ID=...
META_APP_ID=... YT_CLIENT_ID=... (OAuth free)
```

---

## 7. Database Schema (Minimal V1)

```sql
users(id UUID PK, email UNIQUE, name, plan TEXT, created_at)
social_accounts(id, user_id FK, platform TEXT, access_token_encrypted, page_id, expires_at)
sources(id, user_id FK, type TEXT, title, metadata JSONB, video_url TEXT, thumb TEXT, score INT)
trends_cache(id UUID PK, source TEXT, title TEXT, metadata JSONB, score INT, fetched_at TIMESTAMPTZ)
prompts(id, user_id FK, trend_id FK NULL, raw TEXT, enhanced TEXT, style TEXT, ratio TEXT)
master_videos(id, source_id FK NULL, trend_id FK NULL, prompt_id FK NULL, s3_url TEXT, duration INT, status TEXT)
clips(id, master_video_id FK, start FLOAT, end FLOAT, s3_url TEXT, thumb TEXT, title TEXT, description TEXT, hashtags TEXT[], score FLOAT, status TEXT)
scheduled_posts(id, clip_id FK, platform TEXT, run_at TIMESTAMPTZ, status TEXT, external_post_id TEXT, error TEXT)
analytics(id, scheduled_post_id FK, views INT, likes INT, comments INT, fetched_at TIMESTAMPTZ)
jobs(id, user_id FK, type TEXT, status TEXT, progress INT, payload JSONB, created_at)
```

---

## 8. API Contract (V1 REST)

```
POST /auth/login
GET  /trending
POST /sources
POST /prompts/from-trend
POST /prompts/enhance
POST /videos/generate
GET  /jobs/:id (websocket ws://.../jobs/:id for live %)
POST /clips/generate
GET  /clips?master_video_id=xxx
PUT  /clips/:id
POST /publish
GET  /analytics?clip_id=xxx
```

All responses: `{success: bool, data: {}, error: {code, message}}`

---

## 9. Folder Structure (Extensible)

```
Hope/
├── frontend/ (Next.js on Vercel FREE, components/clip-card, upload-dialog, telegram-status)
├── backend/ (FastAPI single-service FREE-ready for Render)
│   ├── app/
│   │   ├── api/v1/ (routes: trending.py, telegram.py, prompts.py, clips.py, publish.py)
│   │   ├── application/usecases/ (SearchTrending, CreatePromptFromTrend, FetchViaTelegram, CreateClips, Publish)
│   │   ├── domain/entities + interfaces/
│   │   ├── infrastructure/
│   │   │   ├── generators/ (free_slideshow.py, huggingface_free.py, pexels_stock.py, runway.py OPTIONAL paid)
│   │   │   ├── llm/ (gemini_free.py, groq_free.py)
│   │   │   ├── movies/ (telegram_bot.py, telethon_big.py, tmdb.py, youtube_trend.py)
│   │   │   ├── clippers/ (viral_strategy.py, scene_strategy.py)
│   │   │   ├── publishers/ (facebook.py, instagram.py, youtube.py, tiktok.py)
│   │   ├── workers/ (jobs_runner.py using BackgroundTasks + APScheduler, NO Celery needed for free)
│   │   └── core/ (config, security, db_neon.py, r2_storage.py, upstash_cache.py)
│   ├── tests/
│   ├── Dockerfile (ffmpeg slim, 720p) + render.yaml (free web service) + requirements-free.txt
├── docs/myidea.md (this file)
└── .env.example
```

> To add new feature: add new file in `infrastructure/publishers/` + register in `UploaderFactory` — no other file touched.

---

## 10. Legal / Compliance — MUST READ (esp. Telegram)

1. **Movie clips = copyrighted. Telegram movie bots = high risk.** Uploading full movie clips to FB/IG/YT will get strikes/bans. Telegram bots forwarding pirated movies can get Bot token banned + channel deleted + legal notice.
   - SAFE V1 RULE: Only fetch via Telegram from channel/bot YOU own with YOUR OWN uploads / trailers / Creative Commons / royalty-free (Pexels). Add checkbox: "I own rights or have permission".
   - Add `Fair Use` mode: max 30s, transformative (commentary + subtitles + crop + hook text), auto-disclaimer in description.
   - Add pre-publish copyright self-check + DMCA delete API (`DELETE /api/posts/:id` removes from platforms).
   - Never commit `TELEGRAM_BOT_TOKEN`, `TG_API_HASH` to git. Store in Render Env (encrypted).
2. Store Meta/YouTube tokens encrypted (Fernet), refresh automatically, respect free rate limits (YT 10k/day, IG 25 posts/day, TikTok 10/day).
3. Render free sleeps = uploads can fail mid-way → all uploads idempotent with `external_post_id` check + 3x retry, never double-post.

---

## 11. MVP Roadmap (4 Weeks, FREE-ONLY)

**Week 1 — Foundation (free):** Auth (JWT) + Neon DB + R2 + TMDB/YouTube trending UI + Telegram Bot connect + `[Fetch via Telegram]` button + UptimeRobot keep-alive
**Week 2 — AI Video + Clipper (free):** Gemini/Groq prompt enhance + FreeSlideshow/Pexels video gen + FFmpeg 720p worker with resume (max 5 clips, 30s)
**Week 3 — Publisher (free):** FB Page + YT Shorts upload + APScheduler + Gemini caption generator + retry queue
**Week 4 — Polish & Free flawless:** IG Reels + TikTok, analytics, Render deploy, Sentry free, rate-limit guards, tests, quota dashboard (show YT/Gemini usage so you never hit paywall)

**V2 Ideas (when earning):** Runway/Sora upgrade (1-file plugin), ElevenLabs voice, best-time AI, mobile app, team workspace, paid Render no-sleep.

---

## 12. Success Metrics

- Time to 10 clips < 5 min
- Upload success rate > 98%
- User retention: 3+ publishes/week
- Viral hit rate: % clips >10k views

---

## 13. What To Do Next? (FREE keys only)

1. Approve this spec
2. I scaffold `backend (FastAPI single-service free-ready) + frontend + render.yaml` in this `Hope/` folder
3. You give ONLY FREE keys: `TMDB_API_KEY, YOUTUBE_API_KEY, GEMINI_API_KEY, GROQ_API_KEY, TELEGRAM_BOT_TOKEN, TG_API_ID/HASH, Neon DATABASE_URL, R2 keys, UPSTASH, META_APP_ID/SECRET`
4. We build Week 1 slice first.

> Free-first + Clean Architecture + Strategy + Factory + DB-queue: any new feature (new platform, new paid AI) = add 1 file, no rewrite. Free limits handled by resume/checkpoint/cache so flow never breaks.
