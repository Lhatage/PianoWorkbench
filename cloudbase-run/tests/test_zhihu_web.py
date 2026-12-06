import http.client
import io
import json
from threading import Thread
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

from zhihu_gateway import Gateway
from zhihu_web import Settings, WebServer


class Answer:
    def __init__(self):
        self.stdout = io.BytesIO(
            b'data: {"choices":[{"delta":{"reasoning_content":"private","content":"first"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":" second"}}]}\n\n'
            b'data: [DONE]\n\n')

    def poll(self):
        return 0

    def wait(self):
        return 0


class FakeGateway(Gateway):
    def __init__(self):
        super().__init__(secret='test-access-secret')
        self.requests = []

    def http(self, url, headers, form=None):
        self.requests.append((url, headers, form))
        if url.endswith('/access_token'):
            return {'code': 20000, 'data': {'access_token': 'fake-user-token', 'expires_in': 3600}}
        if url.endswith('/user'):
            return {'uid': 969570047710216201, 'fullname': '乐谱用户', 'email': 'private@example.org'}
        return {'Code': 0, 'Data': {'Items': [], 'Paging': {'IsEnd': False, 'NextOffset': '14'}}}

    def public(self, action, params):
        return {'Code': 0, 'Data': {'Items': [{'Title': action + ' ' + params.get('query', '')}]}}

    def owner(self, action, params):
        return {'Code': 0, 'Data': {'Items': [{'Title': action}]}}

    def upload(self, path, base):
        return {'Code': 0, 'Data': {'FileName': path.name, 'FileSize': len(path.read_bytes()), 'base': base}}

    def answer(self, params):
        return Answer()


class WebTest(unittest.TestCase):
    def setUp(self):
        self.origin = 'https://piano.example.org'
        self.password = 'fixture owner password, not deployed'
        self.gateway = FakeGateway()
        self.server = WebServer(('127.0.0.1', 0), Settings(app_id='200', app_key='fixture-key',
            redirect=self.origin + '/auth/zhihu/callback', owner_password=self.password, web_origin=''),
            self.gateway)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method='GET', data=None, cookie='', origin=None, file=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
        headers = {'Cookie': cookie} if cookie else {}
        if method == 'POST':
            headers.update({'Origin': origin or self.origin, 'Content-Type': 'application/json'})
            if file is not None:
                headers['Content-Type'] = 'application/octet-stream'
        body = file if file is not None else json.dumps(data).encode() if data is not None else None
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def oauth_start(self):
        status, headers, _ = self.request('/auth/zhihu/start')
        self.assertEqual(status, 303)
        url = urlsplit(headers['Location'])
        query = parse_qs(url.query)
        self.assertEqual(url.hostname, 'openapi.zhihu.com')
        self.assertEqual(query['app_id'], ['200'])
        self.assertEqual(query['redirect_uri'], [self.origin + '/auth/zhihu/callback'])
        self.assertIn('Secure', headers['Set-Cookie'])
        self.assertNotIn('fixture-key', headers['Location'])
        return query['state'][0], headers['Set-Cookie'].split(';')[0]

    def test_oauth_profile_pagination_and_logout(self):
        state, flow = self.oauth_start()
        callback = '/auth/zhihu/callback?' + urlencode({'state': state, 'authorization_code': 'fixture-code'})
        status, headers, _ = self.request(callback, cookie=flow)
        self.assertEqual(status, 303)
        self.assertEqual(headers['Location'], '/#profile')
        cookie = next(item for item in headers.get_all('Set-Cookie') if item.startswith('pw_user='))
        self.assertIn('HttpOnly', cookie)
        self.assertNotIn('fake-user-token', cookie)
        cookie = cookie.split(';')[0]
        status, _, body = self.request('/api/session', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['user']['uid'], '969570047710216201')
        self.assertNotIn(b'private@example.org', body)
        self.assertEqual(self.gateway.requests[0][2]['code'], 'fixture-code')
        self.assertEqual(self.gateway.requests[1][1]['Authorization'], 'Bearer fake-user-token')
        denied, _, _ = self.request('/api/user/contents', 'POST', {})
        self.assertEqual(denied, 401)
        for action in ('followees', 'contents', 'recent', 'folders', 'folder'):
            status, _, body = self.request('/api/user/' + action, 'POST',
                                           {'offset': '14', 'folder': '28'}, cookie)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['Data']['Paging']['NextOffset'], '14')
            url, request_headers, _ = self.gateway.requests[-1]
            if action in ('followees', 'contents', 'folder'):
                self.assertIn('Offset=14', url)
            self.assertEqual(request_headers['X-OAuth-Token'], 'fake-user-token')
            self.assertEqual(request_headers['Authorization'], 'Bearer test-access-secret')
        self.assertEqual(self.request('/api/owner/bases', 'POST', {}, cookie)[0], 403)
        self.assertEqual(self.request('/auth/logout', 'POST', {}, cookie)[0], 200)
        self.assertIsNone(json.loads(self.request('/api/session', cookie=cookie)[2])['user'])
        self.assertEqual(self.request(callback, cookie=flow)[1]['Location'], '/?login=state#profile')

    def test_oauth_rejects_missing_or_mismatched_state(self):
        for suffix in ('', '&state=incorrect'):
            _, flow = self.oauth_start()
            status, headers, _ = self.request('/auth/zhihu/callback?authorization_code=demo' + suffix,
                                              cookie=flow)
            self.assertEqual(status, 303)
            self.assertEqual(headers['Location'], '/?login=state#profile')
        self.assertEqual(self.gateway.requests, [])

    def test_owner_and_upload(self):
        self.assertEqual(self.request('/api/owner/bases', 'POST', {})[0], 403)
        self.assertEqual(self.request('/auth/owner', 'POST', {'password': 'wrong'})[0], 403)
        status, headers, _ = self.request('/auth/owner', 'POST', {'password': self.password})
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie'].split(';')[0]
        self.assertEqual(self.request('/api/owner/bases', 'POST', {}, cookie)[0], 200)
        denied = self.request('/api/owner/upload?name=../notes.txt', 'POST', cookie=cookie, file=b'test')
        self.assertEqual(denied[0], 400)
        uploaded = self.request('/api/owner/upload?name=notes.txt&base=111', 'POST', cookie=cookie, file=b'test')
        self.assertEqual(uploaded[0], 200)
        self.assertEqual(json.loads(uploaded[2])['Data']['FileName'], 'notes.txt')
        self.assertEqual(self.request('/auth/logout', 'POST', {'owner': True}, cookie)[0], 200)
        self.assertEqual(self.request('/api/owner/bases', 'POST', {}, cookie)[0], 403)

    def test_public_origin_and_stream(self):
        self.assertEqual(self.request('/')[0], 200)
        self.assertEqual(self.request('/api/discover/zhihu', 'POST', {'query': '钢琴'})[0], 200)
        self.assertEqual(self.request('/api/discover/hot', 'POST', {}, origin='https://other.example')[0], 403)
        status, headers, body = self.request('/api/answer', 'POST', {'query': '钢琴'})
        self.assertEqual(status, 200)
        self.assertIn('text/event-stream', headers['Content-Type'])
        self.assertIn(b'first', body)
        self.assertIn(b'second', body)
        self.assertNotIn(b'private', body)
        self.assertIn(b'"done": true', body)


if __name__ == '__main__':
    unittest.main()
