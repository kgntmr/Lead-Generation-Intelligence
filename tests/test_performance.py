import time,statistics
import pytest
from fastapi.testclient import TestClient
from lead_engine.intelligence import search

@pytest.mark.perf
def test_5000_company_search_and_api(prod_store,app,auth):
    start=time.perf_counter()
    with prod_store.engine.begin() as c:
        for i in range(5000):prod_store.entity(c,'legal_entity','perf:'+str(i),f'Synthetic {"food" if i%10==0 else "industrial"} {i}')
    ingest=time.perf_counter()-start
    timings=[]
    for _ in range(5):
        start=time.perf_counter()
        with prod_store.engine.connect() as c:out=search(prod_store,c,'food',limit=20)
        timings.append(time.perf_counter()-start);assert len(out)==20
    h={'Authorization':'Bearer '+auth['token']('sales')};client=TestClient(app);api=[]
    for _ in range(10):
        start=time.perf_counter();r=client.get('/v1/accounts?limit=100',headers=h);api.append(time.perf_counter()-start);assert r.status_code==200 and len(r.json()['items'])==100
    p95=lambda values:sorted(values)[max(0,int(len(values)*.95+.999)-1)]
    print(f'PERF companies=5000 ingest_s={ingest:.3f} search_p95_s={p95(timings):.4f} api_p95_s={p95(api):.4f}')
    assert ingest<30 and p95(timings)<2 and p95(api)<1
