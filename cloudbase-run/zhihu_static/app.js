'use strict';

const $ = id => document.getElementById(id);
const sections = ['discover', 'hot', 'answer', 'profile', 'library', 'creator'];
const dataOf = result => result.Data ?? result.data ?? result;
const itemsOf = data => Array.isArray(data) ? data : Array.isArray(data.Items) ? data.Items : [];
let session = {user: null, oauth: false, owner: false, ownerConfigured: false};
let profileLoaded = false;
let profileVersion = 0;
let ownerVersion = 0;
let answerController;
let latestSearch = 0;
let hot = [];
let snapshots = [];
try { snapshots = JSON.parse(localStorage.getItem('pianoHot') || '[]'); } catch {}
if (!Array.isArray(snapshots)) snapshots = [];

function element(tag, value, name) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (name) node.className = name;
  return node;
}

function button(text, click) {
  const node = element('button', text, 'quiet');
  node.type = 'button';
  node.addEventListener('click', click);
  return node;
}

function formValues(form) {
  return Object.fromEntries(new FormData(form));
}

function show(container, text, error = false) {
  container.replaceChildren(element('p', text, error ? 'error' : ''));
}

function showLoading(container, label = '正在加载…', count = 3) {
  const nodes = [element('p', label, 'visually-hidden')];
  for (let i = 0; i < count; i++) {
    const cardNode = element('div', undefined, 'skeleton-card');
    cardNode.setAttribute('aria-hidden', 'true');
    cardNode.append(
      element('div', undefined, 'skeleton-line title'),
      element('div', undefined, 'skeleton-line'),
      element('div', undefined, 'skeleton-line short')
    );
    nodes.push(cardNode);
  }
  container.replaceChildren(...nodes);
}

async function api(path, values, signal) {
  const options = values === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(values), signal
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path.startsWith('/api/user/') && session.user) {
      refreshSession().catch(() => {});
    }
    throw new Error(result.error || '请求失败。');
  }
  return result;
}

function httpsUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' && !url.username && !url.password) return url;
  } catch {}
  return null;
}

function avatar(url, name) {
  const src = httpsUrl(url);
  const initial = element('span', [...(name || '知')][0], 'avatar');
  initial.setAttribute('aria-hidden', 'true');
  if (!src || !src.hostname.endsWith('.zhimg.com')) return initial;
  const image = element('img', undefined, 'avatar');
  image.src = src.href;
  image.alt = '';
  image.loading = 'lazy';
  image.addEventListener('error', () => image.replaceWith(initial), {once: true});
  return image;
}

function text(value) {
  if (value === undefined || value === null) return '';
  if (Array.isArray(value)) return value.map(text).filter(Boolean).join('\n\n');
  if (typeof value === 'object') return '';
  return String(value).replace(/<br\s*\/?>|<\/p>/gi, '\n').replace(/<[^>]*>/g, '').trim();
}

function card(row, extra) {
  const item = element('article', undefined, 'result');
  const title = text(row.Title || row.Fullname || row.Name || row.FileName || row.ContentType || '知乎内容');
  const heading = element('h3');
  const url = httpsUrl(row.Url || row.OriginUrl || row.URL);
  if (url) {
    const link = element('a', title);
    link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    heading.append(link);
  } else heading.textContent = title;
  if (row.AvatarUrl) item.append(avatar(row.AvatarUrl, title));
  item.append(heading);
  const metadata = [row.AuthorName || row.Author?.Name,
    (row.VoteUpCount ?? row.LikeCount) !== undefined ? '赞 ' + (row.VoteUpCount ?? row.LikeCount) : '',
    row.FollowerCount !== undefined ? '关注者 ' + row.FollowerCount : ''].filter(Boolean);
  if (metadata.length) item.append(element('p', metadata.join(' · '), 'meta'));
  const detail = text(row.Summary || row.Abstract || row.ContentText ||
                      row.Headline || row.Description || row.Content);
  if (detail) item.append(element('p', detail.slice(0, 520) + (detail.length > 520 ? '…' : '')));
  if (extra) extra(item, row, title);
  return item;
}

function syncNavIndicator() {
  const indicator = $('nav-indicator');
  const active = document.querySelector('nav a[aria-current="page"]');
  if (!indicator) return;
  if (!active) {
    indicator.style.opacity = '0';
    return;
  }
  indicator.style.width = active.offsetWidth + 'px';
  indicator.style.transform = `translateX(${active.offsetLeft}px)`;
  indicator.style.opacity = '1';
}

