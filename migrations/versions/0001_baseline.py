"""Adopt v0.1 schema without rewriting existing records."""
from alembic import op
from lead_engine.store import entities,sources,snapshots,claims,suppressions,runs
revision='0001_baseline'
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    conn=op.get_bind()
    for table in (entities,sources,snapshots,claims,suppressions,runs):table.create(conn,checkfirst=True)

def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
