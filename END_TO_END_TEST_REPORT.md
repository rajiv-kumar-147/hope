# Hope — End-to-End Test Report

Date: 2026-11-06
Environment: Windows 11, Python 3.12 (` .venv `), local media storage,
Neon Postgres configured, Facebook Page **Entertainment Adda**.

## 1. Facebook live publishes (verified)

| Item | Result |
|---|---|
| Full clip (10 min / 600 s) | Video id `1893926258686619`, `https://www.facebook.com/reel/1893926258686619/`, status ready |
| Reel (25 s, Hinglish subs + outro) | Video id `1586669673142767`, `https://www.facebook.com/reel/1586669673142767/` |
| Caption link normalization | Graph returned `/reel/...`; updated live to the absolute URL via Graph `POST` |
| Earlier good post | `1775527067085145` |

Notes:
- The full clip is 48.6 MB and uploaded within the 600 s Facebook timeout.
- Hinglish subtitles and the 3 s outro were verified by extracting frames.
- Groq romanization uses `qwen/qwen3.8-27b`; `llama-3.1-8b-instant` returned 404
  and `gpt-oss-20b` returned empty/reasoning-only content.

## 2. Automated tests

Command (project venv):

```
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

Result: **43 passed** in ~300 s.

Coverage added for this change:
- Series auto-numbering: `1,2`, idempotent reserve, release reuse, manual
  override conflict, locked series.
- Job transitions: invalid `DOWNLOADING → COMPLETED` rejected; valid path to
  `AWAITING_CLIP_APPROVAL`.
- Approval transitions: approve → publishing → published; duplicate approve is
  a no-op; reject after publish rejected.
- Publish gate: real upload without approval is rejected with
  `clip not approved`; approving unblocks the same clip.
- Telegram control: non-admin denied, admin allowed, duplicate `update_id`
  ignored.

## 3. Telegram control bot

- Bot: `@hoperajiv1bot` (id `8729532398`), no webhook, long polling.
- Allowed user id: `7906030548`.
- `getMe` succeeds and `TELEGRAM_ADMIN_IDS` parses correctly.
- A test `sendMessage` returned **`chat not found`**: the owner has not opened a
  chat with `@hoperajiv1bot` yet. Telegram blocks bot-initiated DMs until the
  user presses Start.
- Required manual step: open `https://t.me/hoperajiv1bot` and send `/start`.

## 4. Remaining risks / limitations

1. Instagram/YouTube remain blocked because public storage is paused.
2. Friend-bot content is third-party; publish only authorized content.
3. A restart mid-download leaves the friend `Job` in a state where `/retry`
   cannot re-select the same option; start a new `/new` job.
4. The AI-generated-content label is deferred by the owner.
5. `render.env` is gitignored; keep secrets in Render env vars.

## 5. Faceless AI reel pipeline (2026-11-06)

Unit/integration:
- `backend/tests/test_faceless.py` (3 tests, ffmpeg required):
  3 scenes -> fake script/images/voice -> real `assemble_reel` -> `Clip` +
  `ClipApproval(AWAITING_APPROVAL)` + `video_url` under `/media/`.
- Script template fallback test when no LLM keys are configured.
- Full suite: `46 passed` in 371s (`.venv\Scripts\python.exe -m pytest
  backend\tests -q`).

Live provider run (real Groq, temporary SQLite + local storage):
- Google Trends RSS returned seeds (e.g. `kerala psc`).
- Groq `openai/gpt-oss-120b` produced a 3-scene English script ("Why is the
  ocean salty?"); narration was sanitized (replacement chars / smart dashes).
- No Pexels/Unsplash key -> color-card images; no TTS key -> silent audio.
- Reel rendered as 360x640 H.264 + AAC, 9:16, with short on-screen captions
  and reached `AWAITING_CLIP_APPROVAL`.
- Verified frame shows the full caption (`Why is the ocean salty?`) with no
  truncation; `ffprobe` shows h264 360x640 + aac.

To make production-quality reels:
1. Add `PEXELS_API_KEY` or `UNSPLASH_ACCESS_KEY` (images).
2. Add `ELEVENLABS_API_KEY` or `SARVAM_API_KEY` (voice).
3. Replace the leaked `GEMINI_API_KEY`; Groq works now.
4. Optionally add `STABILITY_API_KEY` for original music.

Follow-up live run (auto-trend, no topic): Google Trends seeds -> Groq title
"Turn Failure into Fuel" -> keyless Pollinations AI images for some scenes +
color-card fallback for the rest -> silent audio -> 360x640 reel. The extracted
frame shows a cinematic mountain/silhouette image with the short caption
"Turn setbacks into fuel". Pollinations is free but rate-limited (402/429);
the provider retries once, then falls back to a color card.

Real-provider live run (2026-11-06): topic "why your brain needs boredom",
4 scenes, Groq `openai/gpt-oss-120b` script, Stability `core` images (all four
scenes), ElevenLabs `jUrIrhDMRD2stVP0y1yj` (Vikram, Indian English) voice,
music disabled. Output: 720x1280 H.264 + AAC, 58.7s, 1.75 MB, clean yellow
captions, voice mean -22 dB / peak -5.5 dB, job `AWAITING_CLIP_APPROVAL`.
Inspected frames at 1s/8s/16s; scene images and captions looked production
ready. Stability audio works but costs ~47 credits per 12s, so
`MUSIC_ENABLED=False` by default. Groq keys 1-2 returned 401; key 3 works.
Leonardo key 3 has 3 API credits, key 2 has 2; Stability is primary.

Additional keys verified (2026-11-06): Cohere `command-r-plus-08-2024`,
Unsplash random-photo search, and Stability `core` image generation all
return 200. AssemblyAI, Replicate, and Voyage keys authenticate and are
stored, but the current faceless path does not need them. Cerebras keys
authenticate for `/models` but chat returns 402 Payment Required, so they
are not in `SCRIPT_PROVIDERS`.
