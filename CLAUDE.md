# Kash: notes for Claude

## Verify your work before calling it done
- Run `uv run ruff check src tests`, `uv run ruff format --check src tests` and `uv run pytest tests -q`.
- For anything visible in the browser (pages, templates, styling), also run the app and look at it:
  - Start the `kash-preview` dev server from `.claude/launch.json`. Point its `DATABASE_URL` at a fresh
    throwaway SQLite file in the scratchpad, never at `data/kash.db` (it holds real data; use a copy to read it).
  - Create a test account on the setup page, then seed rows with `sqlite3` so the page has realistic data
    (include the empty/edge cases, e.g. a missing date).
  - Check **desktop and mobile** (`resize_window` presets), read the console for errors, and fix anything cramped,
    wrapped or cut off before reporting.
  - Stop the server and reset the viewport to desktop when finished.
- Say plainly what was verified and what was not (e.g. real SimpleFIN data needs an actual sync).

## Workflow
Feature branches go into `dev` by PR (no image), then `dev` into `main` (publishes the Docker image).
Wait for both CI jobs (`test`, `test-postgres`) before merging. See `docs/` for the architecture and AI plan.
