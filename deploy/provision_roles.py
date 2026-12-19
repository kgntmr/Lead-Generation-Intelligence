"""One-time administrator task. Secrets come only from the private environment.
Run after Alembic upgrade. Never run this script in the API container's startup.
"""
import os
from pathlib import Path
import psycopg
from psycopg import sql

def provision():
    dsn=os.environ['KW_MIGRATION_DATABASE_URL'].replace('postgresql+psycopg://','postgresql://',1)
    if dsn.startswith('postgres://'):dsn='postgresql://'+dsn.removeprefix('postgres://')
    users=[('kw_api_login','kw_api',os.environ['KW_API_DB_PASSWORD']),('kw_worker_login','kw_worker',os.environ['KW_WORKER_DB_PASSWORD'])]
    for group in ('kw_contact_reader','kw_contact_worker','kw_contact_reviewer','kw_contact_verifier','kw_sales_api'):
        password=os.environ.get(group.upper()+'_DB_PASSWORD')
        if password:users.append((group+'_login',group,password))
    if any(len(password)<24 for _,_,password in users) or len({p for _,_,p in users})!=len(users):raise ValueError('Distinct strong database credentials required')
    with psycopg.connect(dsn) as c:
        with c.cursor() as cur:
            cur.execute(Path(__file__).with_name('roles.sql').read_text())
            for user,group,password in users:
                cur.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(user,))
                if cur.fetchone() is None:
                    cur.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}').format(sql.Identifier(user),sql.Literal(password)))
                else:
                    # Do not silently rotate a pre-existing runtime identity.
                    raise RuntimeError('Runtime login already exists; use reviewed credential rotation')
                cur.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(group),sql.Identifier(user)))
            cur.execute('SELECT current_database()')
            database=cur.fetchone()[0]
            for user,_,_ in users:
                cur.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(database),sql.Identifier(user)))
    print('Restricted runtime roles provisioned')
if __name__=='__main__':provision()
