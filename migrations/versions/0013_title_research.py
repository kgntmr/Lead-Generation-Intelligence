"""Private, expiring title research separate from reviewed claims."""
from alembic import op
from lead_engine.title_research import runs

revision = '0013_title_research'
down_revision = '0012_role_index'
branch_labels = depends_on = None


def upgrade():
    runs.create(op.get_bind(), checkfirst=True)


def downgrade():
    runs.drop(op.get_bind())
