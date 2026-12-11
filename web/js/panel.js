// 오른쪽 판: 곁 대화(btw) · 파일 · 바뀐 파일(git) · 링크(이 대화에 나온 URL) · 터미널 · GPU 서버
import { h, icon, api, ago, dur, size, toast, toastErr, confirmDlg, modal, lightbox, copyText, LS, $, U, patch } from './util.js';
import { renderMd } from './markdown.js';
import { unifiedView } from './blocks.js';
import { S, on, emit, project } from './state.js';
import { renderTasksTab } from './tasks.js';

let A, panel, tabsEl, bodyEl;
const P = { tab: null, root: null, dir: '', file: null, wide: LS.get('panelWide', false), termId: null };
let term = null;     // 붙어 있는 터미널 {id, x, ws, fit, ro}

const TABS = [
  ['btw', '곁 대화', 'question'],
  ['tasks', '업무', 'map'],
  ['files', '파일', 'folder'],
  ['git', '바뀐 파일', 'git'],
  ['links', '링크', 'web'],
  ['term', '터미널', 'term'],
  ['gpu', 'GPU', 'gpu'],   // 이름은 서버 설정(BRIDGE_GPU_NAME), 설정이 없으면 탭을 숨김
];

export function initPanel(actions) {
  A = actions;
  panel = $('#panel');
  tabsEl = h('div.tabs');
  bodyEl = h('div.panel-body');
  panel.replaceChildren(
    h('div.panel-head', tabsEl,
      h('button.icon-btn', { title: '넓게/좁게 (왼쪽 경계선을 끌면 원하는 폭)', onclick: () => { P.wide = !P.wide; LS.set('panelWide', P.wide); applyWidth(); fitTerm(); } }, icon('panel')),
      h('button.icon-btn', { title: '닫기', onclick: closePanel }, icon('x'))),
    bodyEl, resizer());
  applyWidth();
  on('gpu', () => { if (P.tab === 'gpu') renderGpu(); renderTabs(); });
  on('sess', ({ sid, why }) => {
    if (P.tab === 'git' && why === 'done' && sid === S.cur) renderGit();
    if (P.tab === 'links' && sid === S.cur && why) renderLinks(true);   // 턴이 끝나거나 바뀌면 새 링크
  });
  on('cur', () => { if (P.tab === 'links') { P.linksSid = null; renderLinks(); } if (P.tab === 'btw') renderBtw(); });
  on('sev', (ev) => { if (ev.t === 'btw' && P.tab === 'btw' && ev.sid === S.cur) btwEvent(ev); });
  on('state', () => { if (P.tab === 'term') renderTermTabs(); });
  // 업무 탭: 판이 바뀌거나 이 대화의 Qwen 작업이 끝나면 다시 그림(입력 중이면 미룸)
  const redrawTasks = () => {
    if (P.tab !== 'tasks') return;
    if (bodyEl.contains(document.activeElement) && document.activeElement.matches('input, textarea, select')) { P.tasksDirty = true; return; }
    renderTasksTab(bodyEl);
  };
  on('cur', () => { if (P.tab === 'tasks') renderTasksTab(bodyEl); });
  on('tasksBoard', redrawTasks);
  on('tasksTab', redrawTasks);
  on('tasksJob', (j) => { if (j && S.cur) redrawTasks(); });
  bodyEl.addEventListener('focusout', () => setTimeout(() => { if (P.tasksDirty && !bodyEl.contains(document.activeElement)) { P.tasksDirty = false; redrawTasks(); } }, 50));
}

// 폭: 왼쪽 경계선을 끌어 정한 값(LS panelW)이 기본, 「넓게」를 누르면 넓은 폭 — 끌면 다시 직접 정한 폭으로
const PW_MIN = 320;
function pwMax() { return Math.max(PW_MIN, window.innerWidth - 380); }     // 가운데 대화가 너무 좁아지지 않게
function applyWidth() {
  panel.classList.toggle('wide', P.wide);
  const w = LS.get('panelW', 0);
  panel.style.width = !P.wide && w ? Math.min(Math.max(PW_MIN, w), pwMax()) + 'px' : '';
}
function resizer() {
  const el = h('div.panel-resize', { title: '끌어서 폭 조절 · 두 번 누르면 기본 폭' });
  let x0 = 0, w0 = 0;
  const move = (e) => {
    const w = Math.min(Math.max(PW_MIN, w0 + (x0 - e.clientX)), pwMax());
    panel.style.width = w + 'px';
  };
  el.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    x0 = e.clientX; w0 = panel.getBoundingClientRect().width;
    el.setPointerCapture(e.pointerId);
    document.body.classList.add('resizing-x');
    el.classList.add('on');
    el.addEventListener('pointermove', move);
  });
  const end = (e) => {
    if (!el.classList.contains('on')) return;
    el.removeEventListener('pointermove', move);
    el.classList.remove('on');
    document.body.classList.remove('resizing-x');
    try { el.releasePointerCapture(e.pointerId); } catch { }
    const w = Math.round(panel.getBoundingClientRect().width);
    P.wide = false; LS.set('panelWide', false); LS.set('panelW', w);
    applyWidth(); fitTerm();
  };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
  el.addEventListener('dblclick', () => { LS.set('panelW', 0); P.wide = false; LS.set('panelWide', false); applyWidth(); fitTerm(); });
  window.addEventListener('resize', () => { if (panel.style.width) applyWidth(); });
  return el;
}

export function panelOpen() { return !panel.hidden; }
export function panelTab() { return P.tab; }

/** 지금 화면 기준 파일 뿌리: 세션이면 그 작업 폴더, 아니면 프로젝트 */
function rootFor(pid) {
  if (pid) return { project: pid };
  if (S.cur) return { sid: S.cur };
  if (S.draft) return { project: S.draft.project };
  if (S.projects[0]) return { project: S.projects[0].id };
  return null;
}
const qs = (r) => r ? (r.sid ? `sid=${r.sid}` : `project=${r.project}`) + (r.uploads ? '' : '') : '';
function rootLabel(r) {
  if (!r) return '';
  if (r.sid) {
    const s = S.sessions.get(r.sid);
    const p = s && project(s.project);
    return p ? p.name : '세션 폴더';
  }
  return (project(r.project) || {}).name || '';
}
function rootPath(r) {
  if (!r) return '';
  if (r.sid) { const s = S.sessions.get(r.sid); return (s && s.cwd) || (s && (project(s.project) || {}).path) || ''; }
  return (project(r.project) || {}).path || '';
}

export function openPanel(tab, pid) {
  panel.hidden = false;
  if (tab !== P.tab || pid) {
    if (P.tab === 'term' && tab !== 'term') detachTerm();
    P.tab = tab;
    if (tab === 'files' || tab === 'git') {
      const r = rootFor(pid);
      if (JSON.stringify(r) !== JSON.stringify(P.root)) { P.root = r; P.dir = ''; P.file = null; }
    }
    if (tab === 'term' && pid) P.termProject = pid;
  }
  S.panel = tab;
  LS.set('panel', tab);
  renderTabs();
  render();
  emit('panel', tab);
}

export function closePanel() {
  detachTerm();
  panel.hidden = true;
  P.tab = null;
  S.panel = null;
  LS.set('panel', null);
  emit('panel', null);
}

