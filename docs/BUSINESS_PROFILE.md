# Business Profile and API v1 (design)

**Status:** approved 2026-12-10, with the decisions in section 13. Nothing here is built yet; section 10 gives the build order.

Kash keeps one person's or household's money today. This design adds a **business profile**: a separate set of books for any small business, next to the personal one. It also adds a token-protected **API v1** that lets other apps send invoices to that profile and read back whether they've been paid.

- **Profiles are separate books.** Each profile has its own accounts, transactions, categories, rules and reports. The personal profile stays on today's id, so no data moves and it looks the same as it does now.
- **One bank connection feeds both.** Each SimpleFIN account belongs to one profile. Money moved between a personal and a business account is an owner draw or contribution, so it isn't income or spending in either profile. Wages paid to the owner still count on both sides.
- **Business screens** show revenue, expenses and operating profit, a profit and loss report, and **receivables** (invoices waiting to be paid) in place of Bills.
- **Kash matches deposits to receivables** using the bill matcher it already has. When it's sure, it marks the invoice paid. When it isn't, it asks you.
- **The API is general.** A connected app pushes receivables with its own ids and polls for their status. A token sees only that app's receivables and their outcome, never transactions.
- **Kash stays independent.** Everything works with no connected app, and nothing in Kash names a particular app or trade.

---

## 1. Profiles as separate books

### Today

- Every data table has a `user_id` column, and every row holds `OWNER_USER_ID` (`src/kash/owner.py`; ADR-010). Logins are other rows in `users` that see the owner's data (ADR-019).
- Each `user_id` column is a foreign key to `users.id`, and the foreign keys are enforced on PostgreSQL and on SQLite (`PRAGMA foreign_keys=ON` in `db/session.py`). So a second set of books needs a second id that some table has.
- `OWNER_USER_ID` now appears **175 times in 28 files**, not the 63 the plan lists for `TASK-P8-05`:

| Where | Uses | What happens to them |
|---|---|---|
| Page routes (rules 26, ai 26, connections 12, transactions 10, bills 10, categories, settings, merchant icons, accounts, goals, dashboard, budget, reports, pages) | ~119 | Become the request's profile (a few in connections, settings and merchant icons stay household) |
| Logins and the household (auth, people, middleware, notifications routes, push keys, reset_password, the `deps` re-export) | ~31 | Stay: they are about people, not books |
| Background work and seeding (scheduler, alert checker and rules, startup, `seed_initial_defaults`) | ~24 | Loop over profiles |

### Options

| | A. The `user_id` key becomes the profile id, with a `profiles` table | B. The business profile is a second `users` row | C. A new `profile_id` column on every table | D. A separate database (or a second Kash) |
|---|---|---|---|---|
| Data moved | None. Personal keeps `OWNER_USER_ID` | None | Every row gets a backfilled `profile_id` | Business data starts empty somewhere else |
| Schema change | New `profiles` table, and the data tables' foreign keys point to it instead of `users` | None | A column and index on 13 tables | None |
| Code change | Where the id comes from (the ~119 route uses), plus checks on fetches by id | Same as A | Every repository method takes and filters a second key | Two installs, or a connection per request |
| Risk of mixing books | Low: queries already filter by this key | Low | High: one missed filter leaks rows, and `user_id` becomes a constant nobody reads | None |
| One SimpleFIN connection, draws paired | Yes | Yes | Yes | No: two connections share the 24-requests-a-day limit, and nothing can see both sides of a draw |
| Fits `TASK-P8-05` | Yes: a login gets access to some profiles | Badly: `users` would mean both "a person" and "a set of books" | Yes, with two keys to keep in step | No |

### Recommendation: A

Keep the `user_id` columns and their meaning of "whose books", and make that the profile id.

1. Add a `profiles` table. The personal profile row gets the id `OWNER_USER_ID`, so every existing row already points at it. The same UUID stays in `users` for the owner's login. Two tables share one value, which is fine and is documented in both.
2. Point the data tables' `user_id` foreign keys at `profiles.id` instead of `users.id` (migration `0022`; batch mode rebuilds the tables on SQLite). Column names stay `user_id`, because renaming the column in 13 tables and every query is churn for nothing. In code a `ProfileId` type alias and the parameter name say what it means.
3. Business profiles get new ids. B is cheaper, but it turns `users` into "a person, or maybe a set of books", which every login, people and alert query would have to filter out, and it's the wrong base for `TASK-P8-05`.

