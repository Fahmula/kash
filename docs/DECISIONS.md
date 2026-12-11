# Kash: Architectural Decision Records (ADRs)

This document records the foundational architectural and design decisions made for **Kash**, detailing context, options considered, trade-offs, and final rationales.

---

## ADR-001: Technology Stack Selection
- **Status**: Accepted
- **Context**: Kash is a self-hosted personal finance application prioritizing speed, low resource consumption, maintainability, and clean UX on both mobile and desktop.
- **Options Evaluated**:
  1. *React / Next.js SPA + Python/Node API*: High build complexity, duplicate data models in TypeScript and backend, heavy client bundles, unnecessary for self-hosted single-user/small-group apps.
  2. *Django + Templates + Vanilla JS*: Batteries-included but heavier runtime, less modern async support, rigid ORM conventions.
  3. *FastAPI + Jinja2 + HTMX + Tailwind CSS + DaisyUI* (Selected): Fast, lightweight, async-native ASGI server; modern reactive UI via HTMX without JavaScript framework overhead; clean component styling with DaisyUI; unified Python data modeling with Pydantic v2 and SQLAlchemy 2.0.
- **Decision**: Adopt Python 3.12+, FastAPI, Jinja2, HTMX 2.x, Tailwind CSS, DaisyUI, PostgreSQL 16, and SQLAlchemy 2.0.
- **Consequences**: Minimal build infrastructure, rapid development cycle, high server-rendered performance, mobile-friendly responsive design.

---

## ADR-002: UI-First Development with Centralized Demo Data Provider
- **Status**: Retired (2026-09-28). The demo provider served its purpose during UI development and was removed once real bank data was connected; the app now runs only against the database. The repository-protocol boundary it introduced remains.
- **Context**: The project requires establishing the visual design, screen inventory, and responsive shell early, without hardcoding dummy balances or static values inside templates that later have to be ripped out.
- **Options Evaluated**:
  1. *Database-first*: Build migrations, schemas, seed scripts, and services before any UI can be seen. Delays visual feedback and makes iterative UI refinement slower.
  2. *Hardcoded template mockup*: Write static HTML with dummy values. Fast initially, but requires a complete rewrite to connect real backend data.
  3. *Repository Interface + Centralized Demo Data Provider* (Selected): Define Pydantic domain contracts and abstract repository protocols. Implement `DemoDataProvider` delivering cohesive, mathematically sound financial data across all screens.
- **Decision**: Build the application shell and functional screens using `DemoDataProvider`. Transition to `DatabaseDataProvider` via dependency injection with zero modifications to templates or routes.
- **Consequences**: Immediate visual and interactive verification of mobile/desktop layouts; clean architectural boundaries from day one.

---

## ADR-003: Monetary Precision & Arithmetic using Python `Decimal` and PostgreSQL `NUMERIC(18, 4)`
- **Status**: Accepted
- **Context**: Financial balances, exchange calculations, and split transactions cannot tolerate floating-point rounding errors (e.g. `0.1 + 0.2 != 0.3`).
- **Options Evaluated**:
  1. *IEEE 754 Floats (`float` / `DOUBLE PRECISION`)*: Subject to binary representation drift, unacceptable for accounting.
  2. *Integer Cents (`BIGINT`)*: Avoids floating point, but complicates multi-currency fractional rates, sub-cent pricing, and percentage allocations.
  3. *Fixed-Precision Decimal (`Decimal` / `NUMERIC(18, 4)`)* (Selected): Native exact arithmetic, standard 4 decimal places for intermediate financial calculations, rounding to 2 places only on UI presentation.
- **Decision**: Enforce `Decimal` across all Python schemas and `NUMERIC(18, 4)` in PostgreSQL. Disallow float in monetary calculations via linters and schema validators.
- **Consequences**: Absolute numerical accuracy and auditability across all accounts, budgets, and ledgers.

---

## ADR-004: Explainable Heuristic Bill Detection vs. Black-Box Machine Learning
- **Status**: Accepted
- **Context**: Automatic bill detection is a top-priority flagship feature. The system must discover repeating obligations from synchronized or imported transactions without requiring third-party AI keys or opaque models.
- **Options Evaluated**:
  1. *External AI / LLM Prompting*: Requires API keys, costs money per sync, introduces latency and privacy risks for self-hosted financial data, can hallucinate recurring charges.
  2. *Static Rule List*: Only detects pre-configured vendors (e.g. Netflix, Spotify). Fails to detect local utilities, gyms, or regional providers.
  3. *Explainable Multi-Stage Heuristic Clustering* (Selected): Deterministic pipeline using regex merchant normalization, time interval grouping ($\Delta t$), cadence clustering, amount variance scoring, and explicit confidence thresholds.
- **Decision**: Implement the explainable heuristic clustering engine. When confidence is $\ge 75\%$, present a review banner ("We detected these bills. Would you like to add them?") with full transparency on why it was detected.
- **Consequences**: Zero third-party dependencies, instant execution, verifiable logic, transparent explanations to the user.

---

