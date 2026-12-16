// 터미널 도크: 가운데 창을 위(대화)·아래(터미널)로 나눈다. 예전에는 오른쪽 판의 탭이라 좁았다(12-15 사용자 요청).
// 높이는 위 경계선을 끌어 정하고(LS termH), 최대화하면 대화를 가리고 가운데 전체를 쓴다. 숨겨도 셸은 서버에서 계속 돈다.
import { h, icon, api, toastErr, confirmDlg, LS, $, U, narrow } from './util.js';
import { S, on, emit } from './state.js';
import { t } from './i18n.js';

let A, dock, tabsEl, box, keysEl, center;
let term = null;     // 붙어 있는 터미널 {id, x, ws, fit, ro}
let curId = null;
let ctrlOn = false;
const H_MIN = 140;
const hMax = () => Math.max(H_MIN, innerHeight - 220);

export function initTermDock(actions) {
  A = actions;
  dock = $('#termdock');
  center = $('#center');
  tabsEl = h('div.term-tabs');
  box = h('div.term-box');
  keysEl = h('div.term-keys', termKeys());
  dock.replaceChildren(resizer(),
    h('div.td-head', icon('term', 'td-ic'), tabsEl,
      h('button.icon-btn.sm', { title: t('최대화/되돌리기 — 대화를 가리고 가운데 전체를 씁니다'), onclick: toggleMax }, icon('max')),
      h('button.icon-btn.sm', { title: t('숨기기 (Ctrl+`) — 셸은 계속 돕니다'), onclick: hideTerm }, icon('down'))),
    box, keysEl);
  applyHeight();
  on('state', () => { if (termOpen()) renderTabs(); });
  addEventListener('resize', () => { if (termOpen()) applyHeight(); });
  addEventListener('keydown', (e) => {
    if (e.ctrlKey && !e.metaKey && !e.altKey && (e.key === '`' || e.code === 'Backquote')) { e.preventDefault(); e.stopPropagation(); toggleTerm(); }
  }, true);
  if (LS.get('termOpen', false) && !narrow() && S.terms.some((x) => !x.exited)) showTerm();
  else LS.set('termOpen', false);
}

export const termOpen = () => !!dock && !dock.hidden;

function applyHeight() {
  const max = LS.get('termMax', false);
  center.classList.toggle('term-max', max && termOpen());
  dock.style.height = max ? '' : Math.min(Math.max(H_MIN, LS.get('termH', 320)), hMax()) + 'px';
}

function toggleMax() {
  LS.set('termMax', !LS.get('termMax', false));
  applyHeight();
  if (term) term.x.focus();
}

function resizer() {
  const el = h('div.td-resize', { title: t('끌어서 높이 조절 · 두 번 누르면 기본 높이') });
  let y0 = 0, h0 = 0;
  const move = (e) => { dock.style.height = Math.min(Math.max(H_MIN, h0 + (y0 - e.clientY)), hMax()) + 'px'; };
  el.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || LS.get('termMax', false)) return;
    e.preventDefault();
    y0 = e.clientY; h0 = dock.getBoundingClientRect().height;
    el.setPointerCapture(e.pointerId);
    document.body.classList.add('resizing-y');
    el.classList.add('on');
    el.addEventListener('pointermove', move);
  });
  const end = (e) => {
    if (!el.classList.contains('on')) return;
    el.removeEventListener('pointermove', move);
    el.classList.remove('on');
    document.body.classList.remove('resizing-y');
    try { el.releasePointerCapture(e.pointerId); } catch { }
    LS.set('termH', Math.round(dock.getBoundingClientRect().height));
  };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
  el.addEventListener('dblclick', () => { LS.set('termH', 320); LS.set('termMax', false); applyHeight(); });
  return el;
}

/** 도크를 연다. pid가 있으면 그 프로젝트의 셸(없으면 새로 띄움)을 보여 준다 */
export function showTerm(pid) {
  dock.hidden = false;
  LS.set('termOpen', true);
  applyHeight();
  const alive = S.terms.filter((x) => !x.exited);
  if (pid && !alive.some((x) => x.project === pid)) { newTerm(pid); emit('term'); return; }
  const want = (pid && alive.find((x) => x.project === pid)) || (curId && alive.find((x) => x.id === curId)) || alive[0];
  renderTabs();
  if (want) { if (!term || term.id !== want.id) attach(want.id); else term.x.focus(); }
  else {
    detach();
    box.replaceChildren(h('div.empty-s', { style: { color: '#aaa' } }, t('열린 터미널이 없습니다. '),
      h('a', { href: '#', onclick: (e) => { e.preventDefault(); pickNew(e); } }, t('프로젝트 폴더에서 셸 열기'))));
  }
  emit('term');
}

export function hideTerm() {
  detach();
  dock.hidden = true;
  center.classList.remove('term-max');
  LS.set('termOpen', false);
  emit('term');
}

/** 열기/닫기 — 열 때 셸이 하나도 없으면 지금 보는 세션의 프로젝트에서 하나 띄운다 */
export function toggleTerm() {
  if (termOpen()) return hideTerm();
  const s = S.cur && S.sessions.get(S.cur);
  const pid = (s && s.project) || (S.draft && S.draft.project) || null;
  showTerm(S.terms.some((x) => !x.exited) ? undefined : pid || undefined);
}

function pickNew(e) {
  A.pickProject(e, (pid) => newTerm(pid), S.cur ? (S.sessions.get(S.cur) || {}).project : null);
}

