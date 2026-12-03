"""Durable on-demand requests and graph result references."""
from alembic import op
from lead_engine.demand import requests,results
revision='0004_demand'
down_revision='0003_readiness'
branch_labels=None
depends_on=None
def upgrade():
    for table in (requests,results):table.create(op.get_bind(),checkfirst=True)
def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