```sql
CREATE TABLE profiles (
    id UUID PRIMARY KEY,                         -- personal: OWNER_USER_ID
    kind VARCHAR(20) NOT NULL,                   -- 'personal' | 'business'
    name VARCHAR(100) NOT NULL,                  -- "Personal", "Northwind Studio"
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,  -- the household
    settings JSONB,                              -- per-profile settings (below); empty = defaults
    sort_order INT NOT NULL DEFAULT 0,
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

Which tables follow the profile:

| Scope | Tables | `user_id` points to |
|---|---|---|
| **Profile (the books)** | accounts, transactions (splits follow their transaction), category_groups, categories, rules, bills, bill_occurrences (through bills), bill_detection_candidates, bill_dismissals, recurring_transactions, budgets, goals, ai_suggestions, ai_runs, and the new receivables tables and api_clients | `profiles.id` |
| **Household** | bank_connections, user_settings (sync schedule, AI provider, push keys, currency, defaults), merchant_icons (a logo is the same in every profile) | `users.id` (the owner), unchanged |
| **Login** | users, push_subscriptions, notifications_sent | `users.id`, unchanged |

Profile settings live in `profiles.settings`: the dashboard layout (the personal profile keeps using `user_settings.dashboard_widgets` so nothing moves), the auto-match score, the default revenue category, and which alerts apply. Currency and locale stay household-wide (ADR-015).

### Choosing the profile per request

- A `kash_profile` cookie holds the chosen profile id. The middleware checks that the profile is one of the household's (every login sees every profile, decision 2) and falls back to personal. A `CurrentProfile` dependency replaces `OWNER_USER_ID` in routes.
- **Two tabs, two profiles.** A cookie is shared between tabs, so a form in a tab still showing Business could save into Personal after you switch in another tab. So `<body>` carries `hx-headers='{"X-Kash-Profile": "<id>"}'`, and a POST whose header doesn't match the cookie gets "You switched to Personal in another tab" and a reload, with nothing saved. Forms already go through hx-boost (ADR-020), so the header goes with every save.
- Any page accepts `?profile=<id>` to switch, so an alert tapped on a phone opens the right books.
- Fetches by id check the profile. Routes today load `get_transaction(id)` and trust it, which is safe with one set of books. With two, a row from another profile answers 404. A test walks every route with both profiles seeded and fails if personal shows a business row, or the other way round.
- **Considered instead:** a URL prefix (`/b/<id>/transactions`). It's clearer in the address bar, but every link, form action, `hx-get` and redirect would change. The cookie plus the header guard gets the same safety.

**Switcher:** with only the personal profile there's no switcher, and Kash looks exactly as it does today. Once a business exists, the sidebar's brand row becomes a menu ("Personal ▾"), the mobile top bar gets the same menu, and a business profile shows its name and a different accent colour, so you always know which books you're in.

### Relation to `TASK-P8-05`

This is the groundwork P8-05 needs: data hangs off a profile, and the request decides which profile. P8-05 then becomes "each login gets their own personal profile, and a login sees the profiles it's been given". That needs a `profile_access(user_id, profile_id)` table, which this design leaves out (decision 2).

---

## 2. Accounts and the bank connection

- **The connection belongs to the household.** `bank_connections.user_id` stays the owner. One SimpleFIN connection syncs once and fans out by account. Every profile's Accounts page shows and syncs the household's connections.
- **Each account belongs to one profile** (`accounts.user_id`). New accounts start in Personal, or in the profile a connection was added from (its first sync). Once a business profile exists, the "new account" question that sync already asks (`pending_accounts`, migration 0017) also asks which profile it goes to.
- **One connection is enough.** Every setup token of a SimpleFIN account sees every bank and login linked in SimpleFIN Bridge, under the same account ids. A business login at a bank Kash already syncs is linked in Bridge and arrives on the existing connection's next sync, where the new-account question puts it in the business. The Bank Sync dialog says so once there is a connection.
- **Two logins at one bank don't double accounts.** A business login often shows the owner's personal checking and savings, and the personal login shows a loan the business login doesn't, so both get linked in Bridge and each reports the shared accounts under its own ids. Kash keeps one account and skips the other login's copy on every sync: same bank, name, currency and last 4 digits, and most of the same transactions in the same answer (or neither has any and the balances match), from a different login (SimpleFIN's `conn_id`). Nothing about the copy is stored, so when the login Kash follows is removed in Bridge, the copy is an account under a new id and is relinked with its history. A copy answered as a replacement before this (which retires its id for good) is taken off that list once it's seen as a live copy (`identity.seen_twice`).
- **A second connection doesn't double accounts.** An account whose SimpleFIN id another of the household's connections already syncs is left to that connection; the first sync names the ones it left out. If that connection is removed in Kash, the next sync takes the account over with its history.
- **Sync writes each transaction to its account's profile.** `_import_transactions` takes the profile from the account instead of the connection, and loads rules per profile. The steps after import (transfer pairing, rules, bills, AI, receivable matching, snapshots) run once for each profile the sync touched.
- **Moving an account to another profile** (account editor → Profile) moves its whole history in one database transaction:
  - The account and its transactions get the new `user_id`.
  - Categories don't exist in the other profile, so they're cleared, and that profile's rules and AI run on the moved transactions. The confirmation says how many will need a category.
  - Bill payments matched to them come off (the due date reopens), and their AI suggestions are deleted. Receivable matches come off too, which reopens those receivables and bumps their `updated_at`, so clients see it.
  - Transfer pairs stay paired, and a pair that now crosses profiles becomes a draw or contribution (below).
  - The whole history moves, including from before the business existed (decision 4). Anything in it that was really personal can be recategorized or moved to Owner draws by hand.

### Owner draws and contributions

Money moved between a personal and a business account is the owner taking money out (a **draw**) or putting it in (a **contribution**). It is neither income nor expense in either profile.

- Transfer pairing (`link_transfers`) runs per profile as it does now, plus one pass across all of the household's accounts. It uses the business profile's transfer matching rules, which default to the same exact-amount rule.
- A cross-profile pair is marked `is_transfer` with `matched_transfer_id` on both legs, so `counts_as_cash_flow` already leaves it out of both profiles. If the business leg has no category, it gets **Owner draws** (money out) or **Owner contributions** (money in). The personal leg gets **Transfers**.
- When only one leg is visible (cash, or an account Kash doesn't sync), you pick Owner draws or Owner contributions by hand. Both are "treat as transfer" categories (`categories.is_transfer`), so they never count.
- A business deposit that the deposit default (section 3) already filed under Sales & services is still paired when the personal leg shows up in a later sync. Pairing then moves it to Owner contributions.
- The business dashboard shows draws and contributions for the period on their own line, because "how much did I take out" is a question owners ask.

### Paying yourself a salary

A business taxed as an S corporation (or one with the owner on payroll) pays the owner wages. Wages are an expense to the business and income to the owner, so they must not be paired away as a draw:

- Through a payroll service, the business pays the service (gross pay plus taxes) and the service deposits the net pay. The amounts differ and so do the names, so nothing pairs. The business side is **Wages & payroll** (by rule or by hand) and the personal side is income (**Salary & Income**).
- If the business pays the owner straight from its account, give that payment **Wages & payroll**. Cross-profile pairing never pairs a business payment that's already in an expense or cost-of-goods category, so the personal deposit stays income.
- Anything paired by mistake can be unpaired from the transaction pop-up, as today (`unlink_transfer`).

So a draw (money the owner takes out of profit) is a transfer in both profiles, and a paycheck is an expense in the business and income at home. Every transaction can still be recategorized by hand.

---

## 3. What counts in a business profile

The rules of ADR-011 carry over unchanged, so the engine is shared. Labels change and one section is added:

| Business word | Engine meaning |
|---|---|
| **Revenue** | Income: money in under a category in an income group. A debit there, such as a customer refund, reduces it. |
| **Deposits default to revenue** | Money in that nothing else claimed gets **Sales & services** (below). With the default turned off, it counts as "Uncategorized deposits" in revenue, as personal does with "Uncategorized". |
| **Cost of goods sold** | Spending in a group of kind `cost_of_sales`. Optional: with nothing in it, the P&L hides it and the gross profit line. |
| **Operating expenses** | All other spending. A refund from a vendor reduces its category, as today. |
| **Not counted** | Transfers, card payments, owner draws and contributions, loan principal and proceeds: "treat as transfer" categories and paired legs. |

**Operating profit = revenue − cost of goods sold − operating expenses.** Without cost of goods sold, that's revenue − operating expenses. Cash basis: a sale counts when the money lands, not when you invoice. Receivables are tracked beside the P&L, not in it.

**Deposits are revenue unless something says otherwise.** Almost every deposit into a business account is a sale, so a business profile files deposits under **Sales & services** by default (a profile setting, on by default, with the category to use). It's a step after the others, not a rule. Rules run as each transaction is imported, before transfer pairing, and the first rule to set a category wins (`apply_rules_to_transaction`), so a catch-all rule would file owner contributions as revenue. After every sync, for each business profile:

1. **Rules** as each transaction is imported. A refund from a vendor your rules know (the fuel station, the software company) gets that vendor's expense category, so it reduces that expense.
2. **Transfer pairing**, including across profiles. Owner contributions become transfers and aren't counted.
3. **Receivable matching** (section 5). A paid invoice gets its app's revenue category.
4. **The deposit default.** Every other posted deposit with no category, not a transfer and not ignored, gets Sales & services.
5. **AI**, for what's still uncategorized, which in a business profile is spending.

Anything it gets wrong (a loan, a tax refund, a contribution from an account Kash doesn't see) is fixed by recategorizing that deposit, or with a rule, which then runs first next time.

**Group kinds instead of the "Income" name.** Today a category counts as income when its group is *named* "Income" (`income_category_ids`). Migration `0023` adds `category_groups.kind` (`income` | `cost_of_sales` | `expense`), set to `income` for a group named Income and `expense` for the rest. Personal behaves exactly the same, and renaming the Income group stops quietly breaking income. A business profile's Revenue group is kind `income`.

### Default business categories

Generic, for any small business. Every name can be edited or hidden. They follow the expense lines of the US **Schedule C**, which also cover the deductions of an S corporation's Form 1120-S. Kash doesn't store tax-form lines in v1 (decision 8): which form applies depends on how the business is taxed, and that can change. The column below only shows where each category comes from.

| Group (kind) | Category | Schedule C line |
|---|---|---|
| **Revenue** (income) | Sales & services | 1 Gross receipts |
| | Other business income | 6 |
| **Cost of goods sold** (cost_of_sales) | Inventory & materials | 4 (Part III) |
| **Operating expenses** (expense) | Advertising & marketing | 8 |
| | Vehicle & fuel | 9 |
| | Commissions & fees | 10 |
| | Contract labor | 11 |
| | Equipment (expensed when paid, decision 7) | 13 |
| | Employee benefits | 14 |
| | Insurance | 15 |
| | Interest & loan fees (an operating expense, decision 7) | 16b |
| | Legal & professional | 17 |
| | Office expenses | 18 |
| | Retirement plans | 19 |
| | Rent & leases | 20a / 20b |
| | Repairs & maintenance | 21 |
| | Supplies | 22 |
| | Taxes & licenses | 23 |
| | Travel | 24a |
| | Meals | 24b |
| | Utilities | 25 |
| | Phone & internet | 25 |
| | Wages & payroll | 26 |
| | Software & subscriptions | 27a |
| | Bank & payment fees | 27a |
| | Shipping & postage | 27a |
| | Education & training | 27a |
| | Dues & memberships | 27a |
| | Other expenses | 27a |
| **Owner & financing** (not counted) | Owner draws (the owner's income tax payments count here too) | none |
| | Owner contributions | none |
| | Transfers | none |
| | Credit card payment | none |
| | Loans (principal and proceeds) | none |

The default rules for a business profile are small and generic: transfer matching, card payments, bank fees (`SERVICE CHARGE`, `MONTHLY MAINTENANCE FEE`, `WIRE FEE`), shipping carriers, phone carriers, fuel stations and common software vendors. AI categorization is told the books are a business's, and picks from that profile's categories.

---

## 4. Business screens

| | Personal (unchanged) | Business |
|---|---|---|
| Bottom nav (phone) | Dashboard, Bills, Budget, Accounts, More | Dashboard, **Receivables**, **Reports**, Accounts, More |
| Sidebar | Dashboard, Bills, Budget, Accounts · Transactions, Categories, Rules, Reports, Goals, Settings | Dashboard, Receivables, Reports, Accounts · Transactions, Categories, Rules, Settings |
| Not shown | none | Bills, Budget, Goals (decision 9), bill detection |

- **Dashboard** (customizable like today, its own layout): Revenue, Operating expenses and **Operating profit** with margin for the period; receivables (open total, overdue total, "3 payments need review"); owner draws and contributions; business cash (the profile's checking, savings and cash); expenses by category; recent transactions. It uses the same period selector as today.
- **Reports → Profit and loss:** months, quarters or years as columns, for this year, last year, the last 12 months or a custom range, with a compare-to-previous column. Rows are Revenue by category (and Uncategorized deposits, only with the deposit default off), Total revenue, Cost of goods sold, Gross profit, Operating expenses by category, Total operating expenses, **Operating profit**, and below a rule, Owner draws and Owner contributions (not part of profit). Every number links to its transactions. CSV export by category.
- **Receivables:** "Needs review" at the top, then Open (overdue first), then Paid and Void (collapsed, searchable). Add or edit by hand: customer, amount, issued, due, expected (optional), reference, link. Each receivable shows where it came from (by hand, or the app's name), its link back, and its payment. Covered in section 5.
- **Transactions, Accounts, Categories, Rules:** the same screens with the profile's data. A deposit that pays a receivable shows "Pays INV-1013 · Northwind client" in its pop-up, linked to the receivable.
- **Settings** is split into **This profile** (name, matching, the deposit default, connected apps, layout) and **Household** (people, bank connections, sync, AI provider, notifications, display), which are shared.
- **Shared engines, data per profile:** the rules engine, AI categorization, merchant normalization, bank sync and alerts are one implementation, called with a profile id. Bill detection runs only for personal profiles, and receivable matching only for business ones.
- **Alerts** (ADR-021), per person: new kinds `receivable_review` ("A payment needs review in Northwind Studio") and `receivable_overdue` (an invoice 7 days past due, once). Large transactions, low balances and uncategorized cover every profile, and say which profile when there are several. Still no amounts.

---

## 5. Receivables

A receivable is money a customer owes the business: an invoice sent and not yet paid. It's added by hand in Kash or through the API.

```mermaid
stateDiagram-v2
    [*] --> open: added (by hand or PUT)
    open --> needs_review: a likely deposit found (score 50+)
    needs_review --> open: Not this one
    open --> paid: auto-match (score >= threshold, exact amount)
    needs_review --> paid: Confirm
    open --> paid: Mark paid by hand
    paid --> open: Mark unpaid (undo)
    open --> void: void (app or by hand)
    needs_review --> void: void
