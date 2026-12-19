"""Offline regression fixtures. Run from the scripts directory."""
from intelligence import *
from sources import mx,snapshot,Page
from datetime import timedelta
import unittest

class Tests(unittest.TestCase):
    def test_domain(self):
        d=dict(Status=0,Question=[dict(name='example.org.',type=15)])
        self.assertEqual(mx('example.org',d),'no explicit MX')
        d['Answer']=[dict(name='example.org.',type=15,data='0 .')]
        self.assertEqual(mx('example.org',d),'null MX')
        self.assertEqual(mx('other.org',d),'unresolved')
        d['Answer'][0]['data']='10 mail.example.org.'
        self.assertEqual(mx('example.org',d),'MX present')
        self.assertEqual(mx('example.org',dict(d,Status=3)),'NXDOMAIN')
        self.assertEqual(mx('example.org',dict(d,TC=True)),'unresolved')
    def test_archive(self):
        stamp='20230101000101'
        c=dict(status='200',available=True,timestamp=stamp,url='http://web.archive.org/web/'+stamp+'/http://example.org:80/')
        d=dict(archived_snapshots=dict(closest=c))
        self.assertTrue(snapshot('example.org',d))
        self.assertIsNone(snapshot('other.org',d))
        c['url']+='foo'
        c['timestamp']='20240101000101'
        self.assertIsNone(snapshot('example.org',d))
    def test_html(self):
        p=Page()
        p.feed("""<a href="https://web.archive.org/web/20221220164817/mailto:office@example.org?subject=test">Mail</a>
        <script type="application/ld+json">{"@graph":[{"@type":"Person","name":"A B"},{"@type":"Organization","telephone":"001"}]}</script>""")
        self.assertEqual(p.links,{'mailto:office@example.org'})
        self.assertNotIn('telephone',p.blocks[0])
        self.assertEqual(p.blocks[1]['telephone'],'001')
    def test_holdouts(self):
        e=[dict(first=a,last='Test',email=a+'@example.org',reviewed=True,source='https://example.org/'+s,era='historical') for a,s in [('amy','a'),('sam','a'),('kim','b')]]
        self.assertEqual(evaluate('example.org',e)['people'],0)
        r=evaluate('example.org',e,'historical')
        self.assertEqual(r['document'],dict(exact=1,wrong=0,abstained=2))
        self.assertEqual(r['person']['exact'],3)
        e[-1]['email']='kim.test@example.org'
        self.assertEqual(evaluate('example.org',e,'historical')['person']['wrong'],1)
        self.assertFalse(propose(dict(domain='example.org',examples=e[:2],targets=[dict(first='Pat',last='Four',role_source='https://example.org',reviewed=True)])))
    def test_rotation_and_links(self):
        ids=list(range(13))
        self.assertEqual(set(ids),{x for i in range(5) for x in rotation(ids,str(date(2026,1,1)+timedelta(days=i)))})
        a=dict(kind='erp_partner',company_id='a',entity_id='z',period='2020',source='https://example.org/',reviewed=True)
        self.assertEqual(links([a,dict(a,company_id='b',suppressed=True)]),[])
        self.assertEqual(links([a,dict(a,company_id='b')])[0]['companies'],['a','b'])
        self.assertEqual(changes(['x','z'],['y','z']),dict(new=['y'],recheck=['x'],unchanged=1))
if __name__=='__main__':unittest.main()
