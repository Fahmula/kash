# Kash: System Architecture & Technical Design

## 1. System Architecture Diagram

```mermaid
flowchart TD
    subgraph Client["Client Tier (Browser)"]
        MobileUI["Mobile Web (Fixed Bottom Nav)"]
        DesktopUI["Desktop Web (Sidebar + Grid)"]
        HTMX["HTMX 2.x Engine (Partial Swaps)"]
    end

    ConnectedApp["Connected App (Bearer token)"]

    subgraph App["Application Tier (FastAPI Web Server)"]
        Router["FastAPI Route Handlers (HTML)"]
        ApiV1["API v1 (/api/v1, token auth, JSON)"]
        Templates["Jinja2 Templates + DaisyUI / Tailwind"]
        
        subgraph Services["Domain Services (Business Logic)"]
            DashboardService["Dashboard Service"]
            LedgerService["Financial Ledger & Balance Service"]
            RuleEngine["Pure Rule Engine (Regex Safety Guard)"]
            BillDetector["Heuristic Bill Detection Engine"]
            BudgetService["Budget & Rollover Service"]
            SyncService["Bank Sync Orchestration Service"]
        end

        subgraph DI["Dependency Injection & Data Access"]
            RepoInterface["Repository Protocols (ABCs)"]
            DBProvider["DatabaseDataProvider (SQLAlchemy 2.0 Async)"]
        end

        subgraph Providers["External Providers Abstraction"]
            BankProviderProto["BankProvider Protocol"]
            SimpleFIN["SimpleFIN Bridge Provider (Encrypted Auth)"]
        end
    end

    subgraph Data["Persistence Tier"]
        Postgres[(PostgreSQL 16 Database)]
        Alembic["Alembic Migrations"]
    end

    MobileUI --> HTMX
    DesktopUI --> HTMX
    HTMX --> Router
    ConnectedApp --> ApiV1
    ApiV1 --> Services
    Router --> Templates
    Router --> Services
    Services --> RepoInterface
    RepoInterface -.-> DBProvider
    DBProvider --> Postgres
    SyncService --> BankProviderProto
    BankProviderProto -.-> SimpleFIN
```

---

## 2. Technology Stack Selection & Rationale

| Layer | Technology | Version | Rationale |
|---|---|---|---|
| **Language** | Python | 3.12+ | High developer ergonomics, strong typing with Pydantic/mypy, mature financial ecosystem (`Decimal`). |
| **Web Framework** | FastAPI | 0.111+ | High performance async ASGI framework with built-in dependency injection, Pydantic validation, and OpenAPI documentation. |
| **Server-Side Rendering** | Jinja2 | 3.1+ | Clean, declarative HTML templating with zero client-side compilation overhead. |
| **Hypermedia Interactivity** | HTMX | 2.0+ | Enables reactive, SPA-like experiences (inline edits, dynamic filters, modal dialogs) without the complexity and bloat of React/Node.js build chains. Pages swap in place with `hx-boost`; `static/js/kash.js` keeps scroll and open sections after saves (ADR-020). |
| **Styling & UI Components** | Tailwind CSS & DaisyUI | 3.4+ / 4.x | Utility-first CSS coupled with DaisyUI semantic component classes (cards, stats, modals, badges, toggles). |
| **Icons** | Lucide Icons | Latest | Modern, clean, consistent SVG iconography matching the UI concept image. |
| **ORM / Data Access** | SQLAlchemy (Async) | 2.0+ | Industry-standard async ORM with complete query type safety and asyncpg driver. |
| **Database Migrations** | Alembic | 1.13+ | Robust schema versioning supporting async SQLAlchemy metadata. |
| **Production Database** | PostgreSQL | 16 | ACID-compliant relational database with native `NUMERIC(18, 4)` fixed-precision support and JSONB indexing. |
| **Deployment / Container** | Docker & Docker Compose | 26+ | Standardized, reproducible self-hosted deployment. |

---

## 3. Data Access & Routes

