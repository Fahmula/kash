# Kash: Progress Log

Chronological record of what was built, what changed, and what is next. Task IDs match `docs/PROJECT_PLAN.md`.

---

## Phase 0: Discovery & Plan (2026-09-28) — done
- Reviewed the UI concept image (`reference image/`) and comparable finance apps for features and layout.
- Wrote the documentation suite: PROJECT_PLAN, FEATURES, ARCHITECTURE, DATA_MODEL, DECISIONS, PROGRESS, TESTING.
- Created `.gitignore` and `.env.example`.

## Phase 1: Foundation (2026-09-28) — done
- `pyproject.toml` (FastAPI, Jinja2, Pydantic v2, SQLAlchemy 2 async, Alembic, httpx, cryptography), Python 3.13 venv.
- Vendored HTMX, Tailwind, DaisyUI into `src/kash/web/static/`; custom `app.css`.
- Pydantic domain models (`domain/models.py`) with strict `Decimal` money; repository protocols (`domain/protocols.py`).
- Dockerfile, `docker-compose.yml`, `/healthz` and `/readyz`.

## Phase 2: UI Shell & Screens (2026-09-28) — done
- Responsive layout: mobile bottom nav (Dashboard, Bills, Budget, Accounts, More), desktop sidebar.
- Screens: Dashboard, Accounts, Transactions (HTMX live search), Bills, Budget, Goals, More, Categories, Rules, Reports, Settings.
- Built against an in-memory demo data provider at first (removed in Phase 5.5).

## Phase 3: Database & Ledger (2026-09-28) — done
- SQLAlchemy async models, SQLite/PostgreSQL support, Alembic initial migration (upgrade/downgrade tested).
- Ledger logic (`services/ledger.py`): net worth, cash flow with transfer exclusion, running balances, split validation, budget progress, transfer detection.
- SQL repositories and `DatabaseDataProvider`.

## Phase 4: Categories & Rules (2026-09-28) — done
- Rules engine: text, number, and date operators; nested and/or groups; accent/case-insensitive matching; regex guards; actions (category, description, merchant, notes, ignore, transfer).
- Rule preview (matched/changed counts, before/after), default categories and rules, Categorization vs. Matching rules tabs, click-to-edit.

## Phase 5: Bank Sync (2026-09-28) — done
- `BankProvider` protocol; SimpleFIN provider (setup-token claim, 24/day rate-limit guard, 90-day windows, investment detection).
- `BankSyncService`: account reconciliation, dedup by external id and fingerprint, pending→posted, rules on import, bill-detection hook.
- AES-256-GCM credential encryption; Connections UI; per-account include/exclude; DB auto-init and default seeding; dynamic dashboard, budget, and reports.
- 97 tests passing at the end of the phase.

## Phase 5.5: Cleanup (2026-09-28) — done
Removed everything fake and fixed bugs found in a full code review.

**Removed**
- In-memory demo provider, `DATA_PROVIDER` setting, `/demo/clear`, and all "clear demo" buttons and banners.
- Mock bank option in the Connections modal (the fake provider now lives in `tests/fakes.py` for tests only).
- Hardcoded name "Alex", fake notification dot, decorative sparkline, placeholder donut slices, always-0% trend numbers, hardcoded bill names/icons, non-functional currency/locale selects and backup buttons.

**Fixed**
- Linked-account balances were double-counted (bank balance plus imported transactions). Bank balance is now authoritative for linked accounts (ADR-009). Existing balances correct themselves on the next sync.
- Excluding an account from sync deleted its transaction history. It now only hides it.
- Category hide and delete buttons called routes that did not exist; renaming a group created a new group; "Reset and reapply" did not reset rules; moving rules with equal priority did nothing.
- Names with apostrophes (e.g. "Trader Joe's") broke the edit/detail buttons; all such values are now JSON-escaped.
- Error messages in redirects were not URL-encoded; `redirect_url` allowed redirects to other sites.
- Bills page said "next 7 days" but showed 14; budget card showed bank balance as "remaining"; reports showed current-month totals for months with no data; month views silently capped at 1,000–2,000 transactions.
- Numeric rule conditions with a non-number value compared against 0.

