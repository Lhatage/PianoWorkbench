"""独立运行的琴谱工房知乎工作台：python -m zhihu_web。"""
import argparse
from collections import deque
from dataclasses import dataclass, field as default
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock, Thread
import time
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
import webbrowser

from zhihu_gateway import Gateway, MAX_FILE, OPEN_API, Problem

STATIC = Path(__file__).with_name('zhihu_static')
ASSETS = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css')}
CALLBACK = '/auth/zhihu/callback'


@dataclass
class Settings:
    app_id: str = default(default_factory=lambda: os.getenv('ZHIHU_OAUTH_APP_ID', '200'))
    app_key: str = default(default_factory=lambda: os.getenv('ZHIHU_OAUTH_APP_KEY', ''))
    redirect: str = default(default_factory=lambda: os.getenv('ZHIHU_OAUTH_REDIRECT_URI', ''))
    owner_password: str = default(default_factory=lambda: os.getenv('ZHIHU_OWNER_PASSWORD', ''))
    web_origin: str = default(default_factory=lambda: os.getenv('PIANOWORKBENCH_WEB_ORIGIN', ''))

    @property
    def origin(self):
        if self.web_origin:
            return self.web_origin.rstrip('/')
        uri = urlsplit(self.redirect)
        return f'{uri.scheme}://{uri.netloc}' if self.redirect else ''

    @property
    def oauth_enabled(self):
        uri = urlsplit(self.redirect)
        return bool(self.app_id and self.app_key and 'xxxx' not in self.app_key.lower() and
                    uri.scheme == 'https' and uri.hostname and not uri.username and not uri.fragment
                    and uri.path == CALLBACK and not uri.query)


class Sessions:
    def __init__(self):
        self.entries = {}
        self.lock = Lock()

    def put(self, value, seconds):
        key = secrets.token_urlsafe(32)
        with self.lock:
            now = time.monotonic()
            if len(self.entries) >= 1500:
                self.entries = {k: row for k, row in self.entries.items() if row[0] > now}
                if len(self.entries) >= 1500:
                    raise Problem(503, '会话较多，请稍后重试。')
            self.entries[key] = (now + seconds, value)
        return key

    def get(self, key, consume=False):
        with self.lock:
            row = self.entries.get(key)
            if row is None:
                return None
            if consume or row[0] <= time.monotonic():
                self.entries.pop(key)
            return row[1] if row[0] > time.monotonic() else None


def browser_json(value):
    if isinstance(value, dict):
        return {key: browser_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [browser_json(item) for item in value]
    return str(value) if isinstance(value, int) and abs(value) >= 2**53 else value


class WebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, settings=None, gateway=None):
        self.settings = settings or Settings()
        self.gateway = gateway or Gateway()
        self.sessions = Sessions()
        self.slots = BoundedSemaphore(12)
        self.request_lock = Lock()
        self.history = deque()
        self.owner_attempts = deque()
        super().__init__(address, Handler)

    def throttle(self, owner_login=False):
        queue, limit = (self.owner_attempts, 12) if owner_login else (self.history, 120)
        with self.request_lock:
            now = time.monotonic()
            while queue and queue[0] <= now - 60:
                queue.popleft()
            if len(queue) >= limit:
                raise Problem(429, '请求过于频繁，请稍后再试。')
            queue.append(now)


