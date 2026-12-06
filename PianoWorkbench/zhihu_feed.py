"""Local Zhihu credential management and non-blocking live content loader for desktop Discover."""
import json
import os
from pathlib import Path
import re
import threading

from zhihu_gateway import Gateway, Problem

KEY_FIELDS = (
    ('ZHIHU_CLI_BIN', '知乎 CLI 路径（可选）', '留空自动查找本机 ZhihuCLI 或 PATH 中的 zhihu-cli'),
    ('ZHIHU_ACCESS_SECRET', '开放平台 Access Secret', '用于 CLI 检索、热榜、直答与知识库'),
    ('ZHIHU_OAUTH_APP_ID', 'OAuth App ID', '默认 200'),
    ('ZHIHU_OAUTH_APP_KEY', 'OAuth AppKey（可选）', '用于网页工作台登录授权'),
    ('ZHIHU_OAUTH_REDIRECT_URI', 'OAuth HTTPS 回调（可选）', '独立部署 HTTPS 回调地址'),
)

CURATED_TOPICS = (
    {
        'tag': '改编思路',
        'title': '流行与影视原曲改编为双手钢琴谱，如何让主旋律清晰不浑浊？',
        'meta': '知乎音乐精选 · 织体与声部层次',
        'summary': '高声部主旋律保持清晰轮廓，左手用分解和弦或八度低音托底；遇到密集和声时优先保留根音、三音与七音，避免中音区堆叠。',
        'query': '钢琴改编如何突出主旋律',
        'url': '',
    },
    {
        'tag': '踏板技巧',
        'title': '怎样区分手指持键延音与右踏板续响，避免和声混在一起？',
        'meta': '知乎钢琴练习 · 音色控制',
        'summary': '手指保留音塑造清晰的内声部线条，右踏板则在换和声的瞬间做「音后踏板」换踏；在瀑布流中浅色键即代表踏板续响。',
        'query': '怎样区分持键和踏板续响',
        'url': '',
    },
    {
        'tag': '跨度适配',
        'title': '手小够不到九度或十度时，钢琴谱怎么优雅转位与琶音化？',
        'meta': '知乎改编经验 · 手型与指法',
        'summary': '在工作台「改编」页设置个人左右手跨度（如八度/七度），自动折返超跨度和弦并保留外声部进行，再结合指法标注练习。',
        'query': '手小弹钢琴九度十度和弦怎么处理',
        'url': '',
    },
    {
        'tag': '节奏训练',
        'title': '双手节奏不对位（如三对二、切分附点）时，有哪些高效拆解步骤？',
        'meta': '知乎乐理直答 · 独立性练习',
        'summary': '先用慢速节拍器对齐共同落拍点，再借助「乐谱与瀑布流」并排视图观察左右手色块的纵向下落关系，逐小节循环攻克。',
        'query': '钢琴双手节奏不同怎么练',
        'url': '',
    },
)


def _strip_html(value):
    if value is None:
        return ''
    if isinstance(value, list):
        return '\n'.join(_strip_html(v) for v in value if v).strip()
    if isinstance(value, dict):
        return ''
    cleaned = re.sub(r'<br\s*/?>|</p>', '\n', str(value), flags=re.I)
    cleaned = re.sub(r'<[^>]*>', '', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def _items_of(payload):
    data = payload.get('Data', payload.get('data', payload)) if isinstance(payload, dict) else payload
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get('Items'), list):
        return data['Items']
    return []


def normalize_items(payload, default_tag='知乎'):
    rows = []
    for raw in _items_of(payload):
        if not isinstance(raw, dict):
            continue
        title = _strip_html(raw.get('Title') or raw.get('Fullname') or raw.get('Name') or raw.get('ContentType'))
        if not title:
            continue
        author = raw.get('AuthorName') or (raw.get('Author') or {}).get('Name') or ''
        votes = raw.get('VoteUpCount', raw.get('LikeCount'))
        parts = []
        if author:
            parts.append(str(author))
        if votes is not None:
            parts.append(f'赞 {votes}')
        summary = _strip_html(
            raw.get('Summary') or raw.get('Abstract') or raw.get('ContentText')
            or raw.get('Headline') or raw.get('Description') or raw.get('Content')
        )
        url = str(raw.get('Url') or raw.get('OriginUrl') or raw.get('URL') or '')
        if url and not url.startswith('https://'):
            url = ''
        rows.append({
            'tag': default_tag,
            'title': title,
            'meta': ' · '.join(parts) if parts else default_tag,
            'summary': (summary[:160] + '…') if len(summary) > 160 else summary,
            'query': title,
            'url': url,
        })
    return rows


