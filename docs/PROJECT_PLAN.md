# Kash: Project Plan & Roadmap

## 1. Overview
**Kash** is a self-hosted personal finance and budgeting app: a clean ledger, categories, a rules engine for automatic categorization, budgets, reports, and automatic bill detection, with a mobile-first UI and a responsive desktop layout. It is a private, single-owner project licensed under MIT (ADR-008).

---

## 2. Guiding Principles
1. **Own codebase**: Other finance apps may be studied for features and behaviour, but Kash's code is written for Kash (ADR-008).
2. **Real data only**: No demo mode and no hardcoded figures in templates. Everything shown comes from the database.
3. **Repository boundary**: Routes and services depend on repository protocols (`DataProvider`), which keeps logic testable with fakes.
4. **Monetary rigor**: Python `Decimal` and `NUMERIC(18, 4)` everywhere money is involved; no floats in money paths.
5. **Explainable automation**: Categorization, budgeting, and bill detection use deterministic, explainable logic. AI is optional (Phase 9).
6. **Safety**: Bank credentials encrypted at rest (AES-GCM); user regexes guarded against catastrophic backtracking; tests never touch the real database.

---

## 3. Roadmap

| Phase | Description | Status |
|---|---|---|
| **Phase 0** | Discovery, requirements, architecture & plan | [x] Completed |
| **Phase 1** | Repository foundation, design system, data contracts & environment | [x] Completed |
| **Phase 2** | Responsive UI shell & screens | [x] Completed |
| **Phase 3** | Database, migrations & core financial logic | [x] Completed |
| **Phase 4** | Categories, rules engine, budgets & matching rules | [x] Completed |
| **Phase 5** | Bank provider abstraction & SimpleFIN sync | [x] Completed |
| **Phase 5.5** | Cleanup: remove demo/mock data, bug fixes, router split | [x] Completed |
| **Phase 6** | Automatic bill detection, recurrence engine & review workflow | [x] Completed |
| **Phase 7** | Recurring transactions, reports, dashboard widgets & polish | [~] Partially done |
| **Phase 8** | Authentication, security hardening, tests/CI, backups & deployment | [ ] Pending |
| **Phase 9** | Optional AI insights & future enhancements | [ ] Backlog |

Status legend: `[x]` done, `[~]` in progress, `[ ]` not started.

---

## 4. Task Breakdown

### Phases 0–5 (completed)
Task-level history for these phases is in `docs/PROGRESS.md`. Summary:
- **P0**: Requirements, architecture, data model, and decision records.
- **P1**: `pyproject.toml`, vendored HTMX/Tailwind/DaisyUI, Pydantic domain models, repository protocols, Docker Compose, health checks.
- **P2**: Responsive shell (mobile bottom nav + desktop sidebar) and all screens: Dashboard, Accounts, Transactions, Bills, Budget, Goals, More, Categories, Rules, Reports, Settings.
- **P3**: SQLAlchemy async models, Alembic migration, SQL repositories, ledger calculations (net worth, cash flow, transfer exclusion, running balances).
- **P4**: Rules engine (text/number/date operators, nested and/or groups, regex guards, live preview), default categories and rules, categorization vs. matching rules UI, click-to-edit.
- **P5**: `BankProvider` protocol, SimpleFIN provider (token claim, rate limit, 90-day windows), sync service with dedup (external id + fingerprint), rules applied on import, AES-GCM credential encryption, Connections UI, real-account fixes (investment detection, per-account include/exclude), DB auto-init and default seeding, dynamic dashboard/budget/reports.