function chooseTab() {
  const name = location.hash.slice(1);
  const current = sections.includes(name) ? name : 'discover';
  sections.forEach(section => { $(section).hidden = section !== current; });
  document.querySelectorAll('nav a').forEach(link => {
    if (link.hash === '#' + current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  requestAnimationFrame(syncNavIndicator);
  if (current === 'profile' && session.user && !profileLoaded) {
    profileLoaded = true;
    for (const list of ['followees', 'contents', 'recent', 'folders']) loadProfile(list);
  }
  if (current === 'hot' && !$('hot-list').childElementCount) loadHot();
}
window.addEventListener('hashchange', chooseTab);
window.addEventListener('resize', syncNavIndicator);

function askAbout(topic) {
  $('question').value = topic;
  location.hash = 'answer';
  chooseTab();
  $('question').focus();
}

async function search(form) {
  const {query, mode} = formValues(form);
  const revision = ++latestSearch;
  const guide = $('discover-guide');
  if (guide) guide.hidden = true;
  const area = $('search-results');
  area.replaceChildren();
  const providers = mode === 'compare' ? ['zhihu', 'global'] : [mode];
  await Promise.all(providers.map(async provider => {
    const column = element('div');
    const title = element('h2', provider === 'zhihu' ? '知乎社区经验' : '全网参考资料');
    const list = element('div');
    column.append(title, list);
    area.append(column);
    showLoading(list, '正在检索…', 3);
    try {
      const result = await api('/api/discover/' + provider, {query});
      if (revision !== latestSearch) return;
      const rows = itemsOf(dataOf(result));
      if (!rows.length) return show(list, '没有检索到匹配内容。');
      list.replaceChildren(...rows.map(row => card(row, (node, _, topic) => {
        node.append(button('用直答了解', () => askAbout(topic)));
      })));
    } catch (err) {
      if (revision !== latestSearch) return;
      show(list, err.message, true);
      list.append(button('重试', () => $('search').requestSubmit()));
      if (provider === 'zhihu') {
        const link = element('a', '打开知乎网页搜索 ↗', 'search-fallback');
        link.href = 'https://www.zhihu.com/search?' + new URLSearchParams({type: 'content', q: query});
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        list.append(link);
      }
    }
  }));
}

$('search').addEventListener('submit', event => { event.preventDefault(); search(event.currentTarget); });
document.querySelectorAll('[data-query]').forEach(node => node.addEventListener('click', () => {
  $('search-query').value = node.dataset.query;
  $('search').requestSubmit();
}));

function renderHot() {
  const key = $('snapshot').value;
  const rows = key ? snapshots.find(row => row.at === key)?.rows || [] : hot;
  const filter = $('hot-filter').value.trim().toLowerCase();
  const filtered = rows.filter(row => (row.Title + ' ' + row.Summary).toLowerCase().includes(filter));
  const list = $('hot-list');
  if (!filtered.length) return show(list, '没有匹配的热榜议题。');
  list.replaceChildren(...filtered.map(row => card(row, (node, _, title) => {
    node.append(button('对照资料', () => {
      $('search-query').value = title;
      location.hash = 'discover';
      $('search').requestSubmit();
    }));
  })));
}

async function loadHot() {
  const control = $('reload-hot');
  const list = $('hot-list');
  control.disabled = true;
  showLoading(list, '正在读取热榜…', 4);
  try {
    hot = itemsOf(dataOf(await api('/api/discover/hot', {})));
    if (hot.length && JSON.stringify(hot) !== JSON.stringify(snapshots[0]?.rows)) {
      snapshots = [{at: new Date().toISOString(), rows: hot}, ...snapshots].slice(0, 7);
      try { localStorage.setItem('pianoHot', JSON.stringify(snapshots)); } catch {}
    }
    loadSnapshots();
    renderHot();
  } catch (err) {
    loadSnapshots();
    show(list, err.message, true);
  } finally { control.disabled = false; }
}

function loadSnapshots() {
  $('snapshot').replaceChildren(new Option('最新', ''), ...snapshots.map(row =>
    new Option(new Date(row.at).toLocaleString('zh-CN'), row.at)));
}
$('reload-hot').addEventListener('click', loadHot);
$('snapshot').addEventListener('change', renderHot);
$('hot-filter').addEventListener('input', renderHot);

$('ask').addEventListener('submit', async event => {
  event.preventDefault();
  if (answerController) return;
  const form = event.currentTarget;
  const submit = form.querySelector('[type=submit], button:not([type])');
  const target = $('answer-text');
  const status = $('answer-status');
  answerController = new AbortController();
  submit.disabled = true;
  $('stop-answer').hidden = false;
  target.hidden = true;
  target.classList.add('streaming');
  target.replaceChildren();
  status.textContent = '知乎直答正在检索…';
  try {
    const response = await fetch('/api/answer', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(formValues(form)), signal: answerController.signal});
    if (!response.ok) throw new Error((await response.json()).error || '知乎直答失败。');
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '';
    let done = false;
    while (!done) {
      const packet = await reader.read();
      if (packet.done) break;
      pending += packet.value;
      const frames = pending.split('\n\n');
      pending = frames.pop();
      for (const frame of frames) {
        if (!frame.startsWith('data: ')) continue;
        const data = JSON.parse(frame.slice(6));
        if (data.error) throw new Error(data.error);
        if (data.text) {
          target.hidden = false;
          status.textContent = '正在生成答案…';
          target.append(document.createTextNode(data.text));
        }
        done ||= Boolean(data.done);
      }
    }
    if (!done) throw new Error('直答连接在完成前断开。');
    status.textContent = target.hidden ? '知乎直答未返回可展示的正文。' : '知乎直答已完成。';
  } catch (err) { status.textContent = err.name === 'AbortError' ? '已停止接收。' : err.message; }
  finally {
    answerController = undefined;
    submit.disabled = false;
    $('stop-answer').hidden = true;
    target.classList.remove('streaming');
  }
});
$('stop-answer').addEventListener('click', () => answerController?.abort());

const loginErrors = {
  unconfigured: '部署者尚未配置完整的知乎 OAuth AppKey 和 HTTPS 回调。',
  state: '知乎回调未通过 state 验证。请重新登录，或确认知乎开放平台是否支持回传 state。',
  cancelled: '此次知乎授权已取消。',
  failed: '无法完成知乎授权。请核对 AppKey、登记回调和应用权限。'
};

async function refreshSession() {
  const previous = session.user;
  const wasOwner = session.owner;
  session = await api('/api/session');
  if (wasOwner !== session.owner) ++ownerVersion;
  const user = session.user;
  if (user?.uid !== previous?.uid || user?.hash_id !== previous?.hash_id) {
    profileLoaded = false;
    ++profileVersion;
    for (const id of ['followees', 'contents', 'recent', 'folders', 'folder']) $(id).replaceChildren();
    $('folder-pane').hidden = true;
    ++folderVersion;
  }
  const account = $('account');
  const heading = $('profile-heading');
  const loginError = new URLSearchParams(location.search).get('login');
  $('login-notice').textContent = loginErrors[loginError] || '';
  $('profile-data').hidden = !user;
  if (user) {
    const name = user.fullname || '知乎用户';
    account.href = '#profile';
    account.replaceChildren(avatar(user.avatar_path, name), element('span', name));
    const info = element('div');
    info.append(element('h1', name));
    if (user.headline) info.append(element('p', user.headline));
    if (user.description && user.description !== user.headline) info.append(element('p', user.description));
    heading.replaceChildren(avatar(user.avatar_path, name), info, button('退出登录', logout));
  } else {
    account.href = session.oauth ? '/auth/zhihu/start' : '#profile';
    account.textContent = '知乎登录';
    const link = element('a', '前往知乎授权');
    link.href = '/auth/zhihu/start';
    heading.replaceChildren(element('h1', '知乎账户'));
    if (session.oauth) heading.append(link);
    if (!session.oauth && !loginError) $('login-notice').textContent = loginErrors.unconfigured;
    if (previous) $('login-notice').textContent = '知乎会话已离开，请重新登录。';
  }
  ownerPanels();
  chooseTab();
}

async function logout() {
  try {
    await api('/auth/logout', {});
    history.replaceState(null, '', '/#profile');
    await refreshSession();
  } catch (err) { $('login-notice').textContent = err.message; }
}

let folderVersion = 0;
async function loadProfile(kind, offset = '0', folder = '', version = folderVersion) {
  const list = $(kind);
  const profileAtStart = profileVersion;
  const append = offset !== '0';
  if (!append) showLoading(list, '正在读取…', 2);
  try {
    const result = dataOf(await api('/api/user/' + kind, {offset, folder}));
    if (!session.user || profileAtStart !== profileVersion || (kind === 'folder' && version !== folderVersion)) return;
    const rows = itemsOf(result);
    if (!append) list.replaceChildren();
    list.append(...rows.map(row => card(row, kind === 'folders' && row.UrlToken ? (node, record) => {
      node.append(button('查看收藏夹', () => {
        $('folder-pane').hidden = false;
        loadProfile('folder', '0', String(record.UrlToken), ++folderVersion);
      }));
    } : null)));
    const next = result.Paging?.NextOffset;
    if (result.Paging?.IsEnd === false && advances(next, offset)) {
      list.append(more(() => loadProfile(kind, String(next), folder, version)));
    } else if (!list.childElementCount) show(list, '暂无可展示的内容。');
  } catch (err) {
    if (profileAtStart !== profileVersion || (kind === 'folder' && version !== folderVersion)) return;
    if (append) list.append(element('p', err.message, 'error'), more(() => loadProfile(kind, offset, folder, version)));
    else show(list, err.message, true);
  }
}

function advances(next, previous) {
  const value = String(next);
  return /^[0-9]{1,19}$/.test(value) && BigInt(value) > BigInt(previous);
}

function more(load) {
  const control = button('加载更多', () => { control.remove(); load(); });
  return control;
}

function ownerPanels() {
  document.querySelectorAll('.owner-panel').forEach(node => { node.hidden = !session.owner; });
  for (const gate of document.querySelectorAll('.owner-gate')) {
    gate.replaceChildren();
    if (session.owner) {
      gate.append(button('锁定工作区', async () => {
        try { await api('/auth/logout', {owner: true}); await refreshSession(); }
        catch (err) { gate.append(element('p', err.message, 'error')); }
      }));
      continue;
    }
    if (!session.ownerConfigured) {
      show(gate, '部署者设置工作区口令后，可使用本人创作和知识库。');
      continue;
    }
    const form = element('form', undefined, 'query search-card');
    const input = element('input');
    input.type = 'password';
    input.name = 'password';
    input.autocomplete = 'current-password';
    input.setAttribute('aria-label', '工作区口令');
    input.placeholder = '部署者工作区口令';
    input.required = true;
    const submit = element('button', '解锁');
    const status = element('p', '', 'error');
    status.setAttribute('role', 'status');
    form.append(input, submit);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      submit.disabled = true;
      try { await api('/auth/owner', {password: input.value}); await refreshSession(); }
      catch (err) { status.textContent = err.message; }
      finally { input.value = ''; submit.disabled = false; }
    });
    gate.append(form, status);
  }
  if (!session.owner) {
    for (const id of ['kb-items', 'rag-results', 'upload-status', 'creator-results']) $(id).replaceChildren();
    $('base').replaceChildren(new Option('个人知识库范围', ''));
  }
}

