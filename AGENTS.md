# Reading Agent

- Run the API from the repository root with `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`.
- Run the web client with `npm --prefix apps/web run dev` or build it with `npm --prefix apps/web run build`.
- Run deterministic acceptance with `python -m pytest -q`. Run the search benchmark with `python -m evals.run_benchmark`.
- `backend/app/store.py` owns source data and writes. `run_store.py` owns review state. `agent.py` may read through scoped methods and write only from explicit user requests with a stable operation ID.
- Case answers and test fixtures must stay outside model prompts and production data. Never put a user's books, notes, credentials, or unredacted live results in tracked fixtures or reports.
- Preserve ownership, source versions, Unicode code point offsets, suppression of excluded/deleted records, and atomic idempotent receipts. Re-run failure and restart tests for changes to these behaviors.