**Changed / added**
- `web/router.py` split into `web/routes/*` modules and `web/deps.py`.
- Rules engine rewritten with the same public API; rejects nested-quantifier regexes like `(a+)+`.
- Dashboard deltas compare month-to-date with the same span last month.
- `OWNER_NAME` setting for the greeting; single owner id in `src/kash/owner.py` (ADR-010).
- Transactions CSV export (`/transactions/export.csv`), next-due-date field on manual bills, global error banner, MIT `LICENSE`.
- Tests run against a fresh temporary SQLite DB per test; 105 passing.

**Follow-up fixes**
- Transfers no longer count as income or spending (ADR-011): transfer categories are flagged, transfer legs are paired automatically after sync and on "apply all rules", and the transaction modal has a "Transfer between my accounts" checkbox.
- Dashboard: period selector (this month, last month, last 3 months) on web and mobile, replacing the link to Reports; income/expense/surplus cards link to the matching transactions; recent transactions open the detail modal (category, transfer flag, create rule); net worth removed from the balance card.
- Transaction modal moved to `components/tx_modal.html`; its "create rule" section now opens (duplicate element ids) and "apply to existing" re-categorizes all matches.
- Transactions page accepts `start`/`end` date filters; budget progress queries only the current month.
- Bank Synchronization card removed from Settings (managed under Accounts).
- Alembic `env.py` URL priority fixed so the migration test uses its own database.
- Income is split into Salary (Income-group categories) and Other (uncategorized money in); money in under a spending category is a refund that reduces spending (dashboard, reports, budgets). `?type=earned|other_income` transaction filters.
- Default rules: Zelle/Cash App/Venmo/Xoom moved out of Transfers; outgoing payments go to a new "Person to Person" category (added to existing installs on "Reset and reapply").
- Dashboard: month navigation like Reports (arrows + month list) replaces the preset periods; only Total Banking Balance is shown (no investments, debt, or net worth).
- Budgets: click a budget to edit or remove it; budgets carry forward to later months until changed.
- Dashboard Income card is a single number again (Salary/Other breakdown stays on Reports). New "needs a category" nudges: a banner with the month's uncategorized transactions and a "deposits need a category" link on the Income card. Transactions has an "Uncategorized" category filter (`?category_id=none`), and search keeps filters that came from dashboard links.
- Transactions table: fixed layout so long descriptions truncate instead of hiding the Amount column; card list below 1024px.
- Transaction modal: "Add to existing rule" alongside "New rule". The match text becomes an extra "or" alternative on the chosen rule (multi-condition "and" rules are kept together as a group); only the new alternative is applied to history. 126 tests passing.
- Found: templates use Tailwind 3 classes but the vendored `tailwind.min.css` is Tailwind 2.2.19 (with a few colors shimmed in `app.css`), so ~100 utilities (e.g. `text-[11px]`, many hover/amber/rose shades, opacity modifiers, `shrink-0`) did nothing.
- Fixed (TASK-P55-14): Tailwind 3 build from the templates via `scripts/build_css.sh` (32 KB instead of 2.9 MB); `app.css` color shims removed; CSS order is DaisyUI → Tailwind → app.css. Small text, hover states, and tinted backgrounds now render as designed. 128 tests passing.