$('load-bases').addEventListener('click', async () => {
  const select = $('base');
  const ownerAtStart = ownerVersion;
  showLoading($('kb-items'), '正在加载知识库…', 2);
  try {
    const rows = itemsOf(dataOf(await api('/api/owner/bases', {})));
    if (!session.owner || ownerAtStart !== ownerVersion) return;
    select.replaceChildren(new Option('个人知识库范围', ''), ...rows.filter(row => row.KnowledgeBaseID).map(row =>
      new Option(row.Name || String(row.KnowledgeBaseID), String(row.KnowledgeBaseID))));
    show($('kb-items'), rows.length ? '选择知识库后可浏览内容或限定检索范围。' : '当前账户暂无可用知识库。');
  } catch (err) { show($('kb-items'), err.message, true); }
});

let kbRevision = 0;
async function knowledgeItems(base, cursor, version) {
  const list = $('kb-items');
  const ownerAtStart = ownerVersion;
  if (!base) return show(list, '请先加载并选择知识库。');
  if (!cursor) showLoading(list, '正在读取知识库…', 2);
  try {
    const data = dataOf(await api('/api/owner/items', {base, cursor}));
    if (!session.owner || ownerAtStart !== ownerVersion || version !== kbRevision || base !== $('base').value) return;
    if (!cursor) list.replaceChildren();
    list.append(...itemsOf(data).map(row => card(row)));
    if (data.HasMore && data.NextCursor && data.NextCursor !== cursor) {
      list.append(more(() => knowledgeItems(base, data.NextCursor, version)));
    } else if (!list.childElementCount) show(list, '知识库中暂无内容。');
  } catch (err) {
    if (version !== kbRevision) return;
    if (cursor) list.append(element('p', err.message, 'error'), more(() => knowledgeItems(base, cursor, version)));
    else show(list, err.message, true);
  }
}
$('base').addEventListener('change', () => { ++kbRevision; $('kb-items').replaceChildren(); });
$('load-items').addEventListener('click', () => knowledgeItems($('base').value, '', ++kbRevision));