class Handler(BaseHTTPRequestHandler):
    server_version = 'PianoWorkbench'
    sys_version = ''

    def setup(self):
        self.request.settimeout(25)
        super().setup()

    def log_message(self, *_):
        # OAuth 回调 URL 含授权码。
        pass

    def respond(self, status, body=b'', mime='text/plain', headers=()):
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.security_headers()
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def security_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' https://*.zhimg.com; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")

    def json(self, data, status=200, headers=()):
        self.respond(status, json.dumps(browser_json(data), ensure_ascii=False).encode(),
                     'application/json', headers)

    def redirect(self, location, *headers):
        self.respond(303, headers=[('Location', location), *headers])

    def cookie(self, name, value, age, secure=False):
        tls = '; Secure' if secure or self.server.settings.origin.startswith('https://') else ''
        return ('Set-Cookie', f'{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={age}{tls}')

    def cookie_value(self, name):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
        except CookieError:
            return ''
        return cookies[name].value if name in cookies else ''

    def failure(self, error):
        self.json({'error': str(error)}, error.status)

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        try:
            if path == '/healthz':
                self.json({'status': 'ok'})
            elif path in ASSETS:
                file, mime = ASSETS[path]
                self.respond(200, (STATIC / file).read_bytes(), mime)
            elif path == '/api/session':
                session = self.server.sessions.get(self.cookie_value('pw_user'))
                owner = self.server.sessions.get(self.cookie_value('pw_owner'))
                self.json({'user': session['profile'] if session else None, 'owner': owner == 'owner',
                           'oauth': self.server.settings.oauth_enabled,
                           'ownerConfigured': len(self.server.settings.owner_password) >= 20})
            elif path == '/auth/zhihu/start':
                self.start_oauth()
            elif path == CALLBACK:
                self.finish_oauth(parse_qs(url.query))
            else:
                raise Problem(404, '未找到该页面。')
        except Problem as exc:
            self.failure(exc)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def start_oauth(self):
        settings = self.server.settings
        if not settings.oauth_enabled:
            self.redirect('/?login=unconfigured#profile')
            return
        self.server.throttle()
        state = secrets.token_urlsafe(32)
        self.server.sessions.get(self.cookie_value('pw_state'), consume=True)
        flow = self.server.sessions.put(state, 480)
        params = urlencode({'app_id': settings.app_id, 'redirect_uri': settings.redirect,
                            'response_type': 'code', 'state': state})
        self.redirect(OPEN_API + '/authorize?' + params, self.cookie('pw_state', flow, 480, True))

    def finish_oauth(self, params):
        settings = self.server.settings
        clear = self.cookie('pw_state', '', 0, True)
        expected = self.server.sessions.get(self.cookie_value('pw_state'), consume=True)
        returned = params.get('state', [''])
        code = params.get('authorization_code', params.get('code', ['']))
        if (not settings.oauth_enabled or not expected or len(returned) != 1 or
                not returned[0].isascii() or not secrets.compare_digest(expected, returned[0])):
            self.redirect('/?login=state#profile', clear)
            return
        if 'error' in params or len(code) != 1 or not code[0] or len(code[0]) > 2048:
            self.redirect('/?login=cancelled#profile', clear)
            return
        try:
            token, age, profile = self.server.gateway.exchange(settings.app_id, settings.app_key,
                                                               settings.redirect, code[0])
            identifier = self.server.sessions.put({'token': token, 'profile': profile}, age)
        except Problem:
            self.redirect('/?login=failed#profile', clear)
            return
        self.server.sessions.get(self.cookie_value('pw_user'), consume=True)
        self.redirect('/#profile', clear, self.cookie('pw_user', identifier, age, True))

    def length(self, limit):
        values = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(values) != 1 or not values[0].isdigit() or len(values[0]) > 10:
            raise Problem(411, '请求需要有效的数据长度。')
        size = int(values[0])
        if size > limit:
            raise Problem(413, '文件或输入超出大小限制。')
        return size

    def payload(self):
        if self.headers.get_content_type() != 'application/json':
            raise Problem(415, '请使用 JSON 请求。')
        try:
            value = json.loads(self.rfile.read(self.length(256 * 1024)))
        except (ValueError, UnicodeError):
            raise Problem(400, '无效的请求。') from None
        if not isinstance(value, dict):
            raise Problem(400, '无效的请求。')
        return value

    def same_origin(self):
        actual = self.headers.get('Origin', '')
        bind, port = self.server.server_address[:2]
        allowed = {self.server.settings.origin} - {''}
        if bind in ('127.0.0.1', '::1'):
            allowed.update((f'http://127.0.0.1:{port}', f'http://localhost:{port}'))
        if actual not in allowed:
            raise Problem(403, '请求来源与工作台地址不匹配。')

    def do_POST(self):
        try:
            self.same_origin()
            self.server.throttle()
            if not self.server.slots.acquire(blocking=False):
                raise Problem(503, '知乎请求较多，请稍后重试。')
            try:
                self.dispatch_post(urlsplit(self.path))
            finally:
                self.server.slots.release()
        except Problem as exc:
            self.failure(exc)
        except TimeoutError:
            self.failure(Problem(408, '请求数据接收超时。'))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def dispatch_post(self, url):
        path = url.path
        action = path.rpartition('/')[2]
        sessions = self.server.sessions
        gateway = self.server.gateway
        if path == '/api/owner/upload':
            self.require_owner()
            self.json(self.upload(parse_qs(url.query)))
            return
        params = self.payload()
        if path == '/auth/owner':
            self.server.throttle(owner_login=True)
            password = self.server.settings.owner_password
            entered = params.get('password')
            if not isinstance(entered, str) or len(password) < 20 or not secrets.compare_digest(
                    entered.encode('utf-8', 'replace'), password.encode('utf-8')):
                raise Problem(403, '未配置工作区口令，或口令不正确。')
            sessions.get(self.cookie_value('pw_owner'), consume=True)
            key = sessions.put('owner', 3600)
            self.json({'ok': True}, headers=[self.cookie('pw_owner', key, 3600)])
        elif path == '/auth/logout':
            names = ('pw_owner',) if params.get('owner') is True else ('pw_user', 'pw_state', 'pw_owner')
            for name in names:
                sessions.get(self.cookie_value(name), consume=True)
            self.json({'ok': True}, headers=[self.cookie(name, '', 0) for name in names])
        elif path == '/api/answer':
            self.answer(params)
        elif path.startswith('/api/discover/'):
            self.json(gateway.public(action, params))
        elif path.startswith('/api/owner/'):
            self.require_owner()
            self.json(gateway.owner(action, params))
        elif path.startswith('/api/user/'):
            key = self.cookie_value('pw_user')
            session = sessions.get(key)
            if not session:
                raise Problem(401, '请先登录知乎。')
            try:
                self.json(gateway.user_data(action, session['token'], params))
            except Problem as exc:
                if exc.status == 403:
                    sessions.get(key, consume=True)
                    raise Problem(401, '知乎授权或接口权限已失效，请重新登录或联系部署者。') from None
                raise
        else:
            raise Problem(404, '未找到该功能。')

    def require_owner(self):
        if self.server.sessions.get(self.cookie_value('pw_owner')) != 'owner':
            raise Problem(403, '此功能使用部署者账户，请先解锁工作区。')

    def upload(self, params):
        size = self.length(MAX_FILE)
        if size < 1:
            raise Problem(400, '请选择非空文件。')
        name = params.get('name', [''])[0]
        if (not name or len(name) > 180 or name in ('.', '..') or name.rstrip(' .') != name or
                any(ch in '/\\:<>|?*"' or ord(ch) < 32 for ch in name)):
            raise Problem(400, '文件名无效。')
        with TemporaryDirectory(prefix='pianowb-zhihu-') as folder:
            path = Path(folder) / name
            if path.is_reserved():
                raise Problem(400, '文件名无效。')
            with path.open('xb') as dest:
                while size:
                    chunk = self.rfile.read(min(size, 1024 * 1024))
                    if not chunk:
                        raise Problem(400, '文件上传未完成。')
                    dest.write(chunk)
                    size -= len(chunk)
            return self.server.gateway.upload(path, params.get('base', [''])[0])

    def answer(self, params):
        process = self.server.gateway.answer(params)
        self.close_connection = True
        done = False
        try:
            self.send_response(200)
            self.security_headers()
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            for line in process.stdout:
                if line.startswith(b':'):
                    self.wfile.write(b': keep-alive\n\n')
                    self.wfile.flush()
                    continue
                if not line.startswith(b'data:'):
                    continue
                body = line[5:].strip()
                if body == b'[DONE]':
                    self.event({'done': True})
                    done = True
                    break
                try:
                    frame = json.loads(body)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(frame, dict):
                    continue
                if frame.get('error'):
                    break
                for choice in frame.get('choices') or []:
                    chunk = (choice.get('delta') or {}).get('content')
                    if isinstance(chunk, str):
                        self.event({'text': chunk})
            if not done:
                self.event({'error': '直答连接已中断，或当前凭证没有直答权限。'})
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()

    def event(self, data):
        self.wfile.write(b'data: ' + json.dumps(data, ensure_ascii=False).encode() + b'\n\n')
        self.wfile.flush()


