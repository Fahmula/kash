# Kash: Master Project Plan & Roadmap

## 1. Overview & Vision
**Kash** is an independent, self-hosted personal finance and budgeting platform. It blends the simplicity, clean ledger layout, category structure, and rules engine of Securo Finance with the modern, mobile-first navigation and automated recurring bill detection inspired by Sure Finance.

Kash is built as an independent, original codebase with its own architectural principles, domain modeling, and user experience.

---

## 2. Guiding Principles & Methodology
1. **Clean-Room & Independent Codebase**: No code, assets, or proprietary algorithms are copied from reference repositories (`securo`, `sure`).
2. **UI-First with Production Architecture**: Establish interfaces, data contracts, and domain models first. Build a fully functional, responsive UI backed by a centralized, realistic demo data provider before connecting the database.
3. **Zero UI Rewrite on DB/Sync Cutover**: UI routes and components interact with abstract repository/service interfaces. Swapping demo data for PostgreSQL or live bank data requires changing configuration/dependency injection, not rewriting templates or routes.
4. **Monetary Rigor**: All financial values are handled using Python `Decimal` and database `NUMERIC(18, 4)`. Floating-point numbers are strictly forbidden in monetary paths.
5. **Explainable Intelligence over Black-Box AI**: Core features (categorization rules, budgeting, and automatic bill detection) rely on deterministic, explainable heuristic algorithms. AI is strictly an optional enhancement (Phase 8).
6. **Safety & Security First**: Bank credentials and access tokens are encrypted at rest using AES-GCM; regex rules are protected against catastrophic backtracking (ReDoS); test suites run against deterministic fixtures.

---

## 3. Phase & Milestone Roadmap Overview

| Phase | Description | Status |
|---|---|---|
| **Phase 0** | Discovery, Reference Inspection, Architecture & Plan Approval | [x] Completed |
| **Phase 1** | Repository Foundation, Design System, Data Contracts & Environment | [x] Completed |
| **Phase 2** | Responsive UI Shell & Functional Screens with Centralized Demo Data | [x] Completed |
| **Phase 3** | PostgreSQL Database, Migrations & Core Financial Logic | [x] Completed |
| **Phase 4** | Categories, Rules Engine, Budgets & Matching Rules Parity | [x] Completed |
| **Phase 5** | Bank Provider Abstraction & Synchronization Integration | [x] Completed |
| **Phase 6** | Automatic Bill Detection, Recurrence Engine & Review Workflow | [ ] Ready to start |
| **Phase 7** | Frontend Integration, Reports, Recurring Transactions & Polishing | [ ] Pending Phase 6 |
| **Phase 8** | Security Hardening, Automated E2E Testing, Backups & Docker Deployment | [ ] Pending Phase 7 |
| **Phase 9** | Optional AI Insights & Future Enhancements | [ ] Backlog |

---

## 4. Detailed Task Breakdown

### Phase 0: Discovery, Requirements & Architecture Approval
- [x] `TASK-P0-01`: **Workspace & Reference Inspection**
  - *Description*: Inspect workspace folders, reference image, and local `securo` reference codebase. Document findings, license boundaries, and reference capabilities.
  - *Dependencies*: None.
  - *Acceptance Criteria*: Confirmed AGPL-3.0 boundary for `securo`, analyzed UI reference layout, verified external status of `sure` (community fork of Maybe, no local repo present).
  - *Status*: [x] Completed.
- [x] `TASK-P0-02`: **Initial Git & Safety Configuration**
  - *Description*: Set up `.gitignore` to isolate `securo/`, secrets, databases, and temporary build files. Create `.env.example`.
  - *Dependencies*: None.
  - *Acceptance Criteria*: Untracked reference files ignored, template environment created without real credentials.
  - *Status*: [x] Completed.
- [x] `TASK-P0-03`: **Project Documentation Architecture**
  - *Description*: Create the complete documentation suite: `PROJECT_PLAN.md`, `FEATURES.md`, `ARCHITECTURE.md`, `DATA_MODEL.md`, `DECISIONS.md`, `PROGRESS.md`, `TESTING.md`.
  - *Dependencies*: `TASK-P0-01`.
  - *Acceptance Criteria*: All 7 documentation files created with consistent cross-references, stable task IDs, and detailed specifications.
  - *Status*: [x] Completed.
