"""P4.4: per-batch title research execution ledger for safe recovery."""
from alembic import op
from lead_engine.title_research import attempts

revision = '0014_title_attempts'
down_revision = '0013_title_research'
branch_labels = depends_on = None


def upgrade():
    attempts.create(op.get_bind(), checkfirst=True)


def downgrade():
    attempts.drop(op.get_bind())
