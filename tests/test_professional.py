import pytest
from lead_engine.professional import reviewed_people
def test_reviewed_professional_and_link(prod_store,seeded):
    s=prod_store
    with s.engine.begin() as c:
        s.claim(c,seeded['p'],'works_at',{'title':'CFO'},seeded['snap'],'role',object_id=seeded['a'],status='accepted')
        s.claim(c,seeded['p'],'professional_profile',{'url':'https://www.linkedin.com/in/synthetic-example','identity_reviewed':True},seeded['snap'],'profile',object_id=seeded['a'],status='accepted')
        with pytest.raises(PermissionError):reviewed_people(s,c,seeded['a'],['finance.cfo'])
        out=reviewed_people(s,c,seeded['a'],['finance.cfo'],approved=True)
        assert len(out)==1 and out[0]['linkedin_url'].endswith('/synthetic-example') and out[0]['mailbox_status']=='not_tested'
        s.suppress(c,seeded['p'],'objection')
        assert reviewed_people(s,c,seeded['a'],['finance.cfo'],approved=True)==[]