### Phase 5.5: Cleanup (completed 2026-09-28)
- [x] `TASK-P55-01`: **Remove demo and mock data** — deleted the in-memory demo provider and demo mode, the "clear demo data" endpoint and buttons, the mock bank option in the UI, fake greeting name, fake chart slices, fake trend percentages, and non-functional settings controls. The fake bank provider now lives in `tests/fakes.py` only.
- [x] `TASK-P55-02`: **Fix double-counted balances** — linked accounts use the bank's balance; only manual accounts keep a running balance (ADR-009).
- [x] `TASK-P55-03`: **Stop deleting history on exclude** — excluding an account from sync no longer deletes its transactions.
- [x] `TASK-P55-04`: **Router split** — `web/router.py` (~60KB) split into `web/routes/*` modules plus `web/deps.py`.
- [x] `TASK-P55-05`: **UI bug fixes** — broken category hide/delete buttons, group rename creating duplicates, "reset to defaults" not resetting, rule reorder no-op with equal priorities, JS breaking on names with apostrophes, unencoded error redirects, open redirect via `redirect_url`, bills "7 days" label vs. 14-day query.
- [x] `TASK-P55-06`: **Honest numbers** — dashboard deltas compare month-to-date with the same span last month; budget card shows budget remaining (not bank balance); reports no longer fall back to current-month numbers for empty months; month views query by date range instead of a capped list.
- [x] `TASK-P55-07`: **Rules engine rewrite** — same behaviour and API, cleaner structure, nested-quantifier regex rejection, non-numeric comparison values no longer treated as 0.
- [x] `TASK-P55-08`: **Small features** — transactions CSV export, `OWNER_NAME` setting, next-due-date on manual bills, global error banner, MIT `LICENSE`.
- [x] `TASK-P55-09`: **Transfers are not income** — income/spending skip ignored transactions, paired transfers, and categories flagged "treat as transfer" (Transfers, Credit Card Payment by default). Transfer legs across your own accounts are paired on every sync and on "apply all rules" (ADR-011).
- [x] `TASK-P55-11`: **Income split, refunds, budgets** — income shows Salary vs Other; money in under a spending category nets against it (dashboard, reports, budgets); Zelle/Cash App/Venmo no longer default to Transfers; dashboard is month-based like Reports and shows only the banking balance; budgets are editable/removable and carry forward to later months.
- [x] `TASK-P55-12`: **Categorization nudges** — dashboard banner for uncategorized transactions, deposit nudge on the Income card, "Uncategorized" filter on Transactions.
- [ ] `TASK-P55-13`: **Split transactions UI** — split one transaction across categories (e.g. part refund, part income). Data model already supports splits.
- [x] `TASK-P55-15`: **Add transaction to an existing rule** — from the transaction modal.
- [x] `TASK-P55-14`: **Build Tailwind 3 CSS** — `tailwind.config.js` + `scripts/build_css.sh` (standalone Tailwind CLI v3.4.17) build a 32 KB `tailwind.min.css` from the templates, replacing the 2.9 MB Tailwind 2.2.19 file; color shims removed from `app.css`; DaisyUI loads before Tailwind so utilities win; `tests/test_css_build.py` catches stale builds.
- [x] `TASK-P55-10`: **Dashboard period + quick edit** — period selector (this month, last month, last 3 months) on web and mobile; recent transactions open the detail modal to set a category, mark as transfer, or create a rule; net worth removed from the dashboard balance (it lives on Accounts); bank sync card removed from Settings (it lives on Accounts/Connections).

### Phase 6: Automatic Bill Detection (completed 2026-09-29)
Code: `services/bills/` (`merchant.py`, `detection.py`, `service.py`), `services/dates.py`, `web/routes/bills.py`.
- [x] `TASK-P6-01`: **Merchant normalization & clustering** — strips bank/processor prefixes (POS, ACH, "authorized on 09/01", SQ *, ...), reference tails (DES:/ID:), domains, numbers, states and filler words; charges group by first merchant word, and the words they share become the merchant key. `NETFLIX.COM 866-579` and `Netflix.com` both become `NETFLIX`.
- [x] `TASK-P6-02`: **Cadence detection & confidence scoring** — weekly / every 2 weeks / monthly / quarterly / yearly from the median gap; score = 45% gap regularity + 30% amount stability + 15% number of charges + 10% recency; ≥ 75% surfaces for review. Variable amounts become "variable" bills (utilities); frequent variable charges (shopping) and stopped subscriptions are skipped; two plans at one merchant are split by amount. Each candidate lists its reasons.
- [x] `TASK-P6-03`: **Candidate persistence & sync hook** — "Scan history" button and an after-sync hook; re-scans update suggestions instead of duplicating, drop ones that no longer qualify, and skip existing bills, accepted, and dismissed merchants (dismissals remember the price, so a second plan at the same merchant can still be suggested).
- [x] `TASK-P6-04`: **Review workflow & upcoming occurrences** — Add Bill (optionally renamed / different amount) creates the bill and its first due date; "Not a bill" records a dismissal.
- [x] `TASK-P6-05`: **Bill payment matching** — a charge from the bill's merchant inside the due-date window marks it paid (window depends on frequency; settings come from the active "Recurring" matching rule; disabling that rule turns matching off). Fixed bills match within 25% and adopt a new price when it changes ("Price changed" on the bill); variable bills match any amount and expect the average of the last 3. No payment after the window → missed. "Mark paid" for payments Kash can't see.
- [x] `TASK-P6-06`: **Keep occurrences rolling** — every refresh (bills page, sync) keeps exactly one upcoming due date per active bill, keeping the billing day (e.g. the 31st) across short months.
- Also: edit/pause/archive/delete bills, "match payments from" text for manual bills, overdue / due-soon labels.
- [x] **Monthly bills progress** — Bills page card: paid so far vs. left to pay this month, with a list of every due date (paid / upcoming / overdue); later due dates of weekly bills are projected; missed bills count as overdue and can be marked paid late.

