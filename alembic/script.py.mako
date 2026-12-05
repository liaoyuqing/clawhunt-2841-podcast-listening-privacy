"""${message}"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

${upgrades if upgrades else "pass"}
