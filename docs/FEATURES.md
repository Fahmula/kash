# Kash: Comprehensive Feature Specifications

This document defines the functional requirements, edge cases, and design specifications for all 13 core feature areas of **Kash**.

---

## 1. Dashboard
The Dashboard serves as the central command center for personal finance, providing instant visibility into financial health, immediate obligations, and recent movements.

### Key Components
1. **Total Net Worth / Balance Summary**:
   - Aggregate sum of all active liquid accounts minus active credit/debt liabilities.
   - Monthly trend indicator: dollar delta (`+$342.17`) and percentage change (`+2.8%`) relative to the previous month's closing net worth.
   - Sparkline or trend visualization showing 30-day net worth progression.
2. **Monthly Cash Flow Highlights**:
   - **Income Card**: Total earned/credited this month with percentage comparison against the prior month.
   - **Expenses Card**: Total spending/debited this month with percentage comparison against the prior month.
   - **Available Funds / Surplus**: Net remaining unspent cash for the month (Income - Expenses - Committed Upcoming Bills) displayed in both dollars and percentage of total income.
3. **Budget Progress Overview**:
   - Visual gauge/progress bar displaying total budgeted funds vs. actual spent funds.
   - Quick status metric: Remaining dollar amount and overall budget utilization percentage (e.g. `67% used, $1,012.68 remaining`).
4. **Upcoming Bills Preview**:
   - Compact list of upcoming bills due within the next 7 to 14 days.
   - Indicator for due date, bill name, and amount with overdue warnings.
5. **Recent Transactions Feed**:
   - Stream of the 5-10 most recent transactions across all accounts with category icons, merchant names, relative timestamps (e.g. "Today", "Yesterday"), and positive/negative color-coded amounts.
   - Direct link to full transaction ledger (`View all`).
6. **Customizable Widget System**:
   - Grid layout where users can show, hide, and reorder dashboard widgets.
   - Persistent user preferences stored in the database.

---

## 2. Accounts
Kash supports comprehensive account management for tracking liquid assets, investments, and liabilities.

### Account Types & Semantics
- **Checking**: Primary transactional account (positive balance is asset).
- **Savings**: Interest-bearing deposit account (positive balance is asset).
- **Credit Card**: Revolving credit line (positive balance is credit/asset, negative balance is debt/liability).
- **Cash**: Physical cash tracking / petty cash.
- **Investment**: Brokerage, retirement, or crypto accounts.
- **Loan / Mortgage**: Installment debt liability.