## Phase 6: Automatic Bill Detection (2026-09-29) — done
- Merchant normalization, cadence detection, confidence scoring with reasons (`services/bills/detection.py`).
- Review list on Bills: "Scan history", Add Bill (with optional name/amount edits), "Not a bill"; runs automatically after every bank sync.
- Payment matching and rolling due dates: paid / missed / price changed, "Mark paid", one upcoming due date per bill.
- Bills can be edited, paused, archived, or deleted; manual bills can say which merchant pays them.
- Default "Recurring Payment Match" rule now uses the keys the matcher reads (25% amount tolerance; window by frequency).
- No schema changes (existing tables `bill_detection_candidates`, `bill_dismissals`, `bill_occurrences` are used as they were).
- Monthly bills progress card on Bills: paid so far, left to pay, overdue, and each due date this month (`month_progress` in `services/bills/service.py`). 162 tests passing.
- Fixed: bills added from detection start at their next due date, so the payment just made (e.g. this month's) was never recorded and the progress card and "Paid" lines stayed empty. `refresh_bills` now looks one period back for a bill with no paid/missed history and records that payment as paid (linked to the transaction); nothing is marked missed if there isn't one. Existing bills are corrected on the next Bills page load or sync. Removed duplicate `bills-1.html` and `tailwind.min-1.css`. 164 tests passing.

## Phase 7: Reports (2026-09-29)
- `TASK-P7-02` (recurring income/transfers) dropped: Bills cover it. A prototype was built and removed before commit; its 8 unused columns remain on `recurring_transactions` in the dev database (nullable/defaulted, harmless).
- Removed two test transactions from the dev database (a 1970-01-01 card hold and "Phone Test Coffee"); backup at `data/kash.db.bak-2026-09-29-before-test-cleanup`. The 1970 date came from SimpleFIN pending items with `posted: 0` (separate fix).
- `TASK-P7-03`: Reports take a date range (presets or custom `start`/`end`); `?period=YYYY-MM` still works with the month arrows. New "Income vs. Expenses" by month (CSS bars, monthly totals table) and "Net Worth" over time (server-rendered SVG, weekly points up to ~3 months, month ends beyond). Cards and category links open Transactions for the same range.
- New `balance_snapshots` table (one row per account per day), saved on Dashboard/Reports visits and after every sync. Net worth on a past day = the nearest later snapshot (or today's balance) minus the transactions in between (ADR-014).
- Fixed the `arrow-left-right` icon (it drew a mountain), used by the Transfers category and Rules.
- 170 tests passing.

## Phase 7: Settings (2026-09-29)
- `TASK-P7-06`: Settings → Display saves currency, number/date format and theme in `user_settings` (the row existed but was unused). One formatter (`services/formatting.py`) is used by all templates (61 hardcoded `$` amounts and ~25 date formats replaced), the transaction modal (`Intl.NumberFormat`), and bill/rule explanations. Month names stay English. No exchange rates: one display currency.
- Dark mode was unreadable (dark cards, dark text, light page). `app.css` now re-maps the light Tailwind colors the templates use under `[data-theme="dark"]` (ADR-015); every page checked on mobile in both themes. Theme is rendered by the server (no flash); "Follow system" uses `prefers-color-scheme`; the sidebar switch saves via `POST /settings/theme` instead of localStorage.
- `test_settings.py` also fails if a template hardcodes `${{`. 176 tests passing.
- ~~Known issue: dark mode did not look right on the owner's phone~~ — resolved 2026-09-29: it worked after clearing the browser cache (the phone kept the old stylesheet); versioned static URLs now prevent this.
- Fixed: Budget's ring counted spending in categories without a budget against the budgeted total (683% with only Groceries budgeted; now 63%, matching the dashboard). Unbudgeted spending is shown on its own line. The ring's track follows the theme.

## Phase 8: Login, Docker, scheduled sync (2026-09-29)
- `TASK-P8-01` (one account per instance; you and your brother each run your own): first visit shows "Create your account" (optional `SETUP_TOKEN`), then login/logout (sidebar and More), password change in Settings. Argon2id, signed HttpOnly/SameSite=Lax session cookie (7 days) that dies when the password or `SECRET_KEY` changes, same-origin check on all form posts, 5 failed logins per 15 min per client. Older installs' placeholder owner password counts as "no account yet", so existing databases go to setup instead of being locked out.
- `TASK-P8-04` (part): Dockerfile gets tzdata and `--proxy-headers`; compose takes secrets from `.env` (refuses to start without `SECRET_KEY`, `DATA_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`), no published database port, schedule and time zone settings; `.dockerignore`; `docs/DEPLOYMENT.md`. Production refuses an example or short `SECRET_KEY`.
- Automatic bank sync (`services/scheduler.py`) at fixed hours in a time zone (DST-safe), syncing every active connection like the Sync button and saving balance snapshots. Off unless `SYNC_SCHEDULE_HOURS` is set (Docker default: every 4 hours).
- Not verified: Docker build and PostgreSQL (no Docker on the dev machine). 190 tests passing.

## Phase 8: Unraid plan, automatic migrations (2026-09-29)
- Owner verified the Docker deployment on a real server. New Phase 8 tasks for running on Unraid: P8-02 CI + public image on ghcr.io (repo stays private), P8-07 Unraid template and bind mounts, P8-09 sync settings in the app, P8-10 name at signup.
- `TASK-P8-08`: migrations moved from `migrations/` to `src/kash/db/migrations/` (they were not in the Docker image). Startup now runs Alembic instead of `create_all`: empty database -> all migrations; existing database without Alembic history -> missing tables created, then stamped at head; otherwise upgrade. In-memory SQLite (tests) still uses `create_all`. Checked on a copy of the dev database (stamped, data intact). Not yet run on PostgreSQL.
- New migration workflow: change a model, run `alembic revision --autogenerate -m "..."`, review, commit; `test_models_match_the_migrations` fails if one is missing. 194 tests passing.

## Phase 8: CI and published image (2026-09-29)
- `TASK-P8-02`: GitHub Actions workflow (`.github/workflows/ci.yml`): lint, tests with coverage (91%), informational mypy; on `main` after tests pass, the image is built (linux/amd64, layer cache) and pushed to `ghcr.io/fahmula/kash:latest` and `:sha-<commit>`. `docker-compose.yml` now names that image (build still possible with `--build`). One manual step after the first run: set the package to public.

## Phase 8: Unraid (2026-09-29)
- `TASK-P8-07`: Unraid templates for Kash and its Postgres (`unraid/`), installed by copying them to the flash drive (the repo is private, so no template URL). Database settings can be separate `POSTGRES_*` fields; the URL is built with the password escaped, `DATABASE_URL` still wins. The image now defaults to production, the 4-hour sync and America/New_York, so the template only needs the database fields and secrets. Compose uses the `POSTGRES_*` fields too; its database stays in the named volume unless `KASH_DB_PATH` is set (so existing installs keep their data).
- CI: first run failed to start (`astral-sh/setup-uv` has no `v10` tag); pinned to `v10.2.0`.

## Phase 8: Sync settings in the app (2026-09-29)
- `TASK-P8-09`: Settings → Bank sync (automatic on/off, interval, time zone, next sync, last sync per connection). First schema change through the new migrations (0003: three nullable `user_settings` columns; empty = use `SYNC_*` env). The scheduler always runs, re-reads the settings and is woken on save.
- Fixed a P8-08 bug found here: older databases were stamped at *head*, which would have skipped every later migration (0003's columns would never be added). They are now stamped at the revision they match (0002 if `balance_snapshots` exists, else 0001) and then upgraded. Deployed instances were stamped when 0002 was head, so they upgrade correctly. The test now builds old databases from the real old migrations instead of today's models.
- 199 tests passing.

## Phase 8: Name at signup (2026-09-29)
- `TASK-P8-10`: "Create your account" asks for your name; Settings → Your name changes it (the old read-only "Instance" card is gone). Stored on `users.display_name` (migration 0004) and read by the login middleware on each request. `OWNER_NAME` removed; an install that used it shows the plain greeting until a name is saved in Settings.
- 199 tests passing.

## Phase 8: Password reset (2026-09-29)
- `TASK-P8-06`: `python -m kash.reset_password` (`src/kash/reset_password.py`), using the container's database settings: prints the login email, asks for the new password twice, `--email` to change the email, `--password-stdin` for scripts. Refuses short passwords and instances without an account. Resetting logs out every session (they are signed with the password hash). Documented in `docs/DEPLOYMENT.md` for Unraid's container console and compose.
- Workflow change: feature work now goes on a branch with one pull request per feature set (`phase8/account`, PR #1); only merges to `main` publish an image.
- 205 tests passing.

## Fix: fresh PostgreSQL installs (2026-09-29)
- The first Unraid install (new, empty Postgres) crashed on start: migration 0001, generated on SQLite, gave `categories.is_transfer` the default `0`, which PostgreSQL rejects for a boolean. Earlier Postgres installs worked only because they were created by `create_all`. Changed to `sa.false()` (same schema on SQLite; no Postgres database can have run the old version, and the failed attempt rolled back).
- Nothing had ever tested Postgres. The suite now also runs on PostgreSQL (`KASH_TEST_POSTGRES_URL`, schema wiped per test) and CI has a `test-postgres` job (postgres:16); the image is only published when both pass. Checked locally on PostgreSQL 16.2: 205/205 tests, migrated schema == models, an 0002-era install stamps and upgrades to 0004 with data kept.

## Fix: stale CSS after updates (2026-09-29)
- Browsers could keep an old `app.css` / `tailwind.min.css` after an update (the owner's phone showed the old, broken dark mode until its cache was cleared). Templates now link `static_url("css/app.css")` -> `/static/css/app.css?v=<8-hex hash of the file>` (`web/static_files.py`): the URL changes only when the file does, recomputed when its modification time changes. No build argument needed. 209 tests passing.

## Mobile dashboard cards (2026-09-29)
- Removed "net cash flow" under Total Banking Balance (the Surplus/Deficit pill shows it). Instead, like the reference design, the balance card (mobile and desktop) shows the change since the end of last month ("↑ $235.83 (54.7%) this month") and a trend line of the daily banking balance (`balance_series` in `services/reports.py`, from transactions and snapshots); red when down. A past month shows its closing balance ("· Aug 31") and its own change.
- Income and Expenses cards show the amount with a ⌄ to expand: % vs the compared period, last month's amount (same days; a past month names the month), Salary/Other for income, refunds, spending before refunds and the top category for expenses. The "deposits need a category" nudge stays visible. Native `<details>`, no JavaScript. `DashboardSummary` gains `compare_income`/`compare_expenses`. 212 tests passing.

## Fix: bank sync after a network blip (2026-09-29)
- Reported on Unraid: "Temporary failure in name resolution" (the container's DNS) on scheduled and manual syncs, fixed only by a restart.
- Kash made it worse: any network error set the connection to `ERROR`, and the scheduler only synced `ACTIVE` connections, so one DNS blip stopped automatic sync until a manual sync succeeded. The scheduler now also retries `ERROR` connections (still skips paused and needs-new-token ones).
- SimpleFIN requests retry failures to connect (DNS/connection, never reached SimpleFIN, so no quota used) after 2, 5 and 15 s; read timeouts are not retried (could be counted twice).
- `docs/DEPLOYMENT.md`: diagnosing container DNS on Unraid and setting `--dns` for the container.

## Phase 9: AI categorization, phase A (2026-09-29)
- Plan in `docs/AI_PLAN.md` (AI only for transactions rules can't categorize; ambiguous payments never sent; suggestions before any auto-apply; rules only on the user's click). Defaults chosen: past examples in prompts on, ambiguous never sent, auto-apply Never, 500/month, Gemini via its OpenAI-compatible endpoint.
- Phase A (foundation, nothing sent yet): Settings → AI categorization (off by default): provider (OpenAI, Google Gemini, OpenRouter, Ollama, OpenAI-compatible), model (list filled by Test connection), address for local/compatible servers, API key (AES-GCM encrypted, only the last 4 characters shown, empty field keeps it, Remove), auto-apply level (Never / very sure / fairly sure), monthly limit. Only a complete setup can be switched on.
- `services/ai/providers.py`: presets + one `httpx` client for OpenAI-style APIs (`/models`, `/chat/completions` with JSON output), no redirects, plain-language errors that name the server and quote its reason (e.g. "openrouter.ai rejected the API key (401: User not found.)"), with the key removed, and a hint when the key belongs to another provider (`sk-or-…` → OpenRouter, `AIza…` → Gemini). OpenRouter preset added after testing with it locally. Test connection lists models and asks the model for `{"ok": true}`, shown inline.
- Migration 0005 (7 nullable/defaulted `user_settings` columns). Autogenerate again produced the SQLite-only `sa.text('0')` boolean default; written as `sa.false()` (Postgres CI would catch it now).
- 235 tests passing.

## Phase 9: AI categorization, phase B (2026-09-29, on branch `feature/ai-categorization`)
- Suggestions only; nothing is applied without a click. `/ai/review` (More → AI suggestions when AI is on): counts, "Categorize N merchants with AI" (up to 50 per click, within the monthly limit), "See what will be sent" (the exact request, nothing sent), suggestion cards per merchant (Likely/Unsure, reason, category dropdown, Accept/Skip), "Needs your review" for ambiguous payments (opens the transaction pop-up), recent AI activity.
- Pipeline (`services/ai/categorize.py`): eligible = uncategorized, posted, not ignored, not a transfer, amount ≠ 0, active account, never sent; exclusion list set aside; grouped by merchant + direction (the owner's 61 uncategorized transactions → 24 groups); batches of 25; replies checked (unknown codes, low confidence < 0.5 or bad values → "unknown"); one suggestion row per transaction, so nothing is sent twice; failed batches are retried next time.
- What is sent (`services/ai/prompt.py`): descriptions/merchant with 4+ digit runs as "#", direction, rounded amount, account type, month, count; category names as codes (not hidden, not "treat as transfer"); up to 30 "merchant → category" examples from the user's history.
- Exclusion list (`services/ai/exclusions.py`): rules with `rule_type="ai_exclusion"` (person-to-person payments; transfers, deposits and cash), seeded once per install. Found and fixed: import and "apply all rules" run every active rule, and "Reset to defaults" deleted all rules, which would have removed the list for good; both now leave exclusion rules alone.
- Migration 0006 (`ai_suggestions`, `ai_runs`, `user_settings.ai_exclusions_seeded`). Autogenerate produced `sa.text('0')` a third time; a test now fails on that pattern in any migration.
- Categorization requests get 90 s (Test connection keeps 20 s). 260 tests passing.

## Household logins (2026-10-05)
- Several people log in to the same household (ADR-019). Settings → People (owner only): "Invite someone" (name, email) makes a one-time link valid for 7 days, shown once with Copy; the person opens `/join/<token>`, sets their name and password and is logged in. Pending invites show "Invited · until …" / "Invite expired" with "New link"; people who joined have "Password link" (for a forgotten password) and Remove. Others see the list and "Only <owner> can add or remove people."
- Per person: login, name, password, theme and text size (`users.theme`, `users.font_scale`; empty = the household's). Currency, format, bank sync, AI and all data are shared.
- Migration 0016 (`users.theme`, `font_scale`, `invite_token_hash` (unique), `invite_expires_at`). `python -m kash.reset_password --login EMAIL`.

## Push notifications (2026-11-01)
- Settings → Notifications turns push on or off per device and sends a test (ADR-021). The page shows the one state that applies: needs HTTPS, iPhone not on the Home Screen, unsupported, blocked, off or on. Logging out unsubscribes the device.
- Migration 0020 (`push_subscriptions`, `user_settings.vapid_public_key`, `vapid_private_key_encrypted`). New dependencies: `http-ece`, `py-vapid` (needs `cryptography>=46`).
- Alerts: bill overdue, bill due soon, budget, needs category and sync problems, each with its own switch, and a daily hour per person (`services/notifications/checker.py`, `rules.py`, `prefs.py`). Migration 0021 (`notifications_sent`, `users.notification_prefs`).
- Large transaction and low balance alerts: hourly, held overnight, no migration (the choices live in `users.notification_prefs`).
- The uncategorized list now leaves out pending transactions, like the dashboard (`ledger.needs_category`), so the two counts agree.

## Business profile (2026-12-10)
- Profiles hold the books (ADR-022, migration 0022): every data table's `user_id` is a profile; the personal profile keeps the owner's id. Nothing visible changed.
- Settings → Books → Add a business makes a second set of books with its own categories (Revenue, Cost of goods sold, Operating expenses, Owner & financing) and rules (ADR-023). A switcher (sidebar; a pill on a phone) changes books; a save from a tab still showing the other books is refused.
- A business's menu has no Bills, Budget or Goals. Its dashboard shows Revenue, Operating expenses, Operating profit with the margin, Business cash and an Owner draws card, with its own layout.
- Accounts can move to other books, taking their history; the new books' rules file what they can. A held bank account can be added straight to a business. Sync saves each transaction in its account's books.
- Money from a business account to a personal one (or back) is paired as an owner draw (or contribution), counted in neither; wages and a Salary paycheck are never paired. A business's unclaimed deposits go to Sales & services (can be turned off per business).
- Migration 0023 (`category_groups.kind`: income, cost of goods sold or spending, backfilled from the Income name); Categories → "Counts as" per group.
- Reports → Profit and loss (a business's Reports opens on it; "Cash flow & net worth" is the other tab). Revenue by category with uncategorized deposits, cost of goods sold and gross profit (only when there's any), operating expenses by category net of refunds, operating profit and margin, then owner draws and contributions apart. Columns by month, quarter or year (more than 24 columns become the next longer period) for this year, last year, the last 12 months or a custom range, with a total and "Compare with previous" (a year back for the presets, the same days before for a custom range). Every category amount opens its transactions; `/reports/profit-and-loss.csv` exports the same table. Personal books are sent to Reports.
- Receivables (ADR-024, migration 0024): a business's Receivables page (in its menu and bottom bar; Transactions moved under More), added by hand. After each sync, on Check now and when an account moves in, deposits are scored against what's owed; a sure match marks it paid and files the deposit as revenue, a likely one waits for Confirm paid or Not this one. Mark paid by hand (with a deposit or none), Mark unpaid (restores the deposit's category), Void. A deposit's pop-up says what it paid; a Receivables dashboard card; alerts for a payment to review and an invoice a week overdue, each with its own switch. Moving an account out reopens what it paid. Deposit wording (ACH credit, mobile deposit, incoming wire, Zelle from) no longer starts merchant names.
- API v1 for other apps (ADR-025, migration 0025, `docs/API.md`): Settings → Connected apps connects an app to a business with a token shown once (new token, turn off, remove; its own revenue category). `/api/v1`: `GET /me`, `PUT`/`GET /receivables/{external_id}`, `GET /receivables` (changes since a time, in pages), `POST …/void`; bearer tokens only, an app sees only what it sent, 60 requests a minute, 64 KB bodies. Receivables say which app sent them; a batch never mixes apps. The API reference is in Settings, behind the login.
- Profit and loss in the API (ADR-025 update): `GET /api/v1/reports/profit-and-loss?start=&end=&period=` for apps given the `reports` scope, which Settings now offers (a new app gets `receivables` only). Each period's totals, the range's, and each category's amount per period; owner draws and contributions apart; at most 60 periods. The same numbers as the page, loaded by `profit_and_loss.for_profile`.

---

## Decision Log

| Date | Decision | Reference |
|---|---|---|
| 2026-09-28 | Kash is MIT-licensed; other apps may inform features, but code is written for Kash. | ADR-008 |
| 2026-09-28 | Demo data provider retired; app runs only on the database. | ADR-002 |
| 2026-09-28 | Bank balance is authoritative for linked accounts. | ADR-009 |
| 2026-09-28 | Single fixed owner id until authentication. | ADR-010 |
| 2026-09-28 | Transfers (paired or by category) are never income or spending. | ADR-011 |
| 2026-09-29 | Tailwind CSS built from templates and committed. | ADR-012 |
| 2026-09-29 | Bill payments matched by merchant key + frequency window; dismissals remember price. | ADR-013 |
| 2026-09-29 | TASK-P7-02 (recurring income/transfers) dropped; Bills are enough. | PROJECT_PLAN |
| 2026-09-29 | Net worth history rebuilt from transactions, anchored on daily balance snapshots. | ADR-014 |
| 2026-09-29 | One display currency/locale; dark theme by re-mapping light utility colors in app.css. | ADR-015 |
| 2026-09-29 | One login per instance (multi-user later); stateless signed session cookie; Origin check for CSRF. | ADR-016 |
| 2026-09-29 | Alembic migrations run at startup; `create_all` databases stamped once. | ADR-017 |
| 2026-09-29 | Optional AI: one OpenAI-style client + presets, encrypted key, never required. | ADR-018 |
| 2026-10-05 | Several logins per household share one set of data; owner invites by one-time link. | ADR-019 |
| 2026-11-01 | Push notifications per person, through one httpx client; the app makes its own keys. | ADR-021 |
| 2026-12-10 | Profiles hold the books: data tables point at `profiles`; the personal profile keeps the owner's id. | ADR-022 |
| 2026-12-10 | A business's books: group kinds, owner draws and contributions paired across profiles, the deposit default, moving accounts. | ADR-023 |
| 2026-12-10 | Receivables: deposits scored against what customers owe, applied at the threshold, else reviewed; undo and void by hand. | ADR-024 |
| 2026-12-10 | API v1: connected apps send receivables by their own ids with a hashed bearer token and read back payments; no bank data leaves. | ADR-025 |
| 2026-12-10 | The profit and loss in API v1 behind a `reports` scope given by hand: totals and category names only. | ADR-025 |

---

## Next Steps
1. `TASK-P8-03` backup & restore (in-app export/import; Unraid appdata backup notes).
2. Later: `TASK-P8-05` multi-user; `TASK-P7-04` dashboard widgets.
3. Open from 5.5: `TASK-P55-13` split-transaction UI.
