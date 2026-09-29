# AI-assisted categorization: implementation plan

Phase goal: use AI **only** when the existing categorization system cannot determine a
transaction's category, handle uncertainty, learn from user corrections and rules, and
support several providers, without AI ever being required. With AI off (the default),
Kash behaves exactly as without this feature.

Out of scope for this phase: chat, financial advice, broad insights (TASK-P9-03).

## Decisions (defaults chosen 2026-09-29; can change before the phase that uses them)
| # | Question | Default |
|---|---|---|
| 1 | Include up to 30 "merchant → category" examples from the user's history in prompts | Yes, listed in "What Kash sends" |
| 2 | Ambiguous payments (Zelle, Venmo, …) | Never sent; go to "Needs your review" |
| 3 | Auto-apply | Never by default; Settings offers 95/90/85/80/70% (phase C) |
| 4 | Monthly limit | 500 transactions sent per month |
| 5 | Gemini | Its OpenAI-compatible endpoint; native adapter only if needed |

## Pipeline
```
import / manual entry
  → rules (unchanged, user rules first; first matching category wins)
  → transfer linking (unchanged; own-account transfers are never sent)
  → eligibility filter (no category, posted, not ignored, not a transfer, amount ≠ 0,
                        active account, not already sent)
  → ambiguity list ("ai_exclusion" rules)   → never sent, "Needs your review"
  → group by merchant key + direction, batch (~25 groups/request)
  → validate reply (category code from the list, or unknown)
  → ≥ threshold: apply (AI badge, Undo) | 0.5–threshold: suggestion | < 0.5 / unknown: left
  → record outcome per transaction (never sent twice)
```
Runs after each bank sync (new transactions only) and from a "Categorize with AI" button
(backlog, with a preview of what will be sent). Never on page load; never when disabled.

## Components
- `services/ai/providers.py`: presets (OpenAI, Gemini via OpenAI-compatible endpoint, OpenRouter,
  Ollama, generic OpenAI-compatible) and one `httpx` client: `chat_json()`, `list_models()`.
- `services/ai/prompt.py`: payload builder (digit masking, month instead of date, no names,
  notes, balances or account numbers), reply parser/validator.
- `services/ai/exclusions.py`: ambiguity list = rules with `rule_type="ai_exclusion"`
  (reuses the rules engine; seeded defaults; editable tab on the Rules page).
- `services/ai/categorize.py`: the pipeline above.
- `services/ai/rule_suggest.py`: rule proposals from AI results and from user corrections;
  match text from the merchant normalizer (≥ 4 chars, not generic, not ambiguous); rule
  preview must match ≤ ~5% of transactions and change ≤ 2 already-categorized ones; created
  only on the user's click, marked `config.origin="ai_suggested"`, placed after every user
  rule (first match wins, so user rules always win).

## Schema (additive)
- Phase A (0005): `user_settings.ai_enabled, ai_provider, ai_base_url, ai_model,
  ai_api_key_encrypted, ai_auto_apply_threshold (NULL = never), ai_monthly_limit`.
- Phase B: `ai_suggestions` (transaction, category or NULL = unknown, confidence, reason,
  rule_pattern, status pending/auto_applied/accepted/changed/rejected/unknown/excluded,
  provider, model, timestamps) and `ai_runs` (activity log + monthly counter).
- Rules: none (`config.origin`, `rule_type="ai_exclusion"`).

## Security
API key encrypted with the existing AES-GCM helper (`DATA_ENCRYPTION_KEY`), never sent
back to the browser (last 4 characters only), never logged, only sent to the configured
base URL (no redirects), warning for plain `http` to non-local hosts. Descriptions are
untrusted data: strict JSON schema, category must come from the supplied list, the model
cannot create rules or take actions.

## Phases (one branch + PR each)
- [x] **A. Foundation** (2026-09-29): migration 0005, Settings card, encrypted key, presets + client, Test connection. No transaction data is sent yet.
- [x] **B. Suggestions only** (2026-09-29): eligibility, masking, seeded exclusions, backlog button + preview, review page (`/ai/review`, More → AI suggestions). Migration 0006.
- [x] **C. Automatic** (2026-09-29): auto-apply threshold in Settings (percent), after-sync run (last 30 days, toggle, migration 0007, never fails a sync), AI badge in Transactions, "Categorized automatically" list with Undo (back to To review), manual re-categorizing recorded as accepted/changed.
- [ ] **D. Exclusions editor**: "AI exclusions" tab on the Rules page.
- [ ] **E. Rules**: rule proposals from AI results and corrections, safety checks, review-page checkbox.
