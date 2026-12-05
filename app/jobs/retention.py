"""Daily retention sweep.

Rule: raw listening_events are kept for PODCAST_EVENT_RETENTION_DAYS (180 by
default). Everything strictly older than the cutoff day is dropped at the
partition level - DROP TABLE on the child, never DELETE on the parent - so the
sweep costs one catalog operation per expired day regardless of row volume.

Cutoff semantics. A partition for day D holds [D 00:00Z, D+1 00:00Z). It is
expired when its WHOLE day lies before the cutoff instant
(cutoff = today 00:00Z - retention_days), i.e. when D + 1 <= cutoff, which is
the same as D < today - retention_days.

Worked example with retention 180 and today = 2026-12-05:
  cutoff_day = 2026-06-08
  2026-06-07 partition (181 days back) -> DROPPED
  2026-06-08 partition (180 days back) -> KEPT

The consequence is at most one partial day of over-retention at the boundary
(the sliver between the cutoff instant and the end of the cutoff day). That is
the inherent price of partition granularity and it is deliberate: dropping the
partial day instead would delete data that is still inside the retention
window.

The sweep is idempotent: dropping a missing table is a no-op, and the report
lists what was dropped so the run can be audited.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import date, datetime, timezone

from app.config import ConfigError, load_settings
from app.db import get_engine, get_session_factory
from app.models import PrivacyAuditLog
from app.services import partitions
from app.services.erasure import subject_ref


def cutoff_day(today: date, retention_days: int) -> date:
    """Last calendar day that is already out of retention."""
    return date.fromordinal(today.toordinal() - retention_days)


def expired_partitions(names: list[str], cutoff: date) -> list[str]:
    """Partition names whose whole day is at or before the cutoff day."""
    expired: list[str] = []
    for name in names:
        day = partitions.parse_partition_day(name)
        if day is not None and day < cutoff:
            expired.append(name)
    return expired


def sweep(
    engine,
    retention_days: int,
    today: date | None = None,
    dry_run: bool = False,
) -> dict:
    """Drop expired partitions and return a machine-readable report."""
    today = today or datetime.now(timezone.utc).date()
    cutoff = cutoff_day(today, retention_days)
    names = partitions.list_partitions(engine)
    # The catch-all default partition carries no day in its name and is never
    # dropped: it holds rows the day partitions did not claim.
    day_names = [n for n in names if partitions.parse_partition_day(n) is not None]
    expired = expired_partitions(day_names, cutoff)
    dropped: list[str] = []
    if not dry_run:
        for name in expired:
            partitions.drop_partition(engine, name)
            dropped.append(name)
    return {
        "cutoff_date": cutoff.isoformat(),
        "retention_days": retention_days,
        "dropped": dropped,
        "would_drop": expired,
        "kept": len(day_names) - len(expired),
        "default_partition": len(names) - len(day_names),
        "dry_run": dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    """Entry point: python -m app.jobs.retention [--dry-run] [--today DATE]."""
    parser = argparse.ArgumentParser(
        description="Drop listening_events partitions older than the "
        "configured retention window."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report without dropping"
    )
    parser.add_argument(
        "--today",
        default=None,
        help="override the reference day (YYYY-MM-DD) for tests and backfills",
    )
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print("CONFIG_ERROR " + str(exc), file=sys.stderr)
        return 2

    engine = get_engine(settings.database_url)
    today = date.fromisoformat(args.today) if args.today else None
    report = sweep(
        engine, settings.event_retention_days, today=today, dry_run=args.dry_run
    )
    print(
        "RETENTION cutoff="
        + report["cutoff_date"]
        + " retention_days="
        + str(report["retention_days"])
        + " dropped="
        + str(len(report["dropped"]))
        + " kept="
        + str(report["kept"])
        + " dry_run="
        + str(report["dry_run"])
    )
    for name in report["dropped"]:
        print("DROPPED " + name)

    if not args.dry_run:
        session = get_session_factory(settings.database_url)()
        try:
            session.add(
                PrivacyAuditLog(
                    action="retention_sweep",
                    subject_ref=subject_ref(uuid.uuid4(), settings.audit_salt),
                    detail=(
                        "cutoff="
                        + report["cutoff_date"]
                        + ";dropped="
                        + str(len(report["dropped"]))
                    ),
                )
            )
            session.commit()
        finally:
            session.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
