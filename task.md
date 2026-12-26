# task.md — active tracker (read this first, ~30 lines)

## Now (all modules + deploy done ✅)
- [x] Module 3: prompts + video gen (6 tests)
- [x] Module 4: smart clipper (3 tests)
- [x] Module 5: auto packaging (3 tests)
- [x] Module 6: publisher + scheduler (7 tests)
- [x] Publisher endpoint audit vs official docs (FB/IG/YT/TikTok/TG) — 5 fixes
- [x] Module 7: analytics (4 tests)
- [x] Deploy pack: `Dockerfile` + `render.yaml` + `frontend/index.html` (4 tests) — full `pytest -q` 38 passed
- [x] Full repo audit fixes: TG_API_ID setting, Dockerfile frontend bundle, 5-plat publish, FFmpeg landscape crop, packaging telegram, temp cleanup (38 tests)
- [x] Live credentials wired: Neon DB, Upstash Redis, TMDB, YouTube, Groq, Telegram Bot, Supabase S3 storage
- [ ] Remaining optional keys: TG_API_ID/HASH (my.telegram.org), Pexels, Gemini
- [ ] Go live: Render Blueprint deploy, UptimeRobot ping `/healthz`, open dashboard
- [x] Update `implementation_status.md` + this file

## Next (not now)
- Telegram MTProto login (TG_API_ID / TG_API_HASH) if downloading >20MB videos via Telethon
- Social platform OAuth tokens (YouTube, TikTok, Meta) when publishing live

## Done log (last 5)
- 2026-12-11: Reel variety deployed `a780737` — 72-angle bank, 60 custom variants/topic, 30/45-day angle cooldown, `reel_ideas` memory, 8-candidate ideation, similarity gate, randomised template fallback, `/reel` angle card + `/reels`; 10-run no-repeat tests pass.
- 2026-10-04: Supabase S3 storage connected & verified (public HTTP 200 upload/read), TMDB verified (HTTP 200)
- 2026-10-04: Full repo audit & fixes (TG_API_ID, Dockerfile, publish 5-plat, FFmpeg, packaging, temp cleanups; 38 tests passed)
- 2026-09-23: Week 1 fix (paths/tests/env) verified
- 2026-09-23: Week 1 smoke (health/trending/sources/upload/telegram/jobs)

## Rules
- Small diffs only. No new pip deps without asking.
- Run from `Hope/` root: `uvicorn app.main:app --reload --app-dir backend`
- Canonical data: `Hope/data/` (never `backend/data/`).