- [x] `TASK-P0-04`: **Plan Review & User Approval**
  - *Description*: Present architectural plan, bill detection design, and initial decisions to user for review and sign-off.
  - *Dependencies*: `TASK-P0-03`.
  - *Acceptance Criteria*: User review completed and explicit approval received to begin Phase 1.
  - *Status*: [x] Completed (User Approved 2026-09-28).

---

### Phase 1: Repository Foundation, Design System, Data Contracts & Environment
- [x] `TASK-P1-01`: **Project Structure & Dependency Management**
  - *Description*: Initialize Python project using `pyproject.toml` (FastAPI, Uvicorn, Jinja2, Pydantic v2, SQLAlchemy 2.0, Alembic, httpx, python-multipart, cryptography). Set up `src/kash` directory structure.
  - *Dependencies*: `TASK-P0-04`.
  - *Acceptance Criteria*: Clean project packaging, lockfile, and virtual environment setup with all core dependencies.
  - *Verification*: `pytest` and `uvicorn src.kash.main:app` can be invoked.
  - *Status*: [x] Completed.
- [x] `TASK-P1-02`: **Tailwind CSS & DaisyUI Asset Pipeline**
  - *Description*: Configure modern CSS build using Tailwind CSS and DaisyUI. Provide compiled CSS and vendor Lucide SVG icons for server-side template rendering without frontend build dependencies during development.
  - *Dependencies*: `TASK-P1-01`.
  - *Acceptance Criteria*: DaisyUI themes (light/dark) working, stylesheet compiled to `src/kash/web/static/css/`.
  - *Verification*: Static assets load correctly with HTTP 200 and proper MIME types.
  - *Status*: [x] Completed.
- [x] `TASK-P1-03`: **Pydantic Domain Data Contracts**
  - *Description*: Create Pydantic v2 schemas for all core entities: Account, Transaction, Category, Rule, Bill, BillCandidate, RecurringTransaction, Budget, DashboardSummary. All monetary fields must use `Decimal`.
  - *Dependencies*: `TASK-P1-01`.
  - *Acceptance Criteria*: Full type validation, serialization/deserialization tests passing with strict Decimal enforcement.
  - *Verification*: Unit tests in `tests/test_schemas.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P1-04`: **Abstract Data Provider & Repository Interfaces**
  - *Description*: Define Python typing `Protocol` or `ABC` interfaces (`AccountRepository`, `TransactionRepository`, `BillRepository`, `BudgetRepository`, `CategoryRepository`, `RuleRepository`).
  - *Dependencies*: `TASK-P1-03`.
  - *Acceptance Criteria*: Repository protocols define asynchronous CRUD and query methods.
  - *Verification*: Type checking via `mypy`.
  - *Status*: [x] Completed.
- [x] `TASK-P1-05`: **Development Environment & Docker Compose Setup**
  - *Description*: Create `docker-compose.yml` defining PostgreSQL 16 service with volume persistence, health checks, multi-stage Dockerfile, and FastAPI `/healthz` and `/readyz` endpoints.
  - *Dependencies*: `TASK-P1-01`.
  - *Acceptance Criteria*: Health check endpoints return HTTP 200; Docker Compose configuration valid.
  - *Verification*: `tests/test_main.py` verifies `/healthz` and `/readyz`.
  - *Status*: [x] Completed.

---

### Phase 2: Responsive UI Shell & Functional Screens with Centralized Demo Data
- [x] `TASK-P2-01`: **Centralized Demo Data Provider Implementation**
  - *Description*: Implement `DemoDataProvider` implementing all repository interfaces. Generate realistic, internally consistent financial data: 5 accounts, 100+ transactions spanning 90 days, 15 categories, 5 upcoming bills, 2 recurring subscriptions, and a monthly budget.
  - *Dependencies*: `TASK-P1-04`.
  - *Acceptance Criteria*: Zero hardcoded values in templates. All screen queries fulfilled via `DemoDataProvider`.
  - *Verification*: Data provider unit test verifying mathematical consistency (e.g. account balances match transaction sums).
  - *Status*: [x] Completed.
