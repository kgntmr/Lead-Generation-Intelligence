"""Keep bounded role tokens on expiring, request-owned document receipts."""
from alembic import op
import sqlalchemy as sa

revision = '0012_role_index'
down_revision = '0011_remediation'
branch_labels = depends_on = None
table = 'professional_document_evidence'


def upgrade():
    # 0010 creates the current metadata table on a fresh install.
    if 'role_terms' not in {col['name'] for col in sa.inspect(op.get_bind()).get_columns(table)}:
        op.add_column(table, sa.Column('role_terms',sa.Text()))
    op.create_index('ix_document_role_history',table,
                    ['company_id','mode','document_url','retrieved_at'])
    if op.get_bind().dialect.name=='postgresql':
        op.execute("CREATE INDEX ix_document_role_terms ON professional_document_evidence "
                   "USING gin(to_tsvector('simple'::regconfig, role_terms))")


def downgrade():
    if op.get_bind().dialect.name=='postgresql':
        op.drop_index('ix_document_role_terms',table_name=table)
    op.drop_index('ix_document_role_history', table_name=table)
    op.drop_column(table,'role_terms')
