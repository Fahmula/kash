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
One long-lived branch, `main`. Feature branches off `main` go into `main` by squash-merged PR
(no image). Wait for the three CI jobs (`test`, `test-postgres`, `docker`) before merging.

Commit subjects and PR titles are Conventional Commits with a user-facing sentence after the
prefix, because release-please reads them from `main`: `fix:` (also `perf:`, `revert:`) is a
patch, `feat:` a minor, `feat!:` a major (needs manual steps on update). `chore:`, `docs:`,
`test:`, `ci:`, `refactor:` and `build:` release nothing, and neither does a subject without a
prefix.

To publish, merge the `chore(main): release X.Y.Z` PR that release-please keeps open. It bumps
`pyproject.toml` (the only place the version is set) and `uv.lock` and writes `CHANGELOG.md`;
the merge tags `vX.Y.Z`, makes the GitHub Release and publishes the Docker image (`:X.Y.Z`,
`:X.Y`, `:X`, `:latest`). The release PR shows no checks (GITHUB_TOKEN PRs don't start CI); the
tests run on the merge, before anything is published. A `Release-As: X.Y.Z` line in a commit
body sets an exact version. "Run workflow" on a tag rebuilds that release's image.
See `docs/` for the architecture and AI plan.
