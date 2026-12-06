"""知乎 CLI 与黑客松 OAuth 的服务端适配器。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

OPEN_API = 'https://openapi.zhihu.com'
DEVELOPER_API = 'https://developer.zhihu.com'
USER_ENDPOINTS = {
    'contents': '/api/v1/user/contents',
    'followees': '/api/v1/user/followees',
    'recent': '/api/v1/user/collections',
    'folders': '/api/v1/user/favlists',
    'folder': '/api/v1/user/favlist_contents',
}
MODELS = ('zhida-fast-1p5', 'zhida-thinking-1p5', 'zhida-agent')
MAX_FILE = 100 * 1024 * 1024


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def status_for(code):
    return {
        '10001': 400, 'INVALID_ARGUMENT': 400, '20001': 403, 'AUTH_REQUIRED': 403,
        'PERMISSION_DENIED': 403, '30001': 429, '30002': 429, '30003': 429,
    }.get(str(code), 502)


def check_result(value):
    if not isinstance(value, dict):
        raise Problem(502, '知乎接口响应格式异常。')
    error = value.get('error')
    code = value.get('Code', value.get('code'))
    if value.get('ok') is False or error or code not in (None, 0, '0', 20000, '20000'):
        if isinstance(error, dict):
            code = error.get('upstream_code') or error.get('code') or code
        status = status_for(code)
        messages = {
            400: '知乎接口拒绝了此参数或内容不适用。',
            403: '知乎凭证失效或当前应用未取得该接口权限。',
            429: '知乎接口已达到调用频率或额度上限。',
        }
        label = str(code) if re.fullmatch(r'[A-Za-z0-9_]{1,40}', str(code)) else ''
        message = ('知乎接口暂时无法连接，可重试或打开知乎网页。' if label == 'NETWORK_ERROR'
                   else messages.get(status, '知乎接口调用失败。'))
        raise Problem(status, message + (f'（{label}）' if label else ''))
    return value


def pick(data, name, options, default):
    value = data.get(name, default)
    if value not in options:
        raise Problem(400, '请选择支持的选项。')
    return value


def field(data, name, label, maximum=400):
    value = data.get(name, '')
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or '\0' in value:
        raise Problem(400, f'请填写有效的{label}（最多 {maximum} 字）。')
    return value.strip()


def integer(value, *, positive=False):
    text = str(value)
    if not re.fullmatch('[0-9]{1,19}', text) or not int(positive) <= int(text) < 2**63:
        raise Problem(400, '标识或分页参数无效。')
    return text


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Gateway:
    def __init__(self, cli=None, secret=None, opener=None):
        local = Path(os.getenv('ZHIHU_CLI_HOME') or Path(os.getenv('LOCALAPPDATA', '')) / 'ZhihuCLI')
        windows = local / 'current' / 'zhihu-cli.exe'
        self.cli = cli or os.getenv('ZHIHU_CLI_BIN') or (str(windows) if windows.is_file() else shutil.which('zhihu-cli'))
        self.secret = secret if secret is not None else os.getenv('ZHIHU_ACCESS_SECRET', '')
        self.opener = opener or build_opener(NoRedirect())

    def command(self, args):
        if not self.cli:
            raise Problem(503, '服务端尚未安装知乎 CLI。')
        return [self.cli, *args]

    def call(self, *args, timeout=30):
        env = None
        if self.secret and os.getenv('ZHIHU_ACCESS_SECRET') != self.secret:
            env = {**os.environ, 'ZHIHU_ACCESS_SECRET': self.secret}
        try:
            result = subprocess.run(self.command(args), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=timeout, env=env,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise Problem(504, '知乎请求超时。若刚提交上传，请先查看知识库。') from None
        except OSError:
            raise Problem(503, '无法启动服务端知乎 CLI。') from None
        try:
            body = check_result(json.loads(result.stdout))
        except (ValueError, UnicodeError):
            raise Problem(502, '知乎 CLI 返回了无效结果。') from None
        if result.returncode:
            raise Problem(502, '知乎 CLI 调用失败。')
        return body

    def answer(self, params):
        query = field(params, 'query', '问题', 1500)
        model = pick(params, 'model', MODELS, MODELS[0])
        command = self.command(('answer', f'--query={query}', f'--model={model}',
                                '--stream', '--output=sse', '--timeout=85s'))
        env = None
        if self.secret and os.getenv('ZHIHU_ACCESS_SECRET') != self.secret:
            env = {**os.environ, 'ZHIHU_ACCESS_SECRET': self.secret}
        try:
            return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError:
            raise Problem(503, '无法启动知乎直答。') from None

    def public(self, action, params):
        if action == 'hot':
            return self.call('hot', '--limit=20')
        if action in ('zhihu', 'global'):
            query = field(params, 'query', '检索词')
            return self.call('search', action, f'--query={query}', '--count=8')
        raise Problem(404, '未找到该功能。')

    def owner(self, action, params):
        offset = f"--offset={integer(params.get('offset', '0'))}"
        if action == 'bases':
            return self.call('knowledge', 'bases', '--scope=all')
        if action == 'items':
            base = integer(params.get('base', ''), positive=True)
            cursor = params.get('cursor', '')
            flags = [f"--cursor={field(params, 'cursor', '分页游标', 4096)}"] if cursor else []
            return self.call('knowledge', 'items', f'--base-id={base}', *flags, '--limit=12')
        if action == 'rag':
            query = field(params, 'query', '检索词')
            base = params.get('base')
            scope = f'--base-id={integer(base, positive=True)}' if base else '--scope=personal'
            return self.call('knowledge', 'search', f'--query={query}', scope, '--limit=8')
        if action == 'stats':
            return self.call('me', 'stats', '--type=all')
        if action in ('content', 'comments', 'content-stats'):
            url = field(params, 'url', '知乎作品链接', 2000)
            flags = (offset, '--limit=12') if action == 'comments' else ()
            return self.call('me', action, f'--content-url={url}', *flags)
        raise Problem(404, '未找到该功能。')

    def upload(self, path, base):
        flags = [f'--base-id={integer(base, positive=True)}'] if base else []
        return self.call('knowledge', 'upload', f'--file={path}', *flags, '--timeout=200s', timeout=210)

    def http(self, url, headers, form=None):
        body = urlencode(form).encode() if form is not None else None
        request = Request(url, data=body, headers={'Accept': 'application/json', **headers})
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read(5 * 1024 * 1024 + 1)
        except HTTPError as exc:
            status = 403 if exc.code in (401, 403) else 429 if exc.code == 429 else 502
            raise Problem(status, '知乎拒绝了请求，请检查凭证、接口权限和回调设置。') from None
        except (URLError, TimeoutError, OSError):
            raise Problem(502, '无法连接知乎开放平台。') from None
        if len(raw) <= 5 * 1024 * 1024:
            try:
                return check_result(json.loads(raw))
            except (ValueError, UnicodeError):
                pass
        raise Problem(502, '知乎接口响应格式异常。')

    def exchange(self, app_id, key, redirect, code):
        response = self.http(OPEN_API + '/access_token', {
            'Content-Type': 'application/x-www-form-urlencoded',
        }, {'app_id': app_id, 'app_key': key, 'redirect_uri': redirect,
            'grant_type': 'authorization_code', 'code': code})
        token_data = response.get('data', response.get('Data', response))
        if not isinstance(token_data, dict):
            raise Problem(502, '知乎没有返回可用的授权凭证。')
        token = token_data.get('access_token')
        expiry = token_data.get('expires_in')
        if (not isinstance(token, str) or not token or not token.isascii() or
                any(ch.isspace() for ch in token) or not str(expiry).isdigit() or int(expiry) <= 0):
            raise Problem(502, '知乎没有返回可用的授权凭证。')
        profile = self.http(OPEN_API + '/user', {'Authorization': 'Bearer ' + token})
        data = profile.get('data', profile.get('Data', profile))
        if not isinstance(data, dict) or not (data.get('uid') or data.get('hash_id')):
            raise Problem(502, '未取得有效的知乎用户信息。')
        public = {key: str(data.get(key) or '') for key in
                  ('fullname', 'headline', 'description', 'avatar_path', 'hash_id', 'uid')}
        return token, min(8 * 3600, int(expiry)), public

    def user_data(self, action, token, params):
        if not self.secret:
            raise Problem(503, '当前可查看基本资料。加载关注、创作或收藏需要服务端配置开放平台 Access Secret。')
        if action not in USER_ENDPOINTS:
            raise Problem(404, '未找到该用户列表。')
        query = {'Limit': 12}
        if action in ('contents', 'followees', 'folder'):
            query['Offset'] = integer(params.get('offset', '0'))
        if action == 'contents':
            query['ContentType'] = 'all'
        if action == 'folder':
            query['FavlistUrlToken'] = integer(params.get('folder', ''), positive=True)
        return self.http(DEVELOPER_API + USER_ENDPOINTS[action] + '?' + urlencode(query), {
            'Authorization': 'Bearer ' + self.secret,
            'X-OAuth-Token': token,
            'X-Request-Timestamp': str(int(time.time())),
            'Content-Type': 'application/json',
        })