```

### Data

```sql
CREATE TABLE receivables (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    client_id UUID REFERENCES api_clients(id) ON DELETE SET NULL,  -- NULL = added in Kash
    external_id VARCHAR(200),                -- the app's own id; unique per app
    customer_name VARCHAR(255) NOT NULL,
    customer_ref VARCHAR(200),               -- the app's customer id, optional
    reference VARCHAR(100),                  -- invoice number people recognize
    source_url VARCHAR(2048),                -- link back to the invoice in the app
    amount NUMERIC(18, 4) NOT NULL,          -- > 0
    issued_on DATE NOT NULL,
    due_on DATE NOT NULL,
    expected_on DATE,                        -- when the app thinks it will really arrive
    payer_hints JSONB NOT NULL DEFAULT '[]', -- names the customer may pay under
    status VARCHAR(20) NOT NULL DEFAULT 'open',  -- open | needs_review | paid | void
    paid_on DATE,
    paid_amount NUMERIC(18, 4),
    paid_by VARCHAR(10),                     -- auto | confirmed | manual
    match_id UUID REFERENCES receivable_matches(id) ON DELETE SET NULL,
    void_reason VARCHAR(20),                 -- cancelled | paid_elsewhere | written_off
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,  -- moves only on a visible change
    CONSTRAINT uq_receivable_external UNIQUE (client_id, external_id)
);
CREATE INDEX idx_receivables_user_status ON receivables(user_id, status);
CREATE INDEX idx_receivables_client_updated ON receivables(client_id, updated_at);

