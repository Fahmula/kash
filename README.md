# Kash

**Self-hosted money tracking for your household, and for a small business if you run one.** Kash syncs your bank accounts, files each transaction, keeps track of bills, budgets and goals, and shows where the money went. A business gets its own books: its profit and loss, and the invoices customers owe, marked paid when the deposit lands. It runs on your own server, and it's built for your phone.

<p align="center">
  <img src="docs/screenshots/dashboard.webp" width="190" alt="Dashboard: the banking balance, this month's income and expenses against the same days last month, the budget and recent transactions">
  <img src="docs/screenshots/bills.webp" width="190" alt="Bills: what's paid and left to pay this month, and the bills due in the next two weeks">
  <img src="docs/screenshots/profit-and-loss.webp" width="190" alt="A business's profit and loss: revenue, costs, operating profit and owner draws, then the lines by category">
  <img src="docs/screenshots/receivables.webp" width="190" alt="Receivables: what customers owe, a deposit waiting to be confirmed as an invoice's payment, and the open invoices">
</p>

## What it does

- **Sync your bank.** Connect your accounts through SimpleFIN Bridge, and Kash brings in balances and transactions on a schedule you set, such as every 4 hours, or when you ask. The bank credentials are encrypted at rest. Accounts the bank doesn't cover, like cash, can be kept by hand.
- **See where you stand.** The dashboard shows your balances, this month's income and spending against the same days last month, the budget, upcoming bills and recent transactions. You choose its cards and their order.
- **Let rules file your transactions.** Rules set the category and clean up the description as transactions arrive, with and/or conditions, safe regular expressions and a preview before you save. Make one straight from a transaction. Optional AI categorization handles what the rules don't, with your own key for OpenAI, Google Gemini or OpenRouter, or a local model through Ollama.
- **Keep up with bills.** Kash finds recurring charges in your history for you to confirm, shows what's paid and left to pay this month, and matches each payment to its due date.
- **Budget by category** each month, and save toward **goals** with a target and a date.
- **Reports:** income, spending and savings rate by category for any range, income against expenses by month, and net worth over time.
- **Notifications** on your phone for upcoming and overdue bills, budgets, transactions that need a category, large transactions, low balances and sync problems. Each person chooses their own (needs HTTPS).
- **The whole household.** One Kash per household, with a login for each person. The owner invites the others by a one-time link, and everyone shares the same books.
- **Install it like an app** on your phone, with its own icon and no browser bar.
- **Take your data with you:** every transaction as CSV, and your rules as a file another Kash can import.

### For a small business

Add a business under Settings → Books. It gets its own accounts, categories, rules and reports, kept apart from your personal books, and you switch between them from the top of the page. A household without a business sees none of this.

- **Profit and loss** by month, quarter or year, on a cash basis: revenue, cost of goods sold, gross profit, operating expenses and operating profit, with an optional comparison with the previous period and a CSV export. Every amount opens the transactions behind it.
- **Receivables:** add what customers owe, and Kash watches the business's deposits for each payment. A sure match is marked paid and filed as revenue; a likely one waits for you to confirm it. Kash learns the names each customer pays under, and one deposit can pay several invoices.
- **Owner draws and contributions:** money moved between the business's accounts and your personal ones is paired up and counted as neither profit nor income.
- **A head start:** a set of business categories and rules to begin with, and bank accounts that can move between books with their history.

### Connect your other apps

An invoicing app, or any app you write, can send a business's invoices to Kash and read back when each one was paid. Each app gets its own token, sees only the invoices it sent and, if you allow it, the profit and loss, and never your transactions or accounts. Set it up under Settings → Connected apps. The API is described in [docs/API.md](docs/API.md), and in Kash under Settings → Connected apps → API reference.

## Run it

Kash runs in Docker with PostgreSQL, or on its own with SQLite. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) covers Docker Compose and Unraid, automatic bank sync, HTTPS, installing it on your phone, notifications, backups and resetting a password.

## Development

Kash is built with Python, FastAPI, Jinja2, HTMX, Tailwind CSS and DaisyUI, on SQLite or PostgreSQL.

```bash
git clone https://github.com/Fahmula/kash.git
cd kash

uv sync                # Kash and its dev tools, at the versions in uv.lock
source .venv/bin/activate

cp .env.example .env   # for local use, uncomment the "Local development" lines
uvicorn kash.main:app --reload --port 8000
```
Open [http://localhost:8000](http://localhost:8000). On first start Kash creates the database tables and a default set of categories and rules, and asks you to create your account.

Run the tests with `pytest` (they use a throwaway SQLite database, never your real one).

### Styles (Tailwind CSS)
The compiled `src/kash/web/static/css/tailwind.min.css` is committed, so running Kash needs no Node or build step. After adding or changing Tailwind classes in templates, rebuild it:
```bash
./scripts/build_css.sh          # one-off build (downloads the standalone Tailwind CLI once into .cache/)
./scripts/build_css.sh --watch  # rebuild while you edit
```
`tests/test_css_build.py` fails if a template uses a class that isn't in the built file.

### Database changes
Migrations live in `src/kash/db/migrations/` and run automatically at startup. After changing a model:
```bash
alembic revision --autogenerate -m "describe the change"
```
Review the generated file and commit it; `tests/test_migrations.py` fails if models and migrations differ.

## Documentation
- [Project Plan & Roadmap](docs/PROJECT_PLAN.md)
- [Feature Specifications](docs/FEATURES.md)
- [Business profiles: design](docs/BUSINESS_PROFILE.md)
- [API for other apps](docs/API.md)
- [System Architecture](docs/ARCHITECTURE.md)
- [Database Schema & Data Model](docs/DATA_MODEL.md)
- [Decision Records](docs/DECISIONS.md)
- [Progress Log](docs/PROGRESS.md)
- [Testing Strategy](docs/TESTING.md)
- [Deploying with Docker](docs/DEPLOYMENT.md)

## License
MIT. See [LICENSE](LICENSE).