- [x] `TASK-P2-02`: **Responsive Application Layout Shell**
  - *Description*: Build `base.html` template. Mobile: fixed bottom navigation bar with active indicators (Dashboard, Bills, Budget, Accounts, More). Desktop: responsive left sidebar navigation with search bar, notifications, and profile menu.
  - *Dependencies*: `TASK-P1-02`, `TASK-P2-01`.
  - *Acceptance Criteria*: Seamless transition between mobile (<768px) and desktop layouts, matching the UI concept image.
  - *Verification*: Responsive layout rendered and verified at 375px (mobile) and 1440px (desktop) viewports.
  - *Status*: [x] Completed.
- [x] `TASK-P2-03`: **Dashboard Screen Implementation**
  - *Description*: Implement Dashboard route and Jinja2/HTMX templates: Total Net Worth card with monthly trend, Income/Expense split cards, Budget Progress bar, Recent Transactions list, and Upcoming Bills preview.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Visual layout mirrors the reference concept image. HTMX used for partial refreshes.
  - *Verification*: Render test via FastAPI TestClient verifying all cards and values.
  - *Status*: [x] Completed.
- [x] `TASK-P2-04`: **Accounts Screen Implementation**
  - *Description*: Implement Accounts route and templates: Net worth header, grouped accounts (Checking, Savings, Credit Cards, Investments, Cash), account balance cards, connection status badges, and recent account activity.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Account balances show negative values in red for debt, positive in green/neutral; modal for adding manual account.
  - *Verification*: FastAPI TestClient assertions on HTML output and account lists.
  - *Status*: [x] Completed.
- [x] `TASK-P2-05`: **Transactions Screen Implementation**
  - *Description*: Implement searchable and filterable transaction list: search input (debounce via HTMX), account/category/date filters, debit/credit styling, split transaction indicator, and transaction edit modal.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Instant HTMX filtering without full page reloads.
  - *Verification*: Filter search query tests with mock transactions.
  - *Status*: [x] Completed.
- [x] `TASK-P2-06`: **Bills Screen Implementation**
  - *Description*: Implement Bills screen: "Upcoming Bills" section with due dates and countdown badges, "Recurring Subscriptions" section, and "Add Bill" modal. Include the "Detected Bills" review banner.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Direct visual alignment with the "Bills" mobile screen from reference concept image.
  - *Verification*: Render tests for upcoming bills and detected candidate review banners.
  - *Status*: [x] Completed.
- [x] `TASK-P2-07`: **Budget Screen Implementation**
  - *Description*: Implement Budget screen: Month selector (`< April 2025 >`), circular progress donut (Spent vs Budgeted vs Remaining), and category progress bars with percentage and status colors.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Visual donut gauge, category bars matching reference image.
  - *Verification*: Render test with various budget utilization levels (under, near limit, overspent).
  - *Status*: [x] Completed.
- [x] `TASK-P2-08`: **More Screen & Secondary Navigation**
  - *Description*: Implement "More" screen on mobile and secondary pages: Categories manager, Rules manager, Reports preview, Goals placeholder, Settings, Bank Connections, and Data & Backup.
  - *Dependencies*: `TASK-P2-02`.
  - *Acceptance Criteria*: Clean list navigation linking to all system configuration modules.
  - *Verification*: Route tests ensuring all sub-pages resolve with HTTP 200.
  - *Status*: [x] Completed.

---

### Phase 3: PostgreSQL Database, Migrations & Core Financial Logic
- [x] `TASK-P3-01`: **SQLAlchemy 2.0 Async Models**
  - *Description*: Create declarative ORM models matching `DATA_MODEL.md` with explicit foreign keys, indexes, cascades, and `Numeric(18, 4)` types.
  - *Dependencies*: `TASK-P1-05`, `TASK-P1-03`.
  - *Acceptance Criteria*: Fully typed async models with Mapped annotations.
  - *Verification*: Unit tests verifying table creation and relation definitions.
  - *Status*: [x] Completed.
- [x] `TASK-P3-02`: **Alembic Database Migration Pipeline**
  - *Description*: Configure Alembic for async migrations. Create initial migration revision for all tables and indices.
  - *Dependencies*: `TASK-P3-01`.
  - *Acceptance Criteria*: `alembic upgrade head` cleanly creates all tables in PostgreSQL. `alembic downgrade base` cleanly reverts.
  - *Verification*: Automated migration test running upgrade and downgrade against live PostgreSQL container.
  - *Status*: [x] Completed.
