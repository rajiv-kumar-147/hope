# Telegram Control Bot — Command Reference

Last updated: 2026-11-07  
Source of truth: `backend/app/application/usecases/telegram_control.py`

This document covers every Telegram command, menu button, approval action, and
setting for the Hope control bot.

## 1. Who can use the bot

Only Telegram user IDs listed in `TELEGRAM_ADMIN_IDS` can run commands or tap
buttons. The bot is `@hoperajiv1bot`.

If you see:

```text
Unauthorized.
Your Telegram id: 123456789
Ask the owner to add it to TELEGRAM_ADMIN_IDS.
```

add that ID to `TELEGRAM_ADMIN_IDS` (comma-separated) and restart the app.

Every callback is also checked against the owner of the clip/job, so one admin
cannot approve another user's clip by replaying a callback.

## 2. Quick command table

| Command | Arguments | What it does | Starts a job? |
|---|---|---|---|
| `/start` | none | Shows the main menu | No |
| `/help` | none | Shows the command list | No |
| `/new` | none | Starts the movie-to-reel flow; the bot asks for a movie name | No |
| `/reel` | `[topic] [english\|hindi\|hinglish]` | Picks a fresh angle and shows a Generate / Another angle card; Hindi by default | After Generate |
| `/reels` | none | Lists recent AI-reel ideas with angle, title, provider, and status | No |
| `/ai` | `[request]` | Conversational assistant; plans, confirms, and resumes jobs | Depends |
| `/exit` | none | Leaves AI mode | No |
| `/jobs` | none | Lists the last 10 jobs | No |
| `/status` | none | Shows the latest active job and clip counts | No |
| `/cancel` | none | Cancels the latest active job | Stops a job |
| `/retry` | none | Retries the latest failed job | Yes |
| `/settings` | none | Shows your effective settings | No |
| `/set` | `<key> <value>` | Changes a setting for future jobs | No |
| `/skip` | none | Only valid while the bot is waiting for a reject reason | No |

`/skip` is not a normal top-level command. It is handled only during the reject
reason prompt.

## 3. Main menu

`/start` sends:

```text
Hope — create a reel

Movie → Reel
AI Reel (Hindi)
AI Assistant
Recent jobs
Settings
```

Menu buttons work the same as:

- `Movie → Reel` → `/new`
- `AI Reel (Hindi)` → `/reel`
- `AI Assistant` → `/ai`
- `Recent jobs` → `/jobs`
- `Settings` → `/settings`

## 4. `/new` — movie to reel

Use `/new` when you want to search the configured friend/movie source and turn a
movie into 10-15 minute full parts plus one short reel per part.

### Flow

1. Send `/new`.
2. Send a movie name, for example `Doraemon`.
3. The bot searches the configured source and sends result buttons.
4. Tap one result.
5. The bot shows the selected result and asks **Start processing?**
6. Tap **Start processing**.
7. The bot downloads the movie and cuts 10-15 minute full parts (3 by default).
8. Each full part is packaged and uploaded first; its public URL is saved.
9. A short reel is cut from each part with a real `WATCH FULL VIDEO` end-card
   scene and the uploaded part URL in its caption.
10. The bot asks you to review each reel. Approve, reject with a reason, edit,
    regenerate, or skip.
11. Approved reels are uploaded to the selected platform.

### Sending a movie file directly

You can also send a movie video/file (`.mp4`, `.mkv`, `.mov`, etc.) straight to
the bot, including a forwarded file up to Telegram's 4 GB limit. Hope:

1. Replies `Movie received … Downloading from Telegram`.
2. Downloads the file through the Telethon user session (`TG_API_ID`,
   `TG_API_HASH`, `TELEGRAM_SESSION_STRING`) because Bot API downloads are
   capped at 20 MB.
3. Saves it as a `telegram` source and queues the same sequential full-part +
   reel pipeline with your current movie settings.
4. Uses a unique series key if a sequence with that title already exists, so
   `/ai continue` works for the newly uploaded movie.

Use `/cancel` while it is downloading to stop the import. Non-video documents
are rejected with a short hint. The caption is used as the title only when it is
short; otherwise the filename is cleaned into the movie title.

### Important behaviour

- The movie name is not passed as an argument to `/new`. Send `/new` first, then
  send the name.
- The selected source result is checked for ownership and expiry.
- Starting the same source option twice is blocked while the earlier job is
  still active. Use `/status`.