function renderTabs() {
  if (!tabsEl) return;
  tabsEl.replaceChildren(
    ...S.terms.map((tm) => h('span.term-tab' + (tm.id === curId ? '.on' : '') + (tm.exited ? '.dead' : ''), { onclick: () => { if (!tm.exited) attach(tm.id); }, title: tm.cwd },
      tm.title, h('button.icon-btn.sm', { title: t('닫기'), onclick: (e) => { e.stopPropagation(); closeTerm(tm); } }, icon('x')))),
    h('button.icon-btn.sm', { title: t('새 터미널'), onclick: pickNew }, icon('plus')));
}

export async function newTerm(pid) {
  try {
    const tm = await api('/api/terms', { project: pid });
    S.terms = [...S.terms.filter((x) => x.id !== tm.id), tm];
    curId = tm.id;
    if (!termOpen()) { dock.hidden = false; LS.set('termOpen', true); applyHeight(); }
    renderTabs();
    attach(tm.id);
    emit('term');
  } catch (e) { toastErr(e); }
}

async function closeTerm(tm) {
  if (!tm.exited && !await confirmDlg(t('터미널 닫기'), t('「{0}」 셸을 끝냅니다. 돌고 있는 명령도 함께 멈춥니다.', tm.title), { ok: t('닫기'), danger: true })) return;
  await api(`/api/terms/${tm.id}/close`, {}).catch(() => { });
  S.terms = S.terms.filter((x) => x.id !== tm.id);
  if (curId === tm.id) { detach(); curId = null; }
  if (S.terms.some((x) => !x.exited)) showTerm(); else hideTerm();
}

function detach() {
  if (!term) return;
  try { term.ro.disconnect(); } catch { }
  clearInterval(term.ka); clearTimeout(term.re);
  try { term.ws.close(); } catch { }
  try { term.x.dispose(); } catch { }
  term = null;
}

const retry = {};
function attach(id) {
  detach();
  curId = id;
  renderTabs();
  box.replaceChildren();
  const x = new window.Terminal({
    fontFamily: '"SF Mono", Menlo, "JetBrains Mono", monospace', fontSize: innerWidth < 860 ? 12 : 13, cursorBlink: true, scrollback: 8000,
    allowProposedApi: true, macOptionIsMeta: true,
    theme: { background: '#111214', foreground: '#e6e6e6', cursor: '#7088ff', selectionBackground: '#3a4a8a' },
  });
  const fit = new window.FitAddon.FitAddon();
  x.loadAddon(fit);
  try { x.loadAddon(new window.WebLinksAddon.WebLinksAddon()); } catch { }
  x.open(box);
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${U(`/api/terms/${id}/ws`)}`);
  ws.binaryType = 'arraybuffer';
  const tm = { id, x, ws, fit };
  term = tm;
  const sendSize = () => { if (ws.readyState === 1) ws.send(JSON.stringify({ r: [x.cols, x.rows] })); };
  ws.onopen = () => { retry[id] = 0; try { fit.fit(); } catch { } sendSize(); x.focus(); };
  // 유지 신호(12-12): 출력 없는 긴 명령(git add 등) 동안 Cloudflare가 쉬는 웹소켓을 100초에 끊었다 — 25초마다 빈 메시지(서버는 무시)
  tm.ka = setInterval(() => { if (ws.readyState === 1) ws.send('{"p":1}'); }, 25000);
  ws.onmessage = (e) => {
    if (typeof e.data === 'string') {
      try {
        const o = JSON.parse(e.data);
        if (o.t === 'exit') {
          x.write('\r\n\x1b[90m[' + t('셸이 끝났습니다 ({0})', o.code) + ']\x1b[0m\r\n');
          const it = S.terms.find((q) => q.id === id);
          if (it) it.exited = { code: o.code };
          renderTabs();
          emit('term');
        }
      } catch { }
      return;
    }
    x.write(new Uint8Array(e.data));
  };
  ws.onclose = () => {
    clearInterval(tm.ka);
    if (term !== tm) return;
    const it = S.terms.find((q) => q.id === id);
    const n = retry[id] = (retry[id] || 0) + 1;
    // 셸이 살아 있으면 스스로 다시 붙는다(최근 출력 300KB를 다시 받음) — 연달아 5번 실패하면 멈춤
    if (it && !it.exited && n <= 5) {
      x.write('\r\n\x1b[90m[' + t('연결이 끊겼습니다 — {0}초 뒤 다시 붙습니다', n * 2) + ']\x1b[0m\r\n');
      tm.re = setTimeout(() => { if (term === tm) attach(id); }, n * 2000);
    } else {
      x.write('\r\n\x1b[90m[' + t('연결이 끊겼습니다 — 탭을 다시 누르면 이어 붙습니다') + ']\x1b[0m\r\n');
    }
  };
  x.onData((d) => {
    if (ctrlOn && d.length === 1) {
      const c = d.toUpperCase().charCodeAt(0);
      if (c >= 64 && c <= 95) d = String.fromCharCode(c - 64);
      ctrlOn = false;
      const k = keysEl.querySelector('[data-k=ctrl]');
      if (k) k.classList.remove('on');
    }
    if (ws.readyState === 1) ws.send(JSON.stringify({ i: d }));
  });
  x.onResize(sendSize);
  tm.ro = new ResizeObserver(() => { try { fit.fit(); } catch { } });
  tm.ro.observe(box);
}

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
