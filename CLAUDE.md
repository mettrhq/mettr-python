# CLAUDE.md

The PyPI package `mettr` (mettr is always lower case): mettr for Python,
with Django, FastAPI/Starlette and Flask middleware. Part of the mettr
project folder (`~/Projects/mettr`): the app is `../www` (read its
CLAUDE.md and `docs/spec.md`, section 6, for what an SDK does), the
Laravel SDK `../laravel` is the reference for what a server SDK sends,
`../js` has `@mettr/node`, built the same way.

- Public, MIT. Repo `mettrhq/mettr-python`.
- Runs in customers' apps: Python 3.10+, no dependencies (the transport is
  `urllib`, never following a redirect, TLS verified). Never raises into the
  app: a failed batch answers False and is told to `on_error` without its
  events. Events go from a daemon `threading.Timer` after `flush_interval`;
  `atexit` sends what is left.
- `mettr/_client.py` holds what every framework shares (`finished`,
  `proxy_script`, `proxy_events`, `script_tag`, `exception`, which skips a
  status under 500); `django/`, `starlette.py` and `flask.py` only read the
  request and call it. Django is L3: sign-ins, sign-ups, `is_staff`.
- `sdk-contract.json` is a copy of the app's `resources/sdk-contract.json`;
  `tests/test_contract.py` holds `_contract.py` to it. Copy it again when
  the app's changes.
- Gates: `uv run ruff check src tests`, `uv run ruff format --check src
  tests`, `uv run mypy` (strict), `uv run pytest` (100% line and branch
  coverage). CI on Python 3.10 and 3.13.
- Published by `.github/workflows/publish.yml` on a `v*` tag through PyPI
  Trusted Publishing, behind a `pypi` environment the user approves. The
  version lives in `pyproject.toml` and `VERSION` (a test holds them
  together). Never publish.

## Working with the user

Same rules as the app: reply in Russian; code, docs and commits in English;
never `git push` or publish; commit on `main` after each logical block,
Conventional Commits, no Claude attribution; Edit tool for edits.
