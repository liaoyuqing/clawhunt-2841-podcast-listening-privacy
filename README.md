# Podcast listening privacy service

Privacy controls for the founder-podcast listening pipeline: a personalization
switch that removes a listener from every personal-dimension output, a
90-day personal-profile export restricted to internal services, a 180-day
raw-event retention enforced by dropping partitions, and account erasure.

Stack: Python 3.11 / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16.

---

## 1. Listening data flow

```
  MINI-PROGRAM PLAYER
          |  POST /internal/podcast/events
          v
  +-------------------+
  |  ingest service   |
  +---------+---------+
            |
   +--------+--------------------------------------------------+
   |                                                           |
   v                                                           v
  reading the switch (stub: membership_opt_out)          (always written)
   get_personalization_opt_out(user_id)                        |
   |                                                           v
   |  opt_in ---------------------------------+     episode_daily_stats
   |  opt_out --+                             |     (aggregate only, no id,
   |            |                             |      kept indefinitely)
   |            v                             v
   |   listening_events row with        listening_progress
   |   user_id = NULL                    (personal resume point)
   |   (volume retained,                     |
   |    no personal dimension)               |
   |            |                             |
   |            +-------------+---------------+
   |                          |
   v                          v
  listening_events (range partitioned by occurred_at, one child per day)
   |
   +--> 90-day window  --> GET /api/internal/podcast/listening-profile/{user_id}
   |                        aggregates: column counts + guest-industry counts
   |                        opted_out => empty payload, no query issued
   |
   +--> 180 days       --> daily job: DROP PARTITION (never DELETE)
   |
   +--> account erasure --> UPDATE user_id = NULL per partition

  DESTROYED ON ERASURE: listening_progress, podcast_subscriptions (hard delete)
  UNAFFECTED BY ERASURE: episode_daily_stats (never held an identifier)
```

A longer version with the decision rationale per arrow lives in
`docs/data-flow.md`.

---

## 2. Install and run

```
python -m venv .venv
. .venv/Scripts/activate        # Windows
pip install -r requirements.txt
cp .env.example .env            # then fill in real values
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8000
```

Startup is fail-fast. The process exits with code 2 when
`PODCAST_EVENT_RETENTION_DAYS`, `PODCAST_PROFILE_WINDOW_DAYS` or
`PODCAST_INTERNAL_TOKEN` is missing or malformed; there is no silent default.

## 3. Environment variables

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `DATABASE_URL` | yes | - | SQLAlchemy URL, PostgreSQL 16 in production |
| `PODCAST_EVENT_RETENTION_DAYS` | yes | 180 (shipped value) | raw event retention |
| `PODCAST_PROFILE_WINDOW_DAYS` | yes | 90 (shipped value) | profile export window |
| `PODCAST_INTERNAL_TOKEN` | yes | - | value expected in `X-Internal-Token` |
| `PODCAST_AUDIT_SALT` | no | fixed placeholder | salt for the audit digest |

"Shipped value" means the number in `.env.example`; the variable itself must
still be present, otherwise startup fails.

## 4. Endpoints

All routes are internal-service only and require `X-Internal-Token`. A missing,
wrong or unconfigured token produces the same 401 body.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/internal/podcast/events` | record one listening beat |
| GET | `/api/internal/podcast/listening-profile/{user_id}` | personal-dimension export, last 90 days |
| POST | `/internal/podcast/users/{user_id}/erase` | account erasure |
| GET | `/internal/podcast/retention/preview` | which partitions the next sweep would drop |
| GET | `/healthz` | liveness, no credential |

`POST /internal/podcast/events` body:

```json
{
  "org_id": "11111111-1111-1111-1111-111111111111",
  "site_id": "22222222-2222-2222-2222-222222222222",
  "user_id": "33333333-3333-3333-3333-333333333333",
  "episode_id": "44444444-4444-4444-4444-444444444444",
  "column_id": "col-founder",
  "guest_industry": "manufacturing",
  "occurred_at": "2026-10-01T09:30:00Z",
  "duration_seconds": 300,
  "completed": true
}
```

Response:

```json
{
  "accepted": true,
  "counted_in_daily_stats": true,
  "identity_retained": false,
  "opted_out": true,
  "stat_date": "2026-10-01"
}
```

`identity_retained` is the field to assert on: it is false exactly when the
raw row was stored without a user_id.

---

## 5. Tests

```
# SQLite smoke run (no partitioning; pg_only tests skip)
python -m pytest

# PostgreSQL 16 run, the delivery target
TEST_DATABASE_URL="postgresql+psycopg://<user>:<password>@<db-host>:5432/<db>" python -m pytest
```

Last recorded runs (see `evidence/`):

| Backend | Result |
| --- | --- |
| PostgreSQL 16.16 | `49 passed` (exit 0) |
| SQLite (no partitioning) | `46 passed, 3 skipped` (exit 0) |

`pg_only` marks the three tests that need real declarative partitioning; they
skip on SQLite rather than pretending to pass.

## 6. Retention job

```
python scripts/retention_sweep.py --dry-run
python scripts/retention_sweep.py
# equivalent:
python -m app.jobs.retention --dry-run
```

Schedule it once a day. Output is one machine-readable line plus one line per
dropped partition:

```
RETENTION cutoff=2026-06-08 retention_days=180 dropped=2 kept=4 dry_run=False
DROPPED listening_events_20260519
DROPPED listening_events_20260607
```

## 7. Integration points

| Seam | Current stub | Replace with |
| --- | --- | --- |
| `app/services/opt_out.py::get_personalization_opt_out` | `membership_opt_out` table | member-centre (S2-IAM) personalization switch |
| org / site identifiers | supplied by the caller per request | S2-IAM data scope |
| listener identifier | UUID from the player | S2-CRM member id |
| internal credential | shared secret in env | service-to-service token from the gateway |

The opt-out read is the only place that touches the switch; replacing that
one function is the whole integration for the switch.

## 8. Known limitations

* SQLite is accepted for a smoke run only. There is no partitioning there, so
  the retention job reports `dropped=0`; AC3 is a PostgreSQL-only result.
* Retention granularity is one day, so at most one partial day of
  over-retention exists at the boundary (rows between the cutoff instant and
  the end of the cutoff day). Dropping that day too would delete data still
  inside the window.
* The profile export counts plays per column and per guest industry. It does
  not compute distinct-episode counts, which would need a different index.
* The audit log stores a salted digest; with the salt rotated, old entries
  can no longer be matched to a subject (by design, but worth noting).

## 9. Repository

The repository is public, anonymously readable, and needs no credential:
`https://github.com/liaoyuqing/clawhunt-2841-podcast-listening-privacy`

Anonymous download of the delivered tree (no token, no git account):

    curl -sSL -o src.tgz https://codeload.github.com/liaoyuqing/clawhunt-2841-podcast-listening-privacy/tar.gz/refs/heads/main
    tar -xzf src.tgz
    cd clawhunt-2841-podcast-listening-privacy-main

Anonymous raw read of a single file:

    curl -sSL https://raw.githubusercontent.com/liaoyuqing/clawhunt-2841-podcast-listening-privacy/main/README.md