function renderTabs() {
  const appr = S.gpu && (S.gpu.queued || []).filter((j) => j.needs_approval).length;
  tabsEl.replaceChildren(...TABS.filter(([k]) => k !== 'gpu' || S.gpuOn).map(([k, l, ic]) => [k, k === 'gpu' ? S.gpuName : l, ic]).map(([k, l, ic]) => h('button.tab' + (P.tab === k ? '.on' : ''), { onclick: () => openPanel(k) }, icon(ic), l,
    k === 'term' && S.terms.filter((t) => !t.exited).length ? h('span.badge', S.terms.filter((t) => !t.exited).length) : null,
    k === 'gpu' && appr ? h('span.badge', { style: { background: 'var(--bad)', color: '#fff' } }, appr) : null)));
}

function render() {
  if (P.tab === 'files') return renderFiles();
  if (P.tab === 'git') return renderGit();
  if (P.tab === 'links') return renderLinks();
  if (P.tab === 'btw') return renderBtw();
  if (P.tab === 'term') return renderTerm();
  if (P.tab === 'gpu') return renderGpu();
  if (P.tab === 'tasks') return renderTasksTab(bodyEl);
}

// ======================================================================== 곁 대화(btw)
// 본 작업을 멈추지 않고 지금까지의 대화를 보고 답하는 옆 질문(server/btw.py) — 기록에 남지 않고 파일 읽기만 한다.
const B = { sid: null, items: [], running: null, els: {}, listEl: null, ta: null };

async function renderBtw() {
  const sid = S.cur;
  if (!sid) { bodyEl.replaceChildren(h('div.empty-s', '세션을 열면 그 대화를 보고 답하는 곁 질문을 할 수 있습니다')); return; }
  bodyEl.replaceChildren(h('div.empty-s', h('span.spin'), ' 곁 대화 읽는 중…'));
  let r;
  try { r = await api(`/api/sessions/${sid}/btw`); } catch (e) { bodyEl.replaceChildren(h('div.empty-s', e.message)); return; }
  if (P.tab !== 'btw' || S.cur !== sid) return;
  B.sid = sid; B.items = r.items || []; B.running = r.running; B.els = {};
  B.listEl = h('div.btw-list');
  B.ta = h('textarea.input', {
    rows: 2, placeholder: '본 작업을 멈추지 않고 물어보기 — Enter 보내기 · Shift+Enter 줄바꿈',
    onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); btwAsk(); } },
  });
  const wrap = h('div.btw',
    h('div.btw-head', h('span.faint', '지금까지의 대화를 보고 답합니다 · 본 작업은 그대로 · 대화 기록에 남지 않음 · 파일 읽기만'),
      h('span.grow'),
      h('button.icon-btn.sm', { title: '곁 대화 지우기', onclick: async () => { if (await confirmDlg('곁 대화 지우기', '이 세션의 곁 문답을 모두 지웁니다(본 대화는 그대로).', { ok: '지우기', danger: true })) api(`/api/sessions/${sid}/btw-clear`, {}).catch(toastErr); } }, icon('trash'))),
    B.listEl,
    h('div.btw-in', B.ta,
      h('button.btn.primary.small', { onclick: btwAsk }, '묻기'),
      h('button.btn.small.btw-stop', { onclick: () => api(`/api/sessions/${sid}/btw-cancel`, {}).catch(toastErr), hidden: !B.running }, icon('stop'), '멈춤')));
  bodyEl.replaceChildren(wrap);
  drawBtw();
  setTimeout(() => B.ta && B.ta.focus(), 30);
}

function btwItem(it) {
  const run = !it.done;
  const a = h('div.btw-a' + (it.err ? '.err' : ''));
  const tools = h('div.btw-tools', (it.tools || []).map((t) => h('span.chip', t)));
  const meta = h('div.btw-meta');
  const el = h('div.btw-qa', h('div.btw-q', it.q), tools, a, meta);
  B.els[it.qid] = { el, a, tools, meta };
  fillBtw(it);
  return el;
}

function fillBtw(it) {
  const e = B.els[it.qid];
  if (!e) return;
  if (it.err) e.a.replaceChildren(h('span', '⚠ ' + it.err));
  else if (it.a) e.a.replaceChildren(renderMd(it.a, { onPath: (p) => A.openPath(p) }));
  else e.a.replaceChildren(h('span.faint', h('span.spin'), it.done ? ' (답 없음)' : ' 대화를 읽고 답하는 중…'));
  e.tools.replaceChildren(...(it.tools || []).map((t) => h('span.chip', t)));
  e.meta.textContent = it.done ? [new Date(it.ts * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }),
    it.ms ? (it.ms / 1000).toFixed(1) + '초' : '', it.cost ? '$' + it.cost.toFixed(3) : ''].filter(Boolean).join(' · ') : '';
}

function drawBtw() {
  if (!B.listEl) return;
  B.listEl.replaceChildren(...(B.items.length ? B.items.map(btwItem)
    : [h('div.empty-s', '예: 「지금 뭐 하고 있어?」 「아까 고친 파일이 어디였지?」 「이 오류는 왜 나?」 — 본 작업을 끊지 않고 답합니다. 입력창에서 /btw 질문 으로도 됩니다.')]));
  const stop = bodyEl.querySelector('.btw-stop');
  if (stop) stop.hidden = !B.running;
  bodyEl.scrollTop = bodyEl.scrollHeight;
}

function btwEvent(ev) {
  if (B.sid !== ev.sid) return;
  if (ev.op === 'clear') { B.items = []; B.running = null; drawBtw(); return; }
  if (ev.op === 'start') { if (!B.items.some((x) => x.qid === ev.item.qid)) B.items.push(ev.item); B.running = ev.item.qid; drawBtw(); return; }
  const it = B.items.find((x) => x.qid === (ev.qid || (ev.item && ev.item.qid)));
  if (!it) return;
  const stick = bodyEl.scrollHeight - bodyEl.scrollTop - bodyEl.clientHeight < 60;
  if (ev.op === 'delta') it.a = ev.a;
  else if (ev.op === 'tool') it.tools = [...(it.tools || []), ev.tool];
  else if (ev.op === 'done') { Object.assign(it, ev.item); B.running = null; const st = bodyEl.querySelector('.btw-stop'); if (st) st.hidden = true; }
  fillBtw(it);
  if (stick) bodyEl.scrollTop = bodyEl.scrollHeight;
}

async function btwAsk(text) {
  const sid = S.cur;
  const q = (typeof text === 'string' ? text : (B.ta && B.ta.value) || '').trim();
  if (!sid || !q) return;
  try {
    await api(`/api/sessions/${sid}/btw`, { text: q });
    if (B.ta && typeof text !== 'string') B.ta.value = '';
  } catch (e) { toastErr(e); }
}

/** 입력창의 /btw 질문 → 곁 대화 판을 열고 묻는다 */
export async function askBtw(text) {
  openPanel('btw');
  await btwAsk(text);
}

// ======================================================================== 링크
// 이 대화(세션)에 나온 URL을 처음 나온 시간순으로(server/links.py). 같은 URL은 한 줄 — 횟수·출처를 함께.
const SRC = { user: '사용자', claude: 'Claude', call: '도구 호출', tool: '도구 결과' };
P.linkF = LS.get('linkF', 'all');
P.linkAll = LS.get('linkAll', false);   // 기본 = 내 서비스 도메인(설정 BRIDGE_LINK_DOMAIN 과 그 하위 주소)만 — 밖에서 여는 접속 주소. 설정이 없으면 모든 주소
// 접속 주소 = 브라우저로 여는 페이지 — API·정적 파일·Cloudflare 내부 경로는 뺀다
const ASSET_RE = /(^|\/)(api|static|assets|cdn-cgi|v1)(\/|$)|\.(js|mjs|css|json|map|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|mp3|wav|glb|txt|xml|webmanifest)$/i;
const isHeyes = (u) => {   // 내 서비스 도메인의 접속 주소인가
  try {
    const x = new URL(u), d = S.linkDomain;
    return !!d && (x.hostname === d || x.hostname.endsWith('.' + d)) && !ASSET_RE.test(x.pathname) && !x.searchParams.has('magic');   // 한 번 쓰는 로그인 링크는 뺌
  } catch { return false; }
};
P.linkQ = '';