- Settings are copied into the job when it starts. Changing `/set` later does
  not change an already queued or running job.
- Movie defaults are `MOVIE_CLIP_COUNT=3`, `MOVIE_CLIP_MIN=600`,
  `MOVIE_CLIP_MAX=900`, `MOVIE_REEL_SECONDS=35`. Override them with
  `/set clips`, `/set min`, `/set max`, `/set reel_seconds`,
  `/set movie_reels off`, or `/set movie_auto_upload off`.
- `/status` shows full-part upload progress and reel counts
  (awaiting/approved/published/rejected/failed) for the active or latest job.

### Viral reel treatment

- Each reel is cut from the **loudest ~35 seconds** of its part (audio-energy
  scan), not from the opening frames, so it normally lands on action or a big
  dialogue moment.
- A two-line hook (`PART 01 | WAIT FOR THE END`) is burned over the first
  ~2.4 seconds, so the reel's opening frame carries the headline.
- The thumbnail is a high-CTR yellow-outline two-line card
  (`PART 01 | FULL VIDEO IN CAPTION`).
- Captions are written with a curiosity-gap hook and a watch-the-full-video
  CTA; the uploaded part URL is appended automatically.
- AI `/reel` output gets the same title hook and two-line thumbnail.
- Facebook Reels do not accept a custom cover through the Graph API, so the
  burned-in opening frame is what the platform can use.

### Example

```text
You:  /new
Bot:  Send the movie name...
You:  Doraemon
Bot:  Results for Doraemon
      [1. Doraemon Movie ...]
You:  (tap result 1)
Bot:  Selected ...
      [Start processing] [Cancel]
You:  (tap Start processing)
Bot:  Queued <job-id>.
      Downloading and clipping now...
```

## 5. `/reel` — AI reel

`/reel` starts with a **fresh angle card**, never the same canned sentence. It
does not need a movie. Language is Hindi unless a language word is present
anywhere in the arguments.

```text
/reel                              random unused motivation angle, Hindi
/reel discipline                   random unused discipline angle, Hindi
/reel motivation english           random unused motivation angle, English
/reel trending                     random unused angle across every pillar
/reel english discipline           English
/reel finance hinglish             Hinglish
/reel अनुशासन                      Hindi
/ai reel discipline                Hindi, with an angle in the plan
```

The card shows the exact angle, pillar, hook type, language, length, and
end-card state:

```text
New AI reel angle
The 5 AM trap: waking up early without a purpose is just tiredness in disguise.
Pillar: motivation · Hook type: mistake
Language: Hindi · about 24s (4 scenes)
Full-video end card: auto from upload

[ Generate ] [ Another angle ]
```

- **Generate** starts the reel with that angle.
- **Another angle** replaces the card with the next unused angle.
- `/reels` shows recent ideas and their review status.

### Freshness

- Each angle is a specific promise, not a broad word such as "motivation".
- Recently used angles are on cooldown (`FACELESS_ANGLE_COOLDOWN_DAYS`, default
  30). Rejected angles stay blacklisted longer
  (`FACELESS_REJECTED_ANGLE_DAYS`, default 45).
- The angle bank covers motivation, discipline, finance, health, relationships,
  career, confidence, habits, and facts, with 60 custom variants per topic.
- The writer generates several scored candidates, then rejects a title/hook that
  is too similar to recent reels (`FACELESS_DEDUPE_THRESHOLD`, default 0.55).
- Even when every LLM key fails, the local fallback uses randomized title, hook,
  context, proof, action, and CTA pools, so two reels are never identical.

### Defaults

- Language: Hindi (`hi`); also accepts `english`/`en` and `hinglish`
- Niche: the topic when one is given, otherwise Hindi motivation
- Scenes: 4
- Target length: 24 seconds
- Platform: Facebook by default (subject to `/set platform`)
- Approval: required
- Angle: picked from the local bank, never a fixed default sentence

### What happens

1. An unused angle is picked and shown for confirmation.
2. 8 scored angle executions are generated (one cheap LLM call) and the best
   one is selected.
3. The script is written; if its title/hook is too similar to recent reels it is
   regenerated up to twice, then the randomized local template is used.
4. Scene images are generated.
5. Hindi voiceover is generated.
6. The reel is rendered with captions.
7. The reel is sent to Telegram for approval.
8. Approve publishes it; Reject asks for a reason and offers a rebuild with a
   new angle.

### Full-video link on AI reels

The current `/set fullurl` value is copied into the AI-reel job when it starts.
It is added to the caption as:

