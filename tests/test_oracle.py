import pytest
from mores.oracle import answer, OracleError, validate_local_endpoint


class Fake:
    def __init__(self,data): self.data=data;self.calls=[]
    def complete(self,system,prompt,schema,max_tokens):
        from types import SimpleNamespace
        self.calls.append(prompt);return SimpleNamespace(data=self.data)


def test_every_claim_requires_real_returned_row_citations():
    evidence=[{'id':'event:12','year':100,'type':'settlement_conquered','canonical_summary':'Year 100: Settlement 2 conquered settlement 1.'}]
    provider=Fake({'sources':['event:12'], 'uncertainty':'causation_unproven'})
    text=answer('Why?',evidence,provider)
    assert 'Settlement 2 conquered settlement 1. [event:12]' in text
    for citations in ([None],['event:999']):
        with pytest.raises(OracleError,match='citation'):
            answer('Why?',evidence,Fake({'sources':citations, 'uncertainty':''}))


def test_no_evidence_does_not_call_a_model():
    provider=Fake({});assert 'No recorded evidence' in answer('Why?',[],provider)
    assert not provider.calls


def test_legacy_cloud_config_can_be_read_but_cannot_construct_a_runtime_client(monkeypatch):
    from dataclasses import replace
    import sys
    from types import SimpleNamespace
    from mores import providers
    from .conftest import tiny_config

    calls = []
    monkeypatch.setitem(sys.modules, 'anthropic', SimpleNamespace(Anthropic=lambda **kwargs: calls.append(kwargs)))
    cfg = tiny_config(3, 3)
    cfg = replace(cfg, flavor=replace(cfg.flavor, provider='anthropic'))
    with pytest.raises(providers.ProviderError, match='local'):
        providers.build(cfg)
    assert not calls


def test_cloud_endpoints_and_authenticated_urls_are_refused():
    for endpoint in ('https://api.example.com/v1','http://localhost.evil/v1','http://u:p@localhost/v1'):
        with pytest.raises(OracleError): validate_local_endpoint(endpoint)
    validate_local_endpoint('http://127.0.0.1:1234/v1')


@pytest.mark.parametrize('kind', ['language', 'image'])
def test_local_model_clients_ignore_environment_proxies(monkeypatch, kind):
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from mores.providers import OpenAICompatibleProvider
    from mores.imagery import Comfy

    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def do_POST(self):
            requests.append((self.path, self.rfile.read(int(self.headers['Content-Length']))))
            body = json.dumps({'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]}).encode()
            self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            requests.append((self.path, b''))
            self.send_response(200); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')

    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.setenv(name, 'http://127.0.0.1:1')
    for name in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(name, '')
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True); thread.start()
        endpoint = f'http://127.0.0.1:{server.server_port}'
        provider = OpenAICompatibleProvider('fixture', endpoint) if kind == 'language' else Comfy(endpoint)
        try:
            if kind == 'language':
                assert provider.complete('fixture system', 'fixture prompt', {}, 10).data == {}
                assert requests[0][0] == '/chat/completions'
            else:
                assert provider.get('/object_info') == {}
                assert requests[0][0] == '/object_info'
        finally:
            (provider._client if kind == 'language' else provider.client).close()
            server.shutdown(); thread.join()


@pytest.mark.parametrize('sources', [None, 'uncited prose', 42, {}])
def test_malformed_model_claims_fail_with_an_actionable_error(sources):
    with pytest.raises(OracleError, match='selection'):
        answer('Why?', [{'id': 'event:12'}], Fake({'sources': sources, 'uncertainty': ''}))


def test_history_questions_keep_event_evidence_and_explicit_scope_when_the_model_selects_only_names():
    from mores.oracle import plan
    request = plan('What changed in settlement 12 between years 5024 and 5025?', Fake({
        'queries': ['oracle-settlements'], 'settlement': None,
        'year_from': None, 'year_to': None, 'dimension': None,
    }))
    assert request['queries'] == ['oracle-events', 'oracle-settlements']
    assert request['settlement'] == 12
    assert (request['year_from'], request['year_to']) == (5024, 5025)


def test_uncertainty_cannot_smuggle_uncited_history_into_the_answer():
    provider = Fake({'sources': [], 'uncertainty': 'Settlement 12 was destroyed in year 700.'})
    with pytest.raises(OracleError, match='limitation'):
        answer('What happened?', [{'id': 'event:12'}], provider)


def test_the_model_cannot_rewrite_a_divergence_as_a_new_conquest():
    evidence = [{'id': 'event:12', 'type': 'culture_diverged',
        'canonical_summary': 'Year 5025: Settlements 9 and 12 grew apart after an earlier conquest.',
        'causes': {'migration_wave': 0.44}}]
    selected = answer('Why did they change?', evidence, Fake({'sources': ['event:12'], 'uncertainty': ''}))
    assert 'grew apart after an earlier conquest' in selected
    assert 'Attribution for this cultural divergence event' in selected
    with pytest.raises(OracleError, match='selection'):
        answer('Why?', evidence, Fake({'sources': ['event:12'], 'uncertainty': '',
            'text': 'Migration caused a conquest in 5025.'}))
