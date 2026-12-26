"""Isolated acceptance fixture. This module is absent from the production image."""
import json
import time

import httpx

from broker.app import create_app as broker_app
from broker.config import Settings
from broker.service import CodexBroker
from tests.test_broker import Upstream


class ResponsesStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        item = {'id': 'msg_fixture', 'type': 'message', 'role': 'assistant', 'status': 'completed',
                'content': [{'type': 'output_text', 'text': 'shared-codex-ok', 'annotations': []}]}
        response = {'id': 'resp_fixture', 'object': 'response', 'created_at': 1, 'model': 'codex-test',
                    'status': 'in_progress', 'output': []}
        events = [
            {'type': 'response.created', 'response': response},
            {'type': 'response.output_item.added', 'output_index': 0, 'item': {**item, 'status': 'in_progress', 'content': []}},
            {'type': 'response.content_part.added', 'item_id': item['id'], 'output_index': 0, 'content_index': 0,
             'part': {'type': 'output_text', 'text': '', 'annotations': []}},
            {'type': 'response.output_text.delta', 'item_id': item['id'], 'output_index': 0, 'content_index': 0, 'delta': 'shared-codex-ok'},
            {'type': 'response.output_text.done', 'item_id': item['id'], 'output_index': 0, 'content_index': 0, 'text': 'shared-codex-ok'},
            {'type': 'response.output_item.done', 'output_index': 0, 'item': item},
            {'type': 'response.completed', 'response': {**response, 'status': 'completed', 'output': [item],
             'usage': {'input_tokens': 2, 'output_tokens': 3, 'total_tokens': 5,
                       'input_tokens_details': {'cached_tokens': 0}, 'output_tokens_details': {'reasoning_tokens': 0}}}},
        ]
        for number, event in enumerate(events):
            event['sequence_number'] = number
            yield ('event: ' + event['type'] + '\ndata: ' + json.dumps(event) + '\n\n').encode()


def create_app():
    upstream = Upstream()
    upstream.ready = False
    clock = {'offset': 0}

    async def handle(request):
        if request.url.path.endswith('/responses'):
            await upstream.handle(request)
            assert request.headers['authorization'].startswith('Bearer secret-access-cloud-one-')
            assert request.headers['chatgpt-account-id'] == 'cloud-one'
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=ResponsesStream())
        return await upstream.handle(request)

    settings = Settings.from_env()
    broker = CodexBroker(settings, client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
                         clock=lambda: time.time() + clock['offset'])
    app = broker_app(settings, broker)

    @app.post('/fixture/authorize')
    async def authorize():
        upstream.ready = True
        return {'ready': True}

    @app.post('/fixture/expire')
    async def expire():
        clock['offset'] += 3600
        return {'expired': True}

    @app.get('/fixture/observations')
    async def observations():
        calls = [request for request in upstream.requests if request.url.path.endswith('/responses')]
        return {'refreshes': upstream.refreshes, 'model_requests': len(calls),
                'oauth_only': all(request.headers.get('authorization', '').startswith('Bearer secret-access-') for request in calls),
                'store_disabled': all(json.loads(request.content)['store'] is False for request in calls),
                'reasoning_seen': any(json.loads(request.content).get('reasoning', {}).get('effort') == 'high' for request in calls),
                'output_limit_omitted': all('max_output_tokens' not in json.loads(request.content) for request in calls)}

    return app