### Phase 7: Recurring Transactions, Reports & Polish
- [x] `TASK-P7-01`: **Database-only data provider** — done in P5.5 (demo mode removed).
- [-] `TASK-P7-02`: **General recurring transactions** — dropped (2026-09-29): Bills cover what's needed. A prototype (Income & Transfers page + end-of-month forecast) was built and removed before commit. The `recurring_transactions` table stays unused.
- [x] `TASK-P7-03`: **Reports** — date ranges (this/last month, last 3/6/12 months, year to date, all time, custom) with month arrows for single months; income vs. expenses by month (bars + table); net worth over time (SVG line) rebuilt from transactions and daily balance snapshots (ADR-014); all links follow the range. Code: `services/reports.py`, `web/routes/reports.py`. Still open: JSON export of reports.
- [x] `TASK-P7-04`: **Customizable dashboard** (2026-09-30) — "Customize" (sliders icon on phones, button on computers) opens a bottom sheet / panel: drag ⋮⋮ to reorder (arrow keys work too), − to remove, + to add, width per card on computers, reset to default. Phone and computer layouts are separate; the defaults are the previous dashboards. New cards: Spending by category on phones, Money flow (Sankey: income → spending categories + saved / from savings), and bills / income-vs-expenses on phones. Stored in `user_settings.dashboard_widgets` (no migration). Code: `services/dashboard_layout.py`, `services/sankey.py`, `components/dashboard_customize.html`.
- [x] `TASK-P7-05`: **Router refactor** — done in P5.5. Remaining: `rules.html` (~70KB) could be split into partials.
- [x] `TASK-P7-06`: **Settings persistence** — Settings → Display: currency (11), number/date format (12 locales) and theme (Light / Dark / Follow system), stored in `user_settings` and applied to every page (Jinja `money`/`day`/`fulldate`/`clock` filters, `window.kashMoney` in the browser, Python-built reasons). Dark mode fixed (ADR-015); the sidebar switch saves to the server. Code: `services/formatting.py`, `web/routes/settings.py`.
- [x] `TASK-P7-07`: **Add a transaction as a bill** (2026-09-30) — "Make this a bill" in the transaction pop-up (money out, posted, not a transfer) loads a form filled in from the transaction: name (payee), amount, monthly, next due one period after the payment (changes with the frequency), category, and "match payments from" = the merchant key; everything is editable, including a variable amount. Adding it records this transaction as the first paid due date (so the next charge is matched as the next payment), clears a "Not a bill" dismissal for the merchant and accepts a pending suggestion. If the merchant already has a bill, or this payment is already recorded for one, the pop-up links to Bills instead. Code: `services/bills/from_transaction.py`, `components/tx_bill_form.html`, routes in `web/routes/bills.py`.
- [x] `TASK-P7-08`: **Merchant logos** (2026-09-30) — `services/merchant_icons.py` + `components/merchant_icon.html` (`merchant_box`): one lookup by normalized merchant name used on Bills (upcoming, recurring, detected), Transactions and the Dashboard. Order: the user's uploaded logo → built-in logo (42 [Simple Icons](https://simpleicons.org) SVGs, CC0, stored in `static/merchants/`, brand colours) → the existing category/transaction icon; a logo that fails to load falls back too. Upload/replace/remove from the bill editor or the transaction pop-up ("Use for" name, shorten it to cover every store; PNG, JPEG, WebP, GIF ≤ 512 KB; stored in the `merchant_icons` table, migration 0009; fitted with object-fit: contain). Not in Simple Icons (trademark removals): Amazon, OpenAI, Walmart, Affirm, Starlink, Dunkin', Domino's, Popeyes, Pilot, Panda Express → upload your own. Add more: copy the SVG into `static/merchants/` and add a `CATALOG` entry.

