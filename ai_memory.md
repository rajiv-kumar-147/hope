# ai_memory.md — facts for AI (don't guess, verify)

## Project
- `Hope`: Trend→Prompt→AI video→Clips→Publish. FREE-first. Spec: `myidea.md`.
- Backend: FastAPI single service (`backend/app/`), SQLite dev / Neon prod, local disk / R2.

## Read-first map (token-light: read only what's needed)
- Spec: `myidea.md` (§5 Module 3 for prompts/video, §7 schema, §8 API)
- Status: `implementation_status.md` | Tasks: `task.md`
- API: `backend/app/main.py`, `backend/app/api/v1/*.py`, `deps.py`
- Logic: `backend/app/application/usecases/*.py`
- Models: `backend/app/infrastructure/db_models.py`
- Infra: `backend/app/infrastructure/movies/*.py`, `llm/*.py`, `generators/*.py`, `clippers/*.py`, `packaging/packager.py`, `publishers/*.py`, `analytics/fetchers.py`
- Core: `backend/app/core/config.py` (PROJECT_ROOT-anchored), `db.py`, `storage.py`, `cache.py`

## Conventions (must follow)
- Envelope: `{success, data, error:{code,message}}` via `deps.ok/fail`.
- Clean arch: `api → application → domain ← infrastructure`. Domain has no infra imports.
- No crash on missing keys: return `[]`/fallback/template + clear `*_failed`/`not_configured` message.
- Jobs resumable via `jobs.{status,progress,checkpoint}`; never restart from 0.
- Free limits: 720p, ≤30s video, ≤5 clips, 1 job at a time.

## Run / verify
- Root: `C:\Users\rk170\Desktop\Hope`. API: `uvicorn app.main:app --reload --app-dir backend`
- Dashboard: `GET /` (serves `frontend/index.html`); API base editable in-page.
- Deploy: Render Blueprint (`render.yaml` + `Dockerfile`); prod needs Neon `DATABASE_URL` + R2 keys (free disk is ephemeral).
- Tests: `pytest -q` in `backend/` (uses tmp SQLite, never dev DB).
- After edit: run `pytest -q`, update `implementation_status.md` + `task.md`.

## Anti-hallucination
- Before claiming a file/endpoint exists: `glob`/`read` it first.
- Before adding a dep: check `backend/requirements.txt` (prefer stdlib + httpx).
- Never commit secrets (`.env`, `*.session`). Template only: `.env.example`.