## ADR-005: Conceptual Separation of "Bills" and "General Recurring Transactions"
- **Status**: Accepted
- **Context**: Users think of "Bills" as upcoming commitments to pay (due dates, liability tracking, utilities, subscriptions). However, finance platforms also track scheduled income (paychecks) and automatic inter-account transfers.
- **Decision**: Maintain a dedicated user-facing section called **"Bills"** for expense liabilities, while maintaining an internal `recurring_transactions` table for general scheduled deposits and transfers.
- **Consequences**: Streamlined user experience matching mental models while retaining comprehensive forecasting power.

---

## ADR-006: Transaction Rule Engine Architecture & Safe Regex Evaluation
- **Status**: Accepted
- **Context**: Users need flexible rules to categorize and clean up transaction descriptions, including regex patterns. In a self-hosted web server, a malicious or poorly written regex (e.g., `(a+)+$`) can cause Catastrophic Backtracking (ReDoS) and freeze the server thread.
- **Decision**:
  1. Build a pure functional rule engine: evaluates conditions and produces action payloads without touching the database.
  2. Implement strict regex guards: reject empty or match-everything patterns, reject nested quantifiers such as `(a+)+`, and cap pattern length (Python's `re` has no timeout).
  3. Provide an interactive Rule Tester with live dry-run diffs on past transactions.
- **Consequences**: High rule performance, resilience against server stalls, and confidence before saving rules.

---

## ADR-007: Bank Synchronization Provider Abstraction & SimpleFIN Integration
- **Status**: Accepted
- **Context**: Kash must sync with financial institutions without tightly coupling the core ledger to a single third-party provider.
- **Decision**:
  1. Define an abstract `BankProvider` protocol.
  2. Use a deterministic fake provider for tests only (`tests/fakes.py`); it is not shipped in the app.
  3. Implement `SimpleFINProvider` supporting token setup, access URL claiming, 90-day windowed transaction requests, 24 req/day rate limit throttling, and AES-GCM credential encryption at rest.
- **Consequences**: Clean separation of concerns; mockable bank sync for CI/CD; zero plaintext bank credentials in database or logs.

---

## ADR-008: Own Codebase, MIT License
- **Status**: Accepted (2026-09-28)
- **Context**: Kash is a private project for its owner. Other open-source finance apps are useful references for features, behaviour, and UX.
- **Decision**:
  1. License Kash under MIT.
  2. Other apps may be studied for ideas and expected behaviour, but Kash's code is written for Kash: no copying of other projects' source files.
  3. Local reference material stays out of the repository (ignored in `.gitignore`).
- **Consequences**: Simple licensing; the codebase stays consistent with Kash's own stack and conventions.

---

## ADR-009: Bank-Linked Balances Come From the Bank
- **Status**: Accepted (2026-09-28)
- **Context**: Sync set each linked account's balance from the bank and then also added every imported transaction to it, so linked balances drifted from reality (e.g. a 90-day backfill counted twice).
- **Decision**: For accounts with a bank connection, the bank's reported balance is authoritative; creating, updating, or deleting transactions does not change it. Manual accounts (no connection) keep a running balance from their transactions. Removing a connection turns its accounts into manual accounts.
- **Consequences**: Correct balances after every sync. Existing wrong balances self-correct on the next sync.

---

## ADR-010: Single Owner Until Authentication
- **Status**: Accepted (2026-09-28)
- **Context**: There is no login yet, but every table is keyed by `user_id`.
- **Decision**: All records belong to a fixed `OWNER_USER_ID` (`src/kash/owner.py`, same UUID as before so existing data is kept). Authentication and real users come in Phase 8.
- **Consequences**: No multi-user support yet; the switch later only needs to replace where the user id comes from.

---

## ADR-011: What Counts as Income and Spending
- **Status**: Accepted (2026-09-28)
- **Context**: Money moved between your own accounts (checking to savings, card payments) showed up as income on one side and spending on the other.
- **Decision**: Ignored transactions, transactions marked as transfers (paired legs or manually flagged), and transactions in a category flagged "treat as transfer" are never income or spending. Everything else is classified by category:
  - Money in, category in the **Income** group → *Salary* (earned income).
  - Money in, uncategorized → *Other income* (e.g. a Zelle from family).
  - Money in, any other category → a *refund* that reduces that category's spending (e.g. a payback filed under Groceries).
  - Money out → spending.
  Income = Salary + Other (shown as one number on the dashboard; Reports shows the breakdown). A payback bigger than the purchase it covers simply leaves that category slightly negative, which lowers total spending; splitting the deposit is the exact alternative once splits have a UI. Net cash flow is always all money in minus all money out, whichever buckets it lands in.
  Payment apps (Zelle, Cash App, Venmo, Xoom) are not transfers by default: money sent goes to a "Person to Person" spending category, money received stays uncategorized. Active transfer matching rules in "links" mode pair a debit and a credit with the same amount in different accounts within a few days; this runs after every sync and on "apply all rules". The "Transfers" and "Credit Card Payment" default categories are flagged as transfers (existing installs are backfilled on startup if no category is flagged yet).
- **Consequences**: Salary is reliable regardless of other deposits, and paybacks no longer inflate both income and spending. Money you receive for shared costs should be filed under the spending category it covers.

---

## ADR-012: Build Tailwind CSS From the Templates
- **Status**: Accepted (2026-09-29)
- **Context**: Templates are written for Tailwind 3, but the vendored file was the full Tailwind 2.2.19 build (2.9 MB). About 100 classes in use (arbitrary sizes like `text-[11px]`, most hover/tint variants) did not exist, and `app.css` patched some colors with `!important`, which also blocked hover states.
- **Decision**: Compile `static/css/tailwind.min.css` with the standalone Tailwind CLI (v3.4.17, pinned in `scripts/build_css.sh`) from `tailwind.config.js`, scanning templates and web Python files. Commit the output so running Kash needs no Node or build step. DaisyUI stays a vendored stylesheet and loads before Tailwind so utility classes win. A test fails when a template uses a class missing from the build.
- **Consequences**: 32 KB CSS instead of 2.9 MB; classes render as written. Changing template classes requires re-running the build script.
- **Update (2026-10-09)**: DaisyUI is now built the same way: `scripts/trim_daisyui.py` (run by `build_css.sh`) keeps only the components and themes the templates use from the pinned full.css (2.9 MB to 58 KB, computed styles unchanged). A test fails when a template uses a DaisyUI class missing from it.

---

## ADR-013: Bill Payment Matching and Dismissals
- **Status**: Accepted (2026-09-29)
- **Context**: Detected and manual bills need their due dates marked paid from bank data without false matches, and dismissed suggestions must stay dismissed.
- **Decision**:
  1. A payment matches a bill when its normalized merchant starts with the bill's merchant key (`merchant_name`, editable as "Match payments from"), it falls inside a window around the due date (by frequency, or the "Recurring" matching rule's `days_early`/`days_late`), and, for fixed bills, the amount is within the rule's tolerance (default 25%). The closest date wins; a transaction pays at most one due date.
  2. Fixed bills adopt a changed price after a matched payment; variable bills expect the average of the last three payments.
  3. Dismissals are stored as `MERCHANT|amount`, so dismissing one plan does not hide another plan at the same merchant at a different price.
  4. Matching and rolling run on the Bills page and after every sync; the active "Recurring" matching rule can switch matching off.
