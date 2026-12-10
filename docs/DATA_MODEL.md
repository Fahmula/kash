# Kash: Database Schema & Domain Data Models

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ profiles : keeps
    users ||--o{ bank_connections : owns
    users ||--o| user_settings : has
    profiles ||--o{ accounts : owns
    profiles ||--o{ categories : configures
    profiles ||--o{ category_groups : configures
    profiles ||--o{ rules : defines
    profiles ||--o{ bills : manages
    profiles ||--o{ bill_detection_candidates : reviews
    profiles ||--o{ bill_dismissals : excludes
    profiles ||--o{ recurring_transactions : schedules
    profiles ||--o{ budgets : plans

    bank_connections ||--o{ accounts : synchronizes

    category_groups ||--o{ categories : contains
    categories ||--o{ transactions : classifies
    categories ||--o{ bills : defaults
    categories ||--o{ budgets : allocated_to

    accounts ||--o{ transactions : contains
    accounts ||--o{ bills : associated_with
    accounts ||--o{ recurring_transactions : debits_from

    transactions ||--o{ transaction_splits : divided_into
    transactions ||--o| bill_occurrences : pays

    bills ||--o{ bill_occurrences : schedules
```

---

## 2. Table Specifications & Column Definitions

All monetary values are strictly typed as `NUMERIC(18, 4)` in PostgreSQL and represented as Python `Decimal`. All primary keys use UUID v4.

### 2.1 `users`
A login. The owner row (`OWNER_USER_ID`) is the household: its settings and bank connections hang off it. Other rows are people the owner invited, who log in to the same data (ADR-019). The books belong to profiles (2.1a).
```sql
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL UNIQUE,
    hashed_password VARCHAR(255) NOT NULL,      -- '!' until an invited person joins
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    display_name VARCHAR(100),
    theme VARCHAR(10),                          -- per person; NULL = user_settings.theme
    font_scale INTEGER,                         -- per person; NULL = user_settings.font_scale
    notification_prefs JSONB,                   -- which alerts this person gets; NULL = defaults
    invite_token_hash VARCHAR(64) UNIQUE,       -- SHA-256 of a pending join/password link
    invite_expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 2.1a `profiles`
A set of books (ADR-022): personal or business. Every data table's `user_id` is a profile id. The personal profile's id is `OWNER_USER_ID`, the same as the owner's login, so the rows from before profiles needed no change (migration 0022). The household's tables (`user_settings`, `bank_connections`, `merchant_icons`) and each login's (`push_subscriptions`, `notifications_sent`) still point at `users`.
```sql
CREATE TABLE profiles (
    id UUID PRIMARY KEY,                        -- the personal profile: OWNER_USER_ID
    kind VARCHAR(20) NOT NULL,                  -- 'personal' or 'business'
    name VARCHAR(100) NOT NULL,
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,  -- the household
    settings JSONB,                             -- per-profile settings (below)
    sort_order INTEGER NOT NULL DEFAULT 0,      -- after the personal profile, which is first
    archived_at TIMESTAMPTZ,                    -- hidden from lists; rows kept
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_profiles_owner ON profiles(owner_user_id);
```
`settings` keys, all optional (ADR-023): `deposit_default` (bool; a business's unclaimed deposits go to revenue, on when missing), `deposit_category_id`, `draw_category_id` and `contribution_category_id` (category ids in that profile, saved when a business is created), and `dashboard_layout` (a business's own card layout; the personal profile's stays in `user_settings`).

### 2.2 `user_settings`
Stores instance and UI customization preferences.
```sql
CREATE TABLE user_settings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    theme VARCHAR(50) NOT NULL DEFAULT 'light',
    currency_code VARCHAR(3) NOT NULL DEFAULT 'USD',
    currency_symbol VARCHAR(5) NOT NULL DEFAULT '$',
    locale VARCHAR(20) NOT NULL DEFAULT 'en_US',
    dashboard_widgets JSONB NOT NULL DEFAULT '["net_worth", "cash_flow", "budget_summary", "upcoming_bills", "recent_transactions"]',
    vapid_public_key VARCHAR(100),              -- push notification keys, made by the app
    vapid_private_key_encrypted TEXT,           -- AES-256-GCM; never shown
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 2.3 `bank_connections`
Represents an integration link to an external financial provider (e.g., SimpleFIN Bridge).
```sql
CREATE TABLE bank_connections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider_name VARCHAR(50) NOT NULL, -- e.g. 'simplefin'
    institution_name VARCHAR(255) NOT NULL,
    encrypted_credentials TEXT NOT NULL, -- AES-GCM encrypted Access URL / token
    status VARCHAR(50) NOT NULL DEFAULT 'active', -- 'active', 'reauth_required', 'error', 'paused'
    last_synced_at TIMESTAMPTZ,
    last_error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_bank_connections_user ON bank_connections(user_id);
```

### 2.4 `accounts`
Financial accounts (checking, savings, credit cards, loans, cash).
```sql
CREATE TABLE accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    connection_id UUID REFERENCES bank_connections(id) ON DELETE SET NULL,
    name VARCHAR(255) NOT NULL,
    account_type VARCHAR(50) NOT NULL, -- 'checking', 'savings', 'credit_card', 'cash', 'investment', 'loan'
    currency VARCHAR(3) NOT NULL DEFAULT 'USD',
    current_balance NUMERIC(18, 4) NOT NULL DEFAULT 0.0000,
    available_balance NUMERIC(18, 4),
    mask VARCHAR(10), -- e.g. '4321'
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    include_in_net_worth BOOLEAN NOT NULL DEFAULT TRUE,
    external_id VARCHAR(255), -- Provider's unique account ID
    last_reconciled_at TIMESTAMPTZ,
    last_reconciled_balance NUMERIC(18, 4),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_account_external UNIQUE (connection_id, external_id)
);
CREATE INDEX idx_accounts_user ON accounts(user_id);
```

### 2.5 `category_groups` & `categories`
Hierarchical spending classification.
```sql
CREATE TABLE category_groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    name VARCHAR(100) NOT NULL,
    kind VARCHAR(20) NOT NULL DEFAULT 'expense', -- 'income' | 'cost_of_sales' | 'expense' (0023, ADR-023)
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE categories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    group_id UUID REFERENCES category_groups(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    icon VARCHAR(50) NOT NULL DEFAULT 'tag', -- Lucide icon identifier
    color VARCHAR(20) NOT NULL DEFAULT '#64748b', -- Hex color code
    is_system BOOLEAN NOT NULL DEFAULT FALSE,
    is_hidden BOOLEAN NOT NULL DEFAULT FALSE,
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_categories_user ON categories(user_id);
CREATE INDEX idx_categories_group ON categories(group_id);
```

### 2.6 `transactions`
The immutable ledger of financial movements.
```sql
CREATE TABLE transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    date DATE NOT NULL,
    amount NUMERIC(18, 4) NOT NULL, -- Negative for debits/expenses, positive for credits/income
    type VARCHAR(20) NOT NULL, -- 'debit', 'credit'
    original_description TEXT NOT NULL,
    clean_description TEXT NOT NULL,
    merchant_name VARCHAR(255),
    notes TEXT,
    is_pending BOOLEAN NOT NULL DEFAULT FALSE,
    is_transfer BOOLEAN NOT NULL DEFAULT FALSE,
    matched_transfer_id UUID REFERENCES transactions(id) ON DELETE SET NULL,
    is_ignored BOOLEAN NOT NULL DEFAULT FALSE,
    source VARCHAR(50) NOT NULL DEFAULT 'manual', -- 'manual', 'sync', 'csv'
    external_id VARCHAR(255), -- Provider's transaction ID
    fingerprint VARCHAR(64), -- SHA-256 deduplication hash
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_transactions_user_date ON transactions(user_id, date DESC);
CREATE INDEX idx_transactions_account ON transactions(account_id);
CREATE INDEX idx_transactions_category ON transactions(category_id);
CREATE INDEX idx_transactions_fingerprint ON transactions(fingerprint);
CREATE INDEX idx_transactions_external_id ON transactions(external_id);
```

### 2.7 `transaction_splits`
Enables splitting a single transaction across multiple categories.
```sql
CREATE TABLE transaction_splits (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transaction_id UUID NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    amount NUMERIC(18, 4) NOT NULL,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_splits_tx ON transaction_splits(transaction_id);
```

### 2.8 `rules`
User-defined categorization and normalization rules.
```sql
CREATE TABLE rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    name VARCHAR(255) NOT NULL,
    priority INT NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    conditions_op VARCHAR(10) NOT NULL DEFAULT 'and', -- 'and', 'or'
    conditions JSONB NOT NULL, -- Array of condition nodes
    actions JSONB NOT NULL, -- Array of action nodes
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_rules_user_priority ON rules(user_id, priority ASC);
```

### 2.9 `bills` & `bill_occurrences`
Tracks payment liabilities, due dates, and links to actual transactions.
```sql
CREATE TABLE bills (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    account_id UUID REFERENCES accounts(id) ON DELETE SET NULL,
    category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    name VARCHAR(255) NOT NULL,
    merchant_name VARCHAR(255) NOT NULL,
    expected_amount NUMERIC(18, 4) NOT NULL,
    is_variable_amount BOOLEAN NOT NULL DEFAULT FALSE,
    frequency VARCHAR(50) NOT NULL, -- 'weekly', 'biweekly', 'monthly', 'quarterly', 'annual'
    due_day INT, -- Day of month (1-31) for monthly bills
    next_due_date DATE NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'active', -- 'active', 'paused', 'archived'
    detected_automatically BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_bills_user_status ON bills(user_id, status);

CREATE TABLE bill_occurrences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bill_id UUID NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    due_date DATE NOT NULL,
    expected_amount NUMERIC(18, 4) NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'upcoming', -- 'upcoming', 'paid', 'missed', 'dismissed'
    matched_transaction_id UUID REFERENCES transactions(id) ON DELETE SET NULL,
    paid_at TIMESTAMPTZ,
    paid_amount NUMERIC(18, 4),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_bill_occurrences_bill ON bill_occurrences(bill_id);
CREATE INDEX idx_bill_occurrences_due_date ON bill_occurrences(due_date);
```

### 2.10 `bill_detection_candidates` & `bill_dismissals`
Stores auto-detected recurring patterns awaiting user confirmation and dismissed patterns.
```sql
CREATE TABLE bill_detection_candidates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    merchant_name VARCHAR(255) NOT NULL,
    normalized_merchant VARCHAR(255) NOT NULL,
    detected_frequency VARCHAR(50) NOT NULL,
    average_amount NUMERIC(18, 4) NOT NULL,
    last_amount NUMERIC(18, 4) NOT NULL,
    is_variable BOOLEAN NOT NULL DEFAULT FALSE,
    confidence_score NUMERIC(5, 2) NOT NULL, -- e.g. 92.50
    evidence_transaction_ids JSONB NOT NULL, -- UUIDs of matching historical transactions
    status VARCHAR(50) NOT NULL DEFAULT 'pending_review', -- 'pending_review', 'accepted', 'dismissed', 'ignored'
    suggested_category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    suggested_account_id UUID REFERENCES accounts(id) ON DELETE SET NULL,
    next_estimated_date DATE NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE bill_dismissals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    normalized_merchant VARCHAR(255) NOT NULL,
    reason VARCHAR(50) DEFAULT 'user_dismissed',
    dismissed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_user_dismissed_merchant UNIQUE (user_id, normalized_merchant)
);
```

### 2.11 `recurring_transactions`
General recurring movements (income salary, inter-account transfers) kept separate from Bills.
```sql
CREATE TABLE recurring_transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    type VARCHAR(20) NOT NULL, -- 'income', 'expense', 'transfer'
    amount NUMERIC(18, 4) NOT NULL,
    description VARCHAR(255) NOT NULL,
    frequency VARCHAR(50) NOT NULL, -- 'weekly', 'biweekly', 'monthly', 'annual'
    start_date DATE NOT NULL,
    end_date DATE,
    next_date DATE NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_recurring_user ON recurring_transactions(user_id);
```

### 2.11a `balance_snapshots`
One balance per account per day, saved as Kash sees it, for net worth history (ADR-014).
```sql
CREATE TABLE balance_snapshots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date DATE NOT NULL,
    balance NUMERIC(18, 4) NOT NULL,
    CONSTRAINT uq_snapshot_account_date UNIQUE (account_id, date)
);
CREATE INDEX idx_snapshots_date ON balance_snapshots(date);
```

### 2.11b `push_subscriptions`
One device that accepts push notifications (ADR-021). Belongs to the login that turned them on, not the household.
```sql
CREATE TABLE push_subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint VARCHAR(2048) NOT NULL UNIQUE,     -- secret address of this device
    p256dh VARCHAR(128) NOT NULL,               -- the device's encryption key
    auth VARCHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_push_subscriptions_user ON push_subscriptions(user_id);
```

### 2.11c `notifications_sent`
What a person was already told, so nothing repeats (ADR-021). Also marks that the day's check ran (`kind` "daily", key the date). Rows go after 400 days.
```sql
CREATE TABLE notifications_sent (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind VARCHAR(30) NOT NULL,                  -- bill_overdue, sync, ...
    dedupe_key VARCHAR(120) NOT NULL,           -- decides when it can fire again
    sent_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_notification_sent UNIQUE (user_id, kind, dedupe_key)
);
```

### 2.12 `budgets`
Monthly category allocations.
```sql
CREATE TABLE budgets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- the profile (ADR-022)
    category_id UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    period VARCHAR(7) NOT NULL, -- Format 'YYYY-MM', e.g. '2025-04'
    budgeted_amount NUMERIC(18, 4) NOT NULL DEFAULT 0.0000,
    enable_rollover BOOLEAN NOT NULL DEFAULT FALSE,
    rollover_balance NUMERIC(18, 4) NOT NULL DEFAULT 0.0000,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_budget_period_category UNIQUE (user_id, category_id, period)
);
CREATE INDEX idx_budgets_user_period ON budgets(user_id, period);
```

### 2.13 `receivables`, `receivable_matches`, `receivable_match_items` & `customer_payer_names`
What customers owe a business and the deposits that pay it (ADR-024, migration 0024). Only business profiles have rows.
```sql
CREATE TABLE receivable_matches (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    transaction_id UUID NOT NULL REFERENCES transactions(id) ON DELETE CASCADE, -- the deposit
    score INTEGER NOT NULL, -- out of 100
    reasons JSON NOT NULL, -- ["Exactly the invoice amount", ...]
    status VARCHAR(20) NOT NULL, -- suggested | applied | rejected | superseded
    decided_by VARCHAR(10), -- auto | you
    previous_category_id UUID REFERENCES categories(id) ON DELETE SET NULL, -- restored on undo
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_receivable_matches_user_status ON receivable_matches(user_id, status);
CREATE INDEX idx_receivable_matches_transaction ON receivable_matches(transaction_id);

CREATE TABLE receivables (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- a business profile
    client_id UUID REFERENCES api_clients(id) ON DELETE SET NULL, -- the app that sent it (0025); NULL = added in Kash, or its app was removed
    external_id VARCHAR(200), -- the app's own id
    customer_name VARCHAR(255) NOT NULL,
    customer_ref VARCHAR(200), -- the app's customer id; groups payer names when given
    reference VARCHAR(100), -- the invoice number people recognize
    source_url VARCHAR(2048), -- http(s) only
    amount NUMERIC(18, 4) NOT NULL,
    issued_on DATE NOT NULL,
    due_on DATE NOT NULL,
    expected_on DATE, -- when payment is expected, if not the due date
    payer_hints JSON NOT NULL, -- names the customer pays under
    status VARCHAR(20) NOT NULL DEFAULT 'open', -- open | needs_review | paid | void
    paid_on DATE,
    paid_amount NUMERIC(18, 4), -- the deposit, when it paid this one alone
    paid_by VARCHAR(10), -- auto | confirmed | manual
    match_id UUID REFERENCES receivable_matches(id) ON DELETE SET NULL,
    void_reason VARCHAR(20), -- cancelled | paid_elsewhere | written_off
    voided_at TIMESTAMPTZ, -- 0025
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_receivable_external UNIQUE (client_id, external_id)
);
CREATE INDEX idx_receivables_user_status ON receivables(user_id, status);
CREATE INDEX idx_receivables_client_updated ON receivables(client_id, updated_at);

CREATE TABLE receivable_match_items ( -- the receivables one deposit pays (up to 4)
    match_id UUID NOT NULL REFERENCES receivable_matches(id) ON DELETE CASCADE,
    receivable_id UUID NOT NULL REFERENCES receivables(id) ON DELETE CASCADE,
    PRIMARY KEY (match_id, receivable_id)
);

CREATE TABLE customer_payer_names ( -- learned when a match is applied or confirmed
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    customer_key VARCHAR(255) NOT NULL, -- 'ref:' + customer_ref, else the normalized name
    payer_key VARCHAR(255) NOT NULL, -- the deposit's normalized merchant name
    learned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_customer_payer UNIQUE (user_id, customer_key, payer_key)
);
```
A business's `profiles.settings.match_threshold` is the score at which a match is applied without asking: 90 (the default), 95, 100, or `"ask"`. Kash sets receivables' `created_at` and `updated_at` itself (with microseconds, also on SQLite); `updated_at` moves only when a saved field changes, which the API's change feed relies on (ADR-025).

### 2.14 `api_clients`
Apps connected to a business through the API (ADR-025, migration 0025, `docs/API.md`).
```sql
CREATE TABLE api_clients (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, -- a business profile
    name VARCHAR(100) NOT NULL,
    scopes JSON NOT NULL, -- ["receivables"]
    revenue_category_id UUID REFERENCES categories(id) ON DELETE SET NULL, -- NULL = the business's
    token_hash VARCHAR(64) NOT NULL, -- SHA-256 of the token, never the token
    token_hint VARCHAR(16) NOT NULL, -- "kash_7Hq2…"
    token_created_at TIMESTAMPTZ NOT NULL,
    last_used_at TIMESTAMPTZ, -- written at most once a minute
    disabled_at TIMESTAMPTZ, -- set = turned off
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX ix_api_clients_token_hash ON api_clients(token_hash);
CREATE INDEX idx_api_clients_user ON api_clients(user_id);
```
Removing an app sets its receivables' `client_id` to NULL: they stay, as if added by hand.
