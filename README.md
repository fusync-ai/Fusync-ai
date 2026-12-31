# Fusync AI

**Fusync AI** is the official Windows desktop AI assistant pre-installed on **Fusync All-in-One PCs**. It combines a Copilot-style dock with progressive Fusync ID authentication, an automatic seasonal executive UI, multi-provider AI chat, local media/file tools, safe PC actions, and Fusync AI Pro Pass licensing.

## Signature Features

### Progressive Authentication Gate
- **Instant Guest Mode:** no sign-in required to start chatting. Bound to the PC's Windows `MachineGuid` with **15 guest messages/day**.
- **Model selector:** ChatGPT, Gemini, Claude, Grok, Nova (guest text chat works across all configured providers).
- **Mandatory Fusync ID for advanced actions:** uploading/analyzing images, attaching documents (`PDF`, `DOCX`, `TXT`, `MD`, `CSV`), `"Ask about my screen"`, advanced PC automation, Pass activation, and cross-session sync trigger the **Fusync ID Sign-In / Create Account** modal with a clear explanation.
- **Real full-stack auth (`gateway_server/`):** bcrypt password hashing, 30-day HS256 JWTs, `/api/v1/auth/register`, `/api/v1/auth/login`, `/api/v1/auth/me`, plus an OAuth-ready `"Continue with Google"` hook (configure `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `.env`).
- **Automatic guest-to-user migration:** signing in links the active guest conversation to the new/existing Fusync Account and unlocks **25 messages/day + 5 uploads/day** (or linked Pro Pass limits).

### Automatic Seasonal Theme Engine
- Detects the local calendar date on startup using a Bangladesh/South Asian climate mapping:
  - **Winter** (Dec–Feb): Arctic Frost & Ice Platinum `#60A5FA` / `#E2E8F0`
  - **Spring** (Mar): Emerald Leaf & Soft Gold `#10B981` / `#F3D98B`
  - **Summer** (Apr–May): Warm Solar Champagne & Amber Gold `#E5C158` / `#F59E0B`
  - **Monsoon** (Jun–Sep): Deep Sapphire & Rain-Mist Cyan `#0284C7` / `#38BDF8`
  - **Autumn** (Oct–Nov): Golden Harvest & Warm Bronze `#D97706` / `#FBBF24`
- Applies season-specific glassmorphic accents, ambient header gradients, and subtle effects over dark obsidian `#0B0D12`.
- **Header Season Pill** (`☀ Summer • Auto`) lets you preview any season or return to `Auto-Season`.

### Desktop & AI Capabilities
- Windows 11 Copilot-style **Fusync AI** tray app; `Alt + Space` toggles the right-side dock; full-window mode from tray.
- Streaming Markdown chat with syntax-highlighted code + one-click copy; SQLite history, pinned & searchable chats.
- Multi-provider streaming (OpenAI, Gemini, Groq, OpenRouter) with automatic fallback on 429/errors.
- Drag-and-drop image analysis, document summarization, and Screen Vision (Pro).
- Safe, confirmation-gated local PC actions: specs (CPU/RAM/disk), allowlisted apps, Windows settings, local file search.
- **Launch on Windows startup** toggle in Settings.

### Usage Tiers
| Tier | Messages / 24h | Uploads / day | Screen Vision | Notes |
|---|---|---|---|---|
| Guest | 15 | 0 (login required) | Locked | Instant, MachineGuid-bound |
| Fusync ID Free | 25 | 5 | Locked | Sign in, synced to account |
| Pro Pass | 500 | 50 | Enabled | Activate key in **My Pass** |

## Project Structure

```text
Fusync AI/
  backend/               # Desktop Flask API + SQLite + providers + actions + pass keys
    app.py
    db.py
    providers.py
    actions.py
    passkeys.py
    models_catalog.py
    requirements.txt
  gateway_server/        # Fusync ID auth service (JWT + bcrypt + Google OAuth hook)
    app.py
    db.py
    auth.py
    requirements.txt
  desktop_app/           # Desktop shell, seasonal engine, gateway client
    desktop.py
    seasonal.py
    auth_client.py
  frontend/              # Obsidian executive UI + offline vendored Markdown/highlight
    index.html
    styles.css
    app.js
    vendor/
  assets/                # fusync-ai.svg and fusync-ai.ico
  data/                  # fusync_ai.db, gateway.db, jwt_secret.key (created on first run)
  desktop_main.py        # Backward-compatible shell entry point
  start_all_local.bat    # Full-stack local launcher (recommended)
  run_fusync_ai.bat      # Source launcher
  build_installer.bat    # PyInstaller OEM EXE build
  .env.example
  PASS_KEYS.md           # 5 demo Pro Pass keys
```

## Quick Start (Windows)

Double-click **`start_all_local.bat`** (or `run_fusync_ai.bat`). It creates `.venv`, installs both `backend/requirements.txt` and `gateway_server/requirements.txt`, initializes SQLite databases, and starts:

- **Desktop API:** `http://127.0.0.1:5137`
- **Fusync ID Gateway:** `http://127.0.0.1:5138`

`Alt + Space` toggles the dock. Close hides to the **Fusync AI** system tray; use **Quit Fusync AI** from the tray to exit.

## Add AI Provider Keys

Open **Settings** in the app and paste keys, or edit `.env` copied from `.env.example`:

```text
OPENAI_API_KEY=
GEMINI_API_KEY=
GROQ_API_KEY=
OPENROUTER_API_KEY=
```

Select **ChatGPT / Gemini / Claude / Grok / Nova** in the toolbar. Claude, Grok, and Nova route through OpenRouter. Automatic fallback applies if a provider is unavailable or rate-limited.

## How to Test Everything

1. **Guest text chat:** launch the app, dismiss onboarding, pick any model, and send a message immediately. Profile badge shows **Guest**; quota shows `0 / 15`.
2. **Progressive Auth Gate:** as Guest, click the paperclip (image or document), drag-and-drop a file, click **Ask about my screen**, or click **Activate Pass** in **My Pass**. Each opens the **Fusync ID** modal explaining why sign-in is required.
3. **Register / Sign in:** switch to **Create Account**, enter an email + 8+ character password, submit. The modal closes, the profile badge becomes **Verified Fusync User**, limits become `25 messages/day` and `5 uploads/day`, your active guest chat is preserved, and image/file tools now work.
4. **Pro Pass:** sign in, open **My Pass**, paste a key from `PASS_KEYS.md`, click **Activate Pass**. Badge becomes **Pro Pass** (`500 messages/day`, `50 uploads/day`) and **Ask about my screen** unlocks. **Remove Pass** returns to signed-in Free.
5. **Settings menu:** click the `⚙` gear next to the profile at the bottom-left to open **Fusync Settings** (Usage Limits, Manage Pro Pass, Theme: Light/Dark/System, Keyboard Shortcuts `Alt + Space` and `Ctrl + /`, Launch on Windows Startup, Clear Chat History, Sign Out). Seasonal detection runs silently in the background with no season pill in the header.
6. **Google OAuth hook:** with `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` configured in `.env`, **Continue with Google** redirects through the gateway's real OAuth2 flow. Without credentials it returns a clear `501` OAuth-ready message instead of a broken button.

## Vercel Cloud Deployment (Serverless)

`api/index.py` + `vercel.json` serve the complete web UI at `/` and the versioned cloud API at `/api/v1/*` with `@vercel/python`:

- `GET /api/v1/health` — seasonal theme, active model, auth & limits status
- `POST /api/v1/device/handshake` — MachineGuid-bound guest session + guest token
- `POST /api/v1/auth/register`, `/api/v1/auth/login`, `GET /api/v1/auth/me`
- `POST /api/v1/chat/stream` (alias `/api/v1/chat`) — SSE guest text chat + auth-gated media
- `POST /api/v1/pass/activate`, `/api/v1/pass/deactivate`, `/api/v1/season`, `/api/v1/models`
- `GET /download/windows` — redirects to the latest GitHub Release `Fusync-AI-Setup.exe`

Root `requirements.txt` contains **serverless-only** packages; Windows GUI deps stay in `desktop_app/requirements-desktop.txt`. On Vercel, SQLite + JWT secret are written to `/tmp/fusync_data` (override with `FUSYNC_DATA_DIR`), and tables auto-initialize on cold start.

Deploy:

```bash
npm i -g vercel
vercel login
vercel --prod --yes --scope tanvir-hassan-01
```

Set provider keys in **Vercel → Settings → Environment Variables**: `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `FREELLMAPI_KEY`, `ANTHROPIC_API_KEY`, `XAI_API_KEY`, plus optional `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` and `FUSYNC_PASS_SALT`.

The top-right **Download Desktop** CTA links to `/download/windows`.

## Packaging as a Windows EXE (OEM)

Run `build_installer.bat` to produce `dist\FusyncAI\FusyncAI.exe` (includes tray icon, frontend, assets, gateway, seasonal engine, and auth client). Deploy the `dist\FusyncAI` folder on Fusync All-in-One PC images.

## Notes / Security
- Passwords are hashed with bcrypt (`$2b$`, 12 rounds); JWT signing secret is generated once in `data/jwt_secret.key` or supplied via `FUSYNC_JWT_SECRET`.
- Guest identity uses the Windows registry `MachineGuid`.
- API keys are stored locally in SQLite settings for this single-PC desktop app.
- PC actions are allowlisted and confirmation-gated; file open/search is restricted to user folders.
