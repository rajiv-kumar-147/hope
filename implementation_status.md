# implementation_status.md — what's built (update after each step)

## Week 1 — Foundation ✅ verified 2026-09-23 (9 tests)
| Item | Files | Endpoints |
|---|---|---|
| Trending (TMDB+YT, 30-min cache, PG fallback) | `api/v1/trending.py`, `usecases/trending.py`, `movies/tmdb.py`, `movies/youtube_trend.py`, `core/cache.py` | `GET /api/trending`, `GET /api/search` |
| Sources + upload | `api/v1/sources.py`, `usecases/sources.py` | `POST /api/sources`, `POST /api/sources/upload`, `GET /api/sources`, `GET /api/jobs/{id}` |
| Telegram (friend 2-step + channel Bot API) | `api/v1/telegram.py`, `usecases/telegram_fetch.py`, `movies/telethon_big.py`, `movies/telegram_bot.py` | `POST /api/telegram/friend/search`, `/friend/select`, `/channel/fetch` |
| Core | `core/config.py` (PROJECT_ROOT-anchored), `db.py`, `storage.py`, `security.py`, `workers/jobs_runner.py` | `GET /healthz` |
| Tables | `sources`, `trends_cache`, `jobs` in `infrastructure/db_models.py` | — |

## Week 2 — Module 3 ✅ done 2026-09-23
| Item | Files | Endpoints |
|---|---|---|
| Prompts (from-trend prefill + Gemini→Groq→template enhance) | `api/v1/prompts.py`, `usecases/prompts.py`, `infrastructure/llm/{gemini_free,groq_free,factory}.py` | `POST /api/prompts/from-trend`, `POST /api/prompts/enhance` |
| Video gen (Pexels→ffmpeg slideshow→honest stub, ≤30s) | `api/v1/videos.py`, `usecases/videos.py`, `infrastructure/generators/{factory,free_slideshow,pexels_stock}.py` | `POST /api/videos/generate`, `GET /api/videos/{id}` |
| Tables | `prompts`, `master_videos` (+ auto `ai_generated` source) in `db_models.py` | — |
| Keys (all optional) | `GEMINI_API_KEY`, `GROQ_API_KEY`, `PEXELS_API_KEY` in `config.py` + `.env.example`; `/healthz` reports `gemini/groq/pexels` | `GET /healthz` |

## Week 2 — Module 4 ✅ done 2026-09-23
| Item | Files | Endpoints |
|---|---|---|
| Clipper (viral_hook/scene/ai_highlight strategies, ffmpeg 720p→stub fallback, per-clip checkpoints) | `api/v1/clips.py`, `usecases/clips.py`, `infrastructure/clippers/{strategies,ffmpeg_clipper,factory}.py` | `POST /api/clips/generate` (count≤5), `GET /api/clips?master_video_id=`, `GET /api/clips/{id}`, `PUT /api/clips/{id}` |
| Tables | `clips` in `db_models.py` | — |

## Week 2 — Module 5 ✅ done 2026-09-23
| Item | Files | Endpoints |
|---|---|---|
| Packaging (Gemini→Groq strict-JSON→template; title≤100, 8–12 tags, platform tag guaranteed) | `api/v1/packaging.py`, `usecases/packaging.py`, `infrastructure/packaging/packager.py` | `POST /api/clips/{id}/package {platform}` |

## Week 3 — Module 6 ✅ done 2026-09-23, endpoint-verified 2026-09-24
| Item | Files | Endpoints |
|---|---|---|
| Publisher (BasePublisher template method + FB/IG/YT/TikTok/TG adapters, honest errors only) | `api/v1/publish.py`, `usecases/publish.py`, `infrastructure/publishers/{base,facebook,instagram,youtube,tiktok,telegram,factory}.py` | `POST /api/publish`, `GET /api/posts`, `GET /api/posts/{id}`, `DELETE /api/posts/{id}` |
| Endpoint fixes vs official docs | FB→`graph-video` host + v26.0 + title; IG v26.0 + ERROR/EXPIRED fail-fast; YT `multipart/related` + `uploadType=multipart`; TikTok `/inbox/` init URL + `error.code` check; TG `sendVideo` publisher added | — |
| Scheduler (APScheduler 60s poll, 3x backoff 2^n min, dead-letter, idempotent) | `workers/jobs_runner.py` (`publish-due` + `process_due_posts`) | — |
| Tables | `scheduled_posts` in `db_models.py` | — |
| Keys (all optional) | `FACEBOOK_PAGE_ID/TOKEN`, `INSTAGRAM_USER_ID/TOKEN`, `YOUTUBE_ACCESS_TOKEN`, `TIKTOK_ACCESS_TOKEN`; `/healthz.publishers` map | `GET /healthz` |

## Week 3 — Module 7 ✅ done 2026-09-24
| Item | Files | Endpoints |
|---|---|---|
| Analytics (YT stats via API key; FB/IG token-gated; TikTok/TG honest zeros; best clip/platform/hour) | `api/v1/analytics.py`, `usecases/analytics.py`, `infrastructure/analytics/fetchers.py` | `POST /api/analytics/refresh {post_id}`, `GET /api/analytics?clip_id=` |
| Scheduler | `workers/jobs_runner.py` (`analytics-refresh` every 30 min, last-7d done posts, cap 20) | — |
| Tables | `analytics` in `db_models.py` | — |

## Deploy pack ✅ done 2026-09-24
| Item | Files |
|---|---|
| Container (python 3.12-slim + ffmpeg, single-service uvicorn) | `Dockerfile`, `.dockerignore` |
| Render free blueprint (docker runtime, `/healthz` check, all keys `sync:false`, sleep/R2 notes) | `render.yaml` |
| Minimal dashboard (single-file, no build: trending→telegram→prompt→video→clips→publish→analytics) | `frontend/index.html`, served at `GET /` + open CORS in `app/main.py` |

## Repository Audit Fixes ✅ done 2026-10-04 (38 tests)
| Fix | Files | Notes |
|---|---|---|
| Telegram config | `app/core/config.py` | Fixed commented-out `TG_API_ID` field definition |
| Docker deploy pack | `Dockerfile`, `app/core/config.py` | Bundled `frontend/index.html`; container-safe `PROJECT_ROOT` detection |
| 5-platform publish | `app/api/v1/publish.py` | Increased `platforms` max_length from 4 to 5 |
| FFmpeg landscape crop | `app/infrastructure/clippers/ffmpeg_clipper.py` | Fixed crop filter for landscape 16:9 videos |
| Packaging telegram | `app/infrastructure/packaging/packager.py` | Added telegram to PLATFORMS and PLATFORM_TAG |
| Clip len calculation | `app/application/usecases/clips.py` | Fixed min_len and max_len average calculation |
| Storage & temp cleanups | `app/core/storage.py`, `usecases/clips.py`, `usecases/telegram_fetch.py` | `shutil.move` cross-drive safe; temp folders deleted after use |
| Frontend dashboard | `frontend/index.html` | Fixed clip count input reading, API video links, quote escaping in cards |

## Not started
- Nothing — backend + deploy pack complete. Next only when earning: Runway/Sora plugin, ElevenLabs voice, mobile app.

## Last verify
- `pytest -q` (backend/): 38 passed. Full chain + dashboard + deploy files OK.