function hostKind(u) {
  try {
    const x = new URL(u);
    if (/^(localhost|127\.|0\.0\.0\.0|\[::1\])/.test(x.hostname)) return ['Mac 안', '이 Mac에서만 열립니다(밖에서는 안 열림)'];
    if (/^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)/.test(x.hostname) || x.hostname.endsWith('.local')) return ['내부망', '집 내부망에서만 열립니다'];
  } catch { }
  return null;
}

async function renderLinks(quiet) {
  const sid = S.cur;
  if (!sid) { bodyEl.replaceChildren(h('div.empty-s', '세션을 열면 그 대화에 나온 링크를 시간순으로 보여 줍니다')); return; }
  if (!quiet || P.linksSid !== sid) bodyEl.replaceChildren(h('div.empty-s', h('span.spin'), ' 대화에서 링크를 찾는 중…'));
  let r;
  try { r = await api(`/api/sessions/${sid}/links`); } catch (e) { bodyEl.replaceChildren(h('div.empty-s', e.message)); return; }
  if (P.tab !== 'links' || S.cur !== sid) return;
  const keepScroll = quiet && P.linksSid === sid ? bodyEl.scrollTop : null;
  const atBottom = quiet && P.linksSid === sid && bodyEl.scrollHeight - bodyEl.scrollTop - bodyEl.clientHeight < 40;
  P.linksSid = sid;
  P.links = r.items || [];
  drawLinks();
  if (atBottom || keepScroll == null) bodyEl.scrollTop = bodyEl.scrollHeight;   // 처음엔 맨 아래(가장 최근)
  else bodyEl.scrollTop = keepScroll;
}

