import os
from alembic import context
from sqlalchemy import create_engine
from lead_engine.store import m
import lead_engine.contact_queue
import lead_engine.demand
import lead_engine.production_store  # register operational tables
import lead_engine.sales_store
config=context.config
url=os.environ.get('KW_DATABASE_URL') or config.get_main_option('sqlalchemy.url')
if url.startswith('postgres://'):url='postgresql+psycopg://'+url.removeprefix('postgres://')
elif url.startswith('postgresql://'):url='postgresql+psycopg://'+url.removeprefix('postgresql://')
if context.is_offline_mode():
    context.configure(url=url,target_metadata=m,literal_binds=True)
    with context.begin_transaction():context.run_migrations()
else:
    engine=create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection,target_metadata=m)
        with context.begin_transaction():context.run_migrations()
