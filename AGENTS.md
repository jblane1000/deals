# AGENTS.md

## Acceptance Commands

```bash
cd /home/jblane1000/projects/deals
/usr/bin/python3.12 -m venv .venv && . .venv/bin/activate && pip -q install -r requirements.txt
pytest -q
DEALS_NET=1 pytest -q -k live
ruff check . && ruff format --check .
```

Smoke check against a running server:

```bash
uvicorn app.main:app --port 8091 & sleep 3
curl -s localhost:8091/healthz
python scripts/smoke.py
```

## Operational & Reliability Rules

- **Degraded `flipp` results must always be reported, never hidden.** When `flipp` exits non-zero, times out, or emits invalid JSON, surface `degraded: true` in API responses (`X-Deals-Degraded: true` and item/match flags) and display the degraded banner in the UI.
- **No network calls in default tests.** Only `tests/test_live.py` hits real `flipp`, and it must remain gated behind `DEALS_NET=1`.
- **Never hardcode real postal codes, passwords, cookies, or `DEALS_SECRET`.** Never log secrets or credentials.
- **Bind Docker only to `127.0.0.1:8090`.** Never publish `0.0.0.0` in `docker-compose.yml`.