def open_workspace(query='', section='discover'):
    remote = os.getenv('PIANOWORKBENCH_WEB_URL')
    if not remote:
        # 桌面程序退出时由系统关闭监听。需要 HTTPS 回调的部署使用独立服务。
        if not getattr(open_workspace, 'server', None):
            settings = Settings(redirect='', web_origin='')
            server = WebServer(('127.0.0.1', 0), settings)
            Thread(target=server.serve_forever, daemon=True).start()
            open_workspace.server = server
        remote = f'http://127.0.0.1:{open_workspace.server.server_port}/'
    url = urlsplit(remote)
    if url.scheme not in ('http', 'https') or not url.hostname or url.username:
        raise ValueError('Invalid workspace URL')
    target_section = section if section in ('discover', 'hot', 'answer', 'library', 'creator', 'profile') else 'discover'
    if query:
        params = dict(parse_qsl(url.query, keep_blank_values=True))
        params['q'] = query[:400]
        url = url._replace(query=urlencode(params), fragment=target_section)
    elif target_section != 'discover':
        url = url._replace(fragment=target_section)
    return webbrowser.open(urlunsplit(url))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default=os.getenv('HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.getenv('PORT', '8765')))
    args = parser.parse_args()
    with WebServer((args.host, args.port)) as server:
        print(f'PianoWorkbench · http://{args.host}:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
