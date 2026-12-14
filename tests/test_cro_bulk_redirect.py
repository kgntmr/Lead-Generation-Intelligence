"""CRO now serves the companies file through a signed 302 to its public
object-storage bucket. Exactly one redirect, to that bucket and resource, is followed."""
import hashlib, io
from datetime import datetime, timedelta, timezone
import pytest
from lead_engine.live_cro import Approval, DATASETS, download

PKG, RES, FILE = DATASETS['companies']
URL = f'https://opendata.cro.ie/dataset/{PKG}/resource/{RES}/download/{FILE}'
BUCKET = f'https://nl-ams-1.linodeobjects.com/cro-bulk-store-public/dataset/resources/{RES}/{FILE}?X-Amz-Signature=abc&X-Amz-Expires=3600'
BODY = b'PK synthetic zip bytes'


def approval():
    return Approval(dataset='companies', resource_url=URL, approved_by='synthetic-owner',
                    expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())


def server(routes, seen):
    class Response:
        def __init__(self, status, headers, body):
            self.status, self._h, self._b = status, headers, io.BytesIO(body)
        def getheader(self, k, d=None): return self._h.get(k, d)
        def read(self, n): return self._b.read(n)

    class Conn:
        def __init__(self, host, ip): self.host = host
        def request(self, method, path, headers): seen.append((self.host, path)); self.key = (self.host, path.split('?')[0])
        def getresponse(self): return Response(*routes[self.key])
        def close(self): pass
    return Conn


def resolver(host, port, type):  # a public address, no DNS in tests
    return [(None, None, None, None, ('93.184.216.34', 443))]


def run(routes, url=URL, appr=None):
    seen = []; out = io.BytesIO()
    r = download(url, out, 10_000, resolver=resolver, connection=server(routes, seen), approval=appr or approval())
    return r, seen, out.getvalue()


def bucket_key(location):
    from urllib.parse import urlsplit
    u = urlsplit(location); return (u.hostname, u.path)


def test_follows_one_redirect_to_the_cro_bucket():
    routes = {('opendata.cro.ie', URL.split('cro.ie')[1]): (302, {'Location': BUCKET}, b''),
              bucket_key(BUCKET): (200, {'Content-Length': str(len(BODY))}, BODY)}
    r, seen, body = run(routes)
    assert body == BODY and r['sha256'] == hashlib.sha256(BODY).hexdigest()
    assert [h for h, _ in seen] == ['opendata.cro.ie', 'nl-ams-1.linodeobjects.com']
    assert seen[1][1].endswith('X-Amz-Signature=abc&X-Amz-Expires=3600')  # signed query preserved


@pytest.mark.parametrize('location', [
    'https://evil.example.com/cro-bulk-store-public/dataset/resources/%s/companies.csv.zip' % RES,
    'https://nl-ams-1.linodeobjects.com/other-bucket/dataset/resources/%s/companies.csv.zip' % RES,
    'https://nl-ams-1.linodeobjects.com/cro-bulk-store-public/dataset/resources/another-resource/companies.csv.zip',
    'https://nl-ams-1.linodeobjects.com/cro-bulk-store-public/dataset/resources/%s/other.zip' % RES,
    'http://nl-ams-1.linodeobjects.com/cro-bulk-store-public/dataset/resources/%s/companies.csv.zip' % RES,
    None,
])
def test_refuses_any_other_redirect_target(location):
    routes = {('opendata.cro.ie', URL.split('cro.ie')[1]): (302, {'Location': location} if location else {}, b'')}
    with pytest.raises(PermissionError):
        run(routes)


def test_refuses_a_second_redirect():
    routes = {('opendata.cro.ie', URL.split('cro.ie')[1]): (302, {'Location': BUCKET}, b''),
              bucket_key(BUCKET): (302, {'Location': BUCKET}, b'')}
    with pytest.raises(PermissionError):
        run(routes)


def test_catalogue_request_never_follows_redirects():
    meta = f'https://opendata.cro.ie/api/3/action/package_show?id={PKG}'
    routes = {('opendata.cro.ie', '/api/3/action/package_show'): (302, {'Location': BUCKET}, b'')}
    with pytest.raises(PermissionError, match='HTTP 302'):
        run(routes, url=meta)