```text
WATCH FULL VIDEO: <url>
```

If a full URL is set, a real end-card scene is appended after the reel:

```text
WATCH FULL VIDEO
<url>
LINK IN CAPTION
```

The rendered file is checked for an audible audio stream before it is accepted.
When no full URL is set, `/set outro` still controls the simple text overlay.

AI reels are short. `/reel` and `/ai reel` do **not** generate a 10–15 minute
video; they only attach the URL you provide to the short reel. Long sequential
movie clips are handled by the movie pipeline (section 6), not by AI reels.

### Daily limit

AI reels are limited by `FACELESS_MAX_DAILY` (default `10` per user per day).
When the limit is reached, the bot replies with a limit error.

## 6. `/ai` — conversational assistant

`/ai` is a persistent natural-language mode. Intent parsing is deterministic and
does not spend tokens; free-text questions use one small Groq answer capped at
160 tokens. Jobs are never started silently: the bot shows a **Confirm** plan and
waits for the **Yes** button or a text reply such as `yes`.

```text
/ai
generate a hindi motivation reel
make a movie clip of Interstellar 10-15 min
continue the movie
```

Type `exit`, `quit`, or send `/exit` to leave AI mode. `/ai help` shows the
static help without entering the mode.

### `/ai` commands and requests

| Input | Action | LLM tokens |
|---|---|---|
| `/ai` | Turns on AI mode and shows AI_MODE_HELP | 0 |
| `/ai help` | Shows the short AI help | 0 |
| `/ai trending` | Top movies/TV from TMDB (plus YouTube when configured) | 0 |
| `/ai suggest`, `/ai recommend`, `/ai top movies` | Same as trending | 0 |
| `/ai what should i post` | Same as trending | 0 |
| `/ai start Interstellar` | Searches the movie source | 0 |
| `/ai search Interstellar` | Searches the movie source | 0 |
| `/ai movie Interstellar` | Plans a sequential movie job | 0 |
| `/ai make a movie clip of Interstellar 10-15 min` | Plans 3 full parts of 600–900s each, upload + one reel per part | 0 |
| `/ai reel discipline` | Plans a Hindi AI reel | 0 for routing |
| `/ai make a reel about discipline` | Plans a Hindi AI reel | 0 for routing |
| `/ai continue` | Plans the next full part from the latest saved sequence (default 1) | 0 |
| `/ai continue 3` | Plans the next 3 full parts (1–10; also `continue 3 parts`) | 0 |
| `/ai requests` | Shows unsupported requests saved for the advanced version | 0 |
| `/ai status`, `/ai jobs`, `/ai settings` | Runs the matching command | 0 |
| `/ai <other question>` | One small Groq answer | Up to 160 |

### Confirmation

Every plan is stored in the user state as `ai_pending` and is valid until the
user confirms, cancels, or sends a new plan. Reel plans also show the chosen
fresh angle. The bot sends:

```text
Confirm AI plan
...
[ Yes, do it ] [ Another angle ] [ Cancel ]
```

- `aiconfirm:<plan_id>` executes the plan.
- `aicancel:<plan_id>` drops the pending plan.
- `rang:<plan_id>` rerolls the reel angle and shows a new card.
- Text `yes` / `no` does the same for the pending plan.
- Text `cancel` clears the pending plan or, if none exists, cancels the active job.
- `/ai` again clears a stale pending plan.

### Movie clips and sequential progress

Movie plans always use `sequential` mode and save their position in
`MovieSequence` (keyed by Telegram user + series key). Movie defaults are
`MOVIE_CLIP_COUNT=3` full parts of `MOVIE_CLIP_MIN=600` to
`MOVIE_CLIP_MAX=900` seconds. Each request cuts the next parts, uploads each
part first, then creates one short reel per part. `/set min` and `/set max`
accept up to 900.

- The pipeline resumes from the saved `next_start`, not from the beginning.
- `/status` shows the saved position and percent when a sequence exists.
- `/ai continue` (or `continue the movie`) queues the next full part + reel.
- `/ai continue <N>` (1–10, default 1) queues the next N full parts and one
  reel per part; the count is shown in the confirmation plan.
- A finished sequence reports that the movie is complete.
- Per-part progress is stored in `movie_parts`: long upload status/URL and reel
  status/URL survive restarts. `/status` reports `full parts uploaded`,
  `reels awaiting/approved/published/rejected/failed`, and `done X/Y`.