def key_file(folder):
    return Path(folder) / 'zhihu_keys.json'


def load_keys(folder):
    path = key_file(folder)
    data = {}
    try:
        raw = json.loads(path.read_text(encoding='utf8'))
        if isinstance(raw, dict):
            for name, _, _ in KEY_FIELDS:
                val = raw.get(name)
                if isinstance(val, str) and val.strip():
                    data[name] = val.strip()
    except (OSError, ValueError, TypeError):
        pass
    return data


def apply_keys(keys):
    for name, _, _ in KEY_FIELDS:
        val = (keys.get(name) or '').strip()
        if val:
            os.environ[name] = val
    # Also refresh running embedded zhihu_web server if already started
    try:
        import zhihu_web
        srv = getattr(zhihu_web.open_workspace, 'server', None)
        if srv is not None:
            srv.gateway = Gateway()
            srv.settings = zhihu_web.Settings(
                redirect=os.getenv('ZHIHU_OAUTH_REDIRECT_URI', ''),
                web_origin=os.getenv('PIANOWORKBENCH_WEB_ORIGIN', ''),
            )
    except Exception:
        pass


def save_keys(folder, keys):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    clean = {name: (keys.get(name) or '').strip() for name, _, _ in KEY_FIELDS if (keys.get(name) or '').strip()}
    path = key_file(folder)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(path)
    apply_keys(clean)
    return clean


def parse_key_file(path):
    """Parse keys from a .json or .env file."""
    text = Path(path).read_text(encoding='utf8')
    allowed = {name for name, _, _ in KEY_FIELDS}
    found = {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                key = str(k).strip().upper()
                if key in allowed and isinstance(v, (str, int)):
                    found[key] = str(v).strip()
            return found
    except ValueError:
        pass
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.replace('export ', '').strip().upper()
        v = v.strip().strip('"').strip("'")
        if k in allowed and v:
            found[k] = v
    return found


def gateway_status():
    gw = Gateway()
    has_cli = bool(gw.cli)
    has_secret = bool(gw.secret)
    if has_cli and has_secret:
        return True, '密钥与 CLI 已就绪'
    if has_cli:
        return True, 'CLI 已连接'
    if has_secret:
        return False, '已导入密钥（待安装知乎 CLI）'
    return False, '未配置密钥'


def fetch_async(kind, query, callback):
    """Fetch live Zhihu content in a background thread and invoke callback(ok, items_or_msg)."""
    def worker():
        try:
            gw = Gateway()
            if kind == 'hot':
                raw = gw.public('hot', {})
                items = normalize_items(raw, default_tag='知乎热榜')
                callback(True, items)
            elif kind == 'zhihu':
                raw = gw.public('zhihu', {'query': query})
                items = normalize_items(raw, default_tag='知乎回答')
                callback(True, items)
            elif kind == 'answer':
                proc = gw.answer({'query': query, 'model': 'zhida-fast-1p5'})
                chunks = []
                try:
                    for line in proc.stdout:
                        if not line.startswith(b'data:'):
                            continue
                        body = line[5:].strip()
                        if body == b'[DONE]':
                            break
                        try:
                            frame = json.loads(body)
                        except (ValueError, UnicodeError):
                            continue
                        for choice in frame.get('choices') or []:
                            delta = (choice.get('delta') or {}).get('content')
                            if isinstance(delta, str):
                                chunks.append(delta)
                        if sum(len(c) for c in chunks) > 1200:
                            break
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
                    proc.stdout.close()
                text = ''.join(chunks).strip()
                if not text:
                    callback(False, '知乎直答未返回正文内容。')
                else:
                    callback(True, [{
                        'tag': '知乎直答',
                        'title': query,
                        'meta': '知乎直答 · AI 乐理与练琴拆解',
                        'summary': text,
                        'query': query,
                        'url': '',
                    }])
            else:
                callback(False, '未知内容源。')
        except Problem as exc:
            callback(False, str(exc))
        except Exception as exc:
            callback(False, f'读取知乎内容失败：{exc}')

    threading.Thread(target=worker, daemon=True).start()
