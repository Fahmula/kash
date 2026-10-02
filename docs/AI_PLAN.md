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
| 2 | Ambiguous payments (Zelle, Venmo, …) | Sent like the rest; the prompt tells the model to answer unknown (changed 2026-10-01, was a hardcoded never-send list) |
| 3 | Auto-apply | Always on: at or above the threshold (default 90%, Settings 60–95%) the category is applied; below it the transaction stays uncategorized (2026-09-30) |
| 4 | Limits | None in the app (removed 2026-09-30); provider errors and rate limits stop a run, the rest is tried next time |
| 5 | Gemini | Its OpenAI-compatible endpoint; native adapter only if needed |

## Pipeline
```
import / manual entry
  → rules (unchanged, user rules first; first matching category wins)
  → transfer linking (unchanged; own-account transfers are never sent)
  → eligibility filter (no category, posted, not ignored, not a transfer, amount ≠ 0,
                        active account, not already sent)
  → group by merchant key + direction, batch (~25 groups/request)
  → validate reply (category code from the list, or unknown)
  → ≥ threshold: apply (AI badge, Undo) | below / unknown: left uncategorized (normal list)
  → record outcome per transaction (never sent twice)
```
Runs after each bank sync and from "Categorize now" on the AI page (with a preview of
what will be sent). Never on page load; never when disabled. One run at a time.
The AI page is not an inbox: it shows recent AI categorizations (Undo), rule proposals,
AI-added rule conditions and the request log.

## Components
- `services/ai/providers.py`: presets (OpenAI, Gemini via OpenAI-compatible endpoint, OpenRouter,
  Ollama, generic OpenAI-compatible) and one `httpx` client: `chat_json()`, `list_models()`.
- `services/ai/prompt.py`: payload builder (digit masking, month instead of date, no names,
  notes, balances or account numbers), reply parser/validator.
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
- Rules: none (`config.origin`).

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
- [x] **D. Exclusions editor** (dropped 2026-10-01): no exclusion list at all; migration 0013 deletes the seeded `ai_exclusion` rules. What the AI leaves alone (Zelle, Venmo, deposits, own-account transfers) is in the prompt (Settings → AI → Advanced), so it is fully editable.
- [x] **Automatic by default** (2026-09-30): threshold always applies (no "never"), no quotas, AI page = history + proposals, Settings split into basic + Advanced (prompt override, temperature, output tokens, batch size, examples; migration 0008 `ai_options`), one built-in prompt with a fixed output format.
- [x] **E. Rules** (2026-09-30): `services/ai/rule_proposals.py`. Evidence = AI-categorized transactions still in the AI's category, and user choices after an AI answer; ≥ 3 per merchant + category. Condition = `merchant contains <words every store shares>` (description only without a merchant); rejected if it matches a transaction in another category, a rule already covers it, or it's only generic words. Prefers adding a condition to the user's rule for that category (`add_condition`), else `create_rule` placed after all rules. Applied only on Approve; AI-added conditions are listed in `rule.config["ai_conditions"]` and only those can be removed (AI page); dismissals stored in `ai_options`.
- [x] **Raw description only** (2026-10-01): the payload sends the bank's original description (digits masked) and no longer `merchant` or `bank_text`; the bank feed's payee was often a mangled fragment ("US MOBILE" → "Mobile") that hid what the text said. Grouping and examples still use the merchant normalizer.
- [x] **Ask again** (2026-10-02): "No answer" rows on the AI page have an "Ask again" button (and "Ask again for all"); it forgets the "unknown" result and re-asks just those transactions with the current prompt (`categorize.ask_again`, `run(only=...)`). Only transactions still uncategorized are offered. If the provider fails, the transaction is simply unsent again and shows in "Categorize now". The default prompt also says to categorize bank-generated charges with no merchant (interest, overdraft, annual or late fees) by what they are.
- [x] **Show guesses** (2026-10-02): below-threshold guesses (`pending`) are listed in "Recent AI categorization" with a "Guess" tag, the suggested category and its confidence, and a **Use guess** button (`categorize.accept_guesses`): the transaction gets the category and the guess counts as accepted (so rule proposals can learn from it). Nothing is applied automatically.
  The default prompt now asks for a best guess (confidence 0.4 to 0.8) instead of "unknown" when the kind of business is clear; "unknown" is for text with nothing to go on, and person-to-person payments, own-account transfers and card/loan payments stay "unknown". Only 0.9+ (the threshold) is applied automatically.
- [x] **Review where you already look** (2026-10-02): the needs-a-category list (`/transactions?category_id=none`, reached from the dashboard banner) shows each AI guess as an "AI: Category · NN% Accept" chip and an "Accept all" bar (`categorize.guesses_for`, `POST /ai/accept` with a `next` redirect). The dashboard banner adds "· N with an AI suggestion". A new notice/error replaces an old one in a redirect (`deps.redirect_to`).
- [x] **Rules added automatically** (2026-10-02): `rule_proposals.py` evidence is now any categorized transaction no rule covers (by hand, accepted guess, or AI), `MIN_EVIDENCE` 2 (the one just categorized plus an earlier one). Right after a manual category or "Accept" (`auto_apply`), proposals that transaction is evidence for are applied when a person chose or accepted at least one category involved; evidence made only of the AI's own auto-applied answers stays a proposal to approve on the AI page. Same safety checks as before (nothing matching another category; generic words and Zelle/Venmo-type words never make a rule alone). A notice says what was added; the AI page lists it with a remove button.