- All routes and services talk to repository protocols (`AccountRepository`, `TransactionRepository`, `BillRepository`, ...) bundled in a `DataProvider` (`src/kash/domain/protocols.py`).
- The only implementation is `DatabaseDataProvider` (SQLAlchemy async, SQLite or PostgreSQL). There is no demo or in-memory mode; templates contain no hardcoded figures.
- On startup Kash creates the schema and seeds default categories and rules for the owner (`seed_initial_defaults`).
- Records belong to a profile, one set of books (ADR-022): the personal one, whose id is `OWNER_USER_ID` (`src/kash/owner.py`), or a business. The middleware picks the profile from the `kash_profile` cookie and routes read it with `CurrentProfile`. `OWNER_USER_ID` in code means only the household, whose logins, settings and bank connections all profiles share (`household_of` in `services/profiles.py`). What counts in a business's books (group kinds, owner draws, the deposit default) is ADR-023, in `services/business.py`. Receivables and the deposits that pay them are ADR-024, in `services/receivables.py`; what bill and receivable matching share is in `services/matching.py`.
- The API for other apps (ADR-025, `docs/API.md`) is its own FastAPI app in `src/kash/api/`, mounted at `/api/v1`: bearer tokens instead of the login cookie, JSON errors, its own OpenAPI (shown behind the login at Settings → Connected apps → API reference). The web middleware lets `/api/` through untouched. Tokens, scopes and limits are in `services/connected_apps.py`; what an app's PUT and void do to a receivable is in `services/receivables.py` (`save_from_app`, `void_from_app`). The profit and loss (`api/reports.py`) comes from `services/profit_and_loss.py`, like the page.
- HTML routes live in `src/kash/web/routes/` (one module per screen). Shared dependencies (`get_data_provider`, `get_bank_providers`, month helpers, safe redirects) are in `src/kash/web/deps.py`. Tests swap the bank provider through FastAPI dependency overrides.
- Account balances: bank-linked accounts take their balance from the bank on each sync; only manual accounts keep a running balance from their transactions (see ADR-009).

### Repository Protocol Architecture

```python
# Conceptual Architecture Pattern
class TransactionRepository(Protocol):
    async def get_by_id(self, tx_id: UUID) -> Transaction | None: ...
    async def list_transactions(
        self,
        account_id: UUID | None = None,
        category_id: UUID | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Transaction]: ...
    async def create(self, tx: TransactionCreate) -> Transaction: ...
    async def update(self, tx_id: UUID, tx: TransactionUpdate) -> Transaction: ...
```

---

## 4. Responsive UI Shell & Navigation System

The layout system adapts dynamically based on viewport size while preserving visual parity with the UI concept image:

### 1. Mobile-First Layout (< 768px viewport)
- **Top App Bar**: Contextual page title ("Dashboard", "Bills", "Budget", "Accounts", "More") and user avatar.
- **Main Viewport**: Scrollable content container with pull-to-refresh / HTMX polling support.
- **Fixed Bottom Navigation Bar**:
  - 5 primary tab destinations:
    1. **Dashboard** (`/`)
    2. **Bills** (`/bills`)
    3. **Budget** (`/budget`)
    4. **Accounts** (`/accounts`)
    5. **More** (`/more`)
  - Active indicator highlights the current tab using DaisyUI primary color styling.

### 2. Desktop Layout (>= 768px viewport)
- **Persistent Left Sidebar Navigation**:
  - Brand header: App logo + "Kash".
  - Global search bar: Instant keyboard shortcut (`/` or `Cmd+K`) to search transactions, merchants, or categories.
  - Direct navigation links:
    - Primary: Dashboard, Bills, Budget, Accounts.
    - Secondary: Transactions, Categories, Rules, Reports, Goals, Settings.
- **Header Bar**: Date range selector and user account dropdown.
- **Multi-Column Grid**: Responsive CSS grid (1 column on tablet, 2-3 columns on desktop, 4 stat cards across top).

---

## 5. Automatic Bill Detection Engine

The bill detection engine operates on historical transaction movements to identify recurring obligations without requiring external AI APIs.

### Detection Pipeline Architecture

```mermaid
flowchart LR
    RawTx["Raw Transactions"] --> Norm["Merchant Normalization<br/>(Regex Tokenizer)"]
    Norm --> Cluster["Clustering Engine<br/>(Group by Counterparty & Account)"]
    Cluster --> Cadence["Cadence Analyzer<br/>(Interval Statistics: Δt)"]
    Cadence --> Variance["Amount Variance Evaluator<br/>(Fixed vs Variable)"]
    Variance --> Scorer["Confidence Scorer<br/>(Score >= 75%)"]
    Scorer --> Candidates["Bill Candidates Table"]
    Candidates --> ReviewUI["User Review UI<br/>(Accept / Edit / Dismiss)"]
    ReviewUI --> ActiveBills["Active Bills Schedule"]
```

### Heuristic Clustering Details
1. **Description Normalization**:
   - Strips dynamic payment metadata (e.g. `STORE #4829`, `PPD ID: 98124`, `TXN*9283`, trailing dates).
   - Generates a canonical `normalized_merchant` key (e.g., `"NETFLIX"`).
2. **Interval Analysis**:
   - Calculates time deltas $\Delta t_i = t_i - t_{i-1}$ between consecutive payments.
   - Evaluates standard deviations $\sigma_{\Delta t}$ against target cadences:
     - Monthly: $\mu \approx 30 \pm 3\text{ days}$
     - Bi-weekly: $\mu \approx 14 \pm 2\text{ days}$
     - Weekly: $\mu \approx 7 \pm 1\text{ days}$