$('rag').addEventListener('submit', async event => {
  event.preventDefault();
  const list = $('rag-results');
  const ownerAtStart = ownerVersion;
  showLoading(list, '正在检索相关片段…', 2);
  try {
    const data = dataOf(await api('/api/owner/rag', {query: $('rag-query').value, base: $('base').value}));
    if (!session.owner || ownerAtStart !== ownerVersion) return;
    const rows = itemsOf(data);
    if (!rows.length) return show(list, '没有检索到相关片段。');
    list.replaceChildren(...rows.map(row => card({...row, Content: undefined}, node => {
      for (const chunk of Array.isArray(row.Content) ? row.Content : []) {
        if (typeof chunk === 'string') node.append(element('div', chunk, 'reading'));
      }
    })));
  } catch (err) { show(list, err.message, true); }
});

$('upload').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const file = $('file').files[0];
  const status = $('upload-status');
  const ownerAtStart = ownerVersion;
  if (!file || file.size > 100 * 1024 * 1024 || !file.size) {
    status.textContent = '请选择非空文件，最大 100 MiB。';
    return;
  }
  const control = form.querySelector('button');
  control.disabled = true;
  status.textContent = '正在上传。';
  try {
    const query = new URLSearchParams({name: file.name, base: $('base').value});
    const response = await fetch('/api/owner/upload?' + query, {method: 'POST', body: file});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '上传失败。');
    if (!session.owner || ownerAtStart !== ownerVersion) return;
    status.textContent = '已上传 ' + (dataOf(result).FileName || file.name) + '。';
    form.reset();
  } catch (err) { status.textContent = err.message; }
  finally { control.disabled = false; }
});

