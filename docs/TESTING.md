# Kash: Testing Strategy & Verification Guidelines

## 1. Overview & Quality Objectives
Because **Kash** manages personal finances, budgets, and bank synchronization, reliability and mathematical precision are paramount. The testing strategy emphasizes:
1. **Zero Financial Discrepancies**: 100% test coverage on balance calculations, transfers, and split transactions.
2. **Deterministic Rules & ReDoS Defense**: Verifying regex safety under hostile inputs.
3. **High Precision & Recall in Bill Detection**: Measuring heuristic accuracy against synthetic transaction benchmarks.
4. **Mocked External Dependencies**: Comprehensive bank provider tests without live network calls.

---

## 2. Testing Pyramid & Categories

```mermaid
flowchart TD
    E2E["End-to-End & UI Tests (FastAPI TestClient + HTMX Headers)"]
    Integration["Integration Tests (PostgreSQL, Alembic Migrations, Sync Service)"]
    Unit["Unit Tests (Financial Ledger, Pure Rule Engine, Bill Clustering, Decimal Schemas)"]
    
    Unit --> Integration
    Integration --> E2E
```

### 2.1 Unit Tests (`tests/unit/`)
- **Domain Arithmetic & Precision**:
  - Validates that all balances, transfers, and budgets operate strictly with `Decimal`.
  - Tests rounding behaviors (`ROUND_HALF_UP`) and asserts zero binary floating-point drift.
  - Validates transfer neutrality: transfers between accounts increase one account and decrease another while leaving total net cash flow untouched.
- **Rule Engine**:
  - Tests all condition operators (`contains`, `starts_with`, `regex`, numeric comparisons).
  - Tests nested `AND` and `OR` boolean evaluation.
  - **ReDoS Safety Test**: Executes pathological regular expressions (e.g., `^(a+)+$`, `(x+x+)+y`) with long strings to verify timeout enforcement and thread safety.
- **Bill Detection Heuristics**:
  - Tests merchant description normalization across varied raw bank strings (`AMZN MKTP`, `SQ *COFFEE`, `NETFLIX.COM 0928`).
  - Tests interval delta calculations for weekly, bi-weekly, monthly, quarterly, and annual cadence detection.
  - Tests fixed vs. variable variance thresholds.

### 2.2 Integration Tests (`tests/integration/`)
- **Database & Repositories**:
  - Executes against a real PostgreSQL container.
  - Verifies database transactions, foreign key cascades, and unique constraints.
- **Alembic Migrations**:
  - Automated test verifying a full migration run: `alembic upgrade head` followed by `alembic downgrade base` and re-upgrade.
  - Startup migrations (`tests/test_migrations.py`): new database, stamping a `create_all` database once, and models == migrated schema (fails when a model change has no migration).
- **Bank Synchronization & Deduplication**:
  - Tests `BankSyncService` against the fake provider in `tests/fakes.py`.
  - Simulates initial sync, followed by incremental sync with overlapping dates, verifying zero duplicate transactions are created.

### 2.3 UI & Template Tests (`tests/ui/`)
- **FastAPI TestClient with HTMX Headers**:
  - Tests endpoints with `HX-Request: true` header to ensure partial HTML snippets are returned rather than full pages.
  - Verifies modal responses, inline row replacements, and error badges.
  - Asserts proper HTTP status codes and content security headers.

---

## 3. Synthetic Benchmark Dataset for Bill Detection

To guarantee the quality of the Automatic Bill Detection Engine, Kash maintains a dedicated synthetic benchmark dataset (`tests/fixtures/transactions_benchmark.json`):
- **Size**: 1,200 transactions across 12 months.
- **Embedded Ground Truth Recurring Patterns**:
  1. *Apartment Rent*: $1,450.00 exact on the 1st of every month (Monthly Fixed).
  2. *Electric Utility*: $95.00 - $165.00 between the 10th and 14th of every month (Monthly Variable).
  3. *Internet ISP*: $79.99 exact on the 18th of every month (Monthly Fixed).
  4. *Streaming Service (Netflix)*: $15.99 on the 23rd of every month (Monthly Fixed).
  5. *Gym Membership*: $45.00 on the 5th of every month (Monthly Fixed).
  6. *Bi-Weekly Salary*: +$2,400.00 every other Friday (Bi-Weekly Income).
  7. *Noise Transactions*: ~1,100 irregular, non-recurring expenses (grocery trips, restaurant meals, gas stations, random Amazon orders).
- **Target Metrics**:
  - **Recall**: $\ge 95\%$ (detects all 5 bills).
  - **Precision**: $\ge 90\%$ (does not falsely classify sporadic grocery trips as monthly bills).

---

## 4. Quality Gates & Enforcement

| Check | Tool | Command | Requirement |
|---|---|---|---|
| **Code Formatting** | Ruff | `ruff format --check .` | Zero formatting issues. |
| **Linting** | Ruff | `ruff check .` | Zero lint warnings. |
| **Type Checking** | Mypy / Pyright | `mypy src/kash` | Strict mode; zero type errors. |
| **Test Suite** | Pytest | `pytest -v --cov=src/kash` | 100% passing tests; >85% domain coverage. |
| **Float Detection** | Ast-Grep / Custom Linter | `python scripts/check_no_floats.py` | Zero `float` usage in ledger and calculation modules. |

---

## Current Setup (2026-09-28)
- Run everything with `pytest`. `tests/conftest.py` points the app at a fresh temporary SQLite database for each UI test, so your real data is never touched.
- `client` fixture: app client with the fake bank provider injected. `run` fixture: call async repository methods on the app's event loop. `provider` fixture: the app's data provider.
- 205 tests passing (2026-09-29), including migrations, on both SQLite and PostgreSQL 16.

### PostgreSQL
The Docker/Unraid installs use PostgreSQL, so the whole suite also runs there (CI job `test-postgres`, postgres:16). Locally, point it at an empty, disposable database; its `public` schema is wiped before every test:
```bash
KASH_TEST_POSTGRES_URL=postgresql+asyncpg://postgres:pw@localhost:5432/kash_test pytest -q
```
