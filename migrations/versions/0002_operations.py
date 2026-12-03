"""Operational jobs, policies, quota and verifier/audit records."""
from alembic import op
from lead_engine.production_store import NEW_TABLES
revision='0002_operations'
down_revision='0001_baseline'
branch_labels=None
depends_on=None

def upgrade():
    for table in NEW_TABLES:table.create(op.get_bind(),checkfirst=True)

def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
