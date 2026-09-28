# Kash: System Architecture & Technical Design

## 1. System Architecture Diagram

```mermaid
flowchart TD
    subgraph Client["Client Tier (Browser)"]
        MobileUI["Mobile Web (Fixed Bottom Nav)"]
        DesktopUI["Desktop Web (Sidebar + Grid)"]
        HTMX["HTMX 2.x Engine (Partial Swaps)"]
    end

    subgraph App["Application Tier (FastAPI Web Server)"]
        Router["FastAPI Route Handlers (HTML & API)"]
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
            DemoProvider["DemoDataProvider (In-Memory Centralized Data)"]
            DBProvider["DatabaseDataProvider (SQLAlchemy 2.0 Async)"]
        end

        subgraph Providers["External Providers Abstraction"]
            BankProviderProto["BankProvider Protocol"]
            MockBank["MockBankProvider"]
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
    Router --> Templates
    Router --> Services
    Services --> RepoInterface
    RepoInterface -.-> DemoProvider
    RepoInterface -.-> DBProvider
    DBProvider --> Postgres
    SyncService --> BankProviderProto
    BankProviderProto -.-> MockBank
    BankProviderProto -.-> SimpleFIN
```

---

## 2. Technology Stack Selection & Rationale

| Layer | Technology | Version | Rationale |
|---|---|---|---|
| **Language** | Python | 3.12+ | High developer ergonomics, strong typing with Pydantic/mypy, mature financial ecosystem (`Decimal`). |
| **Web Framework** | FastAPI | 0.111+ | High performance async ASGI framework with built-in dependency injection, Pydantic validation, and OpenAPI documentation. |
| **Server-Side Rendering** | Jinja2 | 3.1+ | Clean, declarative HTML templating with zero client-side compilation overhead. |
| **Hypermedia Interactivity** | HTMX | 2.0+ | Enables reactive, SPA-like experiences (inline edits, dynamic filters, modal dialogs) without the complexity and bloat of React/Node.js build chains. |
| **Styling & UI Components** | Tailwind CSS & DaisyUI | 3.4+ / 4.x | Utility-first CSS coupled with DaisyUI semantic component classes (cards, stats, modals, badges, toggles). |
| **Icons** | Lucide Icons | Latest | Modern, clean, consistent SVG iconography matching the UI concept image. |
| **ORM / Data Access** | SQLAlchemy (Async) | 2.0+ | Industry-standard async ORM with complete query type safety and asyncpg driver. |
| **Database Migrations** | Alembic | 1.13+ | Robust schema versioning supporting async SQLAlchemy metadata. |
| **Production Database** | PostgreSQL | 16 | ACID-compliant relational database with native `NUMERIC(18, 4)` fixed-precision support and JSONB indexing. |
| **Deployment / Container** | Docker & Docker Compose | 26+ | Standardized, reproducible self-hosted deployment. |

---

## 3. UI-First Development & Replaceable Demo Data Strategy

A foundational architectural requirement is **UI-First with Production Architecture**:
- All UI routes and templates consume abstract repository protocols (`AccountRepository`, `TransactionRepository`, `BillRepository`, etc.).
- Under `DATA_PROVIDER=demo`, the dependency injection system provides `DemoDataProvider`.
  - The demo provider serves realistic, mathematically consistent financial data (5 accounts, 100+ transactions, 5 upcoming bills, budgets, and categorization rules).
  - No hardcoded balances or dummy rows exist inside Jinja templates.
- Under `DATA_PROVIDER=database`, the dependency injection system provides `DatabaseDataProvider` backed by PostgreSQL.
- **Zero UI Rewrites**: The HTML templates, HTMX attributes, and controller routes remain 100% untouched when transitioning from demo mode to the production database or live bank synchronization.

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
- **Top App Bar**: Contextual page title ("Dashboard", "Bills", "Budget", "Accounts", "More"), notification bell, and user avatar.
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
- **Header Bar**: Date range selector, active notifications, and user account dropdown.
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
2. **Regex Compilation Linting**: Regex patterns are parsed to detect common pathological constructions (nested quantifiers like `(a+)+$`).
3. **Execution Timeout Guard**: Regular expression evaluations are executed with a timeout (e.g. 50ms) using a worker thread or the safe `regex` module with strict step limits.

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
- **Deduplication**: Transactions are assigned a deterministic fingerprint `hash(account_id, date, amount, external_id or clean_description)`. Re-synced charges are updated in-place without creating duplicates.

---

## 8. Financial Precision & Calculations
- **Monetary Types**: All monetary values are represented as Python `Decimal` and PostgreSQL `NUMERIC(18, 4)`. Floating-point arithmetic (`float`) is strictly prohibited.
- **Transfer Neutrality**: Inter-account transfers and credit card payments are linked and tagged as `is_transfer=True`. All cash flow, income, expense, and budget calculations strictly exclude transactions where `is_transfer=True`.