- Retention keeps a full part while its reel is pending, awaiting review, or
  recently rejected, so Regenerate can cut a new reel from it.

Facebook publishing is routed by clip length. Clips up to
`FACEBOOK_LONG_VIDEO_SECONDS` (default 90) use Reels; longer clips use the
normal Page `/videos` endpoint and appear in the Videos section. This uses the
local file directly, so no public URL is required for Facebook. The job and
saved sequence remain if upload fails.

### AI reel plans

The plan preview shows the fresh angle, topic, language, approximate length, and
whether a full-video end card will be used. **Another angle** rerolls it before
confirmation. Confirming calls the same pipeline as `/reel` with the plan's
angle, language, scene count, seconds, and feedback. `fullurl` and `outro` apply
only when `fullurl` is set.

### Reject and rebuild

Rejecting an AI reel asks for a reason and saves it as the approval note. The
bot then offers **Rebuild with feedback**, which regenerates the reel using that
reason. Movie clips use the same rebuild flow through `reg:<clip_id>`.

### Unsupported requests

Requests that do not map to a supported action are stored in
`ai_requests` (last 20) and shown by `/ai requests`. The bot does not create a
GitHub issue automatically.

### Trending results

`/ai trending` sends buttons such as:

```text
Trending movies (TMDB)
1. Lupin (2021) — TV
2. Resident Evil (2022) — Movie
...
live · Tap a title to search the source.
```

Tapping a title starts the same friend/source search used by `/new`. It does not
download or publish automatically; you still choose a source result and confirm.

The source label can be `live`, `cache`, or `fallback`, depending on TMDB,
YouTube, cache, and the local trend fallback.

### `start` behaviour

`/ai start <movie>` searches the movie source and shows options. This is a
two-step flow:

1. Choose a source result.
2. Confirm **Start processing**.

### Free-text fallback

If no deterministic route matches, the bot sends your question to Groq with a
short system prompt and a 160-token output limit. If `GROQ_API_KEY` is missing or
the call fails, the bot replies with the `/ai` help instead.

### IMDb note

The project uses TMDB because it has a working API. IMDb does not provide an
official public API for this use case. Trending and search results therefore
come from TMDB and the configured YouTube adapter.

## 7. `/jobs`, `/status`, `/cancel`, `/retry`

### `/jobs`

Shows the **last 10 jobs** for your Telegram user ID:

```text
<job-id-prefix> <STATE> — <movie or topic> (created time)
```

It includes completed, failed, cancelled, and active jobs.

### `/status`

Shows only the latest **active** job (a job not in `COMPLETED`, `FAILED`, or
`CANCELLED`):

```text
<movie/topic>
<job-id>
State: <state>
Clips: {'AWAITING_APPROVAL': 2, 'APPROVED': 1}
Error: -
```

If there is no active job, it replies `No active job.`

### `/cancel`

Cancels the latest active job after checking ownership. The job moves to
`CANCELLED`, and queued scheduled posts for that job's clips are cancelled.

It cannot cancel a job already in `PUBLISHING`, `COMPLETED`, or `CANCELLED`.

Special context:

- If you are editing a clip, `/cancel` cancels the edit.
- If the bot is waiting for a reject reason, `/cancel` is treated like
  `/skip` for the reason prompt.

### `/retry`

Finds the latest `FAILED` job among the last 5 jobs, moves it back to `QUEUED`,
clears the error, and starts the pipeline again.

If there is no failed job, it replies `No failed job to retry.`

## 8. Clip review buttons

Each generated clip is sent with inline buttons:

| Button | Meaning |
|---|---|
| Approve | Mark the clip approved and publish it to the job's platform |
| Reject | Reject the clip and ask for a reason |
| Edit | Change title/caption/hashtags, then preview again |
| Regenerate | Create a replacement cut for the same position |
| Skip | Reject immediately without asking for a reason |

### Approve

- Only allowed while the clip is `AWAITING_APPROVAL`.
- The upload runs asynchronously.
- The bot reports the published URL or the upload error.
- Approve is idempotent; tapping it again does not publish twice.
- Real publishing requires the clip to be approved unless the API is called with
  `dry_run`.

### Reject — asks for a reason

Rejecting does **not** immediately move to the next clip. It does this:

1. Marks the clip `REJECTED`.
2. Sends:

   ```text
   Rejected — it will not be published.

   What was wrong, or what needs to change?
   Reply with a short reason.
   Send /skip to move on without a reason.
   ```

