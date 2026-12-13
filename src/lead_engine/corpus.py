"""R04/A1: truthful corpus state.

A request against a corpus that was never bootstrapped must say so, rather than
look like an empty search or a queued request waiting on an external wake. The
bootstrap itself is the owner-run CRO import (``kw-cro-bootstrap``), which
records a ``runs`` row per imported snapshot.
"""
from sqlalchemy import select, func
from .store import entities, runs, suppressions
from .intelligence import ACCOUNT_KINDS

def corpus_state(c):
    imports=c.execute(select(func.count()).select_from(runs)).scalar_one()
    last=c.execute(select(func.max(runs.c.finished_at))).scalar_one()
    accounts=c.execute(select(func.count()).select_from(entities).where(entities.c.kind.in_(ACCOUNT_KINDS),
        ~entities.c.id.in_(select(suppressions.c.entity_id)))).scalar_one()
    if not imports and not accounts:state='empty'
    elif not accounts:state='imported_no_candidates'
    else:state='seeded'
    from datetime import timedelta,datetime
    from .production_store import aware,utcnow
    stale=last is not None and aware(datetime.fromisoformat(last) if isinstance(last,str) else last)+timedelta(hours=36)<=utcnow()
    return {'state':state,'import_runs':imports,'accounts':accounts,'last_import_at':last,
        'bootstrap_command':None if state=='seeded' else 'kw-cro-bootstrap --from-env --live --private-root <dir>',
        # W1/A1: daily scheduled refresh (Railway cron); flagged when overdue.
        'refresh_due':stale,'refresh_command':'kw-cro-bootstrap --from-env --dataset companies --live --refresh --private-root <dir>'}
