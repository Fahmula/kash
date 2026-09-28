# Kash

**Kash** is an independent, self-hosted personal finance and budgeting application built with Python, FastAPI, Jinja2, HTMX, Tailwind CSS, DaisyUI, and PostgreSQL.

It provides a clean, modern, mobile-first experience with a responsive desktop layout, inspired by the usability and layout of Securo Finance and the mobile navigation and bill-tracking focus of Sure Finance.

## Core Features
- **Dashboard**: Net worth, cash flow (income vs expenses), budget progress, upcoming bills, and recent transactions.
- **Accounts**: Multi-account management (checking, savings, credit cards, cash, investments, loans) with reconciliation.
- **Transactions**: Full ledger search, multi-filter, split transactions, transfer pairing, and duplicate detection.
- **Categories**: Two-tier taxonomy with icons, colors, and active/hidden states.
- **Rules Engine**: Automated categorization and description cleanup with ReDoS-safe regex evaluation and live dry-run testing.
- **Bills (Flagship)**: Explainable automatic bill detection clustering algorithm, candidate review workflow, due date countdowns, and transaction matching.
- **Budgets**: Category-based monthly envelopes with optional rollover.
- **Reports**: Spending breakdowns, cash flow history, and net worth charts.
- **Bank Sync**: Decoupled provider interface supporting both a mock test harness and the SimpleFIN Bridge protocol with AES-GCM encrypted credentials.

## Documentation
- [Project Plan & Roadmap](docs/PROJECT_PLAN.md)
- [Feature Specifications](docs/FEATURES.md)
- [System Architecture](docs/ARCHITECTURE.md)
- [Database Schema & Data Model](docs/DATA_MODEL.md)
- [Architectural Decision Records (ADRs)](docs/DECISIONS.md)
- [Development Progress Log](docs/PROGRESS.md)
- [Testing Strategy](docs/TESTING.md)

## Quick Start (Development)
```bash
# Clone the repository
git clone https://github.com/Fahmula/kash.git
cd kash

# Create virtual environment and install dependencies
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# Run in UI-first Demo mode
uvicorn kash.main:app --reload --port 8000
```
Open [http://localhost:8000](http://localhost:8000) in your browser.
