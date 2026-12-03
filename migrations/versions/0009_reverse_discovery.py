"""Bind private reverse URL proposals to the reviewed observed-email evidence."""
from alembic import op
from lead_engine.reverse_publisher_discovery import reverse_bindings
revision='0009_reverse_discovery'
down_revision='0008_email_intelligence'
branch_labels=None
depends_on=None
def upgrade():
    reverse_bindings.create(op.get_bind(),checkfirst=True)
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
