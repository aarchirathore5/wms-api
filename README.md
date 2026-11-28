# WMS API (Django REST Framework)

Backend for the Warehouse Management System take-home. The primary documentation
(overview, design, AI usage, test results) lives in the UI repository:
**[wms-ui README](https://github.com/<your-github-user>/wms-ui#readme)** ·
[DESIGN.md](https://github.com/<your-github-user>/wms-ui/blob/main/DESIGN.md).

## Runtime

| | |
|---|---|
| Python | **3.12** (tested on 3.12.10) |
| Framework | Django 5.2 LTS, Django REST Framework 3.16, SimpleJWT 5.5 |
| Database | SQLite locally (`SQLITE_PATH`), PostgreSQL when hosted (`DATABASE_URL`) |
| API docs | Swagger UI at `/api/docs/`, OpenAPI schema at `/api/schema/` |

## Quick start

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt      # or requirements.txt for runtime only

cp .env.example .env                     # then fill in the three EVAL_*_PASSWORD values
python manage.py migrate --noinput
python manage.py seed_demo               # demo accounts + shuttle + 7-day sample history
python manage.py runserver 127.0.0.1:8000 --noreload
```

Check it: `GET http://127.0.0.1:8000/health/` → `{"status": "ok", "database": "up"}`.

## Commands

| Command | Effect | Safe to repeat? |
|---|---|---|
| `python manage.py migrate --noinput` | Creates schema, the 25 grid locations and shuttle `SH-01` (data migration). | Yes |
| `python manage.py seed_demo` | Creates/updates `demo_admin`, `demo_auditor`, `demo_technician` from `EVAL_*` variables; generates sample history **once**. | Yes: never duplicates or deletes |
| `python manage.py seed_demo --skip-history` | Accounts and shuttle only. | Yes |
| `python manage.py reset_sample_data --confirm-database <NAME>` | **Destructive:** deletes and regenerates only the generated sample history (`is_sample=True`). Refuses to run unless `<NAME>` matches the configured database (SQLite path or Postgres DB name). | n/a |
| `python manage.py simulate_activity [--operations 3]` | **Hosted demo only.** A few sample loads/unloads *now*, through the normal stock services; only sample pallets are ever unloaded. Run three times a day by `.github/workflows/demo-activity.yml` so the 7-day chart stays current. | Yes |
| `pytest` | Backend test suite (125 tests). | Yes |
| `ruff check . && ruff format --check .` | Lint / format. | Yes |

A missing `EVAL_*_PASSWORD` skips that account with a warning. There is no default password.

## Environment variables

See [`.env.example`](.env.example) for the full list. The important ones:

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_DEBUG` | `false` | `true` for local runs (enables a dev-only secret key and the browsable API). |
| `DJANGO_SECRET_KEY` | none | **Required** when `DJANGO_DEBUG=false`. |
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file. Takes precedence over `DATABASE_URL`. |
| `DATABASE_URL` | none | PostgreSQL URL for hosted deployments. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated. |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | The UI's origin(s). |
| `WAREHOUSE_TIME_ZONE` | `Asia/Kolkata` | Defines "end of day" for the occupancy history. |
| `LOGIN_THROTTLE_RATE` | `30/min` | Login attempts per client IP. |
| `JWT_ACCESS_MINUTES` / `JWT_REFRESH_HOURS` | `15` / `12` | Token lifetimes. |
| `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_{USERNAME,PASSWORD}` | usernames `demo_*` | Read by `seed_demo`. |

## Evaluation conventions

`evaluation.json` sets local-only values (`DJANGO_DEBUG=true`, CORS for `{ui_url}`,
a relaxed login throttle for the test suite), runs `python manage.py seed_demo` and
uses `/health/` as the readiness path. It contains no secrets.

## Local vs hosted differences

| | Local evaluation | Hosted (Render + Neon) |
|---|---|---|
| Database | SQLite file, WAL mode, `BEGIN IMMEDIATE` transactions | PostgreSQL; stock operations serialise on a `SELECT … FOR UPDATE` row lock on the shuttle |
| Debug | `DJANGO_DEBUG=true` | `false`, real secret key, HTTPS-only proxy headers, WhiteNoise static files |
| Start | `runserver` | `gunicorn config.wsgi` (see `render.yaml`) |
| Cold start | none | the free Render instance sleeps after ~15 min idle; first request takes ~30–60 s |

## Layout

```
config/       settings (env-driven), urls, env helpers
core/         error envelope + DomainError, capability permission, health check, middleware
accounts/     custom User + roles/capabilities, auth & user-admin API, demo-account provisioning
warehouse/    models (constraints), services (writes), selectors (reads), API, sample data, commands
tests/        pytest suite: permission matrix, stock rules, DB invariants, history maths, seeding
```