- **Consequences**: Transparent, adjustable matching with no schema changes. A bill paid from an account Kash can't see is marked missed unless marked paid by hand.


---

## ADR-014: Net Worth History From Transactions and Daily Snapshots
- **Status**: Accepted (2026-09-29)
- **Context**: Reports need net worth over time, but accounts only store today's balance. Transaction history exists for bank accounts; investment values also change without transactions.
- **Decision**:
  1. New table `balance_snapshots` (account, day, balance; unique per account per day). It is a new table, so `create_all` adds it to existing databases; Alembic `0002` creates it for Alembic-managed ones. Snapshots are saved on Dashboard and Reports visits and after every sync (replacing that day's row).
  2. An account's balance at the end of day D = the earliest snapshot on or after D (or today's balance if none) minus the posted transactions after D up to that anchor. Net worth then uses the same rules as today's figure (`calculate_net_worth`: active accounts included in net worth; liabilities stored negative).
  3. Charts are server-rendered (CSS bars, a stretched SVG line with non-scaling strokes and HTML labels) with no JavaScript library.
- **Consequences**: History is available immediately for bank accounts and becomes exact from the first snapshot on. Investment gains before the first snapshot are not visible, and a transaction imported late with an earlier date can make days before a snapshot slightly off.


---

## ADR-015: Display Settings and Dark Theme
- **Status**: Accepted (2026-09-29)
- **Context**: Templates hardcoded `$` and US dates; `user_settings` existed unused. The Dark Mode switch only stored a browser flag and made pages unreadable, because ~280 template spots use light Tailwind colors (`bg-white`, `text-slate-900`, …).
- **Decision**:
  1. One display currency and locale for the owner (ADR-010), kept in memory by `services/formatting.py` (loaded at startup, replaced on save) and used through Jinja filters, `window.kashMoney` (browser `Intl.NumberFormat`) and Python helpers. Locales and currencies are a small built-in table (separators, symbol position, decimals, date order, 12/24h clock); no Babel dependency, month names stay English. No currency conversion.
  2. Dark theme: `app.css` re-maps each light color class the templates use, under `[data-theme="dark"]` (including hover/focus/group-hover and `/opacity` variants), instead of adding `dark:` variants to every template. Dark-surface classes (sidebar, hero cards, `text-white`) are untouched. A template that starts using a new light color needs a matching line there.
  3. The theme is rendered on `<html>` by the server; "system" is resolved before paint from `prefers-color-scheme`.
- **Consequences**: Formatting and theming change in one place; per-user settings need a request-scoped formatter once authentication (P8-01) adds users.


---

