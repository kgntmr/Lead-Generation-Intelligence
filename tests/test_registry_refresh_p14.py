"""P1.4: scheduled companies-only CRO refresh guards. Synthetic data only."""
import json
from datetime import timedelta

from lead_engine.ingestion import import_cro
from lead_engine.live_cro import RefreshLock, scheduled_refresh
from lead_engine.production_store import utcnow
from lead_engine.store import runs

CSV = ('company_num,company_name,company_status,nace_v2_code,eircode\n'
       '900001,Synthetic Industrial Foods Ltd,Normal,10.11,F91 X2Y3\n')


def run(store, root, acquire_fn):
    lines = []
    status = scheduled_refresh(store, ['companies'], root, acquire_fn=acquire_fn, emit=lines.append)
    return status, [json.loads(x) for x in lines]


def recent_import(store, tmp_path):
    path = tmp_path / 'registry.csv'
    path.write_text(CSV, encoding='utf-8')
    return import_cro(store, path, identity_evidence=True)


def entity_count(store):
    from sqlalchemy import func, select
    from lead_engine.store import claims, entities
    with store.engine.connect() as c:
        return (c.execute(select(func.count()).select_from(entities)).scalar(),
                c.execute(select(func.count()).select_from(claims)).scalar())


def test_concurrent_run_does_no_work(prod_store, tmp_path):
    calls = []
    with RefreshLock(prod_store, tmp_path / 'root') as held:
        assert held
        status, lines = run(prod_store, tmp_path / 'root', lambda *a, **k: calls.append(a))
    assert status == 0 and lines == [{'refresh': 'skipped_concurrent_run'}] and not calls
    # The lock is released afterwards.
    with RefreshLock(prod_store, tmp_path / 'root') as held:
        assert held


def test_failure_alerts_and_preserves_previous_snapshot(prod_store, tmp_path):
    root = tmp_path / 'root'
    root.mkdir(mode=0o700)
    previous = root / ('a' * 64 + '-companies.zip')
    previous.write_bytes(b'previous usable snapshot')

    def invalid(*args, **kwargs):
        raise ValueError('Invalid CRO companies file')

    status, lines = run(prod_store, root, invalid)
    assert status == 1
    assert lines[-1]['refresh'] == 'failed' and lines[-1]['alert'] is True
    assert lines[-1]['error'] == 'ValueError'
    assert previous.read_bytes() == b'previous usable snapshot'


def test_recent_import_skips_and_unchanged_data_does_not_duplicate(prod_store, tmp_path):
    recent_import(prod_store, tmp_path)
    before = entity_count(prod_store)
    calls = []
    status, lines = run(prod_store, tmp_path / 'root', lambda *a, **k: calls.append(a))
    assert status == 0 and lines == [{'refresh': 'skipped_recent_import'}] and not calls
    # A due refresh of unchanged source data replays without new entities.
    with prod_store.engine.begin() as c:
        c.execute(runs.update().where(runs.c.source_id == 'S01').values(
            finished_at=(utcnow() - timedelta(hours=21)).isoformat()))

    def unchanged(store, approval, root, enabled):
        return recent_import(store, tmp_path)

    status, lines = run(prod_store, tmp_path / 'root', unchanged)
    assert status == 0 and lines[-1] == {'refresh': 'completed'}
    assert entity_count(prod_store) == before
