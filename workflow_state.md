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
- Completed: committed `708a2b7`, pushed to `origin/main`, deployed to Vercel production, verified live site.

## Exact next action
- If API keys / Google OAuth are to be activated later, set them via `vercel env add <NAME> production` on `md-tanvir-hassan1/fusync-ai` and redeploy; no frontend changes needed.

## Key file paths
- frontend/index.html, frontend/app.js, frontend/styles.css
- backend/app.py, api/index.py, README.md, workflow_state.md

## Missing assets / blockers
- Vercel CLI authenticated as `tanvirhassan7242-2302`, team scope `md-tanvir-hassan1` (no scope literally named `tanvir-hassan-01`); project `md-tanvir-hassan1/fusync-ai` deployed at `https://fusync-ai-seven.vercel.app`.
- AI provider keys and Google OAuth vars are server-side env vars only (not set by this task).

## Last verified result
- Commit `708a2b7` pushed (`d34e56c..708a2b7 main -> main`). Vercel production deployment `dpl_7ShrPsguQJ4xLYyouBr7ZR7H62HN` READY at `https://fusync-ai-seven.vercel.app`.
- Live HTML: `Fusync Settings`, `Usage Limits`, `Manage Pro Pass`, `Launch on Windows Startup`, `Download Desktop` present; `settingsModal`, `AI Provider & Keys`, key placeholders, `Winter • Auto` absent.
- Live `/api/settings`: only `{active_model, launch_on_startup, onboarding_done, season_override, theme_accent}`; live `/api/v1/health`: guest limits `15 messages/24h`, `3 uploads/day`, `season.active: winter`, no `env_keys`.
- Local checks: `SMOKE_OK`, `GW_SMOKE_OK`, `PROVIDER_SMOKE_OK`, `node --check`, `compileall`, 0 missing DOM IDs; Google start URL includes `prompt=select_account`.
