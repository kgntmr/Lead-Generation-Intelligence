"""P4.4: interrupted title research resumes only known-safe work. Synthetic only."""
from datetime import timedelta
import sqlite3

import pytest
from sqlalchemy import select, update

from lead_engine import contact_queue, title_research
from lead_engine.production_store import utcnow

from test_komova_title_research import company, configure, profiles, seed_request


class Crash(BaseException):
    """A killed worker process: no exception handler or cleanup runs."""


@pytest.fixture
def world(prod_store, seeded, tmp_path, monkeypatch):
    configure(monkeypatch, tmp_path)
    cid = company(prod_store, seeded)
    rid = seed_request(prod_store, cid)
    killed = []
    engine = prod_store.engine
    for name in ('begin', 'connect'):
        real = getattr(engine, name)

        def guarded(*a, _real=real, **k):
            if killed:
                raise Crash('process killed')
            return _real(*a, **k)
        monkeypatch.setattr(engine, name, guarded)

    def kill():
        killed.append(True)
        raise Crash('process killed')

    def revive():
        with engine.begin() as c:
            c.execute(update(title_research.runs).values(started_at=utcnow()-timedelta(minutes=11)))
        # The ten-minute lease outlasts the provider pacing and duplicate windows.
        with sqlite3.connect(tmp_path / 'usage.sqlite') as db:
            db.execute('DELETE FROM search_recent')
            db.execute('DELETE FROM search_pause')
    return dict(store=prod_store, cid=cid, rid=rid, kill=kill, revive=revive, monkeypatch=monkeypatch,
                dead=killed,
                usage=tmp_path / 'usage.sqlite')


def resume(world):
    calls = []
    def fetch(*args):
        calls.append(args)
        return profiles()
    state = contact_queue.run_request(world['store'], world['rid'], fetcher=lambda *_: None,
                                      identity_fetch=fetch)
    return state, calls


def ledger(world):
    with world['store'].engine.connect() as c:
        return sorted(c.execute(select(title_research.attempts.c.state)).scalars())


def run_state(world):
    with world['store'].engine.connect() as c:
        return c.execute(select(title_research.runs.c.state, title_research.runs.c.dispatched)).one()


def crash_on_ledger(world, state, after=0):
    real = title_research.insert_once
    seen = []
    def insert_once(c, table, row):
        if table is title_research.attempts and row.get('state') == state:
            seen.append(row)
            if len(seen) > after:
                world['kill']()
        return real(c, table, row)
    world['monkeypatch'].setattr(title_research, 'insert_once', insert_once)
    return real


def first_run(world, fetch=lambda *_: profiles()):
    with pytest.raises(Crash):
        contact_queue.run_request(world['store'], world['rid'], fetcher=lambda *_: None, identity_fetch=fetch)
    world['dead'].clear()  # The process is gone; its committed writes remain.


def provider_usage(world):
    with sqlite3.connect(world['usage']) as db:
        return db.execute('SELECT coalesce(sum(used),0) FROM search_usage').fetchone()[0]


def test_interrupted_before_dispatch_resends_once(world):
    real = crash_on_ledger(world, 'dispatched')
    first_run(world)
    assert ledger(world) == ['intended']
    world['monkeypatch'].setattr(title_research, 'insert_once', real)
    world['revive']()
    state, calls = resume(world)
    assert len(calls) == 2 and ledger(world) == ['received', 'received']
    assert run_state(world) == ('completed', 2)
    assert len(title_research.projected(world['store'], world['rid'], [world['cid']])) == 3


def test_interrupted_after_dispatch_is_visible_and_never_resent(world):
    first_run(world, fetch=lambda *_: world['kill']())
    assert ledger(world) == ['dispatched']
    world['revive']()
    state, calls = resume(world)
    assert calls == []
    assert run_state(world) == ('interrupted', 1)
    with world['store'].engine.connect() as c:
        assert title_research.progress(c, world['rid'])['companies'] == {'interrupted': 1}
    assert not title_research.projected(world['store'], world['rid'], [world['cid']])


def test_interrupted_after_receipt_reuses_result_within_budget(world):
    real = crash_on_ledger(world, 'intended', after=1)
    first_run(world)
    assert ledger(world) == ['received']
    used = provider_usage(world)
    world['monkeypatch'].setattr(title_research, 'insert_once', real)
    world['revive']()
    state, calls = resume(world)
    # Only the unsent second batch is dispatched; the request cap of two holds.
    assert len(calls) == 1 and ledger(world) == ['received', 'received']
    assert run_state(world) == ('completed', 2)
    assert provider_usage(world) == used + 1


def test_interrupted_before_projection_publishes_without_new_calls(world):
    real = title_research.project_rows
    def crash(*args):
        world['kill']()
    world['monkeypatch'].setattr(title_research, 'project_rows', crash)
    first_run(world)
    assert ledger(world) == ['received', 'received']
    used = provider_usage(world)
    world['monkeypatch'].setattr(title_research, 'project_rows', real)
    world['revive']()
    state, calls = resume(world)
    assert calls == [] and provider_usage(world) == used
    assert run_state(world) == ('completed', 2)
    assert len(title_research.projected(world['store'], world['rid'], [world['cid']])) == 3
    # Raw provider rows are cleared once the run has finished.
    with world['store'].engine.connect() as c:
        assert set(c.execute(select(title_research.attempts.c.result)).scalars()) == {'{}'}


def test_cancelled_or_revoked_research_never_resumes(world):
    real = crash_on_ledger(world, 'dispatched')
    first_run(world)
    world['monkeypatch'].setattr(title_research, 'insert_once', real)
    world['revive']()
    world['monkeypatch'].delenv('KW_KLI_RESEARCH_APPROVAL')
    with pytest.raises(PermissionError):
        title_research.prepare(world['store'], world['rid'])
    configure(world['monkeypatch'], world['usage'].parent)
    contact_queue.cancel(world['store'], world['rid'])
    calls = []
    with pytest.raises(PermissionError):
        contact_queue.run_request(world['store'], world['rid'], fetcher=lambda *_: None,
                                  identity_fetch=lambda *a: calls.append(a))
    assert calls == [] and ledger(world) == ['intended']