-- One deposit paying one or more receivables (a suggestion until confirmed)
CREATE TABLE receivable_matches (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    transaction_id UUID NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    score INT NOT NULL,
    reasons JSONB NOT NULL,                  -- short sentences, shown as they are
    status VARCHAR(20) NOT NULL,             -- suggested | applied | rejected | superseded
    decided_by VARCHAR(10),                  -- auto | you
    previous_category_id UUID REFERENCES categories(id) ON DELETE SET NULL,  -- for undo
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE receivable_match_items (
    match_id UUID NOT NULL REFERENCES receivable_matches(id) ON DELETE CASCADE,
    receivable_id UUID NOT NULL REFERENCES receivables(id) ON DELETE CASCADE,
    PRIMARY KEY (match_id, receivable_id)
);

-- Names a customer has actually paid under, learned from confirmed matches
CREATE TABLE customer_payer_names (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    customer_key VARCHAR(255) NOT NULL,      -- customer_ref if given, else the normalized name
    payer_key VARCHAR(255) NOT NULL,         -- merchant key of the deposit
    learned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_customer_payer UNIQUE (user_id, customer_key, payer_key)
);
```

Kash learns the bank names a customer pays under, so apps don't need to know them. `payer_hints` only help with the first payment.

### Matching

It reuses the bill matcher's pieces. `merchant_tokens`, `description_words`, `same_merchant` and `transaction_merchant` (`services/bills/merchant.py`) are used as they are. The "payee leads, or every word appears anywhere" check in `_pays_bill`, the amount tolerance, the window search and the "each transaction once" `used` set move from `services/bills/service.py` to a small `services/matching.py`, which bills and receivables both call. Bills keep their behaviour; their tests guard that.

**Candidate deposits** are posted (never pending, which can post under a new id at a new amount), money in, not a transfer, not ignored, and on an active checking, savings or cash account of the profile. They're uncategorized or in a revenue category: a deposit you filed as a vendor refund, a loan or a contribution is left alone. They're dated from `issued_on` to `due_on` + 60 days, and not already in an applied match.

**Deposit wording.** `merchant_tokens` was written for charges, so it leaves deposit boilerplate in front of the payer: `ACH CREDIT NORTHWIND CLIENT CO` becomes `CREDIT NORTHWIND CLIENT`, and `INCOMING WIRE NORTHWIND CLIENT` becomes `INCOMING WIRE NORTHWIND`. Step 4 adds the common deposit prefixes (`ACH CREDIT`, `DEPOSIT`, `MOBILE DEPOSIT`, `REMOTE DEPOSIT`, `INCOMING WIRE`, `WIRE TRANSFER FROM`, `ZELLE FROM`, …) with tests, so the payer's name comes first. Bills only look at money out, so they aren't affected.

**Expected date:** `expected_on`, else `due_on`. The **window** is 7 days either side of it.

**Score** (out of 100), for each candidate deposit against one receivable or a set:

| | Points |
|---|---|
| **Amount** (exactly one; anything else isn't a candidate) | |
| Equal to the amount (or the set's total), to the cent | 60 |
| Up to 5% under it (a bank or card fee, a prompt-pay discount) | 30 |
| 5–20% under it (a short pay) | 10 |
| **Payer** (the higher one) | |
| The deposit's merchant key matches a learned payer name for this customer, or one of its `payer_hints` (`same_merchant`) | 30 |
| The deposit's first merchant word is the customer name's first word, or every word of the customer name appears in the bank text (`description_words`) | 20 |
| **Timing** | |
| Inside the window | 10 |
| Elsewhere between `issued_on` and `due_on` + 60 days | 5 |
| **Ambiguity** | |
| Another candidate for the same receivables, or for the same deposit, within 10 points | cap at 89 |

**Several invoices in one deposit:** Kash also tries 2 to 4 open receivables of the same customer whose amounts add up to the deposit exactly. A set takes the weakest timing of its members. Only exact sums count, so a short-paid batch is left for you.

**Assignment:** score every candidate, apply the cap, then take the best first (ties: closer to the expected date, then the older receivable). Each deposit and each receivable goes into at most one suggested or applied match. A pair you rejected is never suggested again.

**Then:**

- **Applied without asking** when the score is at least the profile's threshold (a setting, default **90**, or "always ask"), *and* the amount is exact, *and* every receivable is still open or needs review. Exact is required at any threshold.
- **Suggested** (the receivable becomes `needs_review`) at 50 or more. Below 50 it's not worth asking about.
- A suggestion is scored again on every run: it updates, or becomes `superseded` when something better or more certain takes its place.

**Runs:** after every sync, after rules and transfer pairing and before the deposit default and AI (section 3); after an API `PUT` for that profile; after Confirm or Not this one; and from **Check now** on Receivables.

**What a match does:**

- Each receivable becomes `paid`, with `paid_on` the deposit date and `paid_amount` its amount. A smaller deposit confirmed for one receivable records the actual amount paid (the fee or short pay shows); a short batch can't be confirmed, so mark those paid one by one.
- The deposit gets the app's revenue category (set per connected app; for receivables added by hand, the profile's default, **Sales & services**). The match remembers the category the deposit had, for undo.
- The deposit's merchant key is saved as a payer name for the customer.
- **Mark unpaid** (undo) puts the receivables back to open, restores the deposit's category and marks the match `rejected`.
- **Mark paid by hand** chooses a deposit from the likely ones, or none (paid in cash, or into an account Kash doesn't see). With no deposit, `paid_by` is `manual`.

| Deposit | Amount | Payer | Timing | Score | Result |
|---|---|---|---|---|---|
| $3,350.00 "ACH CREDIT NORTHWIND CLIENT CO", 1 day after expected, name learned | 60 | 30 | 10 | **100** | Paid without asking |
| The same, the first time this customer pays ("NORTHWIND" = "Northwind") | 60 | 20 | 10 | **90** | Paid without asking |
| $3,350.00, name matches, 12 days earlier than expected | 60 | 20 | 5 | **85** | Review |
| $3,334.50 (a $15.50 wire fee), name learned | 30 | 30 | 10 | **70** | Review |
| $3,350.00 "DEPOSIT 88213", no name | 60 | 0 | 10 | **70** | Review |
| $5,800.00 = INV-1013 + INV-1019, name learned | 60 | 30 | 10 | **100** | Both paid without asking |
| Two $2,450.00 deposits from one customer, one open $2,450.00 invoice | | | | **89** each | Review |

---

## 6. API v1

### Principles

- JSON over HTTPS under **`/api/v1`**. Adding a field or an endpoint is not a new version; a change that breaks a client is `/api/v2`, served alongside v1 for at least one minor release.
- Money is a string with up to two decimals in requests (`"3350"`, `"3350.5"` and `"3350.50"` are fine) and exactly two in responses. It must be more than zero and at most 12 digits before the point. Kash uses `Decimal`, and floats lose cents.
- Dates are `YYYY-MM-DD`. Timestamps are RFC 3339 in UTC with microseconds (`2026-12-29T14:02:11.482113Z`).
- The token decides the profile, so no profile id appears in a URL.
- One currency per Kash, the household's (ADR-015). A request that names another currency gets 422.

### Connected apps and tokens

Settings → **This profile → Connected apps → Add an app**: a name ("Invoicing app"), scopes, and the revenue category for its paid receivables. Kash shows the token **once**, with the Kash address to paste into the app.

```sql
CREATE TABLE api_clients (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    scopes JSONB NOT NULL,                    -- ["receivables"], ["receivables", "reports"]
    revenue_category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,   -- SHA-256 of the token, never the token
    token_hint VARCHAR(16) NOT NULL,          -- "kash_7Hq2…", to recognize it in Settings
    token_created_at TIMESTAMPTZ NOT NULL,
    last_used_at TIMESTAMPTZ,
    disabled_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

- **The app, not the token, owns its receivables.** Rotating the token (new token, old one stops working at once) keeps them. Removing the app keeps its receivables in Kash as if added by hand (`client_id` becomes NULL).
- **Token:** `kash_` followed by 32 random bytes in base64url. The prefix lets secret scanners spot a leaked token. It's random enough that SHA-256 is the right hash (as for invite links, ADR-019). Lookup is by hash, so there's no comparison to time.
- **Scopes:** `receivables` (read and write its own receivables) and `reports` (read the profit and loss). Read and write stay together (decision 13). As built, a new app gets `receivables` only; `reports` is ticked by hand.
- `Authorization: Bearer <token>` on every request. The session cookie never works on `/api/`, so the API needs no CSRF protection, and the middleware skips its login redirect and same-origin check there.
- **Limits** (in memory, one worker, ADR-016): 60 requests a minute per app, then `429` with `Retry-After`. Failed tokens are limited per address like failed logins. Request bodies are capped at 64 KB.
- `last_used_at` is updated at most once a minute and shown in Settings.

### Endpoints

| Method and path | Scope | What it does |
|---|---|---|
| `GET /api/v1/me` | any | Which app and profile the token is for, its scopes, the currency and the auto-match threshold. For a client's "Test connection". |
| `PUT /api/v1/receivables/{external_id}` | receivables | Create or replace one receivable by the app's own id. Idempotent. |
| `GET /api/v1/receivables/{external_id}` | receivables | One receivable. |
| `GET /api/v1/receivables?updated_since=…` | receivables | What changed since then, oldest change first, paged. |
| `POST /api/v1/receivables/{external_id}/void` | receivables | Stop expecting payment. Idempotent. |
| `GET /api/v1/reports/profit-and-loss` | reports | Revenue, costs and profit by period and category (build step 6). |

`external_id`: 1–200 characters from `A–Z a–z 0–9 . _ : ~ -`, case-sensitive. Two apps can use the same ids without clashing.

#### `PUT /api/v1/receivables/{external_id}`

```json
{
  "customer": { "name": "Northwind Client Co", "id": "cust-17" },
  "amount": "3350.00",
  "issued_on": "2026-12-05",
  "due_on": "2027-01-04",
  "expected_on": "2026-12-28",
  "payer_hints": ["NORTHWIND CLIENT"],
  "reference": "INV-1013",
  "source_url": "https://invoices.example.com/invoices/1013"
}
```

- Required: `customer.name`, `amount`, `issued_on` and `due_on`. Optional: `customer.id`, `expected_on`, `payer_hints` (up to 10, 100 characters each), `reference` and `source_url` (`http` or `https` only; shown as a link that opens in a new tab with `rel="noopener noreferrer"`).
- It replaces what the app sent before, so an optional field left out is cleared. Notes and payments made in Kash are kept.
- `201` with the receivable when it's new. `200` when it existed. If nothing changed, `updated_at` doesn't move, so a client that re-sends everything on each run doesn't flood the feed.
- After a change to an open or needs-review receivable, its suggestions are dropped and matching runs for the profile.
- **On a paid receivable,** a change to the customer, reference, link or hints is accepted. A different amount or dates gets `409 receivable_paid`: undo the payment in Kash first.
- **On a void receivable:** `409 receivable_void`.
- `422 invalid_field` (with `field`): amount not above zero, `due_on` or `expected_on` before `issued_on`, a bad date or URL, or text too long.

#### The receivable as returned

```json
{
  "external_id": "INV-1013",
  "status": "paid",
  "customer": { "name": "Northwind Client Co", "id": "cust-17" },
  "amount": "3350.00",
  "issued_on": "2026-12-05",
  "due_on": "2027-01-04",
  "expected_on": "2026-12-28",
  "payer_hints": ["NORTHWIND CLIENT"],
  "reference": "INV-1013",
  "source_url": "https://invoices.example.com/invoices/1013",
  "payment": {
    "paid_on": "2026-12-29",
    "amount": "3350.00",
    "matched_by": "auto",
    "score": 100,
    "reasons": ["Exact amount", "Paid under a name this customer used before", "Inside the expected window"],
    "paid_together_with": ["INV-1019"]
  },
  "review": null,
  "void": null,
  "created_at": "2026-12-05T16:20:03.120004Z",
  "updated_at": "2026-12-29T14:02:11.482113Z"
}
```

| `status` | Also filled in |
|---|---|
| `open` | nothing |
| `needs_review` | `review`: `{ "score": 85, "reasons": [...] }`. Someone needs to look in Kash. |
| `paid` | `payment`: `paid_on`, `amount` (what arrived), `matched_by` (`auto`, `confirmed` when you confirmed it in Kash, `manual` when marked paid by hand), `score` (null for manual), `reasons`, and `paid_together_with` (this app's other receivables paid by the same deposit) |
| `void` | `void`: `{ "reason": "cancelled", "voided_at": "…" }` |

**Never in a response:** transaction ids, bank descriptions, account names or numbers, balances, categories, the learned payer names, or another app's (or a hand-added) receivable. The reasons are fixed sentences with no bank text in them.

A receivable can go from `paid` back to `open` (Mark unpaid in Kash, or its account moved to another profile). Clients must accept that.

#### `GET /api/v1/receivables`

`?updated_since=<timestamp>` (inclusive), `&status=open,needs_review,paid,void` (optional filter), `&limit=` (default 100, at most 500), `&cursor=` (from the previous page).

```json
{ "receivables": [ ... ], "next_cursor": null }
```

**Polling contract:** keep the largest `updated_at` you've processed, and pass it as `updated_since` next time. Kash returns changes at or after it, so you may see the last one again; handle each receivable by `external_id` and the repeat does nothing. Poll every few minutes at most; Kash's bank data only changes at sync times anyway. Without `updated_since`, you get everything the app owns. Webhooks can come later without changing this.

#### `POST /api/v1/receivables/{external_id}/void`

`{ "reason": "cancelled" }`, where the reason is `cancelled`, `paid_elsewhere` or `written_off` (default `cancelled`). It returns the receivable. Voiding again returns `200` with nothing changed. Voiding a paid receivable gets `409 receivable_paid`. Its suggestions become `superseded`, and Kash stops looking for its payment. `paid_elsewhere` is how an app says "I marked it paid by hand".

#### Errors

```json
{ "error": { "code": "invalid_field", "message": "due_on is before issued_on", "field": "due_on" } }
```

| Status | `code` |
|---|---|
| 401 | `unauthorized` (missing, unknown, rotated or disabled token; with `WWW-Authenticate: Bearer`) |
| 403 | `insufficient_scope` |
| 404 | `not_found` (also for another app's id) |
| 409 | `receivable_paid`, `receivable_void` |
| 413 | `body_too_large` |
| 422 | `invalid_field`, `invalid_json` (FastAPI's own validation errors are reshaped to this) |
| 429 | `rate_limited` |

**API reference:** FastAPI's generated OpenAPI for `/api/v1`, shown to logged-in people at Settings → Connected apps → API reference. `docs/API.md` gets the same contract in prose.

#### `GET /api/v1/reports/profit-and-loss`

As built (step 6), the query is `?start=2026-01-01&end=2026-12-31&period=month|quarter|year` (at most 60 periods), and the full shape is in `docs/API.md`. It returns `basis: "cash"`, one column per period (revenue, cost of goods sold, gross profit, operating expenses, operating profit) and the lines by category (name, kind, amount per period). Owner draws and contributions come separately. The scope is `reports`; the category names are the user's own, and they chose to share them by granting that scope.

---

## 7. Security and privacy

- **This adds a way in.** An earlier idea had Kash only call out to other apps, so it opened no API at all. That made every app integration Kash's code, so this design opens a small, general API instead. It accepts only invoices and answers only about them. The rest of Kash, transactions included, stays behind the login.
- With no connected app, every `/api/` request is `401`, so the API does nothing. There's no separate on/off switch (decision 14).
- Tokens are stored as SHA-256 hashes and shown once. Each is scoped and tied to one profile, can be rotated and disabled, and shows when it was last used.
- **Data that leaves Kash:** only what the app sent in, plus each payment's date, amount, how it matched, its score and fixed reasons. No bank text, accounts or other transactions.
- Use HTTPS, or a private Docker network when both apps run on one host. Settings warns when the token is shown on a page that isn't HTTPS.
- A matching mistake can't move money; it can only mark an invoice paid. Auto-paid needs an exact amount, and every auto-paid receivable can be undone in Kash, which the app then sees.

## 8. Independence

- Kash works without any connected app. The business profile works without the API, with receivables added by hand.
- With no business profile, Kash is exactly today's personal app: no switcher, no new menu items.
- Kash's code, API and docs name no other app or trade. Examples use a made-up business, and the default categories are generic.

---

## 9. Migrations

| # | Change |
|---|---|
| 0022 | `profiles`; the personal row (id `OWNER_USER_ID`, "Personal") when the owner exists; the data tables' `user_id` foreign keys moved from `users` to `profiles` (SQLite batch mode rebuilds those tables; PostgreSQL drops and adds the constraints). No rows change. |
| 0023 | `category_groups.kind` (backfilled from the name); the deposit default lives in `profiles.settings` |
| 0024 | `receivables`, `receivable_matches`, `receivable_match_items`, `customer_payer_names` |
| 0025 | `api_clients` |

Fresh installs: `seed_initial_defaults` creates the personal profile next to the owner row. Creating a business profile seeds its categories and rules (the seeding already takes an id).

## 10. Build order

Each step is a PR into `main` and leaves Kash working:

1. `refactor: profiles hold the books` (0022). `CurrentProfile` replaces `OWNER_USER_ID` in routes, by-id fetches check the profile, and background work loops over profiles. Nothing visible changes. Includes the test that walks every route with two profiles.
2. `feat: a business profile with its own accounts, categories and dashboard` (0023). Creating a profile, the switcher and the tab guard, account → profile and moving accounts, sync per account profile, draws and contributions (with wages left unpaired), the deposit default, business categories and rules, the business dashboard and nav.
3. `feat: profit and loss report by month, quarter and year`.
4. `feat: receivables, with deposits matched to them` (0024). Adding by hand, `services/matching.py` taken out of bills, scoring, review, undo, alerts.
5. `feat: an API for other apps to send receivables` (0025). Connected apps, tokens, `/api/v1`, `docs/API.md`.
6. `feat: profit and loss in the API` (optional).

## 11. Tests

- **Isolation:** both profiles seeded with look-alike data. Every page and HTMX partial for one must show none of the other's rows, and posting another profile's id gets 404.
- **Migration 0022** on SQLite and PostgreSQL (both CI jobs): rows untouched, foreign keys point at `profiles`, the models-vs-migrations test passes.
- **Sync:** one connection with accounts in two profiles. Transactions land in the right profile, each profile's own rules apply, and a draw is paired across profiles and counted in neither.
- **Matching:** the scoring table above as parametrized cases, plus each deposit used once, batches, the cap, rejects not suggested again, undo restoring the category, and a moved account reopening its receivables.
- **API:** auth, scopes, rotation, idempotent PUT (no `updated_at` change on an identical PUT), each 409 and 422, paging and `updated_since`, and a token never seeing another app's, a hand-added or another profile's receivable.

## 12. Docs to update once approved

ADR-022 (profiles as books: the key, the cookie and the tab guard), ADR-023 (what counts in a business profile: group kinds, draws), ADR-024 (receivables and the deposits that pay them), ADR-025 (API v1 and tokens). Update notes on ADR-010 and ADR-019, `DATA_MODEL.md`, `ARCHITECTURE.md` (the API tier, profiles), a Phase 10 in `PROJECT_PLAN.md`, and `TASK-P8-05`'s count of 175 uses. `docs/API.md` with step 5.

---

## 13. Decisions (2026-12-10)

The owner approved the recommendations. Where the draft had none, the choice below is the simpler one, and the reason is given.

1. **Profile key:** option A. A `profiles` table, with the existing `user_id` key as the profile id and the foreign keys moved to it. No data moves.
2. **Who sees a business profile:** every household login, as with personal data today. Limiting it to chosen people is left for `TASK-P8-05` (`profile_access`).
3. **How many businesses:** any number. The design handles several anyway, and the switcher is the same.
4. **Moving an account:** its whole history moves. The moved transactions' categories are cleared, and the new profile's rules, deposit default and AI redo them.
5. **Choosing the profile:** the cookie plus the `X-Kash-Profile` guard, not a URL prefix.
6. **Cost of goods sold:** an optional section with gross profit, hidden when empty.
7. **Interest and equipment:** loan interest is an operating expense (as on Schedule C). Equipment is an expense when paid (cash basis).
8. **Tax lines:** not stored in v1. The owner may move to S corporation taxation (Form 1120-S instead of Schedule C), so the line numbers depend on the entity. The categories fit either, and a per-form mapping can come later.
9. **Budget and Goals** are hidden in business profiles in v1.
10. **Payments:** batches (one deposit, 2 to 4 invoices, exact total) are in v1, under the same rules as a single invoice: paid without asking at the threshold with an exact total, otherwise reviewed. Partial payments (several deposits for one invoice) are not in v1; mark those paid by hand.
11. **Auto-match:** one threshold per business profile (default 90, or "always ask"), and an exact amount is always required. No per-app threshold.
12. **Review** happens in Kash only. An API to confirm or reject can come later without breaking v1.
13. **Scopes:** `receivables` and `reports`, not split into read and write.
14. **API switch:** none. With no connected app every `/api/` request is refused, and removing an app turns it off.
15. **Void** is final for that id. A reissued invoice gets a new id.
16. **Owner draws and wages** (added from the review): money moved between business and personal is a draw or contribution, counted in neither profile. Wages paid to the owner are an expense in the business and income at home (section 2, "Paying yourself a salary").
17. **Deposits default to revenue** (added from the review): business deposits that rules, transfer pairing and matching didn't claim go to Sales & services (section 3).