3. Waits for your next text.
4. Saves the reason in `ClipApproval.note`.
5. For movie clips, shows a **Regenerate this clip** button.
6. Sends the next clip.

Valid replies:

- Normal text, for example `Too slow and boring`: saved as the reason.
- `/skip`, `/cancel`, `skip`, or `cancel`: saves `no reason provided` and moves
  on.

The next clip is held until you reply with a reason or `/skip`. This is
intentional so the reason is not mistaken for a movie search.

### Edit

Tap **Edit** and send:

```text
title | caption | hashtags
```

Rules:

- You can send just the title: `New title`
- You can send title + caption: `New title | New caption`
- You can send all three: `New title | New caption | tag1, tag2`
- Hashtags can be comma- or space-separated; leading `#` is stripped.
- Send `/cancel` to abort the edit.
- The bot updates the clip and sends a new preview.

### Regenerate

- Creates a replacement clip with the same target length and position.
- The old clip is released/rejected.
- The new clip is sent for approval.
- It can be used from `AWAITING_APPROVAL` or from `REJECTED` if the reject
  follow-up shows the regenerate button.
- Faceless AI reels do not show a regenerate button; use `/reel` with a changed
  topic instead.

### Skip

- Immediately rejects the clip with reason `skipped`.
- Does not ask for a reason.
- Moves to the next clip.

## 9. `/settings` and `/set`

`/settings` shows the effective per-user values:

```text
clips: 3
min: 20
max: 35
lang: hinglish
platform: facebook
series:
fullurl:
subtitles: True
fulltext_outro: WATCH FULL VIDEO: LINK IN CAPTION
```

### Settings keys

| Key | Values | Default | Effect |
|---|---|---|---|
| `clips` | 1–10 | `DEFAULT_CLIP_COUNT` (3) | Number of clips per movie job |
| `min` | 3–900 | `DEFAULT_CLIP_MIN` (20) | Minimum clip length in seconds |
| `max` | 3–900 | `DEFAULT_CLIP_MAX` (35) | Maximum clip length in seconds |
| `lang` | `en`, `hi`, `hinglish` | `DEFAULT_SUBTITLE_LANG` (`hinglish`) | Subtitle language |
| `platform` | `facebook`, `instagram`, `youtube`, `tiktok`, `telegram` | `facebook` | Target platform |
| `series` | non-empty text | empty | Series name for automatic part numbering |
| `fullurl` | URL | `FULL_CLIP_URL` (usually empty) | Full-video URL added to captions |
| `outro` | text | `WATCH FULL VIDEO: LINK IN CAPTION` | End-card text burned into the clip |
| `subtitles` | `1`, `true`, `on`, `yes` = true; anything else = false | `True` | Burn subtitles |

Use `max` greater than or equal to `min`. Values above 600 are intended for
sequential long clips; `/ai movie` applies 600–900 automatically.

Examples:

```text
/set clips 2
/set min 20
/set max 35
/set lang hinglish
/set platform facebook
/set series Doraemon
/set fullurl https://example.com/full-video
/set outro WATCH FULL VIDEO: LINK IN CAPTION
/set subtitles true
```

### When settings apply

Settings are copied into a job when the job starts. Changing a setting does not
change an already queued/running job; it applies to the next job.

### Full-video URL and end card

For movie jobs, `fullurl` is added to the caption as:

```text
FULL CLIP: <url>
```

For AI reels, `fullurl` and `outro` are read when `/reel` or `/ai reel` starts.
If `fullurl` is non-empty, the URL is added to the caption and `outro` is burned
into the end card. If `fullurl` is empty, no full-video end card is added.

The end card uses `outro`. The default only says `LINK IN CAPTION`. If you want
the actual URL burned into the video, set a custom outro, but long URLs may wrap
or overflow:

```text
/set outro WATCH FULL VIDEO: https://example.com/full-video
```

AI reels do not create a 10–15 minute video; they only attach the URL you
provide. Movie jobs can create long sequential clips; the URL is still separate
from the generated footage.

### Platform availability

`/set platform` accepts all five platform values, but publishing only works when
that publisher is configured. Check:

```text
GET http://127.0.0.1:8000/healthz
```

The `publishers` section shows which platforms are ready. Instagram, YouTube,
and TikTok generally need public storage/tokens; local storage is not enough.

## 10. Job and clip lifecycle

### Job states

