# Kash API v1

Another app can send a business's invoices (receivables) to Kash under its own ids and read back whether they've been paid. Kash matches them to the deposits in that business's bank accounts (ADR-024) and tells the app only what it needs: the payment's date and amount, how it matched, a score and fixed reasons. An app you allow can also read the business's profit and loss. The design and its reasons are ADR-025 and `docs/BUSINESS_PROFILE.md` section 6.

The same contract is in Kash itself, generated from the code: **Settings → Connected apps → API reference**, which can also download it as OpenAPI JSON. Only people logged in to Kash can see it.

## Connecting an app

1. In Kash, add a business under Settings → Books, if there isn't one.
2. Settings → **Connected apps** → Connect an app: a name ("Invoicing app"), what it may do (see [Scopes](#scopes)) and, optionally, the revenue category for the deposits that pay its invoices (the business's own revenue category otherwise).
3. Kash shows the **Kash address** and the **token** once. Paste both into the app. If the token gets lost, make a new one: the old one stops working at once, and the app keeps its receivables.

An app can be turned off (its token is refused until it's turned on again) or removed. Removing it keeps the invoices it sent in Kash, as if they'd been added by hand. Settings shows each app's token hint (`kash_7Hq2…`) and when it was last used.

With no app connected, every request to `/api/` is refused, so the API does nothing until you connect one.

## Basics

- Every path starts with `<Kash address>/api/v1`.
- Every request sends `Authorization: Bearer <token>`. The token decides the app and the business, so no business id appears in a URL. The login cookie doesn't work on the API.
- JSON in and out. Request bodies are at most 64 KB.
- **Money** is a string with up to two decimals in requests (`"3350"`, `"3350.5"` and `"3350.50"` all work) and exactly two in responses. It must be more than zero, with at most 12 digits before the point. Numbers are refused, because they turn into floats that lose cents.
- **Dates** are `YYYY-MM-DD`. **Timestamps** are RFC 3339 in UTC with microseconds: `2026-12-29T14:02:11.482113Z`.
- **Currency:** Kash has one, the household's. A request may leave `currency` out; if it sends one, it must be that currency.
- **Limits:** 60 requests a minute per app, then `429` with `Retry-After` in seconds. Ten wrong tokens from one address in 15 minutes get that address `429` for a while, the way failed logins do.
- **Use HTTPS**, or a private network when both apps run on one host. Settings warns when the token is shown on a page that isn't HTTPS.

### Scopes

| Scope | Opens |
|---|---|
| `receivables` | sending, reading and voiding the app's own receivables |
| `reports` | reading the business's profit and loss: totals by category and period, with the category names |

A new app gets `receivables` only; tick `reports` in Settings to add it, for a new app or later. `/me` works with any valid token and lists the app's scopes.

## Endpoints

| Method and path | Scope | What it does |
|---|---|---|
| `GET /me` | any | Which app and business the token is for. For a "Test connection" button. |
| `PUT /receivables/{external_id}` | receivables | Create or replace one receivable by your own id. Idempotent. |
| `GET /receivables/{external_id}` | receivables | One receivable. |
| `GET /receivables` | receivables | What changed, oldest change first, in pages. |
| `POST /receivables/{external_id}/void` | receivables | Stop expecting payment. Idempotent. |
| `GET /reports/profit-and-loss` | reports | Revenue, costs and profit by month, quarter or year. |

`external_id` is your own id for the invoice: 1 to 200 characters from `A–Z a–z 0–9 . _ : ~ -`, case-sensitive. Two apps can use the same ids without clashing.

### `GET /me`

```json
{
  "app": "Invoicing app",
  "profile": "Northwind Studio",
  "scopes": ["receivables"],
  "currency": "USD",
  "match_threshold": 90
}
```

`match_threshold` is the score at which Kash marks a receivable paid without asking (with the exact amount); `null` means every match waits for someone to look in Kash.

### `PUT /receivables/{external_id}`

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

- **Required:** `customer.name` (up to 255 characters), `amount`, `issued_on`, `due_on` (not before `issued_on`).
- **Optional:**
  - `customer.id` (up to 200): your id for the customer. Kash learns the bank names a customer pays under, keyed by this id when you send it, so renaming the customer keeps them.
  - `expected_on`: when you expect the money, if not the due date. Not before `issued_on`.
  - `payer_hints`: up to 10 names of up to 100 characters that the customer's payments may arrive under. Kash learns these from paid receivables anyway.
  - `reference` (up to 100): the invoice number people recognize.
  - `source_url` (up to 2048, `http` or `https`): a link back to the invoice in your app. Kash opens it in a new tab.
- It **replaces** what you sent before, so an optional field you leave out is cleared. Notes and payments made in Kash are kept.
- `201` with the receivable when it's new, `200` when it existed. Sending exactly the same thing again changes nothing, not even `updated_at`, so an app that re-sends everything on each run doesn't flood the change feed.
- After a change to an open or needs-review receivable, Kash scores it again against the business's deposits.
- **On a paid receivable,** a change to the customer, reference, link or hints is accepted. A different amount or dates gets `409 receivable_paid`: someone has to undo the payment in Kash first.
- **On a void receivable:** `409 receivable_void`. Void is final for that id; send a reissued invoice under a new id.

### The receivable as returned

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
    "reasons": ["Exactly the invoice amount", "Paid under a name this customer used before", "Arrived 1 day after the expected date"],
    "paid_together_with": []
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
| `needs_review` | `review`: `{"score": 85, "reasons": [...]}`. A deposit probably paid it, and someone needs to confirm it in Kash. |
| `paid` | `payment`: `paid_on`, `amount` (what arrived), `matched_by` (`auto`; `confirmed` when someone confirmed it in Kash; `manual` when marked paid by hand), `score` (`null` for manual), `reasons`, and `paid_together_with`: your other receivables paid by the same deposit. |
| `void` | `void`: `{"reason": "cancelled", "voided_at": "…"}` |

- A receivable can go from `paid` back to `open`: someone undid the payment in Kash, or the bank account it was paid into moved to other books. Your app must accept that.
- **Never in a response:** transaction ids, bank text, account names or numbers, balances, categories, the names Kash learned, or any receivable your app didn't send. The reasons are fixed sentences built from the amounts, dates and the names you sent.
- One deposit can pay 2 to 4 of one customer's receivables at their exact total. Such a batch only ever joins receivables from the same app.

### `GET /receivables`

Query: `updated_since` (RFC 3339, inclusive), `status` (comma-separated: `open,needs_review,paid,void`), `limit` (default 100, at most 500), `cursor` (from the previous page).

```json
{ "receivables": [ ... ], "next_cursor": null }
```

**Polling:** keep the largest `updated_at` you've handled, and pass it as `updated_since` next time. Kash returns changes at or after it, so you may see the last one again; handle each receivable by `external_id` and the repeat changes nothing. Follow `next_cursor` until it's `null`, keeping the same `updated_since` and `status`. Without `updated_since` you get everything your app sent. Poll every few minutes at most: Kash's bank data changes only when it syncs.

### `POST /receivables/{external_id}/void`

Body (optional): `{"reason": "cancelled"}`, where the reason is `cancelled` (the default), `paid_elsewhere` (you marked it paid by hand in your app) or `written_off`. Returns the receivable. Voiding again returns `200` and changes nothing. A paid receivable gets `409 receivable_paid`.

### `GET /reports/profit-and-loss`

Query: `start` and `end` (dates, both required, inclusive) and `period` (`month`, the default, `quarter` or `year`). The same numbers as Reports → Profit and loss in Kash.

```json
{
  "basis": "cash",
  "currency": "USD",
  "start": "2026-01-01",
  "end": "2026-03-31",
  "period": "month",
  "periods": [
    {
      "start": "2026-01-01",
      "end": "2026-01-31",
      "revenue": "12000.00",
      "cost_of_goods_sold": "2000.00",
      "gross_profit": "10000.00",
      "operating_expenses": "3150.00",
      "operating_profit": "6850.00",
      "owner_draws": "4000.00",
      "owner_contributions": "0.00"
    }
  ],
  "total": { "revenue": "31500.00", "cost_of_goods_sold": "5200.00", "...": "..." },
  "lines": [
    {
      "section": "revenue",
      "name": "Sales & services",
      "uncategorized": false,
      "amounts": ["12000.00", "9500.00", "10000.00"],
      "total": "31500.00"
    }
  ]
}
```

- **Cash basis:** money counts on the day it moved in the business's bank accounts, so an invoice counts when it's paid, not when it's sent. Pending transactions, transfers and accounts set not to count are left out.
- **Periods** are calendar months, quarters or years; the first and last are clipped to `start` and `end`. At most 60 periods: for a longer range, ask by quarter or year.
- `periods` has the totals of each period, `total` those of the whole range, and `lines` the amount per period of each category: revenue first, then `cost_of_goods_sold` (only with a cost of goods sold group), then `operating_expenses`. Within a section the largest comes first and the uncategorized money (`"uncategorized": true`) last.
- Revenue is net of refunds to customers and expenses net of refunds from vendors, so an amount here can be zero or negative.
- `owner_draws` and `owner_contributions` are money the owner took out or put in. They aren't in the profit.
- Only totals leave Kash: category names and amounts, never transactions, bank text or accounts.

## Errors

```json
{ "error": { "code": "invalid_field", "message": "due_on is before issued_on.", "field": "due_on" } }
```

| Status | `code` |
|---|---|
| 401 | `unauthorized`: no token, or a wrong, replaced, turned-off or removed one. With `WWW-Authenticate: Bearer`. |
| 403 | `insufficient_scope` |
| 404 | `not_found`, also for an id another app sent |
| 409 | `receivable_paid`, `receivable_void` |
| 413 | `body_too_large` |
| 422 | `invalid_field` (with `field`, such as `amount` or `customer.name`), `invalid_json` |
| 429 | `rate_limited`, with `Retry-After` |

## Example

```bash
curl -X PUT "$KASH/api/v1/receivables/INV-1013" \
  -H "Authorization: Bearer $KASH_TOKEN" -H "Content-Type: application/json" \
  -d '{"customer": {"name": "Northwind Client Co"}, "amount": "3350.00",
       "issued_on": "2026-12-05", "due_on": "2027-01-04", "reference": "INV-1013"}'

curl "$KASH/api/v1/receivables?updated_since=2026-12-29T14:02:11.482113Z" \
  -H "Authorization: Bearer $KASH_TOKEN"

curl "$KASH/api/v1/reports/profit-and-loss?start=2026-01-01&end=2026-12-31&period=quarter" \
  -H "Authorization: Bearer $KASH_TOKEN"
```

## Versions

Adding a field or an endpoint doesn't change the version, so ignore fields you don't know. A change that would break a client becomes `/api/v2`, served next to v1 for at least one minor release.
