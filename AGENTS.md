# AGENTS.md

## Acceptance Commands

```bash
cd /home/jblane1000/projects/deals
env -u PYTHONPATH .venv/bin/python -m pytest -q
env -u PYTHONPATH DEALS_NET=1 .venv/bin/python -m pytest -q -k live
env -u PYTHONPATH .venv/bin/python -m ruff check .
env -u PYTHONPATH .venv/bin/python -m ruff format --check .
```

Smoke check against a running server:

```bash
env -u PYTHONPATH DEALS_USERS="jason:p1,zhanna:p2" DEALS_POSTAL=A1A1A1 DEALS_SECRET=smoke-test-only \
  DEALS_DB=/tmp/deals_smoke.db .venv/bin/python -m uvicorn app.main:app --port 8091
env -u PYTHONPATH DEALS_USERS="jason:p1,zhanna:p2" DEALS_POSTAL=A1A1A1 \
  .venv/bin/python scripts/smoke.py --base-url http://127.0.0.1:8091
```

## Operational & Reliability Rules

- **Degraded `flipp` results must always be reported, never hidden.** When `flipp` exits non-zero, times out, or emits invalid JSON, surface `degraded: true` in API responses (`X-Deals-Degraded: true` and item/match flags) and display the degraded banner in the UI.
- **No network calls in default tests.** Only `tests/test_live.py` hits real `flipp`, and it must remain gated behind `DEALS_NET=1`.
- **Never hardcode real postal codes, passwords, cookies, or `DEALS_SECRET`.** Never log secrets or credentials.
- **Bind Docker only to `127.0.0.1:8090`.** Never publish `0.0.0.0` in `docker-compose.yml`.