3. **Amount Variance**:
   - Calculates coefficient of variation $c_v = \frac{\sigma}{\mu}$.
   - If $c_v < 0.05$: Classifies as **Fixed Bill** (e.g., Netflix subscription, Gym).
   - If $0.05 \le c_v \le 0.40$: Classifies as **Variable Bill** (e.g., Electric power utility).
4. **Exclusion & Anti-Reprompting**:
   - When a user clicks **Dismiss**, a permanent exclusion record is stored for `(normalized_merchant, user_id)`. The engine will never prompt for this merchant again.

---

## 6. Rules Engine & ReDoS Safety

The transaction categorization rules engine operates purely on transaction attributes:
- Rules run sequentially based on user-defined integer priority.
- Supported operations: String exact, contains, starts_with, regex matching; numeric greater_than, less_than.

### ReDoS Protection Strategy
To ensure self-hosted stability, user-authored regular expressions are protected against Catastrophic Backtracking:
1. **Empty Pattern Rejection**: Expressions matching `^$` or empty strings are rejected at creation time.
2. **Nested-quantifier rejection**: Patterns with a quantified group that is itself quantified (e.g. `(a+)+$`) are rejected, since Python's `re` has no timeout.
3. **Length cap**: Patterns longer than 500 characters are rejected. Compiled patterns are cached.

---

## 7. Bank Synchronization Architecture (SimpleFIN Bridge)

Kash connects to banks using a decoupled provider model:

### Provider Abstraction (`BankProvider`)
```python
class BankProvider(Protocol):
    async def exchange_token(self, setup_token: str) -> ConnectionCredentials: ...
    async def fetch_accounts(self, credentials: ConnectionCredentials) -> list[ProviderAccount]: ...
    async def fetch_transactions(
        self,
        credentials: ConnectionCredentials,
        start_date: date,
        end_date: date,
    ) -> list[ProviderTransaction]: ...
```

### SimpleFIN Implementation Details
- **Protocol**: SimpleFIN Bridge provides a read-only REST interchange protocol (`GET /accounts?version=2`).
- **Authentication**: Setup token is claimed once to generate an Access URL with embedded Basic Auth.
- **Security & Secrets**: The Access URL is encrypted at rest in PostgreSQL using AES-256-GCM (`cryptography.fernet` or `AESGCM`). The decryption key is supplied via `DATA_ENCRYPTION_KEY` environment variable. Plaintext credentials are never written to disk or logs.
- **Sync Windows & Quotas**:
  - SimpleFIN rate limits access to 24 requests/day.
  - Kash schedules automated background sync every 12 hours (2 requests/day).
  - Sync uses 45-day overlapping windows to catch retroactive posted transactions while staying within the 90-day SimpleFIN query boundary.
- **Profiles**: one connection can feed accounts in several profiles. Each transaction is saved in its account's profile with that profile's rules. After the import, transfers are linked within each profile, money between a business and a personal account is paired as an owner draw or contribution, a business's deposits are matched to its receivables (ADR-024, `services/receivables.py`), bills are refreshed (personal books only), a business's deposit default runs, and the AI goes last.
- **Accounts** (`services/bank/identity.py`): matched by provider id; an unknown id is a re-added account (relinked when certain), another bank login's copy of one in the same answer (skipped: one bank linked twice in Bridge, told apart by SimpleFIN's `conn_id`), one another connection already syncs, a held question, or new.
- **Deduplication**: A transaction is matched by its provider id, else (the id changed: pending posted under a new id, bank re-added in SimpleFIN) to a saved one whose id the provider no longer sends, by `fingerprint = hash(account_id, date, amount, description)` (kept on the bank's latest wording) or by the same date and amount with a description equal apart from masked reference numbers. Matches are updated in place, never duplicated.

---

## 7a. Push Notifications
Web Push to the installed app (ADR-021). The service worker (`web/routes/pwa.py`) shows what arrives and opens the page a tap asks for; `static/js/kash.js` holds the browser's side of turning it on and off; `web/routes/notifications.py` stores devices in `push_subscriptions`; `services/notifications/push.py` holds the keys, encrypts for each device and sends through one `httpx` client. `deliver` never raises: a push service that's down counts as a failed send.

What to send is decided by `services/notifications/checker.py`, a second background task at 15 minutes past each hour (it doesn't hang off the sync loop, which waits forever when sync is off). `rules.py` lists what qualifies now; each alert's key in `notifications_sent` decides whether a person was told already, so a restart catches up on a missed day and can't repeat anything.

---

## 8. Financial Precision & Calculations
- **Monetary Types**: All monetary values are represented as Python `Decimal` and PostgreSQL `NUMERIC(18, 4)`. Floating-point arithmetic (`float`) is strictly prohibited.
- **Transfer Neutrality**: Inter-account transfers and credit card payments are linked and tagged as `is_transfer=True`. All cash flow, income, expense, and budget calculations strictly exclude transactions where `is_transfer=True`.
