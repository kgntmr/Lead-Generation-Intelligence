"""Bind private title research wakes to the API's approval fingerprint."""
from alembic import op
from sqlalchemy import Column, String, inspect

revision = '0015_title_wake_approval'
down_revision = '0014_title_attempts'
branch_labels = depends_on = None


def upgrade():
    # Earlier fresh installs create the wake table from current metadata.
    columns = inspect(op.get_bind()).get_columns('professional_wakes')
    if not any(column['name'] == 'title_approval_digest' for column in columns):
        op.add_column('professional_wakes', Column('title_approval_digest', String(64)))


def downgrade():
    op.drop_column('professional_wakes', 'title_approval_digest')