let creatorRevision = 0;
async function creation(mode, url = '', offset = '0', version = ++creatorRevision) {
  const list = $('creator-results');
  const ownerAtStart = ownerVersion;
  if (offset === '0') showLoading(list, '正在读取创作数据…', 2);
  try {
    const data = dataOf(await api('/api/owner/' + mode, {url, offset}));
    if (!session.owner || ownerAtStart !== ownerVersion || version !== creatorRevision) return;
    if (offset === '0') list.replaceChildren();
    if (mode === 'content') {
      list.append(card(data), element('article', text(data.Body) || '未返回可显示的全文。', 'reading'));
    } else if (mode === 'comments') {
      for (const row of itemsOf(data)) {
        const node = card({Title: '评论', Content: row.Comment?.Content, LikeCount: row.Comment?.LikeCount});
        for (const child of Array.isArray(row.Children) ? row.Children : []) {
          node.append(element('p', '回复：' + text(child.Content ?? child.Comment?.Content)));
        }
        list.append(node);
      }
      const next = data.Paging?.NextOffset;
      if (data.Paging?.IsEnd === false && advances(next, offset)) {
        list.append(more(() => creation(mode, url, String(next), version)));
      } else if (!list.childElementCount) show(list, '暂无评论。');
    } else {
      list.append(element('pre', JSON.stringify(data, null, 2), 'reading'));
    }
  } catch (err) {
    if (version !== creatorRevision) return;
    if (offset === '0') show(list, err.message, true);
    else list.append(element('p', err.message, 'error'), more(() => creation(mode, url, offset, version)));
  }
}
$('account-stats').addEventListener('click', () => creation('stats'));
$('creator-form').addEventListener('submit', event => {
  event.preventDefault();
  const {mode, url} = formValues(event.currentTarget);
  creation(mode, url);
});

chooseTab();
const desktopQuery = new URLSearchParams(location.search).get('q');
if (desktopQuery) {
  const clipped = desktopQuery.slice(0, 400);
  if (location.hash === '#answer') {
    $('question').value = clipped;
    $('question').focus();
  } else {
    $('search-query').value = clipped;
    $('search').requestSubmit();
  }
}
refreshSession().catch(err => { $('login-notice').textContent = err.message; });