- [x] `TASK-P3-03`: **SQLAlchemy Database Repositories**
  - *Description*: Implement `DatabaseDataProvider` satisfying the same repository protocols as `DemoDataProvider`.
  - *Dependencies*: `TASK-P3-02`.
  - *Acceptance Criteria*: Async CRUD operations with clean session management, pagination, and transactional safety.
  - *Verification*: Integration tests running against test database.
  - *Status*: [x] Completed.
- [x] `TASK-P3-04`: **Core Financial Ledger & Calculation Engine**
  - *Description*: Build domain service for financial arithmetic: running balances, net worth calculation, cash flow calculation (income vs expenses), transfer exclusion, and debt handling.
  - *Dependencies*: `TASK-P3-03`.
  - *Acceptance Criteria*: Strict prevention of double-counting credit card payments or inter-account transfers.
  - *Verification*: 100% unit test coverage on financial calculation edge cases (negative balances, multi-currency, fee deductions).
  - *Status*: [x] Completed.

---

### Phase 4: Categories, Rules Engine, Budgets & Matching Rules Parity
- [x] `TASK-P4-01`: **Category Taxonomy & Hierarchy Service**
  - *Description*: Implement two-tier category system (Category Groups & Categories), default initial seed data (Housing, Food, Utilities, Transport, etc.), icon/color assignment, and custom category management.
  - *Dependencies*: `TASK-P3-03`.
  - *Acceptance Criteria*: Seed script initializes default taxonomy; API/UI supports creating, updating, and hiding categories.
  - *Verification*: Unit and integration tests for category hierarchy.
  - *Status*: [x] Completed.
- [x] `TASK-P4-02`: **Transaction Rule Engine & Safe Regex Evaluator**
  - *Description*: Build deterministic, pure-function rule engine supporting conditions (contains, equals, starts_with, regex, numeric comparisons) and actions (set_category, set_description, set_payee, append_notes, ignore). Implement safe regex compilation with timeout guards against ReDoS.
  - *Dependencies*: `TASK-P3-03`.
  - *Acceptance Criteria*: Safe evaluation of rules in priority order. Rule tester endpoint that previews matches on past transactions without mutating data.
  - *Verification*: Test suite testing complex conditions, nested AND/OR logic, and pathological regex patterns.
  - *Status*: [x] Completed.
- [x] `TASK-P4-03`: **Categorization & Matching Rules Separation & UI Parity**
  - *Description*: Implement separate tabs for Categorization Rules and Matching Rules matching reference design, criteria summary badges, and execution controls.
  - *Dependencies*: `TASK-P4-02`.
  - *Acceptance Criteria*: Full visual and functional separation with clean toggle states.
  - *Verification*: Tests in `tests/test_rules_ui.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P4-04`: **Click-to-Edit Rule Workflows**
  - *Description*: Interactive click-to-edit modal for existing categorization and matching rules, allowing modifying conditions, actions, priority, and links/suggests mode.
  - *Dependencies*: `TASK-P4-03`.
  - *Acceptance Criteria*: Clicking any rule row opens pre-populated edit modal; updates persist accurately.
  - *Verification*: Automated tests verifying rule updates in `tests/test_rules_ui.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P4-05`: **Budgeting Engine & Rollover Calculations**
  - *Description*: Implement monthly category budgeting logic: budget vs actual calculation, remaining amount, optional rollover from previous month, and overspending warnings.
  - *Dependencies*: `TASK-P3-04`, `TASK-P4-01`.
  - *Acceptance Criteria*: Budget calculations correctly factor in split transactions and exclude transfers.
  - *Verification*: Unit tests for month-to-month rollovers and multi-category aggregations.
  - *Status*: [x] Completed.

---