### Phase 8: Security, Testing & Deployment
- [x] `TASK-P8-01`: **Authentication & sessions** (one account per instance, ADR-016) — first-run account creation (optional `SETUP_TOKEN`), login/logout, Argon2id passwords, signed HttpOnly SameSite=Lax cookies with expiry, same-origin check on every form post (CSRF), failed-login limit, password change (logs out other devices). Production refuses an example/short `SECRET_KEY`; compose secrets moved to `.env`.
- [ ] `TASK-P8-05`: **Multi-user** (follow-up) — several logins with separate data in one instance: replace `OWNER_USER_ID` (63 uses) with the logged-in user, per-user settings, seeding and sync.
- [x] `TASK-P8-06`: **Password reset command** — `python -m kash.reset_password` in the container console (Unraid: container → Console): shows the login email, asks for the new password twice (or `--password-stdin`), optional `--email`; logs out every session.
- [x] `TASK-P8-02`: **CI + image build** — `.github/workflows/ci.yml`: on every push and pull request, ruff, tests with coverage, and mypy (informational until the 15 old errors are fixed); on `main`, build the Docker image and push it to `ghcr.io/fahmula/kash` (`:latest`, `:sha-<commit>`). The package is made public once in GitHub's package settings; the repo stays private.
- [ ] `TASK-P8-03`: **Backup & restore** — full JSON export/import and SQL dump instructions.
- [x] `TASK-P8-04`: **Production deployment** — Dockerfile (tzdata, proxy headers, single worker), compose with secrets from `.env` and a private database, `docs/DEPLOYMENT.md`; automatic sync at fixed hours (`SYNC_SCHEDULE_HOURS`, default in Docker 0/4/8/12/16/20 America/New_York; off for local dev). Verified by the owner on a real server (2026-09-29).
- [x] `TASK-P8-07`: **Unraid support** — templates `unraid/my-kash.xml` and `unraid/my-kash-postgres.xml` (bind mount `/mnt/user/appdata/kash-postgres`, `kash` Docker network); `POSTGRES_HOST/PORT/USER/PASSWORD/DB` build the database URL when `DATABASE_URL` is unset; production defaults baked into the image; compose keeps its volume by default, `KASH_DB_PATH` switches to a bind mount; Unraid section in `docs/DEPLOYMENT.md`.
- [x] `TASK-P8-08`: **Automatic migrations** — Alembic runs at startup from `src/kash/db/migrations/` (now inside the package and the Docker image); databases created by `create_all` get any missing tables and are stamped as current once (ADR-017). A test fails when models and migrations differ.
- [x] `TASK-P8-09`: **Sync settings in the app** — Settings → Bank sync: on/off, every 1/2/3/4/6/8/12/24 hours from midnight, time zone, next run and each connection's last sync; applies without a restart. Stored in `user_settings` (migration 0003); unset values fall back to `SYNC_SCHEDULE_HOURS`/`SYNC_TIMEZONE`.
- [x] `TASK-P8-10`: **Name at signup** — "Create your account" asks for your name (stored on `users.display_name`, migration 0004); shown in the greeting and sidebar, editable in Settings → Your name. `OWNER_NAME` removed from config, compose and `.env.example`.
- Order: P8-08 → P8-02 → P8-07 → P8-09 → P8-10, then P8-06.
- [x] `TASK-P7-09`: **Transactions grouped by day** (2026-10-01) — each date gets its own card (Today / Yesterday / "Wed, Sep 27", year added for other years, and the day's count) instead of one container around the whole list, on phones and computers; the date column and per-row date are gone. `dayheading` filter in `services/formatting.py`; grouping in `components/tx_table.html`.
- [x] `TASK-P7-10`: **Month filter on Transactions** (2026-10-01) — month picker at the top of the filters on phones and computers: "All months" (default) or any month with transactions, with ‹ › arrows once a month is picked. Changing it reloads the page keeping search, account, category and type; a month replaces a date range. Dashboard links (a whole-month `start`/`end`) show in the picker, so the type banner reads e.g. "September 2026: Expenses"; a month alone shows no banner. `_month_options` in `web/routes/transactions.py`.
- [x] `TASK-P7-11`: **Smaller "New transaction" button on phones** (2026-10-01) — a small round + button like the Accounts page; computers keep the labeled button.
- [x] `TASK-P7-12`: **Pending transactions** (2026-10-01) — synced with `pending=1`, shown with a "Pending" label, left out of dashboard/budget/report totals. SimpleFIN sends `posted: 0` for pending ones; they now use `transacted_at` (or today) instead of 1970-01-01, and a still-pending one's date is kept current. Posting under the same id takes the posted date and amount (tips, fuel). After each sync, synced pending transactions the bank no longer returns are deleted when dated inside the fetch window or older than 14 days (`STALE_PENDING_DAYS`); a category the user gave one carries over to the posted transaction that replaced it (same account and amount). Nothing is removed when a fetch returns no transactions. Code: `_remove_stale_pending` in `services/bank/sync.py`. Not done: a separate Pending section in the list.
- [x] `TASK-P7-13`: **Investment income** (2026-10-01) — keyword matching (DIVIDEND/INTEREST/CAP GAIN) counted investment income automatically. Replaced the same day by TASK-P7-16 (no hidden logic: a per-account setting and your rules decide).
- [ ] `TASK-P7-14`: **"Bank data as of" time** — SimpleFIN refreshes from the banks once a day at a time it picks (for the owner, mid-afternoon; clicking refresh on the SimpleFIN site forces it), and Kash's syncs only fetch what SimpleFIN already has. Store each account's SimpleFIN `balance-date` (new column on `accounts`, migration) during sync and show it on Accounts and Connections, e.g. "Bank data as of 2:47 PM yesterday", in the display time zone; flag it when older than ~24 h. Shows when data is stale and, over a few days, when SimpleFIN refreshes. SimpleFIN's docs don't say whether the refresh time can be changed: ask their support about ~5 AM.
- [x] `TASK-P7-15`: **Day totals and income by category** (2026-10-01) — Transactions: each day's header shows the date with a subtle count ("TODAY · 2") and the day's total (every transaction, transfers included); Pending is a pill with a clock next to the name. Dashboard Income card: the "Salary / Other" lines (which were really "any Income-group category" / "uncategorized") are replaced by one line per Income-group category, largest first, then Uncategorized; each links to those transactions. Reports' Total Income card shows the top two categories. Every Income-group category counts as income. `income_by_category` in `services/ledger.py`.
- [x] `TASK-P7-16`: **No hidden income logic: per-account "Income & spending" setting** (2026-10-01) — the account editor has Count everything (default; rules and categories decide) / Count income only (only money in with an Income-group category, so dividends a rule files under one count while buys, sells and transfers never do) / Don't count (default for investment accounts: balance and net worth only). Shown as a badge on Accounts. Used by the dashboard, its summary, budgets, reports and the Transactions filters (`as_counted` / `cash_flow_transactions` in `services/ledger.py`). Removed: sync marking every investment-account transaction as a transfer, and the keyword matching. Settings → Bank sync → "Pair transfers between my accounts automatically" (on by default) switches off transfer pairing and debt-payment marking after syncs, when applying rules and when an account becomes a card/loan. Migration 0011: `accounts.cash_flow` (investment → none), `user_settings.auto_transfers`, and clears the hidden transfer flag on unpaired synced investment transactions. Money in with no category still counts as income ("Uncategorized").

### Phase 9: Optional AI & Backlog
- [x] `TASK-P9-01`: Pluggable AI provider (local or API); app works identically without it. Plan: `docs/AI_PLAN.md`. Settings → AI categorization (OpenAI, Gemini, OpenRouter, Ollama, OpenAI-compatible), encrypted key, Test connection. Merged 2026-09-29 (PR #7).
- [~] `TASK-P9-02`: AI-assisted category and rule suggestions. AI plan phases B–C merged; 2026-09-30: automatic by default (threshold, no quotas), AI page as history + rule proposals, Advanced settings, rule proposals (phase E). Open: D (exclusions editor).
- [ ] `TASK-P9-03`: Price-increase and unusual-spending alerts.
- Backlog: multi-currency with FX rates; receipt attachments; OFX/QIF import; CSV import with column mapping; passkeys; PWA/offline.
