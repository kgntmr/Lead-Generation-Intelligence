"""Zero-cost, credentialless web locator for bounded engineering pilots.

The search provider is a locator only. Nothing returned by search is a
qualification, ownership, or collection approval. Do not retain response
bodies, snippets, or search-result records. Verify the live publisher
independently using the normal first-party crawler. No billing credentials,
paid fallback, automated retries, or scraping a search-engine UI.
"""
import json
import re
from urllib.parse import urlsplit

from .discovery_scope import clean_url
from .mail_routing import valid_domain
from .publisher_discovery import EXCLUDED

ENDPOINT = 'https://mcp.parallel.ai/mcp'
MAX_QUERIES = 5
MAX_RESULTS = 10
MAX_RESPONSE = 1_000_000
# Known profiles, directories and corporate-register intermediaries are not
# first-party candidates. Unknown intermediaries must still pass the live
# site's independent first-party ownership checks.
DIRECTORIES = EXCLUDED | {'google.com','google.ie','bing.com','wikipedia.org',
    'solocheck.ie','vision-net.ie','irishcompanyinfo.com','companycheck.co.uk',
    'companycheck.ie','everycompanyever.ie','details.ie','globaldatabase.com',
    'goldenpages.ie','kompass.com','crunchbase.com','opencorporates.com',
    'cro.ie','yell.com','europages.com','businesses.ie','maps.google.com'}


def query_for(label):
    label = ' '.join(re.findall(r"[\w&.'-]+", label, flags=re.UNICODE))[:125]
    if not label:
        raise ValueError('Missing company name')
    return label + ' Ireland official company website'


def candidate_links(rows, label):
    """Return at most three distinct candidate sites, never result content."""
    out, hosts = [], set()
    for row in rows[:MAX_RESULTS]:
        if not isinstance(row, dict):
            continue
        try:
            url = clean_url(row.get('url'))
            host = valid_domain((urlsplit(url).hostname or '').removeprefix('www.'))
            if not host or any(host == d or host.endswith('.'+d) for d in DIRECTORIES):
                continue
            if host not in hosts and len(hosts) >= 3:
                continue
            if url not in out:
                hosts.add(host)
                out.append(url)
        except (ValueError, TypeError, AttributeError, PermissionError):
            continue
    return out


class SearchUnavailable(Exception):
    pass


def _event_lines(response):
    """SSE framing uses CR, LF or CRLF. Unicode line separators belong inside JSON."""
    size = 0
    line = bytearray()
    last_cr = False
    for part in response.iter_bytes():
        size += len(part)
        if size > MAX_RESPONSE:
            raise ValueError('Search response limit')
        for byte in part:
            if byte in (10, 13):
                if not (byte == 10 and last_cr):
                    yield line.decode('utf-8')
                    line.clear()
            else:
                line.append(byte)
            last_cr = byte == 13
    if line:
        yield line.decode('utf-8')


class KeylessSearch:
    """Anonymous, read-only MCP search. No credentials or paid tool calls."""
    endpoint = ENDPOINT
    tool = 'web_search'

    def __init__(self, *, client=None):
        self.client = client
        self.attempts = self.completed = 0
        self.failure = None
        self.session = None
        self.protocol = '2025-03-26'
        self.initialized = False
        self.next_id = 1

    def rpc(self, client, method, params, *, notification=False):
        headers={'Accept':'application/json, text/event-stream'}
        if self.session:
            headers['Mcp-Session-Id']=self.session
        if self.initialized:
            headers['MCP-Protocol-Version']=self.protocol
        message={'jsonrpc':'2.0','method':method,'params':params}
        if not notification:
            message['id']=self.next_id
            self.next_id+=1
        with client.stream('POST',self.endpoint,json=message,headers=headers,follow_redirects=False) as response:
            if response.status_code not in ({200,202,204} if notification else {200}):
                raise SearchUnavailable('http_'+str(response.status_code))
            if notification:
                return None
            self.session=response.headers.get('Mcp-Session-Id',self.session)
            if 'text/event-stream' in response.headers.get('Content-Type',''):
                # Read only one matching JSON-RPC response, not an open-ended
                # event stream. Bound the total bytes including notifications.
                event=[]
                for line in _event_lines(response):
                    if line.startswith('data:'):
                        event.append(line[5:].lstrip())
                    elif not line and event:
                        obj=json.loads('\n'.join(event));event=[]
                        if obj.get('id')==message['id']:break
                else:
                    if not event:raise ValueError('Search response missing')
                    obj=json.loads('\n'.join(event))
            else:
                buf=bytearray()
                for part in response.iter_bytes():
                    buf.extend(part)
                    if len(buf)>MAX_RESPONSE:raise ValueError('Search response limit')
                obj=json.loads(buf)
        if not isinstance(obj,dict) or obj.get('id')!=message['id'] or 'error' in obj:
            raise SearchUnavailable('mcp_error')
        result=obj.get('result')
        if not isinstance(result,dict):raise ValueError('Search result contract')
        return result

    def links(self,label):
        return self._search({
            'objective':'Locate the official Irish company website and public legal or contact page for '+label[:125]+'. Return candidate URLs.',
            'search_queries':[query_for(label),label[:100]+' Ireland contact'],
        },lambda rows: candidate_links(rows,label))

    def _records(self, result):
        data = result.get('structuredContent')
        if not isinstance(data, dict):
            for item in result.get('content', []):
                if item.get('type') != 'text':
                    continue
                try:
                    obj = json.loads(item.get('text',''))
                except (ValueError,TypeError):
                    continue
                if isinstance(obj,dict) and 'results' in obj:
                    data = obj
                    break
        if not isinstance(data,dict):
            raise ValueError('Search result contract')
        return data.get('results')

    def _rows(self, result):
        return self._records(result)

    def _search(self,arguments,project):
        """One bounded lookup. Project the response in memory without caching it."""
        if self.failure or self.attempts>=MAX_QUERIES:return []
        import httpx
        self.attempts+=1
        owned=self.client is None
        client=self.client or httpx.Client(timeout=20,follow_redirects=False,trust_env=False)
        try:
            # Stateless servers may omit the session header. A new HTTP
            # connection can still use the server's negotiated session ID.
            if not self.initialized:
                init=self.rpc(client,'initialize',{'protocolVersion':self.protocol,
                    'capabilities':{},'clientInfo':{'name':'KomodoWorks KLI','version':'0.5.0'}})
                version=init.get('protocolVersion')
                if version not in {'2025-03-26','2025-06-18','2025-11-25'}:
                    raise ValueError('Unsupported MCP protocol')
                self.protocol=version;self.initialized=True
                self.rpc(client,'notifications/initialized',{},notification=True)
            result=self.rpc(client,'tools/call',{'name':self.tool,'arguments':arguments})
            if result.get('isError'):
                error = str(result.get('content',''))[:1024].casefold()
                raise SearchUnavailable('http_429' if 'rate limit' in error else 'tool_error')
            rows = self._rows(result)
            if not isinstance(rows,list):
                raise ValueError('Search result contract')
            self.completed+=1
            return project(rows[:MAX_RESULTS])
        except SearchUnavailable as exc:
            self.failure=str(exc);return []
        except (ValueError,TypeError,AttributeError,httpx.HTTPError):
            self.failure='unavailable';return []
        finally:
            if owned:client.close()

    def summary(self):
        return {'provider':'parallel_keyless_mcp','queries':self.attempts,
                'completed':self.completed,'failure':self.failure,'paid_requests':0}