```text
QUEUED
  -> DOWNLOADING
  -> PROCESSING
  -> CLIPS_GENERATED
  -> AWAITING_CLIP_APPROVAL
  -> PUBLISHING
  -> COMPLETED

FAILED and CANCELLED are terminal.
FAILED can be retried with /retry.
```

### Clip states

```text
GENERATED
  -> AWAITING_APPROVAL
  -> APPROVED
  -> PUBLISHING
  -> PUBLISHED

Side states: REJECTED, REGENERATING, UPLOAD_FAILED
```

A job is completed when all clips have been handled and no publish task is still
running.

## 11. Internal callback reference

This section is for developers. Telegram inline button callback data uses:

| Callback | Meaning |
|---|---|
| `menu:movie` | Start `/new` flow |
| `menu:reel` | Show the `/reel` angle card |
| `menu:ai` | Show `/ai` help |
| `menu:jobs` | Show recent jobs |
| `menu:settings` | Show settings |
| `pick:<job_id>:<index>` | Select a friend/source result |
| `confirm:<job_id>:<index>` | Start processing a selected result |
| `cancelpick:<job_id>` | Cancel a selection |
| `aip:<index>` | Pick a trending title from `/ai` |
| `aiconfirm:<plan_id>` | Confirm and execute a pending AI plan |
| `aicancel:<plan_id>` | Drop a pending AI plan |
| `rplan:<plan_id>` | Generate the reel shown on a `/reel` angle card |
| `rang:<plan_id>` | Reroll the angle on a reel plan |
| `apv:<clip_id>` | Approve a clip |
| `rej:<clip_id>` | Reject a clip and start reason prompt |
| `edt:<clip_id>` | Start caption edit prompt |
| `reg:<clip_id>` | Regenerate a movie clip with reject feedback |
| `reb:<clip_id>` | Rebuild an AI reel with reject feedback |
| `skp:<clip_id>` | Skip a clip without a reason |

All callbacks are validated for prefix, IDs, ownership, and allowed state
transitions.

## 12. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Unauthorized` | Telegram ID not in `TELEGRAM_ADMIN_IDS` | Add the ID and restart |
| `/cancel` says `No active job` | Job already completed/failed/cancelled | Use `/jobs` |
| `/retry` says `No failed job` | No failed job in the last 5 | Check `/jobs` |
| Next clip does not arrive after Reject | Waiting for a reason or `/skip` | Reply with a reason or send `/skip` |
| Reject does not ask for a reason | Running old code | Restart the app |
| No Rebuild button after reject | Reel/movie job is not in `REJECTED` | Check `/jobs`, then retry or start a new job |
| AI says a plan expired | Pending plan was cleared or replaced | Re-send the request in AI mode |
| `/ai continue` says no sequence | Movie job has not saved progress yet | Start with `/ai movie ...` and let a clip finish |
| Long clip goes to Reels | Old config/code | Set `FACEBOOK_LONG_VIDEO_SECONDS=90` and restart |
| Long clip upload fails | Upload timeout or missing local file | Keep the file on disk, raise the timeout, or use shorter clips |
| `/ai` free-text returns help | `GROQ_API_KEY` missing or Groq failed | Set the key and restart |
| `/ai trending` is empty | TMDB key missing, no live items, or no fallback | Check `TMDB_API_KEY`, `/healthz` |
| Trending result is not the movie you expected | Friend/source search differs from TMDB metadata | Search the exact title with `/new` or `/ai start` |
| `Already queued` | Same source option already has an active job | Use `/status` or `/cancel` |
| Full URL is missing from caption | `fullurl` was empty when the job started | `/set fullurl ...`, then start a new job |
| End card says only `LINK IN CAPTION` | Default outro was used | Set `/set outro ...` |
| Upload failed | Missing publisher token, public storage, or platform error | Check `/healthz`, tokens, and public video URL |
| AI reel says daily limit reached | `FACELESS_MAX_DAILY` reached | Wait for the next day or raise the limit |
| Job stuck in DOWNLOADING/PROCESSING | Stale job reaper may not have run yet | Wait for scheduler or use `/retry` after it is marked failed |

## 13. Running and testing the bot

Windows PowerShell:

```powershell
$env:PYTHONPATH='backend'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Health check:

```text
http://127.0.0.1:8000/healthz
```

Run tests:

```powershell
$env:PYTHONPATH='backend'
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

The Telegram long-poll worker starts with the app when
`TELEGRAM_CONTROL_ENABLED=True` and the bot token is configured.
