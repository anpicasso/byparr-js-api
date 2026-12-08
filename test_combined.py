"""Regression check for unchanged upstream routes and mounted session lifecycle."""
import unittest
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient

from combined import app, combine
from test_companion import AUTH, make_app


class CombinedTests(unittest.TestCase):
    def test_upstream_routes_retained(self):
        from main import app as original
        self.assertIs(app, original)
        paths = app.openapi()['paths']
        self.assertIn('post', paths['/v1'])
        self.assertIn('post', paths['/load'])
        self.assertIn('get', paths['/health'])
        self.assertTrue(any(getattr(route, 'path', None) == '/js' for route in app.routes))

    def test_mounted_auth_proxy_and_cleanup(self):
        events = []

        @asynccontextmanager
        async def lifecycle(app):
            events.append('start')
            yield
            events.append('stop')

        upstream = FastAPI(lifespan=lifecycle)
        javascript, pages = make_app()
        with TestClient(combine(upstream, javascript)) as client:
            self.assertEqual(events, ['start'])
            self.assertEqual(client.get('/js/health').status_code, 200)
            self.assertEqual(client.get('/js/docs').status_code, 200)
            self.assertEqual(client.post('/js/sessions', json={}).status_code, 401)
            result = client.post('/js/sessions', headers=AUTH, json={
                'url': 'https://example.com', 'proxy': 'http://proxy:1055'})
            self.assertEqual(result.status_code, 200, result.text)
            path = '/js/sessions/' + result.json()['id']
            result = client.post(path + '/evaluate', headers=AUTH,
                                 json={'script': 'arg', 'arg': {'ok': True}})
            self.assertEqual(result.json(), {'result': {'ok': True}})
            self.assertEqual(pages[0].proxy, 'http://proxy:1055')
        self.assertTrue(pages[0].closed)
        self.assertEqual(events, ['start', 'stop'])


if __name__ == '__main__':
    unittest.main()
