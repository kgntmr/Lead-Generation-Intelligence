"""Versioned professional publisher scopes."""
from alembic import op
from lead_engine.discovery_scope import scopes
revision='0006_discovery'
down_revision='0005_contact_queue'
branch_labels=None
depends_on=None
def upgrade():
    scopes.create(op.get_bind(),checkfirst=True)
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
