"""Write sanitized pytest transcripts into evidence/.

Local absolute paths are stripped so the artifacts can be published. The
pass/fail verdict lines are preserved verbatim.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVIDENCE = os.path.join(ROOT, "evidence")


def _sanitize(text: str) -> str:
    """Drop directory-qualified paths and the rootdir banner."""
    kept = []
    for line in text.splitlines():
        if line.startswith("rootdir:") or line.startswith("configfile:"):
            continue
        if line.startswith("platform ") or line.startswith("plugins:"):
            continue
        if line.startswith("asyncio:"):
            continue
        # Replace any absolute path prefix with a stable project marker.
        line = re.sub(r"[A-Za-z]:\\[^\s\']+", "<project>", line)
        line = line.replace(ROOT, "<project>")
        kept.append(line.rstrip())
    return "\n".join(kept) + "\n"


def run(backend: str, extra_env: dict) -> int:
    env = dict(os.environ)
    env.update(extra_env)
    env["PYTHONIOENCODING"] = "utf-8"
    # addopts is cleared so the caller's -q is not stacked onto pytest.ini's
    # -q: a doubled -q suppresses the "N passed" summary line, which is the
    # one line the evidence has to keep.
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    body = _sanitize(proc.stdout + proc.stderr)
    header = "backend=" + backend + "\nexit_code=" + str(proc.returncode) + "\n\n"
    path = os.path.join(EVIDENCE, "pytest-" + backend + ".txt")
    os.makedirs(EVIDENCE, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(header + body)
    print("wrote pytest-" + backend + ".txt exit=" + str(proc.returncode))
    return proc.returncode


def main() -> int:
    sqlite_code = run("sqlite", {"TEST_DATABASE_URL": ""})
    pg_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not pg_url:
        print("TEST_DATABASE_URL not set; skipping the PostgreSQL transcript")
        return sqlite_code
    pg_code = run("pg16", {"TEST_DATABASE_URL": pg_url})
    return sqlite_code or pg_code


if __name__ == "__main__":
    raise SystemExit(main())