## ADR-016: One Login per Instance, Stateless Sessions, Origin-Checked Posts
- **Status**: Accepted (2026-09-29)
- **Context**: Kash is going on servers others can reach. Each person (owner, brother) runs their own instance, so an instance needs exactly one login now; multi-user in one instance (replacing `OWNER_USER_ID`, ADR-010) is deferred to `TASK-P8-05`.
- **Decision**:
  1. The seeded owner row gets real credentials on the first-run setup page; only an Argon2 hash counts as an account (older placeholder values go to setup). An optional `SETUP_TOKEN` must be entered there.
  2. Session cookie = user id, expiry and an HMAC-SHA256 signature keyed by `SECRET_KEY` plus a fingerprint of the password hash: no session table, and a password change or new secret logs everyone out. HttpOnly, SameSite=Lax, `Secure` via `SECURE_COOKIES`.
  3. CSRF: every POST/PUT/PATCH/DELETE with an `Origin`/`Referer` from another site (or `null`) is refused; together with SameSite=Lax this covers all existing forms and HTMX calls without per-form tokens.
  4. A middleware requires the session on every path except `/login`, `/setup`, `/static/`, `/healthz`, `/readyz`; HTMX requests get `HX-Redirect`.
  5. Failed logins are limited in memory per client address (5 per 15 minutes); behind a proxy, `FORWARDED_ALLOW_IPS` makes the real address visible.
  6. Scheduled sync runs in the app process at fixed local hours (`SYNC_SCHEDULE_HOURS`, `SYNC_TIMEZONE`), off by default outside Docker.
- **Consequences**: Simple to run and reason about. One uvicorn worker only (scheduler and throttle live in the process). No "forgot password" e-mail; a reset command is planned (`TASK-P8-06`).


---

## ADR-017: Alembic Migrations at Startup
- **Status**: Accepted (2026-09-29)
- **Context**: Instances created their schema with `create_all`, which adds new tables but never new columns, and the migrations folder was not even in the Docker image. With real deployed instances, later changes (e.g. new settings columns) must reach existing databases safely.
- **Decision**: Migrations live in `src/kash/db/migrations/` and are configured in code (`alembic_config`), so they ship in the package. `init_db` at startup: no tables -> `upgrade head`; tables but no `alembic_version` (every earlier install) -> `stamp` the revision that install matches (0002 if `balance_snapshots` exists, else 0001; never `head`, or later migrations would be skipped), then `upgrade head`; otherwise `upgrade head`. In-memory SQLite keeps `create_all`. Migrations are additive by default; a test compares models with the migrated schema.
- **Consequences**: Schema changes ship as reviewed migrations and apply on container restart. Downgrades stay a manual `alembic downgrade`. Supersedes the startup `create_all` from ADR-001's setup.


---

## ADR-018: Optional AI Categorization, One OpenAI-Style Client
- **Status**: Accepted (2026-09-29); plan in `docs/AI_PLAN.md`
- **Context**: AI should help with transactions the rules engine can't categorize, with a choice of cloud or local providers, while Kash keeps working exactly the same without it.
- **Decision**: AI is off by default and runs only after rules and transfer linking, only for still-uncategorized, non-ambiguous transactions. Providers are presets (OpenAI, Gemini via its OpenAI-compatible endpoint, Ollama, generic OpenAI-compatible) on one `httpx` client, with no vendor SDKs. The API key is encrypted with the existing AES-GCM helper and never sent back to the browser. The model can only choose from the supplied categories (or "unknown"); it can't create rules or act.
- **Consequences**: Small surface: one client, strict JSON validation. A provider that isn't OpenAI-compatible needs its own adapter behind the same interface.


---

