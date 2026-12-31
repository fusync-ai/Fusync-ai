# Workflow State — Fusync AI (Clean Consumer Settings Menu)

## Objective
Completely remove the old "CONFIGURATION / Settings" API-key modal (AI Provider & Keys, key inputs, primary provider dropdown, manual model boxes) so end-users never see API key/provider configuration anywhere in the UI. Replace with a clean glassmorphic **Fusync Settings** popover triggered by bottom-left `⚙` containing only Account (Usage Limits, Manage Pro Pass), Preferences (Theme Light/Dark/System, Keyboard Shortcuts `Alt + Space` / `Ctrl + /`, Launch on Windows Startup), and Data & Privacy (Clear Chat History, Sign Out when logged in). Keep `Download Desktop`, hidden season pill, real Google account picker (`prompt=select_account`), and guest upload quota > 0. Commit, push to `main`, deploy to Vercel production, verify live site.

## Completed steps
- `frontend/index.html`: deleted entire `#settingsModal` and all `sk-...`/`AIza...`/`gsk_...`/`sk-or-...` key inputs, provider selector, and manual model fields; expanded `#sidebarSettingsMenu` into structured consumer-only menu with `#menuUsageLimits`, `#usageLimitsDetail`, `#popoverUsageShort`, `#popoverMsgRemaining`, `#popoverUploadRemaining`, `#menuManagePass`, theme switcher, shortcuts (`Alt + Space`, `Ctrl + /`), `#settingLaunchStartup`, `#menuClearHistory`, `#menuSignOut`; changed `modelMeta` to "Server-managed AI • No key setup needed".
- `frontend/app.js`: removed `openSettingsModal`, `saveSettings`, key form apply/save, and `primary_provider` UI fallback; added `saveStartupPreference`, usage-remaining popover rendering, `menuUsageLimits` expand toggle, `Ctrl + /` shortcut, hide `menuSignOut` for guests, and fixed `isGuest` TDZ in `applyIdentity`.
- `frontend/styles.css`: removed settings-modal/provider-block CSS and dead light-theme selectors; restyled `#sidebarSettingsMenu` as balanced glassmorphic popover using theme variables (works in Light / Dark / System).
- `backend/app.py`: `SAFE_SETTING_KEYS` limited to `launch_on_startup`, `onboarding_done`, `theme_accent`, `season_override`, `active_model`; removed `_mask_key`, `KEY_SETTING_NAMES`, `*_masked` / `*_set` responses and key writes from `/api/settings`; provider keys now come only from server env vars.
- `api/index.py`: removed `env_keys` from `/api/v1/health` and unused `ENV_KEY_MAP` import.
- `README.md`: updated settings/season pill documentation.
- Local checks: `node --check frontend/app.js`, `python -m compileall`, ID consistency check (0 missing), `fusync_smoke.py` (`SMOKE_OK` incl. no key fields in HTML/API), `fusync_gw_smoke.py` (`GW_SMOKE_OK`), `fusync_provider_smoke.py` (`PROVIDER_SMOKE_OK`).

## Current step
- Commit, push to `origin/main`, and deploy production on Vercel.

## Exact next action
- `git add . && git commit -m "Remove API key settings UI and replace with clean user settings menu"` (PowerShell: separate commands with `;`), `git push origin main`, then `vercel --prod --yes` and verify live HTML/API has no key fields.

## Key file paths
- frontend/index.html, frontend/app.js, frontend/styles.css
- backend/app.py, api/index.py, README.md, workflow_state.md

## Missing assets / blockers
- Vercel CLI authenticated as `tanvirhassan7242-2302`, team scope `md-tanvir-hassan1` (no scope literally named `tanvir-hassan-01`); project `md-tanvir-hassan1/fusync-ai` deployed at `https://fusync-ai-seven.vercel.app`.
- AI provider keys and Google OAuth vars are server-side env vars only (not set by this task).

## Last verified result
- `SMOKE_OK`, `GW_SMOKE_OK`, `PROVIDER_SMOKE_OK`; guest limits `15 messages/24h`, `3 uploads/day`; Google start URL includes `prompt=select_account`; `/api/settings` returns only consumer keys and ignores POSTed API keys.