### Phase 5: Bank Provider Abstraction & Synchronization Integration
- [x] `TASK-P5-01`: **Bank Provider Interface & Data Abstraction**
  - *Description*: Define abstract `BankProvider` protocol: `exchange_token()`, `fetch_accounts()`, `fetch_transactions(since, until)`. Create normalized data transfer objects.
  - *Dependencies*: `TASK-P3-03`.
  - *Acceptance Criteria*: Uniform interface allowing multiple bank sync implementations.
  - *Verification*: Type compliance checking and schemas in `src/kash/domain/protocols.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P5-02`: **Mock Bank Provider & Sync Test Harness**
  - *Description*: Build `MockBankProvider` that simulates bank synchronization with deterministic datasets, incremental sync (new charges appearing on subsequent syncs), and network error simulation.
  - *Dependencies*: `TASK-P5-01`.
  - *Acceptance Criteria*: Can simulate initial full sync and incremental daily sync without external network dependencies.
  - *Verification*: Test suite validating provider behavior under normal and simulated failure conditions in `tests/test_bank_sync.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P5-03`: **SimpleFIN Bridge Provider Implementation**
  - *Description*: Implement `SimpleFINProvider`: decode setup token, claim access URL, store encrypted credentials, fetch `/accounts?version=2`, handle rate limiting (24 req/day), map accounts and transactions, and handle 90-day query windows.
  - *Dependencies*: `TASK-P5-01`.
  - *Acceptance Criteria*: Production-grade SimpleFIN integration matching protocol specification; credentials encrypted with AES-GCM; zero plaintext secret exposure.
  - *Verification*: Mocked HTTP test suite covering token claim, error codes, and transaction parsing in `tests/test_bank_sync.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P5-04`: **Sync Orchestration & Deduplication Service**
  - *Description*: Implement `BankSyncService`: manages synchronization lifecycle, duplicate detection via external transaction IDs and date/amount/payee fuzzy fingerprinting, automatic rule application on newly imported transactions, and automatic bill detection trigger.
  - *Dependencies*: `TASK-P5-03`, `TASK-P4-02`, `TASK-P4-03`.
  - *Acceptance Criteria*: Repeated syncs produce zero duplicate transactions. Newly synced charges are automatically categorized by rules and evaluated for bill recurrence.
  - *Verification*: End-to-end sync integration tests in `tests/test_bank_sync.py` and UI tests in `tests/test_connections_ui.py`.
  - *Status*: [x] Completed.
- [x] `TASK-P5-05`: **Real Account Integration, Rule Refinement & Accounts Redesign**
  - *Description*: Resolve real-world SimpleFIN sync challenges: fix greedy `withdrawal` regex rule, auto-detect investment accounts (`Individual`, `SPAXX`, `Fidelity`, etc.), exclude investment purchases from monthly expense calculations, decouple Total Balance on dashboard from investment assets, embed SimpleFIN sync directly on `/accounts`, add per-account sync disabling toggles, and remove horizontal scrolling from `/transactions` on mobile.
  - *Dependencies*: `TASK-P5-04`.
  - *Acceptance Criteria*: Real bank accounts sync cleanly without misclassifying debits as transfers; investments do not inflate expenses or liquid balance; mobile transactions view requires zero horizontal scrolling.
  - *Verification*: Automated unit and UI test suite with 97 passing tests.
  - *Status*: [x] Completed.

---