### Features & Capabilities
- **Manual Accounts**: Full support for self-tracked accounts with manual balance updates or manual transaction logging.
- **Synced Accounts**: Linked to external financial institutions via bank sync providers (e.g. SimpleFIN).
- **Reconciliation Workflow**: Ability to mark accounts as reconciled as of a specific date/balance, locking past transactions against accidental edits.
- **Net Worth Inclusions/Exclusions**: Each account has an explicit `include_in_net_worth` toggle (e.g. excluding a tracked business reimbursement account or shared family account from personal net worth).
- **Multi-Currency Baseline**: Accounts specify an ISO 4217 currency code (defaulting to the user's primary currency, e.g. USD).

---

## 3. Transactions
The transaction ledger is the operational core of Kash, providing fast searching, rich filtering, and data integrity.

### Ledger Features
- **Search & Multi-Facet Filtering**: Real-time filtering by text (merchant/description), date range, account, category, transaction type (debit/credit), and amount bounds.
- **Pending vs. Posted Status**: Clear visual badges for pending charges synced from banks. Pending items update balances when converted to posted.
- **Split Transactions**: A single transaction can be split across multiple categories and notes while ensuring the sum of splits strictly equals the parent transaction amount.
- **Transfer Detection & Pairing**: Automatic detection of transfers between user accounts (e.g. a debit of $500 from Checking and a credit of $500 to Savings on the same day). Paired transfers are excluded from income and expense calculations to prevent double counting.
- **Duplicate Prevention**: Transactions are matched by the bank's id; when the id changes (a pending charge posting under a new id, a bank re-added in SimpleFIN) by same account, date and amount plus the description, ignoring how the bank masks reference numbers (`XXXX1358` / `88881358`).
- **Bulk Editing**: Multi-select transactions to apply categories, re-run rules, mark as reviewed, or delete in bulk.

---

## 4. Categories
Kash organizes spending into a two-tier taxonomy.

### Taxonomy Structure
- **Category Groups**: High-level spending buckets (e.g., *Housing*, *Food & Dining*, *Transportation*, *Utilities*, *Entertainment*, *Personal Care*, *Income*).
- **Subcategories**: Granular classification within each group (e.g., under *Food & Dining*: *Groceries*, *Restaurants*, *Coffee Shops*, *Fast Food*).

### Attributes & Management
- **Visual Identifiers**: Each category has an assigned Lucide icon and theme color code for quick visual recognition across charts and lists.
- **Default System Taxonomy**: Pre-seeded with sensible defaults upon initial setup, which users can customize or expand.
- **Active / Hidden State**: Categories can be hidden rather than deleted, preserving historical transaction integrity while removing them from active selection dropdowns.

---

## 5. Rules Engine
Kash provides an automated transaction categorization and transformation engine.

### Pure Evaluation Architecture
- The rule evaluation engine is purely functional: takes rule definitions and a transaction, returning proposed mutations without mutating the database directly.
- Rules run automatically during bank synchronization and CSV imports, and can be triggered on-demand across existing historical transactions.

### Rule Components
- **Priority & Execution Order**: Rules are ordered by explicit integer priority. Evaluation executes in sequence.
- **Conditions**:
  - Fields: `description`, `original_description`, `merchant`, `amount`, `account_id`, `type`, `date`.
  - String Operators: `contains`, `not_contains`, `starts_with`, `ends_with`, `equals`, `not_equals`, `regex`.
  - Numeric Operators: `equals`, `gt`, `gte`, `lt`, `lte`.
  - Combinators: Top-level `AND` / `OR`, with support for nested condition groups.
- **Actions**:
  - `set_category`: Assigns category (only if not already set, or force override).
  - `set_description`: Normalizes messy merchant names (e.g. `AMZN MKTP US*2A83...` -> `Amazon`).
  - `set_payee`: Normalizes counterparty entity.
  - `append_notes`: Adds tags or reference notes.
  - `ignore`: Flags transaction to be excluded from budgets and reports.

### Safety & Regex Protection (ReDoS Prevention)
- User-supplied regular expressions are strictly sanitized:
  - Patterns matching empty strings (`^$`, `.*`) are rejected.
  - Regex evaluation is executed with strict execution time limits (e.g. 50ms) to prevent catastrophic backtracking attacks from freezing the server thread.
- **Interactive Rule Tester**: A dedicated testing interface in the UI allows users to test proposed rules against their existing transactions, displaying a live dry-run diff preview before saving.

---

## 6. Bills and Automatic Bill Detection (Flagship Feature)
The user-facing section is titled **"Bills"** (not "Recurring"). Bills represent predictable payment commitments with due dates, estimated amounts, and fulfillment statuses.

### Architectural Separation
- **Bills (User-Facing)**: Specific liability commitments with due dates, payment tracking, and merchant recurrence (e.g. Rent, Electric utility, Netflix subscription, Gym membership).
- **General Recurring Transactions (Internal)**: Internal scheduler handling recurring deposits (paycheck/salary), automated transfers between accounts, or non-bill repeats.

### Automatic Bill Detection Algorithm (Explainable Heuristics)
Unlike black-box AI approaches, Kash utilizes an explainable, deterministic multi-stage clustering algorithm:
```
Transaction History (90-365 days)
  │
  ▼
[Stage 1: Merchant & Description Normalization]
  - Strip transaction codes, store numbers, phone numbers, dates, timestamps
  - e.g. "NETFLIX.COM 092824 CA" -> "NETFLIX"
  │
  ▼
[Stage 2: Entity & Account Clustering]
  - Group transactions by normalized counterparty and source account
  │
  ▼
[Stage 3: Interval & Cadence Analysis]
  - Calculate day intervals between sequential occurrences: Δt = t[i] - t[i-1]
  - Evaluate cadence bins:
    * Weekly: 6 - 8 days
    * Bi-weekly: 13 - 16 days
    * Semi-monthly: 14 - 17 days (or fixed calendar days, e.g. 1st & 15th)
    * Monthly: 27 - 33 days
    * Quarterly: 85 - 95 days
    * Annual: 350 - 380 days
  - Minimum occurrences threshold: >= 2 for monthly/annual, >= 3 for weekly/biweekly
  │
  ▼
[Stage 4: Amount Variance & Bill Typing]
  - Fixed-Amount Bills (subscriptions, loans, rent): Amount variance <= 2%
  - Variable-Amount Bills (utilities, electric, water, credit card bills):
    Cadence matches, merchant matches, but amount fluctuates
  │
  ▼
[Stage 5: Confidence Scoring & Candidate Generation]
  - Confidence score computed from cadence regularity + amount stability
  - If Confidence >= 75%, emit BillCandidate
```

### User Review Workflow
1. **Detection Alert**: When candidates are detected, a non-intrusive prompt appears at the top of the Bills screen:
   > *"We detected 3 recurring bills from your recent transactions. Would you like to review and add them?"*
2. **Review Dialog**:
   - Presents each candidate with evidence: merchant name, detected frequency, average/last amount, next estimated due date, and past transaction count.
   - User Actions:
     - **Accept**: Converts candidate into an active tracked Bill.
     - **Edit & Accept**: Adjust name, frequency, expected amount, category, or due day before saving.
     - **Dismiss**: Dismisses the candidate and marks it in the database so the user is **never prompted again** for this merchant/pattern.
     - **Ignore/Snooze**: Postpones review without permanent dismissal.

### Bill Lifecycle & Payment Tracking
- **Due Date Tracking**: Displays upcoming bills sorted chronologically with days-until-due badges.
- **Transaction Linking & Reconciliation**: When a new bank transaction arrives that matches an upcoming bill occurrence (within date window +/- 5 days and matching merchant/amount), it is automatically linked to the bill occurrence and marked as **Paid**.
- **Missed Bill Alerts**: If a bill's due date passes without a matching transaction, the bill enters an overdue state with an amber warning badge.
- **Late Payments**: A payment that arrives after its window closed (say the bank stopped syncing) still pays a due date missed in the last 60 days.

---

## 7. General Recurring Transactions
- Manages non-bill recurring movements:
  - **Recurring Income**: Bi-weekly or monthly salary/paycheck deposits.
  - **Recurring Transfers**: Automated monthly savings contributions or investment deposits.
- Provides projected cash flow data to forecasting engines without cluttering the user-facing Bills list.

---

## 8. Budgets
Kash implements monthly category-based budgeting.

### Budget Principles
- **Envelope / Category Allocations**: Set spending targets per category for a given calendar month.
- **Budget vs. Actual Calculation**:
  - `Spent`: Sum of non-ignored debit transactions for the category during the month.
  - `Remaining`: `Budgeted - Spent`.
  - `Progress`: `(Spent / Budgeted) * 100%`.
- **Rollover Support (Configurable)**:
  - Users can enable rollover on selected categories: positive or negative balances from month $M$ carry into month $M+1$.
- **Transfers & Payment Integrity**: Inter-account transfers and credit card balance payoff transfers are excluded from budget spending calculations to prevent artificial budget depletion.
- **Visual Status**: Color-coded progress indicators: green (<75%), amber (75-99%), red (>=100% overspent).

---

## 9. Reports & Financial Insights
Interactive, server-rendered visual reports.

### Report Types
1. **Spending by Category**: Donut chart with breakdown of expenses across top categories, with drill-down into subcategories.
2. **Income vs. Expenses**: Grouped bar chart comparing monthly income against monthly expenses over 3, 6, or 12 months.
3. **Monthly Cash Flow**: Net savings progression ($Income - Expenses$).
4. **Net Worth History**: Line chart of asset total minus liability total over time.
5. **Custom Date Range Filter**: Flexible range selection (Last 30 Days, This Month, Last Month, Year-to-Date, All Time, Custom Range).
6. **Data Export**: Export filtered reports or complete ledgers to CSV and JSON formats.
7. **Profit and loss** (a business's books): revenue, cost of goods sold, gross profit, operating expenses and operating profit with its margin, one column per month, quarter or year, for this year, last year, the last 12 months or a custom range, with a total and an optional column for the previous span. Owner draws and contributions show below the profit. Cash basis. Every category amount opens its transactions; CSV export by category.

### Receivables (a business's books)
- **What customers owe**: add an invoice by hand (customer, invoice number, amount, invoice, due and expected dates, a link, the name the customer pays under). Needs review at the top, open ones with overdue first, paid and void collapsed and searchable.
- **Matched to deposits**: after each sync, deposits are scored against open receivables on amount (exact, under by a fee, a short pay), payer (a name learned before or the customer's name in the bank text) and timing. One deposit can pay several of one customer's invoices at their exact total. A sure match (90 by default; 95, 100 or always ask under Settings → Books) marks the invoice paid and files the deposit as revenue; a likelier-than-not one waits with its reasons for Confirm paid or Not this one, and a rejected pair isn't suggested again.
- **By hand**: Mark paid with a likely deposit or none (cash, or an account Kash doesn't see), Mark unpaid (the deposit gets its old category back), Void (cancelled, paid some other way, written off), Check now.
- **Elsewhere**: a deposit's pop-up says what it paid ("Pays INV-1013 · Customer") and links to it; the dashboard's Receivables card shows open and overdue totals and payments to review; alerts for a payment to review and an invoice a week overdue (no amounts).
- **From other apps**: Settings → Connected apps gives an app (an invoicing app, say) a token for one business. The app sends its invoices under its own ids and reads back whether each is open, waiting for review, paid (when, how much, how it matched) or void; it never sees transactions, bank text or accounts. An app you also allow to read reports gets the profit and loss (totals by category and month, quarter or year). Each app can have its own revenue category, a new token, be turned off, or be removed (its invoices stay). The contract is `docs/API.md`, and in Kash at Settings → Connected apps → API reference.

---

## 10. Settings & Personalization
Comprehensive user and system configuration.

### Capabilities
- **Theme Selection**: Seamless switching between clean Light and Dark themes via DaisyUI.
- **Currency & Locale**: One display currency (symbol and decimals from its code) and a number/date format (separators, symbol position, day/month order or ISO dates, 12/24h clock). No currency conversion.
- **Dashboard Widget Configuration**: Toggle visibility and reorder dashboard widgets.
- **Bank Connection Management**: Add, sync, or disconnect bank sync feeds on the Accounts page.
- **Notifications**: Turn push notifications on or off per device and send a test. Needs HTTPS (see `docs/DEPLOYMENT.md`); the page explains what's missing if a device can't use them. Each person chooses their alerts and when the daily ones arrive:
  - **Bill overdue**, a chosen number of days after the due date; waits while the bank's data is stale.
  - **Bill due soon**, a chosen number of days before.
  - **Budget exceeded**, or past a chosen percentage, once a month per category.
  - **Transactions need a category**, only when new ones are waiting.
  - **Bank sync problems**, within the hour: a bank needs reconnecting, keeps failing, or has stopped updating. Each login at a bank is watched on its own, so a personal login that stalls is noticed even while a business login at the same bank keeps updating.
  - **Large transaction**, money out at or above a chosen amount, once it posts. Quiet from 10 PM to 7 AM.
  - **Low balance**, with a limit per checking, savings or cash account, and again if it recovers and drops. Quiet from 10 PM to 7 AM.
- **Data Backup & Restore**: One-click encrypted JSON backup export and database restore wizard.
- **System Diagnostics**: Database connectivity status, sync worker health, and storage utilization.

---

## 11. Bank Synchronization (SimpleFIN Bridge Integration)
Automated bank synchronization designed with an isolated provider architecture.

### Architecture & Security
- **Provider Abstraction**: A clean `BankProvider` protocol decouples synchronization logic from specific third-party APIs.
- **Test double**: The test suite uses a deterministic fake provider (`tests/fakes.py`); it is not part of the app.
- **SimpleFIN Provider (`SimpleFINProvider`)**:
  - **Setup Flow**: User inputs a SimpleFIN Setup Token (base64 string). Kash decodes the token, claims an Access URL with embedded Basic Auth credentials, and stores it securely.
  - **Encryption at Rest**: Access URLs and credentials are encrypted using AES-GCM (via Python `cryptography`) before storage in PostgreSQL. No credentials appear in logs or frontend payloads.
  - **Query Windows**: SimpleFIN limits requests to 90-day transaction windows. Initial connection performs chunked backfill; routine syncs use 45-day overlapping windows.
  - **Rate Limiting**: Adheres to SimpleFIN's 24 requests/day quota, with intelligent scheduling (every 12 hours) and manual refresh throttling.
- **Disconnecting**: Removing a connection keeps its accounts and transaction history; they become manual accounts.
- **Two logins at one bank**: A bank linked twice in SimpleFIN Bridge (a personal and a business login that both show the personal checking) reports that account twice, under two ids. Kash keeps one account: the other login's copy (same bank, name, last 4 digits and transactions) is skipped on every sync without asking, and if the login Kash follows is removed, the account carries on through the other one with its history.

---

## 12. Future AI Architecture (Phase 9 Milestone)
Designed for clean future extensibility without complicating initial phases.

### Design Principles
- **Zero Core Dependency**: Core categorization, rules, bill detection, and budgeting operate 100% locally with zero external API calls.
- **Pluggable AI Interface**: An abstract `AIEngine` interface allows swapping between local LLMs (via Ollama) or external APIs (OpenAI/Anthropic/Gemini) if the user provides a key.
- **Planned Capabilities**:
  - Semantic merchant categorization for transactions unmatched by deterministic rules.
  - Natural language search ("How much did I spend on groceries in August?").
  - Proactive financial insights (detecting price creeping on recurring bills).

---

## 13. Production Readiness & Operations
Ensuring security, performance, and operational reliability for self-hosted deployment.

### Standards
- **Authentication**: Local session authentication with Argon2id password hashing, secure HTTP-only cookies, and session invalidation.
- **Validation**: Strict Pydantic v2 schemas validating all incoming form and API payloads.
- **Database Migrations**: Version-controlled Alembic migrations with automated test validation.
- **Docker Deployment**: Optimized multi-stage Dockerfile running non-root container with Docker Compose orchestrating app and PostgreSQL.
- **Health Checks & Observability**: Dedicated `/healthz` and `/readyz` endpoints for Docker and reverse-proxy monitoring. Structured JSON logging with request tracing.
