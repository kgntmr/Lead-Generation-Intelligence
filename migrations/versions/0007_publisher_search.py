"""Persist company-scoped publisher search receipts and review proposals."""
from alembic import op
from lead_engine.publisher_discovery import NEW_TABLES
revision='0007_publisher_search'
down_revision='0006_discovery'
branch_labels=None
depends_on=None
def upgrade():
    for table in NEW_TABLES:table.create(op.get_bind(),checkfirst=True)
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