### Phase 6: Frontend Integration, Reports, Recurring Transactions & Polishing
- [ ] `TASK-P6-01`: **Dynamic Cutover to Database & Provider Mode**
  - *Description*: Wire application configuration so setting `DATA_PROVIDER=database` seamlessly switches repository dependencies from `DemoDataProvider` to `DatabaseDataProvider`.
  - *Dependencies*: `TASK-P3-03`, `TASK-P2-03`.
  - *Acceptance Criteria*: Entire UI works identically against live database as it did against demo data.
  - *Verification*: Automated smoke tests passing in both `demo` and `database` modes.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P6-02`: **General Recurring Transactions Module**
  - *Description*: Implement backend and UI for general recurring transactions (recurring income like salary, recurring inter-account transfers, debt payments). Keep cleanly separated from the "Bills" UI section.
  - *Dependencies*: `TASK-P4-04`.
  - *Acceptance Criteria*: General recurring transactions support customizable recurrence schedules and cash flow forecasting.
  - *Verification*: Recurrence calculation tests.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P6-03`: **Financial Reports & Visualizations**
  - *Description*: Implement Reports section: Spending by Category donut chart, Income vs Expenses cash flow chart, Net Worth progression over time, date range picker, and CSV/JSON export.
  - *Dependencies*: `TASK-P6-01`.
  - *Acceptance Criteria*: Responsive charts rendering smoothly on mobile and desktop without heavy JavaScript frameworks.
  - *Verification*: Chart data endpoint validation and export data verification.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P6-04`: **Customizable Dashboard Widgets**
  - *Description*: Allow user to reorder, toggle, and customize dashboard widgets (Net worth, quick budget, upcoming bills, recent activity, cash flow chart). Persist widget layout preferences in database.
  - *Dependencies*: `TASK-P2-03`, `TASK-P6-01`.
  - *Acceptance Criteria*: Layout persists across sessions; user can reset to default layout.
  - *Verification*: UI interaction tests with HTMX widget ordering endpoints.
  - *Status*: [ ] Not Started.

---

### Phase 7: Security Hardening, Automated E2E Testing, Backups & Production Deployment
- [ ] `TASK-P7-01`: **Authentication & Session Security**
  - *Description*: Implement local authentication: password hashing with Argon2id, secure HTTP-only cookies, session expiration, and CSRF token verification on HTMX requests.
  - *Dependencies*: `TASK-P6-01`.
  - *Acceptance Criteria*: Unauthenticated requests redirected to login; session tokens verified on every mutation; protection against XSS and CSRF.
  - *Verification*: Auth security test suite covering session invalidation, tampering, and brute-force mitigation.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P7-02`: **Comprehensive Test Suite & CI Automation**
  - *Description*: Build complete test suite: Unit tests (financial logic, rules, bill detection), Integration tests (repositories, migrations, bank sync), and UI smoke tests. Target >85% code coverage on core domain services.
  - *Dependencies*: All previous tasks.
  - *Acceptance Criteria*: Single command `pytest` runs all tests and produces coverage report.
  - *Verification*: Test suite execution in under 60 seconds with 100% pass rate.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P7-03`: **Backup & Disaster Recovery Tooling**
  - *Description*: Build CLI and UI tools for full database backup (encrypted JSON export / SQL dump) and restore.
  - *Dependencies*: `TASK-P3-03`.
  - *Acceptance Criteria*: One-click backup generation; restore procedure tested and documented in `docs/PROGRESS.md`.
  - *Verification*: Backup/restore roundtrip test verifying zero data loss.
  - *Status*: [ ] Not Started.
- [ ] `TASK-P7-04`: **Production Docker Compose & Health Checks**
  - *Description*: Finalize multi-stage `Dockerfile`, production `docker-compose.yml`, health check endpoints (`/healthz`, `/readyz`), and deployment documentation.
  - *Dependencies*: `TASK-P7-01`, `TASK-P7-02`.
  - *Acceptance Criteria*: App boots from clean `docker compose up` with zero manual intervention; passes health checks.
  - *Verification*: Clean container spin-up and healthcheck verification.
  - *Status*: [ ] Not Started.

---

### Phase 8: Optional AI Features & Future Enhancements (Backlog)
- [ ] `TASK-P8-01`: **AI Insight Architecture & Pluggable Provider**
  - *Description*: Design optional `AIEngine` abstraction. Supports local LLM (Ollama) or external API (OpenAI/Anthropic/Gemini) if user configures key.
  - *Dependencies*: Phase 7 completion.
  - *Acceptance Criteria*: App functions 100% identically with or without AI configured.
  - *Status*: [ ] Backlog.
- [ ] `TASK-P8-02`: **AI-Assisted Category & Rule Suggestions**
  - *Description*: Provide smart suggestions for unclassified merchants and suggest new auto-categorization rules.
  - *Dependencies*: `TASK-P8-01`.
  - *Status*: [ ] Backlog.
- [ ] `TASK-P8-03`: **Financial Anomaly & Subscription Creep Alerts**
  - *Description*: Proactively alert user to unexpected price increases in recurring bills or anomalous spending surges.
  - *Dependencies*: `TASK-P8-01`.
  - *Status*: [ ] Backlog.

---

## 5. Backlog & Future Ideas
- **Multi-currency support with automated FX rates**
- **Receipt and invoice document attachment storage (local S3-compatible or disk)**
- **Open Financial Exchange (OFX) and QIF file import parser**
- **CSV custom column mapper with format auto-detection**
- **Passkey / WebAuthn passwordless authentication**
- **Mobile PWA manifest and offline-capable service worker**
