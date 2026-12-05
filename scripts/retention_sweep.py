"""Operator entry point for the daily retention sweep.

Thin wrapper so the job can be scheduled without remembering the module path:

    python scripts/retention_sweep.py --dry-run
    python scripts/retention_sweep.py

Delegates to app.jobs.retention.main; the exit code is the job exit code.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.jobs.retention import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