## ADR-019: Several Logins per Household, One Set of Data
- **Status**: Accepted (2026-10-05); partly supersedes ADR-016 ("one login per instance")
- **Context**: Partners in one household want their own logins to the same budget. Separate data per person in one instance (`TASK-P8-05`) is a bigger change and not needed yet.
- **Decision**:
  1. All data stays on `OWNER_USER_ID` (the household). Other people are extra `users` rows that log in to it; `request.state.user_id` is who is logged in, never whose data is shown.
  2. The owner (the person who ran first-run setup) is the only one who adds or removes people. Others change only their own name, password, theme and text size; everything else in Settings is shared.
  3. Joining is by a one-time link `/join/<token>`, valid 7 days, that the owner sends however they like (Kash sends no email). Only the token's SHA-256 is stored; a short-lived cookie shows the link once on Settings. A new link replaces the old one. The same link lets someone who forgot their password set a new one.
  4. Sessions keep ADR-016's format: the cookie's user id picks the login, and its password hash signs it, so removing a person or changing their password logs them out. Login looks the email up (case-insensitive).
  5. Theme and text size live on `users` (empty = the household's value in `user_settings`, which login pages use). Notifications are per person too (ADR-021).
- **Consequences**: Small change to auth; data access untouched. Up to 20 people. `python -m kash.reset_password --login EMAIL` resets someone else's password from the console. Separate data per person remains `TASK-P8-05`.


---

## ADR-020: Pages Swap In Place (hx-boost), Server Stays the Source of Truth
- **Status**: Accepted (2026-10-09)
- **Context**: Every link and save was a full page load (saves two: POST, then the redirect), so each click re-read all CSS and scripts, and lost the scroll position, open sections, the Rules tab and filters. A JavaScript framework (Vue, React) would need JSON APIs, client-side state and a Node build for little more.
- **Decision**:
  1. `<body hx-boost="true">`: links and forms fetch in the background and swap the body; routes and their 303 redirects are unchanged. Downloads, logout and the rules-import preview opt out with `hx-boost="false"`. Theme and text size live on `<html>`, which a swap keeps, so `kash.js` copies them (and the status-bar colour) from each new page.
  2. A save sent from a page that redirects back to that page returns to the exact address it came from (`_stay_on_page` in `web/middleware.py`, HTMX requests only), and `static/js/kash.js` swaps it in place: same scroll, open `<details id>` and `data-keep-hidden` sections kept, history entry replaced. A notice above the fold is repeated as a toast.
  3. htmx keeps no page copies (`historyCacheSize: 0`): Back and Forward always ask the server, and `kash.js` restores only the scroll position (sessionStorage).
  4. HTMX partials are answered only to the element that asks for them (`HX-Target`); boosted and history requests get whole pages.
  5. Small touches without a framework: page transitions (View Transitions API), a delayed progress bar, forms disabled while sending, an error toast. Pop-ups are bottom sheets below 768px (swipe down or tap outside to close; opening one doesn't bring up the keyboard) and centred cards above. Below 1024px Settings is a menu with one section per screen (`?section=`). Inline page scripts must be safe to run again (no top-level `let`/`const`).
- **Consequences**: No full reloads within the app; no new runtime dependency or build step. A form whose action is set by a script works because `kash.js` reads the action when sending. Without JavaScript, links and forms still work as plain page loads.


---

## ADR-021: Push Notifications, Per Person, Through One httpx Client
- **Status**: Accepted (2026-11-01)
- **Context**: A failed scheduled sync, an overdue bill or a pile of uncategorized transactions only shows if you open the right page. Kash already installs as a PWA, so Web Push can reach a phone without a Kash-run server in between.
- **Decision**:
  1. Standard Web Push (RFC 8291 encryption, RFC 8292 VAPID) with `http-ece` and `py-vapid` on the existing `httpx`, not `pywebpush`, which adds `aiohttp` and `requests`. No vendor SDK (ADR-018).
  2. Each device is a row in `push_subscriptions` tied to the login that turned it on, never to `OWNER_USER_ID`, because each person has their own phone (extends ADR-019). The endpoint is unique, so a device moves to whoever subscribes on it next. A push service's 404 or 410 deletes the row, and logging out unsubscribes the device.
  3. The app makes its VAPID keys the first time Settings opens and stores them in `user_settings`, the private key encrypted (AES-256-GCM). There's nothing to configure. They stay off the `UserSettings` domain model because they're never shown or edited with the settings. If the private key can't be decrypted, sending stops and Settings offers a reset; nothing regenerates by itself, so a mistyped `SECRET_KEY` can't cost every device its subscription.
  4. The VAPID subject is the project URL, not an email, so no personal data reaches a push service. `py_vapid` needs `no-strict` to accept a URL with a path.
  5. Endpoints come from the browser and the server POSTs to them, so only public `https` hosts are accepted, redirects aren't followed, and logs show the host alone.
  6. Notifications name a bill or account but never show an amount: they can appear on a locked phone.
  7. Each person picks their alerts and a daily hour (`users.notification_prefs`, JSON, bad values fall back to defaults). The data they're about stays shared: the check looks at the household once and tells each person separately.
  8. An hourly background task, separate from the sync schedule, which waits forever when sync is off and which the Sync button bypasses. It waits out a running sync, so transfers are paired and the AI has run. Bills, categories and budgets go out with the first tick after your chosen hour; sync problems go out on any tick.
  9. "Told already" is a row with a unique key per person, kind and thing (`notifications_sent`). A rule only lists what qualifies now, and its key decides when it can fire again: a bill's key is its due date, a sync problem's holds the last good sync, so a recovery re-arms it with no cleanup. Keys are claimed before sending and released if no device took the message, so a crash can lose an alert but never doubles one.
  10. Large transactions and low balances go out hourly because they're stale by morning, but hold from 22:00 to 07:00 household time, since default syncs run overnight. Sync problems ignore the hold. Large transactions wait until they post: a hold can post under a new id at a new amount, so alerting on pending ones could say it twice. Low balances use one optional limit per checking, savings or cash account, never a card or loan, whose sign varies by bank, and the balance shown on screen. A stale balance neither alerts nor counts as recovered.
  11. Sync problems include a bank that stopped updating, which SimpleFIN reports as no error at all (see `TASK-P7-14`). SimpleFIN refreshes each bank login on its own, so a login counts when all its accounts' balance dates are 3+ days old: a personal login can stall while a business login at the same bank keeps going, and one dormant account at a working login doesn't count. Each account keeps the login it was last reported through (`accounts.login_id`, SimpleFIN's `conn_id`, migration 0026); accounts not synced since then count with their bank. An overdue alert waits while the bank's data is that stale, because "no payment yet" means nothing then.
- **Consequences**: Needs HTTPS, plus iOS 16.4+ from the Home Screen; the page explains which applies. The server must reach the push services (Apple, Google, Mozilla) over outbound HTTPS. They see only encrypted bytes and which device to wake. Changing keys ends every subscription.



---

## ADR-022: Profiles Hold the Books
- **Status**: Accepted (2026-12-10)
- **Context**: A household wants a business's books kept apart from its personal ones: their own accounts, categories, rules, bills and reports, in the same Kash (docs/BUSINESS_PROFILE.md). Every data table has a `user_id` that always held `OWNER_USER_ID` (ADR-010), and its foreign key points at `users`, so a second set of books needs something else for `user_id` to point at.
- **Decision**:
  1. A `profiles` table holds the sets of books: `kind` (personal or business), `name`, `owner_user_id` (the household's login), `settings`, `sort_order`, `archived_at`. The personal profile's id is `OWNER_USER_ID`, so every existing row already belongs to it and migration 0022 changes no rows.
  2. The 13 tables of books (accounts, ai_runs, ai_suggestions, bill_detection_candidates, bill_dismissals, bills, budgets, categories, category_groups, goals, recurring_transactions, rules, transactions) keep the column name `user_id`, which now means the profile, and its foreign key points at `profiles`. The household's tables (`user_settings`, `bank_connections`, `merchant_icons`) and each login's (`users`, `push_subscriptions`, `notifications_sent`) still point at `users`.
  3. Routes take the profile from `CurrentProfile` (`web/deps.py`), which the middleware sets; until there's a switcher it is always the personal profile. `OWNER_USER_ID` in code now means only the household. A row fetched by id from a URL or form is used only if it belongs to the current profile (`in_profile`); another profile's id behaves as if it didn't exist.
  4. Work no page starts (after a sync, the scheduler's snapshots and AI, bill refreshes, alerts) runs for every profile of the household (`services/profiles.py`). Bank connections stay the household's; alerts stay per person and cover every profile.
  5. SQLite can't alter a foreign key, so 0022 rebuilds each table from its own stored `CREATE TABLE` text with only the `user_id` reference changed, keeping every other column, default and `ON DELETE` exactly. It runs with foreign keys off (as on Alembic's connection), checks row counts per table, and fails if the rebuild broke a link that wasn't already broken.
- **Consequences**: Nothing visible changes yet. A business profile, a switcher and moving accounts between profiles come next (docs/BUSINESS_PROFILE.md). `tests/test_profiles.py` seeds a second profile with one row of every kind and checks every page and every action that takes an id; a new action of that kind must be added there. `TASK-P8-05` (separate logins with separate data) can build on profiles: a login gets access to some of them.
- **Update (2026-12-10, the switcher)**: The current profile comes from a `kash_profile` cookie (httponly, SameSite=Lax, 400 days); a GET with `?profile=<id>` switches and sets it. An id that isn't one of the household's live profiles means the personal one. Every page's `<main>` carries `data-kash-profile`, and `kash.js` sends it as `X-Kash-Profile` on each HTMX request. A POST, PUT, PATCH or DELETE whose header names another profile than the cookie's (the books were switched in another tab) is refused: the middleware redirects back with "You switched to … in another tab, so nothing was saved here." Logging out is exempt. The switcher (sidebar on desktop, a pill above the page on a phone) shows only once there's a second profile.

## ADR-023: What Counts in a Business's Books
- **Status**: Accepted (2026-12-10)
- **Context**: A business profile (ADR-022, docs/BUSINESS_PROFILE.md section 3) needs revenue, cost of goods sold and operating expenses, and money moving between the owner and the business must be neither profile's income nor spending. Income was found by its group's *name* ("Income"), so renaming that group quietly broke income.
- **Decision**:
  1. Migration 0023 adds `category_groups.kind`: `income`, `cost_of_sales` or `expense` (the default); a group named Income is backfilled to `income`. Income, revenue and the dashboard figures go by kind (`ledger.py`), so a group's name is free. Categories → a group's "Counts as" sets it; cost of goods sold is offered only in a business.
  2. A new business (Settings → Books → Add a business) is seeded with its own groups: Revenue (income), Cost of goods sold, Operating expenses (named after Schedule C lines) and Owner & financing (Owner draws, Owner contributions, Transfers, Credit card payment, Loans), whose categories are all transfer categories, so they count as neither income nor spending. Its default rules are a short business set (transfers, card payments, bank fees, payroll, shipping, phone, fuel, software); Rules → Reset to defaults in a business restores those.
  3. After each sync, a payment out of a business account and a deposit of the same amount into a personal account within the transfer window (or the reverse) are paired across profiles (`services/business.py`, `link_owner_transfers`). The business side is filed as Owner draws (or Owner contributions) and the personal side as Transfers if it had no category. Only uncategorized or transfer-category legs (and, on the business side, a deposit the deposit default filed) are paired: a business payment filed as wages or any other expense, and a personal paycheck filed as Salary, are never paired. S-corp payroll stays a business expense and personal income.
  4. The deposit default: in a business, a posted deposit that no rule, transfer or owner contribution claimed gets Sales & services, before the AI runs. A vendor refund is expected to be caught first by that vendor's rule, and anything else is fixed by recategorizing it. It can be turned off or pointed at another income category per business (Settings → Books). The choice lives in `profiles.settings` (`deposit_default`, `deposit_category_id`), with `draw_category_id` and `contribution_category_id` saved at creation, so renaming those categories doesn't break pairing.
  5. An account can move to other books (Accounts → edit → Move to other books). Its transactions and recurring items move with it in one database transaction; their categories are cleared (they're the old books'), bill payments it matched are unmatched, its AI suggestions and split categories dropped, and bills and bill candidates pointing at it let go. The new books' rules, owner pairing and deposit default then file what they can, and the AI runs after. A held account from the bank can be added straight to a business. A connection added from a business puts the accounts its first sync creates there; an account whose SimpleFIN id another connection already syncs is not created again (every token of a SimpleFIN account sees every bank linked there, so one connection is enough). One bank account seen through two logins at its bank (personal and business, both linked in Bridge) is kept once: the copy Kash doesn't follow is skipped on every sync and nothing about it is stored, so if the followed login goes away the copy is relinked like a re-added account. Retiring that copy's id ("replaces this account") would have made the account go quiet with no alert, since its bank still updates (docs/BUSINESS_PROFILE.md section 2).
  6. A business has no bills, budget or goals (those pages redirect to its dashboard); its dashboard says Revenue, Operating expenses, Operating profit and Business cash, with an Owner draws card, and keeps its own layout in `profiles.settings.dashboard_layout`. The AI is told when it's filing a business's transactions.
- **Consequences**: Personal books count exactly as before. The profit and loss report (Reports → Profit and loss, `services/profit_and_loss.py`) reads the same kinds and counts exactly as the dashboard does. Settings the household shares (AI, sync, currency, display) are read with the household's id (`household_of`), never a business's. Pairing only sees accounts Kash has: a draw to an account it doesn't see stays a business payment to be filed by hand.

## ADR-024: Receivables, and the Deposits That Pay Them
- **Status**: Accepted (2026-12-10)
- **Context**: A business wants to know what customers owe it and when it's paid, without filing every deposit by hand (docs/BUSINESS_PROFILE.md section 5). Bank text rarely names the invoice, and often names the payer differently from the customer, so a deposit has to be matched on amount, name and timing, and an uncertain match must be asked about, never guessed.
- **Decision**:
  1. Migration 0024 adds four tables, each owned by a profile: `receivables` (what a customer owes: customer, reference, amount, issued, due and expected dates, payer hints, status open / needs_review / paid / void, how it was paid, a void reason), `receivable_matches` (one deposit and the receivables it pays, with a score, the reasons and a status suggested / applied / rejected / superseded), `receivable_match_items` (the receivables of a match) and `customer_payer_names` (names a customer's payments arrived under). `client_id` is there for receivables an app sends; its foreign key comes with the API (0025).
  2. Only a business's books have receivables, and only their deposits are matched: posted money in on an active checking, savings or cash account, not a transfer, not ignored, and uncategorized or in a revenue category, so a deposit filed as a refund, a loan or an owner contribution is left alone. A deposit counts from the invoice date to 60 days after the due date.
  3. Each (deposit, receivables) pair is scored out of 100 (`services/receivables.py`): the amount (exact 60, under by up to 5% as a fee or discount 30, under by up to 20% as a short pay 10, anything else rules it out), the payer (a name this customer paid under before, or one of its payer hints, 30; the bank text naming the customer 20) and timing (within 7 days of the expected date 10, else 5). One deposit can pay two to four of one customer's receivables only at their exact total. When another deposit or invoice scores within 10 points, the match is capped at 89 and says so. Pairs are assigned best first, each deposit and each receivable once.
  4. A match at or above the business's threshold (90 by default; 95, 100 or always ask, under Settings → Books) whose amount is exact is applied: the receivables are paid, the deposit is filed in the revenue category if it was uncategorized or in the deposit default's category (the old category is kept on the match), and the payer's name is learned for that customer. Anything from 50 up waits on the Receivables page, with its reasons, for Confirm paid or Not this one; a rejected pair is never suggested again. Below 50 nothing is shown.
  5. Matching runs after each sync, after transfer and owner pairing and before the deposit default, so a deposit that pays an invoice is filed by the match; also on Check now, after a receivable is added or changed, and when an account moves in. Moving an account out reopens what its deposits paid (`release_account`), and a match whose deposit was deleted reopens its receivables on the next run.
  6. By hand: add, edit and delete receivables made in Kash; Mark paid with one of the likely deposits or with none (cash, or an account Kash doesn't see); Mark unpaid, which rejects the match and gives the deposit back its old category if it's still in the revenue one; Void (cancelled, paid some other way, written off), which is final. Paid and void receivables stay, collapsed and searchable.
  7. Two alerts per person (ADR-021), each with its own switch: `receivable_review` ("A payment needs review in Northwind Studio"), once per suggestion and quiet overnight, and `receivable_overdue`, once per receivable a week past due, waiting while that business's banks are behind. Neither carries an amount, and tapping one opens that business's books.
- **Consequences**: `services/matching.py` holds what bills and receivables share (a payee named in bank text, an amount within a percentage, the closest unused transaction). Deposit wording (ACH credit, mobile and remote deposits, incoming wires, "Zelle from", "transfer from") is stripped from merchant names, so the payer comes first and learned names stay stable. A deposit that paid something says so in its pop-up ("Pays INV-1013 · Northwind Client"). A business's bottom bar becomes Dashboard, Receivables, Reports, Accounts, More, with Transactions under More, and its dashboard gets a Receivables card. Receivables from other apps (the API) are the next step and use the same matching.

## ADR-025: API v1 and Tokens for Connected Apps
- **Status**: Accepted (2026-12-10)
- **Context**: A business usually keeps its invoices in another app. Typing them into Kash again is the work receivables (ADR-024) should save, and teaching Kash to call each app would make every integration Kash's code. So Kash opens a small, general API instead: an app sends its invoices under its own ids and reads back whether they've been paid (docs/BUSINESS_PROFILE.md section 6, docs/API.md). Nothing in it names an app or a trade. Until now nothing reached Kash without the login cookie.
- **Decision**:
  1. Migration 0025 adds `api_clients`, one row per app connected to a business profile: a name, scopes, the revenue category for the deposits that pay its receivables, and its token's SHA-256 hash with a short hint, never the token. `receivables.client_id` gets its foreign key (ON DELETE SET NULL), and `receivables.voided_at` records when one was voided. On SQLite, `receivables` is rebuilt from its stored CREATE TABLE text the way 0022 rebuilt the books' tables.
  2. **The app owns its receivables, not its token.** A token is `kash_` plus 32 random bytes in base64url, shown once (a ten-minute cookie carries it to Settings, as invite links do), looked up by hash, and random enough that SHA-256 is the right hash (as for invite links, ADR-019). A new token stops the old one at once and keeps the receivables. An app can be turned off and on. Removing it keeps its receivables as if added by hand.
  3. The API is its own FastAPI app mounted at `/api/v1` (`src/kash/api/`), with its own error shape (`{"error": {"code", "message", "field"}}`, FastAPI's validation errors reshaped) and its own OpenAPI, which is served only behind the login (Settings → Connected apps → API reference). The web middleware lets `/api/` through without its login redirect or same-origin check, because the API reads only `Authorization: Bearer` and never the session cookie, so there's nothing for CSRF to abuse. A token works only while its app is on and its business exists, isn't archived and is a business. With no app connected, every request is refused, so there's no separate switch.
  4. Scopes are given per app; `receivables` is the only one offered until the profit and loss is served (build step 6 adds `reports`). An app reads and writes only the receivables it sent: another app's, a hand-added or another business's id is `404`. Responses carry what the app sent plus each payment's date, amount, how it matched, its score, the fixed reasons and the app's other receivables paid by the same deposit. They never carry transaction ids, bank text, accounts, categories or learned names. To keep that true, a batch (one deposit paying 2 to 4 receivables) now joins only receivables from one source, so its reasons name no one else's invoices.
  5. `PUT /receivables/{external_id}` replaces the receivable and is idempotent: an identical PUT changes nothing, not even `updated_at`. Receivables' timestamps are now set by Kash rather than the database, so they carry microseconds on SQLite too, which `updated_since` and the cursors (`updated_at`, then id) compare. Changing a paid receivable's amount or dates is `409 receivable_paid`, anything on a void one `409 receivable_void`. `void` is final and idempotent. Writes for one business go one at a time (an in-process lock; one worker, ADR-016), so two sends of a new id can't both create it.
  6. Limits live in memory: 60 requests a minute per app, then `429` with `Retry-After`; ten wrong tokens per address in 15 minutes, like failed logins; bodies up to 64 KB (`413`). `last_used_at` is written at most once a minute.
  7. Settings → Connected apps (shown once there's a business) connects apps per business, shows the token and the Kash address once with a warning when the page isn't on HTTPS, and lets you rename an app, change its revenue category, make a new token, turn it off and on, and remove it. A receivable an app sent says so on the Receivables page.
- **Consequences**: `/api/docs` (the web app's own docs, debug only) moved to `/docs`, since `/api/` now belongs to the API. Review stays in Kash: the API can't confirm or reject a match (decision 12), which can come later without breaking v1, as can webhooks. Every request is authenticated by a database lookup; at a household's scale that's nothing. Behind a reverse proxy, the per-address limit sees the proxy's address unless `FORWARDED_ALLOW_IPS` is set, as for failed logins.
- **Update (2026-12-10, the profit and loss)**: The `reports` scope opens `GET /api/v1/reports/profit-and-loss?start=…&end=…&period=month|quarter|year`: the same cash-basis numbers as Reports → Profit and loss (`services/profit_and_loss.py` now loads them for both), with each period's totals, the whole range's, and the amount per period of each category by name. Owner draws and contributions come apart from the profit. At most 60 periods, so a long range is asked for by quarter or year rather than made coarser without saying. Only totals and category names leave Kash, never transactions, bank text or accounts. Category names are the user's own, so a new app gets `receivables` only and `reports` is ticked by hand in Settings.