function drawLinks() {
  // 끝의 「/」만 다른 주소는 한 줄로(처음 나온 것 기준, 횟수·출처 합침)
  const merged = new Map();
  for (const e of P.links || []) {
    const k = e.url.replace(/\/$/, '');
    const m = merged.get(k);
    if (!m) { merged.set(k, { ...e, src: [...e.src] }); continue; }
    m.count += e.count; m.last = Math.max(m.last, e.last);
    for (const s of e.src) if (!m.src.includes(s)) m.src.push(s);
  }
  const every = [...merged.values()];
  const linkAll = P.linkAll || !S.linkDomain;   // 도메인 설정이 없으면 늘 모든 주소
  const all = linkAll ? every : every.filter((e) => isHeyes(e.url));
  const hidden = every.length - all.length;
  const cnt = (k) => all.filter((e) => k === 'all' || (k === 'talk' ? e.src.some((s) => s === 'user' || s === 'claude') : e.src.includes(k))).length;
  const q = P.linkQ.toLowerCase();
  const shown = all.filter((e) => (P.linkF === 'all' || (P.linkF === 'talk' ? e.src.some((s) => s === 'user' || s === 'claude') : e.src.includes(P.linkF)))
    && (!q || e.url.toLowerCase().includes(q) || (e.snip || '').toLowerCase().includes(q)));
  const chip = (k, l) => h('button.lf' + (P.linkF === k ? '.on' : ''), { onclick: () => { P.linkF = k; LS.set('linkF', k); drawLinks(); } }, l, h('span', cnt(k)));
  const search = h('input.input', { placeholder: '링크 찾기', value: P.linkQ, oninput: (e) => { P.linkQ = e.target.value; const pos = e.target.selectionStart; drawLinks(); const n = bodyEl.querySelector('.lk-top input'); n && (n.focus(), n.setSelectionRange(pos, pos)); } });
  const top = h('div.lk-top',
    h('div.lk-filters', chip('all', '전체'), chip('talk', '대화'), chip('call', '도구 호출'), chip('tool', '도구 결과'),
      h('span.grow'), h('button.icon-btn.sm', { title: '새로 고침', onclick: () => renderLinks(true) }, icon('refresh'))),
    search);
  const rows = [];
  let day = '';
  for (const e of shown) {
    const d = new Date(e.first * 1000);
    const dk = e.first ? `${d.getMonth() + 1}월 ${d.getDate()}일` : '때 모름';
    if (dk !== day) { day = dk; rows.push(h('div.lk-day', dk)); }
    let host = e.url, rest = '';
    try { const x = new URL(e.url); host = x.host; rest = (x.pathname === '/' ? '' : x.pathname) + x.search + x.hash; rest = decodeURI(rest); } catch { }
    const kind = hostKind(e.url);
    rows.push(h('div.lk', { title: e.snip || '' },
      h('div.lk-time', e.first ? `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : ''),
      h('div.lk-main',
        h('a.lk-url', { href: e.url, target: '_blank', rel: 'noopener noreferrer' }, h('b', host), rest ? h('span', rest) : null),
        h('div.lk-meta',
          ...e.src.map((s) => h('span.lk-src.' + s, s === e.first_src && e.tool && (s === 'call' || s === 'tool') ? `${SRC[s]} · ${e.tool.replace(/^mcp__/, '')}` : SRC[s])),
          kind ? h('span.lk-src.local', { title: kind[1] }, kind[0]) : null,
          e.count > 1 ? h('span.faint', `${e.count}번` + (e.last - e.first > 60 ? ` · 마지막 ${ago(e.last)}` : '')) : null)),
      h('button.icon-btn.sm', { title: '주소 복사', onclick: () => copyText(e.url) }, icon('copy'))));
  }
  bodyEl.replaceChildren(top,
    ...(rows.length ? rows : [h('div.empty-s', all.length ? '맞는 링크가 없습니다' : linkAll ? '이 대화에는 아직 링크가 없습니다' : `이 대화에는 아직 ${S.linkDomain} 주소가 없습니다`)]),
    h('div.empty-s', { style: { fontSize: '11.5px' } },
      all.length ? `${all.length}개 · 처음 나온 시간순 · ` : '',
      linkAll ? '모든 주소' + (S.linkDomain ? ' · ' : '') : hidden ? `${S.linkDomain} 접속 주소만(다른 주소·API·정적 파일 ${hidden}개 숨김) · ` : `${S.linkDomain} 접속 주소만 · `,
      S.linkDomain ? h('a', { href: '#', onclick: (ev) => { ev.preventDefault(); P.linkAll = !P.linkAll; LS.set('linkAll', P.linkAll); drawLinks(); } },
        linkAll ? `${S.linkDomain}만 보기` : '모든 주소 보기') : null));
}

// ======================================================================== 파일

function rootPicker() {
  const sel = h('select.input', {
    style: { height: '28px', fontSize: '12px', width: 'auto', maxWidth: '50%' },
    onchange: (e) => { const v = e.target.value; P.root = v.startsWith('s:') ? { sid: v.slice(2) } : { project: v }; P.dir = ''; P.file = null; render(); },
  });
  if (S.cur) sel.appendChild(h('option', { value: 's:' + S.cur, selected: !!(P.root && P.root.sid) }, '이 세션 폴더'));
  for (const p of S.projects) sel.appendChild(h('option', { value: p.id, selected: P.root && P.root.project === p.id }, p.name));
  return sel;
}

function crumbs(path, onGo, extra) {
  const parts = path ? path.split('/') : [];
  const kids = [h('a', { onclick: () => onGo('') }, rootLabel(P.root) || '/')];
  parts.forEach((seg, i) => { kids.push(h('span.sl', '/')); kids.push(h('a', { onclick: () => onGo(parts.slice(0, i + 1).join('/')) }, seg)); });
  return h('div.crumbs', kids, h('span.grow'), extra || null);
}

async function renderFiles() {
  if (!P.root) { bodyEl.replaceChildren(h('div.empty-s', '프로젝트를 먼저 추가하세요')); return; }
  if (P.file) return renderFileView();
  const showHidden = LS.get('showHidden', false);
  bodyEl.replaceChildren(crumbs(P.dir, (d) => { P.dir = d; renderFiles(); }), h('div.empty-s', h('span.spin'), ' 읽는 중…'));
  let r;
  try { r = await api(`/api/files?${qs(P.root)}&path=${encodeURIComponent(P.dir)}`); }
  catch (e) { bodyEl.replaceChildren(crumbs(P.dir, (d) => { P.dir = d; renderFiles(); }), h('div.empty-s', e.message)); return; }
  if (P.tab !== 'files' || P.file) return;
  const items = r.items.filter((it) => showHidden || !it.hidden);
  const list = h('div.flist', P.dir ? h('div.fi.dir', { onclick: () => { P.dir = P.dir.split('/').slice(0, -1).join('/'); renderFiles(); } }, icon('folder'), h('span.n', '..')) : null,
    items.map((it) => h('div.fi' + (it.dir ? '.dir' : '') + (it.hidden ? '.hid' : ''), {
      title: it.name,
      onclick: () => { const p = (P.dir ? P.dir + '/' : '') + it.name; if (it.dir) { P.dir = p; renderFiles(); } else { P.file = p; renderFileView(); } },
    }, icon(it.dir ? 'folder' : /\.(png|jpe?g|gif|webp|svg|avif)$/i.test(it.name) ? 'image' : 'file'), h('span.n', it.name), it.dir ? null : h('span.z', size(it.size)), h('span.z', ago(it.mtime)))));
  if (!items.length) list.appendChild(h('div.empty-s', '빈 폴더'));
  if (r.truncated) list.appendChild(h('div.empty-s', '3000개까지만 보입니다'));
  bodyEl.replaceChildren(
    h('div.pane-pad', { style: { display: 'flex', gap: '6px', alignItems: 'center', padding: '8px 10px 0' } }, rootPicker(), h('span.grow'),
      h('label.check', { style: { fontSize: '12px' } }, h('input', { type: 'checkbox', checked: showHidden, onchange: (e) => { LS.set('showHidden', e.target.checked); renderFiles(); } }), '숨김 파일'),
      h('button.icon-btn.sm', { title: '새로 고침', onclick: renderFiles }, icon('refresh'))),
    crumbs(P.dir, (d) => { P.dir = d; renderFiles(); }),
    list);
}

function splitLines(html) {
  const out = [];
  let open = [];
  for (const line of html.split('\n')) {
    let l = open.join('') + line;
    const re = /<span[^>]*>|<\/span>/g;
    let m;
    while ((m = re.exec(line))) { if (m[0] === '</span>') open.pop(); else open.push(m[0]); }
    l += '</span>'.repeat(open.length);
    out.push(l);
  }
  return out;
}

async function renderFileView() {
  const path = P.file;
  const rawUrl = U(`/api/files/raw?${qs(P.root)}&path=${encodeURIComponent(path)}`);
  const back = () => { P.file = null; renderFiles(); };
  const head = (extra) => h('div.fview-h',
    h('button.icon-btn.sm', { title: '목록으로', onclick: back }, icon('chev', '') /* 아래에서 돌림 */),
    h('span.n', { title: path }, path),
    extra,
    h('button.icon-btn.sm', { title: '입력창에 @경로 넣기', onclick: () => A.insertText('@' + path + ' ') }, h('b', { style: { fontSize: '12px' } }, '@')),
    h('button.icon-btn.sm', { title: '경로 복사', onclick: () => copyText(rootPath(P.root) + '/' + path) }, icon('copy')),
    h('a.icon-btn.sm', { title: '새 탭에서 열기', href: rawUrl, target: '_blank', rel: 'noopener' }, icon('ext')),
    h('a.icon-btn.sm', { title: '내려받기', href: rawUrl + '&dl=1' }, icon('download')));
  const view = h('div.fview', head(null), h('div.empty-s', h('span.spin'), ' 여는 중…'));
  view.querySelector('.fview-h .icon-btn svg').style.transform = 'rotate(180deg)';
  bodyEl.replaceChildren(view);
  let r;
  try { r = await api(`/api/files?${qs(P.root)}&path=${encodeURIComponent(path)}&op=read`); }
  catch (e) { view.lastChild.replaceWith(h('div.empty-s', e.message)); return; }
  if (P.file !== path) return;
  let content;
  let extra = null;
  if (r.kind === 'text') {
    const isMd = /\.(md|markdown)$/i.test(path);
    let mdMode = isMd && LS.get('mdPreview', true);
    const codeEl = () => {
      const pre = h('pre.code-view');
      const txt = r.text;
      let lines;
      if (txt.length < 300000 && r.lang && r.lang !== 'plaintext' && window.hljs.getLanguage(r.lang)) {
        try { lines = splitLines(window.hljs.highlight(txt, { language: r.lang, ignoreIllegals: true }).value); } catch { }
      }
      if (lines) pre.innerHTML = lines.map((l) => `<span class="ln">${l || ' '}</span>`).join('');
      else for (const l of txt.split('\n')) pre.appendChild(h('span.ln', l || ' '));
      pre.classList.add('hljs');
      return pre;
    };
    const box = h('div', { style: { flex: '1', display: 'flex', flexDirection: 'column' } });
    const draw = () => box.replaceChildren(mdMode ? h('div.pane-pad', renderMd(r.text, { onPath: (p) => A.openPath(p) })) : codeEl());
    if (isMd) extra = h('button.btn.small.ghost', { onclick: (e) => { mdMode = !mdMode; LS.set('mdPreview', mdMode); e.currentTarget.textContent = mdMode ? '원문' : '미리 보기'; draw(); } }, mdMode ? '원문' : '미리 보기');
    draw();
    content = [box, r.truncated ? h('div.empty-s', `앞 1.5MB만 보입니다(전체 ${size(r.size)})`) : null];
  } else if (r.kind === 'image' || r.kind === 'svg') {
    content = h('div.media-view', h('img', { src: rawUrl, onclick: () => lightbox(rawUrl), style: { cursor: 'zoom-in' } }));
  } else if (r.kind === 'pdf') {
    content = h('div.media-view', h('iframe', { src: rawUrl }));
  } else if (r.kind === 'video') {
    content = h('div.media-view', h('video', { src: rawUrl, controls: true }));
  } else if (r.kind === 'audio') {
    content = h('div.media-view', h('audio', { src: rawUrl, controls: true }));
  } else {
    content = h('div.empty-s', `보여 줄 수 없는 파일입니다 (${r.mime}, ${size(r.size)}) — 내려받아 여세요`);
  }
  view.replaceChildren(head(extra), ...[].concat(content));
  view.querySelector('.fview-h .icon-btn svg').style.transform = 'rotate(180deg)';
}

/** 대화 속 경로를 눌렀을 때 */
export function openPath(raw) {
  let p = String(raw).trim().replace(/:\d+(:\d+)?$/, '');
  if (p.startsWith('~/')) p = S.home + p.slice(1);
  const s = S.cur ? S.sessions.get(S.cur) : null;
  const up = p.match(/\/bridge-data\/uploads\/([0-9a-f-]{36})\/([^/]+)$/);
  if (up) { window.open(U(`/api/uploads/${up[1]}/${encodeURIComponent(up[2])}`), '_blank', 'noopener'); return; }
  let root = null, relp = null;
  const cands = [];
  if (s && s.cwd) cands.push([{ sid: s.id }, s.cwd]);
  for (const pr of S.projects) cands.push([{ project: pr.id }, pr.path]);
  if (p.startsWith('/')) {
    for (const [r, base] of cands) if (p === base || p.startsWith(base + '/')) { root = r; relp = p.slice(base.length + 1); break; }
  } else if (cands.length) { root = cands[0][0]; relp = p.replace(/^\.\//, ''); }
  if (!root) { toast('프로젝트 밖 파일이라 열 수 없습니다: ' + p, { err: true }); return; }
  P.root = root;
  P.file = relp || null;
  P.dir = relp ? relp.split('/').slice(0, -1).join('/') : '';
  openPanel('files');
}

// ======================================================================== git

async function renderGit() {
  const r0 = P.root || rootFor();
  P.root = r0;
  if (!r0) { bodyEl.replaceChildren(h('div.empty-s', '프로젝트를 먼저 추가하세요')); return; }
  if (P.gitFile) return renderDiff();
  bodyEl.replaceChildren(h('div.empty-s', h('span.spin'), ' git 상태 읽는 중…'));
  let g;
  try { g = await api(`/api/git?${qs(r0)}&op=status`); }
  catch (e) { bodyEl.replaceChildren(h('div.empty-s', e.message)); return; }
  if (P.tab !== 'git' || P.gitFile) return;
  const top = h('div.pane-pad', { style: { display: 'flex', gap: '6px', alignItems: 'center', padding: '8px 10px' } }, rootPicker(), h('span.grow'),
    h('button.icon-btn.sm', { title: '새로 고침', onclick: renderGit }, icon('refresh')));
  if (!g.git) { bodyEl.replaceChildren(top, h('div.empty-s', 'git 저장소가 아닙니다')); return; }
  const staged = g.files.filter((f) => f.x !== ' ' && f.x !== '?');
  const unstaged = g.files.filter((f) => f.y !== ' ' && f.x !== '?');
  const untracked = g.files.filter((f) => f.x === '?');
  const row = (f, st, isStaged) => h('div.git-file', { title: f.path, onclick: () => { P.gitFile = { path: f.path, staged: isStaged }; renderDiff(); } },
    h('span.xy.' + (st === '?' ? 'U' : st), st === '?' ? 'U' : st), h('span.p', '‎' + f.path));
  const sect = (t, list, fn) => list.length ? [h('div.sect-h', t, h('span.chip', list.length)), ...list.map(fn)] : [];
  bodyEl.replaceChildren(top,
    h('div.sect-h', icon('git'), h('span', { style: { textTransform: 'none' } }, g.branch), g.ahead ? h('span.chip.ok', `↑${g.ahead}`) : null, g.behind ? h('span.chip.warn', `↓${g.behind}`) : null,
      h('span.grow'), g.files.length ? h('button.btn.small.ghost', { onclick: () => { P.gitFile = { path: null, staged: false }; renderDiff(); } }, '전체 차이') : null),
    ...(g.files.length ? [] : [h('div.empty-s', '바뀐 파일이 없습니다')]),
    ...sect('스테이징됨', staged, (f) => row(f, f.x, true)),
    ...sect('바뀜', unstaged, (f) => row(f, f.y, false)),
    ...sect('새 파일', untracked, (f) => row(f, '?', false)),
    g.log && g.log.length ? h('div.sect-h', '최근 커밋') : null,
    ...(g.log || []).map((l) => h('div.git-file', { style: { cursor: 'default' } }, h('span.mono.faint', { style: { fontSize: '11px' } }, l.hash), h('span.ell', { style: { flex: '1' } }, l.subject), h('span.faint', { style: { fontSize: '11px', flex: 'none' } }, l.when))));
}

async function renderDiff() {
  const f = P.gitFile;
  const back = h('button.icon-btn.sm', { title: '목록으로', onclick: () => { P.gitFile = null; renderGit(); } }, icon('chev'));
  back.firstChild.style.transform = 'rotate(180deg)';
  const head = h('div.fview-h', back, h('span.n', f.path || '전체 차이'), f.path ? h('button.btn.small.ghost', { onclick: () => A.openPath(rootPath(P.root) + '/' + f.path) }, '파일 열기') : null);
  bodyEl.replaceChildren(h('div.fview', head, h('div.empty-s', h('span.spin'))));
  try {
    const d = await api(`/api/git?${qs(P.root)}&op=diff${f.path ? '&path=' + encodeURIComponent(f.path) : ''}${f.staged ? '&staged=1' : ''}`);
    if (P.gitFile !== f) return;
    bodyEl.replaceChildren(h('div.fview', head, d.diff ? h('div', { style: { padding: '8px' } }, unifiedView(d.diff)) : h('div.empty-s', '차이가 없습니다')));
  } catch (e) { bodyEl.replaceChildren(h('div.fview', head, h('div.empty-s', e.message))); }
}

// ======================================================================== 터미널

let termTabsEl, termBox, keysEl;
let ctrlOn = false;

function renderTerm() {
  termTabsEl = h('div.term-tabs');
  termBox = h('div.term-box');
  keysEl = h('div.term-keys', termKeys());
  bodyEl.replaceChildren(h('div.term-wrap', termTabsEl, termBox, keysEl));
  renderTermTabs();
  const alive = S.terms.filter((t) => !t.exited);
  const want = (P.termId && alive.find((t) => t.id === P.termId)) || (P.termProject && alive.find((t) => t.project === P.termProject)) || alive[0];
  if (P.termProject && !alive.find((t) => t.project === P.termProject)) { const pid = P.termProject; P.termProject = null; newTerm(pid); return; }
  P.termProject = null;
  if (want) attachTerm(want.id);
  else termBox.replaceChildren(h('div.empty-s', { style: { color: '#aaa' } }, '열린 터미널이 없습니다. + 를 눌러 프로젝트 폴더에서 셸을 여세요.'));
}

function renderTermTabs() {
  if (!termTabsEl || P.tab !== 'term') return;
  termTabsEl.replaceChildren(
    ...S.terms.map((t) => h('span.term-tab' + (t.id === P.termId ? '.on' : '') + (t.exited ? '.dead' : ''), { onclick: () => { if (!t.exited) attachTerm(t.id); }, title: t.cwd },
      t.title, h('button.icon-btn.sm', { title: '닫기', onclick: (e) => { e.stopPropagation(); closeTerm(t); } }, icon('x')))),
    h('button.icon-btn.sm', { title: '새 터미널', onclick: (e) => A.pickProject(e, (pid) => newTerm(pid), S.cur ? (S.sessions.get(S.cur) || {}).project : null) }, icon('plus')));
  renderTabs();
}

export async function newTerm(pid) {
  try {
    const t = await api('/api/terms', { project: pid });
    S.terms = [...S.terms.filter((x) => x.id !== t.id), t];
    P.termId = t.id;
    if (P.tab !== 'term') { openPanel('term'); return; }
    renderTermTabs();
    attachTerm(t.id);
  } catch (e) { toastErr(e); }
}

async function closeTerm(t) {
  if (!t.exited && !await confirmDlg('터미널 닫기', `「${t.title}」 셸을 끝냅니다. 돌고 있는 명령도 함께 멈춥니다.`, { ok: '닫기', danger: true })) return;
  await api(`/api/terms/${t.id}/close`, {}).catch(() => { });
  S.terms = S.terms.filter((x) => x.id !== t.id);
  if (P.termId === t.id) { detachTerm(); P.termId = null; }
  renderTerm();
}

function detachTerm() {
  if (!term) return;
  try { term.ro.disconnect(); } catch { }
  clearInterval(term.ka); clearTimeout(term.re);
  try { term.ws.close(); } catch { }
  try { term.x.dispose(); } catch { }
  term = null;
}

const termRetry = {};
function attachTerm(id) {
  detachTerm();
  P.termId = id;
  renderTermTabs();
  termBox.replaceChildren();
  const dark = true;
  const x = new window.Terminal({
    fontFamily: '"SF Mono", Menlo, "JetBrains Mono", monospace', fontSize: innerWidth < 860 ? 12 : 13, cursorBlink: true, scrollback: 8000,
    allowProposedApi: true, macOptionIsMeta: true,
    theme: dark ? { background: '#111214', foreground: '#e6e6e6', cursor: '#7088ff', selectionBackground: '#3a4a8a' } : undefined,
  });
  const fit = new window.FitAddon.FitAddon();
  x.loadAddon(fit);
  try { x.loadAddon(new window.WebLinksAddon.WebLinksAddon()); } catch { }
  x.open(termBox);
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${U(`/api/terms/${id}/ws`)}`);
  ws.binaryType = 'arraybuffer';
  const t = { id, x, ws, fit };
  term = t;
  const sendSize = () => { if (ws.readyState === 1) ws.send(JSON.stringify({ r: [x.cols, x.rows] })); };
  ws.onopen = () => { termRetry[id] = 0; try { fit.fit(); } catch { } sendSize(); x.focus(); };
  // 유지 신호(12-12): 출력 없는 긴 명령(git add 등) 동안 Cloudflare가 쉬는 웹소켓을 100초에 끊었다 — 25초마다 빈 메시지(서버는 무시)
  t.ka = setInterval(() => { if (ws.readyState === 1) ws.send('{"p":1}'); }, 25000);
  ws.onmessage = (e) => {
    if (typeof e.data === 'string') {
      try {
        const o = JSON.parse(e.data);
        if (o.t === 'exit') {
          x.write(`\r\n\x1b[90m[셸이 끝났습니다 (${o.code})]\x1b[0m\r\n`);
          const it = S.terms.find((q) => q.id === id);
          if (it) it.exited = { code: o.code };
          renderTermTabs();
        }
      } catch { }
      return;
    }
    x.write(new Uint8Array(e.data));
  };
  ws.onclose = () => {
    clearInterval(t.ka);
    if (term !== t) return;
    const it = S.terms.find((q) => q.id === id);
    const n = termRetry[id] = (termRetry[id] || 0) + 1;
    // 셸이 살아 있으면 스스로 다시 붙는다(최근 출력 300KB를 다시 받음) — 연달아 5번 실패하면 멈춤
    if (it && !it.exited && n <= 5) {
      x.write(`\r\n\x1b[90m[연결이 끊겼습니다 — ${n * 2}초 뒤 다시 붙습니다]\x1b[0m\r\n`);
      t.re = setTimeout(() => { if (term === t) attachTerm(id); }, n * 2000);
    } else {
      x.write('\r\n\x1b[90m[연결이 끊겼습니다 — 탭을 다시 누르면 이어 붙습니다]\x1b[0m\r\n');
    }
  };
  x.onData((d) => {
    if (ctrlOn && d.length === 1) {
      const c = d.toUpperCase().charCodeAt(0);
      if (c >= 64 && c <= 95) d = String.fromCharCode(c - 64);
      ctrlOn = false;
      keysEl && keysEl.querySelector('[data-k=ctrl]') && keysEl.querySelector('[data-k=ctrl]').classList.remove('on');
    }
    if (ws.readyState === 1) ws.send(JSON.stringify({ i: d }));
  });
  x.onResize(sendSize);
  t.ro = new ResizeObserver(() => { try { fit.fit(); } catch { } });
  t.ro.observe(termBox);
}

function fitTerm() { if (term) setTimeout(() => { try { term.fit.fit(); } catch { } }, 220); }

function termKeys() {
  const send = (s) => { if (term && term.ws.readyState === 1) { term.ws.send(JSON.stringify({ i: s })); term.x.focus(); } };
  const K = [['Esc', '\x1b'], ['Tab', '\t'], ['Ctrl', null, 'ctrl'], ['↑', '\x1b[A'], ['↓', '\x1b[B'], ['←', '\x1b[D'], ['→', '\x1b[C'], ['^C', '\x03'], ['^D', '\x04'], ['^L', '\x0c'], ['|', '|'], ['~', '~'], ['/', '/'], ['-', '-']];
  return K.map(([l, s, k]) => h('button', {
    dataset: k ? { k } : {}, onmousedown: (e) => e.preventDefault(), onclick: (e) => {
      if (k === 'ctrl') { ctrlOn = !ctrlOn; e.currentTarget.classList.toggle('on', ctrlOn); if (term) term.x.focus(); return; }
      send(s);
    },
  }, l));
}

// ======================================================================== gpu2

const COL = { qwen4: 'var(--q4)', comfyui: 'var(--info)', job: 'var(--ok)', outside: 'var(--warn)', used: 'var(--faint)' };

function stackBar(total, parts) {
  const el = h('div.stack');
  for (const p of parts) if (p.v > 0.05) el.appendChild(h('i', { title: `${p.l} ${p.v.toFixed(1)}GB`, style: { width: Math.min(100, (p.v / total) * 100) + '%', background: p.c } }));
  return el;
}

function jobGpuLabel(j) {
  if (j.gpu === 'cpu') return 'CPU';
  if (j.on != null) return 'GPU' + j.on;
  return j.gpu === 'any' ? 'GPU 아무거나' : 'GPU' + j.gpu;
}

function renderGpu() {
  const g = S.gpu;
  if (!g) { bodyEl.replaceChildren(h('div.empty-s', h('span.spin'), ` ${S.gpuName} 상태를 읽는 중…`)); A.refreshGpu(); return; }
  if (g.on === false) { bodyEl.replaceChildren(h('div.empty-s', 'GPU 서버가 설정되지 않았습니다. 서버 환경 변수 BRIDGE_GPUQ · BRIDGE_GPU_STATUS 를 정하면 이 칸에 GPU 상태와 작업 줄이 보입니다.')); return; }
  const v = g.verdict || {};
  const now = g.server_now || g.ts;
  const q4 = (g.residents || {}).qwen4;
  const keepScroll = bodyEl.scrollTop;
  const kids = [];
  kids.push(h('div.g-verdict', h('span.dot.' + v.level), h('div.grow',
    h('b', { free: '여유 있음', busy: '사용 중', queue: '줄 서 있음', approve: '승인을 기다리는 작업', down: '응답 없음' }[v.level] || v.text),
    h('div.sub', v.text, q4 ? ` · Qwen4 ${q4.evicted ? '내려감' : q4.state === 'up' ? (q4.busy ? '처리 중' : '대기') : q4.state}` : '', ` · ${new Date(g.ts * 1000).toLocaleTimeString('ko-KR')}`)),
    h('button.icon-btn.sm', { title: '새로 고침', onclick: () => A.refreshGpu(true) }, icon('refresh')),
    g.dash ? h('a.icon-btn.sm', { title: '자세한 대시보드', href: g.dash, target: '_blank', rel: 'noopener' }, icon('ext')) : null));
  if (g.error) kids.push(h('div.empty-s', { style: { color: 'var(--bad)' } }, g.error));

  // GPU 카드
  const cards = h('div.g-cards');
  const gpus = g.gpus || {};
  for (const idx of Object.keys(gpus).sort()) {
    const G = gpus[idx];
    const hw = (g.hw || []).find((x) => String(x.index) === idx) || {};
    const parts = [];
    for (const [rk, r] of Object.entries(g.residents || {})) if (String(r.gpu) === idx && !r.evicted && r.vram) parts.push({ l: r.label || rk, v: r.vram, c: COL[rk] || 'var(--accent)' });
    for (const j of g.running || []) if (String(j.on) === idx) parts.push({ l: j.name, v: (j.usage && j.usage.vram) || j.vram || 0, c: COL.job });
    const known = parts.reduce((a, p) => a + p.v, 0);
    const other = Math.max(0, (G.used || 0) - known);
    if (other > 0.3) parts.push({ l: '그 밖', v: other, c: COL.used });
    const pw = hw.power_limit ? Math.min(100, Math.round(100 * (hw.power || 0) / hw.power_limit)) : null;
    const full = (hw.util || 0) >= 90 && (pw == null || pw >= 85);
    const meter = (k, pct, txt, cls) => h('div.g-meter' + (cls || ''), h('span.k', k), h('span.bar', h('i', { style: { width: Math.max(0, Math.min(100, pct)) + '%' } })), h('span.v', txt));
    cards.appendChild(h('div.g-card' + (full ? '.hot' : ''),
      h('div.nm', `GPU${idx} · ${(G.name || hw.name || '').replace('NVIDIA ', '').replace('GeForce ', '')}`),
      h('div.big', hw.util != null ? hw.util + '%' : '–', h('small', ` 코어 · ${(G.used || 0).toFixed(1)}/${(G.total || 0).toFixed(0)}GB`), full ? h('span.chip.warn.hot-chip', '최대 부하') : null),
      meter('코어', hw.util || 0, (hw.util ?? '–') + '%', (hw.util || 0) >= 90 ? '.hi' : ''),
      pw != null ? meter('전력', pw, `${Math.round(hw.power || 0)}W`, pw >= 95 ? '.hi' : '') : null,
      h('div.g-meter.vram', h('span.k', 'VRAM'), stackBar(G.total || 1, parts), h('span.v', `${(G.used || 0).toFixed(1)}GB`)),
      h('div.kv', hw.temp != null ? h('span', `${hw.temp}℃`) : null, hw.power != null ? h('span', `${Math.round(hw.power)}/${Math.round(hw.power_limit || 0)}W`) : null,
        h('span', `빈 VRAM ${((g.free || {}).vram || {})[idx] != null ? g.free.vram[idx].toFixed(1) : '?'}GB`)),
      h('div.legend', parts.map((p) => h('span', h('i', { style: { background: p.c } }), `${p.l.replace(/ \(.*\)$/, '')} ${p.v.toFixed(1)}`)))));
  }
  const ram = g.ram || {};
  if (ram.total) {
    const parts = [];
    for (const [rk, r] of Object.entries(g.residents || {})) if (!r.evicted && r.ram) parts.push({ l: (r.label || rk).replace(/ \(.*\)$/, ''), v: r.ram, c: COL[rk] || 'var(--accent)' });
    for (const j of g.running || []) parts.push({ l: j.name, v: (j.usage && j.usage.ram) || j.ram || 0, c: COL.job });
    const known = parts.reduce((a, p) => a + p.v, 0);
    const used = ram.total - (ram.avail || 0);
    if (used - known > 0.5) parts.push({ l: '그 밖', v: used - known, c: COL.used });
    const cpu = g.cpu || {};
    cards.appendChild(h('div.g-card.wide',
      h('div.nm', '메모리(RAM) — 작업마다 예약하는 자원'),
      h('div.big', `${used.toFixed(0)}`, h('small', `/${ram.total.toFixed(0)}GB 사용 · 예약 가능 ${((g.free || {}).ram || 0).toFixed(0)}GB`)),
      stackBar(ram.total, parts),
      h('div.legend', parts.map((p) => h('span', h('i', { style: { background: p.c } }), `${p.l} ${p.v.toFixed(1)}`)),
        cpu.util != null ? h('span', `CPU ${Math.round(cpu.util)}%${cpu.temp != null ? ' · ' + Math.round(cpu.temp) + '℃' : ''}`) : null)));
  }
  kids.push(cards);

  // 줄 밖 프로세스
  if ((g.outside || []).length) {
    kids.push(h('div.sect-h', icon('alert'), '줄 밖에서 GPU를 쓰는 프로세스'));
    kids.push(h('div.jobs', g.outside.map((o) => h('div.job', h('div.top', h('b', o.name || o.cmd || String(o.pid || '')), h('span.chip.warn', 'GPU' + (o.gpu != null ? o.gpu : '?')), o.vram != null ? h('span.faint', `${Number(o.vram).toFixed(1)}GB`) : null)))));
  }

  // 돌고 있는 작업
  kids.push(h('div.sect-h', icon('zap'), '실행 중', h('span.chip', (g.running || []).length)));
  kids.push((g.running || []).length ? h('div.jobs', g.running.map((j) => jobEl(j, 'run'))) : h('div.empty-s', '돌고 있는 작업이 없습니다'));
  // 줄
  kids.push(h('div.sect-h', icon('clock'), '대기 줄', h('span.chip', (g.queued || []).length)));
  kids.push((g.queued || []).length ? h('div.jobs', g.queued.map((j, i) => jobEl(j, 'q', i + 1))) : h('div.empty-s', '기다리는 작업이 없습니다'));

  // 시간 띠(최근 1시간)
  kids.push(h('div.sect-h', icon('list'), '최근 1시간'));
  kids.push(timeline(g, now));

  // 최근 끝난 작업
  const recent = (g.recent || []).slice(0, 12);
  if (recent.length) {
    kids.push(h('div.sect-h', '최근 끝난 작업'));
    kids.push(h('div.jobs', recent.map((j) => jobEl(j, 'done'))));
  }
  if ((g.events || []).length) {
    kids.push(h('div.sect-h', '기록'));
    kids.push(h('div.events', g.events.slice().reverse().map((e) => h('div', e))));
  }
  // 이미 gpu2 화면이면 같은 부분은 그대로 둔다 — 통째로 바꾸면 마우스 올린 버튼이 4초마다 깜빡임(다른 탭에서 넘어올 때만 통째로)
  if (bodyEl.firstElementChild && bodyEl.firstElementChild.classList.contains('g-verdict')) patch(bodyEl, kids);
  else bodyEl.replaceChildren(...kids);
  bodyEl.scrollTop = keepScroll;
}

function stateChip(j) {
  const st = j.state;
  if (st === 'done' && !j.rc) return h('span.chip.ok', '끝');
  if (st === 'running') return h('span.chip.accent', '실행');
  if (st === 'queued') return h('span.chip' + (j.needs_approval ? '.bad' : ''), j.needs_approval ? '승인 필요' : '대기');
  if (/cancel/.test(st || '')) return h('span.chip', '취소');
  return h('span.chip.bad', st === 'done' ? `rc=${j.rc}` : ({ failed: '실패', killed: '강제 종료', oom: 'RAM 상한 초과', error: '오류' }[st] || st || '?'));
}

function jobEl(j, kind, pos) {
  const meta = [h('span', j.profile || '직접'), h('span', jobGpuLabel(j)), j.vram ? h('span', `VRAM ${j.vram}`) : null, h('span', `RAM ${j.ram}`),
    h('span', j.client || ''), h('span', `우선 ${j.prio}`)];
  if (kind === 'run') meta.push(h('span', `${dur(j.ran)} 째`), j.usage ? h('span', `실측 ${j.usage.vram != null ? j.usage.vram.toFixed(1) + '/' : ''}${j.usage.ram != null ? j.usage.ram.toFixed(1) : '?'}GB`) : null);
  if (kind === 'q') meta.push(h('span', `${dur(j.waited)} 기다림`));
  if (kind === 'done') meta.push(h('span', `${dur(j.ran)} 걸림`), j.ended ? h('span', ago(j.ended)) : null, j.peak ? h('span', `최고 ${j.peak.vram != null ? j.peak.vram.toFixed(1) + '/' : ''}${(j.peak.ram || 0).toFixed(1)}GB`) : null);
  const acts = [];
  if (kind === 'q' && j.needs_approval) acts.push(h('button.btn.small.primary', { onclick: () => approve(j) }, icon('check'), '승인(Qwen4 내림)'));
  if (kind !== 'done') acts.push(h('button.btn.small.ghost', { onclick: () => cancel(j) }, icon('x'), kind === 'run' ? '멈추기' : '빼기'));
  acts.push(h('button.btn.small.ghost', { onclick: () => showLog(j) }, icon('list'), '기록'));
  return h('div.job' + (j.needs_approval ? '.appr' : ''),
    h('div.top', pos ? h('span.pos', pos) : null, h('b', { title: j.id }, j.name), stateChip(j)),
    h('div.meta', meta),
    j.why && kind === 'q' ? h('div.why', j.why) : null,
    j.note ? h('div.note', j.note) : null,
    h('div.acts', acts));
}

function timeline(g, now) {
  const span = 3600, t0 = now - span;
  const lanes = {};
  const laneOf = (j) => j.gpu === 'cpu' ? 'CPU' : j.on != null ? 'GPU' + j.on : null;
  const items = [...(g.recent || []), ...(g.running || [])];
  for (const j of items) {
    const ln = laneOf(j);
    if (!ln) continue;
    const end = j.state === 'running' ? now : j.ended;
    if (!end || j.ran == null) continue;
    const start = end - j.ran;
    if (end < t0) continue;
    (lanes[ln] = lanes[ln] || []).push({ j, s: Math.max(start, t0), e: end });
  }
  const names = ['GPU0', 'GPU1', 'CPU'];
  // 뒤 바탕 = 사용률(10초마다, 작업 줄 밖 Qwen4·ComfyUI 부하 포함), 앞 막대 = 작업 줄 작업
  const hist = (g.hist || []).filter((x) => x[0] >= t0);
  // 「기록 N분째」는 가장 오래된 기록 시각으로 판단 — 표본 개수(360개 미만)로 보면 359↔360개를 오가며
  // 줄이 4초마다 나타났다 사라져 아래 화면이 밀렸다(12-09). 서버가 뜬 뒤 58분까지만 보이고 그 뒤로는 다시 안 나온다.
  const since = ((g.hist || [])[0] || [])[0];
  const partial = !!since && since > t0 + 120;
  const area = (n) => {
    const pts = hist.map((x) => [x[0], n === 'CPU' ? x[2] : ((x[1] || {})[n.slice(3)] || [0])[0]]);
    if (pts.length < 2) return null;
    const X = (t) => ((t - t0) / span * 100).toFixed(2), Y = (u) => (100 - Math.min(100, u)).toFixed(1);
    let d = `M${X(pts[0][0])} 100`;
    for (const [t, u] of pts) d += `L${X(t)} ${Y(u)}`;
    d += `L${X(pts[pts.length - 1][0])} 100Z`;
    const avg = Math.round(pts.reduce((a, p) => a + p[1], 0) / pts.length);
    return h('div.util', { title: `${n} 사용률 — 지금 ${pts[pts.length - 1][1]}% · 이 구간 평균 ${avg}%`, html: `<svg viewBox="0 0 100 100" preserveAspectRatio="none"><path d="${d}"/></svg>` });
  };
  const rows = names.map((n) => h('div.tl-row', h('span.lane-n', n), h('div.lane', area(n), ...(lanes[n] || []).map(({ j, s, e }) => h('i.' + (j.state === 'running' ? 'running' : j.state === 'done' && !j.rc ? 'done' : /cancel/.test(j.state) ? 'cancelled' : 'failed'), {
    title: `${j.name} · ${j.profile || ''} · ${dur(j.ran)} · ${j.state}${j.rc ? ' rc=' + j.rc : ''}`,
    style: { left: ((s - t0) / span * 100) + '%', width: Math.max(0.4, (e - s) / span * 100) + '%' },
    onclick: () => showLog(j),
  })))));
  return h('div.timeline', rows, h('div.tl-axis', h('span', '60분 전'), h('span', '30분'), h('span', '지금')),
    h('div.tl-legend', h('span', h('i.u'), '사용률(작업 줄 밖 상주 모델 포함)'), h('span', h('i.j'), '작업 줄 작업'),
      partial ? h('span.faint', `기록 ${Math.round((now - since) / 60)}분째(Bridge 서버가 뜬 뒤부터)`) : null));
}

async function approve(j) {
  if (!await confirmDlg('작업 승인', `「${j.name}」을 승인하면 ${S.gpuName}가 상주 모델(Qwen4)을 내리고 이 작업을 돌립니다.\n작업이 끝나면 Qwen4가 다시 올라옵니다(약 40초). 그동안 Qwen4 세션은 응답이 멈춥니다.`, { ok: '승인' })) return;
  try { await api('/api/gpu2/approve', { ref: j.id }); toast('승인했습니다'); A.refreshGpu(true); }
  catch (e) { toastErr(e); }
}

async function cancel(j) {
  if (!await confirmDlg(j.state === 'running' ? '작업 멈추기' : '줄에서 빼기', `「${j.name}」(${j.client || ''})을 ${j.state === 'running' ? '멈춥니다. 하던 일은 버려집니다' : '줄에서 뺍니다'}.\n다른 세션이 넣은 작업일 수 있습니다.`, { ok: j.state === 'running' ? '멈추기' : '빼기', danger: true })) return;
  try { await api('/api/gpu2/cancel', { ref: j.id }); toast('요청했습니다'); A.refreshGpu(true); }
  catch (e) { toastErr(e); }
}

async function showLog(j) {
  const pre = h('pre.out-pre', { style: { maxHeight: '60vh', margin: '0' } }, '읽는 중…');
  modal({ title: `기록 · ${j.name}`, body: pre, cls: 'lg' });
  try {
    const r = await fetch(U(`/api/gpu2/log?ref=${encodeURIComponent(j.id)}&n=300`), { headers: { 'X-Bridge': '1' } });
    pre.textContent = (await r.text()) || '(기록 없음)';
    pre.scrollTop = pre.scrollHeight;
  } catch (e) { pre.textContent = e.message; }
}
