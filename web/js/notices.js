// 알림 막대·기록 — 다른 세션이 끝나거나(done) 응답을 기다리거나(ask) 오류로 멈추면(error)
//   ① 가운데 머리줄 바로 아래에 긴 막대로 띄운다([x]로 닫기, 10초 뒤 저절로 닫힘 — 마우스를 올려 두면 기다림)
//   ② 기록에 남긴다(브라우저 localStorage, 최근 50개) — 머리줄의 종 단추를 누르면 기록을 보고, 누르면 그 세션으로.
// 입력창 위에 뜨는 짧은 알림(util.toast)은 그대로 다른 용도(저장됨·오류 등)에 쓴다.
import { h, icon, ago, LS, setBarSink } from './util.js';
import { t, L } from './i18n.js';

const KEY = 'notices';
const SEEN = 'notices.seen';
const MAX = 50;
const SHOW_MS = 10000;
const ON_SCREEN = 3;            // 한꺼번에 보이는 막대 수(넘으면 오래된 것부터 닫음)
const ICON = { done: 'check', ask: 'bell', error: 'alert' };

let area = null;                // 머리줄과 본문 사이 막대 자리(chat.js 가 붙인다)
let bellEl = null, badgeEl = null, pop = null;
let openFn = () => { };

const list = () => LS.get(KEY, []);
const unread = () => { const seen = LS.get(SEEN, 0); return list().filter((n) => n.ts > seen).length; };

/** chat.js: 막대 자리 · 세션 열기 함수 */
export function initNotices({ open }) {
  openFn = open || openFn;
  setBarSink(barOnly);              // util.toast(…, { bar: true }) 도 이 막대로(업무 지도·진행 현황 같은 배경 작업 알림)
  area = h('div.notice-area');
  return area;
}

/** 머리줄 오른쪽 종 단추(하나를 만들어 두고 머리줄을 다시 그릴 때마다 옮겨 붙인다) */
export function bell() {
  if (!bellEl) {
    badgeEl = h('span.nb-badge', { hidden: true });
    bellEl = h('button.icon-btn.nb-bell', { title: t('알림 기록'), onclick: (e) => { e.stopPropagation(); pop ? closePop() : openPop(); } }, icon('bell'), badgeEl);
    syncBadge();
  }
  return bellEl;
}

function syncBadge() {
  if (!badgeEl) return;
  const n = unread();
  badgeEl.hidden = !n;
  badgeEl.textContent = n > 9 ? '9+' : String(n);
  bellEl.title = n ? t('알림 기록 — 새 알림 {0}개', n) : t('알림 기록');
}

/** util.toast(msg, { bar: true, err, action }) → 막대 + 기록(기록에는 글만 — 단추 동작은 막대에서만) */
function barOnly(msg, opts = {}) {
  notice({ text: typeof msg === 'string' ? msg : (msg && msg.textContent) || '', kind: opts.err ? 'error' : 'info', action: opts.action || null });
}

/** 알림 하나: {text, kind: 'done'|'ask'|'error'|'info', sid, title, action: {label, fn}} */
export function notice({ text, kind = 'done', sid = null, title = '', action = null }) {
  const item = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), ts: Date.now(), text, kind, sid, title };
  const all = [item, ...list()].slice(0, MAX);
  LS.set(KEY, all);
  syncBadge();
  if (pop) renderPop();
  showBar(item, action);
}

function showBar(item, action) {
  if (!area) return;
  let timer = null;
  const close = () => { clearTimeout(timer); el.classList.add('out'); setTimeout(() => el.remove(), 180); };
  const arm = () => { clearTimeout(timer); timer = setTimeout(close, SHOW_MS); };
  const el = h('div.notice.' + item.kind, { role: 'status', onmouseenter: () => clearTimeout(timer), onmouseleave: arm },
    icon(ICON[item.kind] || 'info'),
    h('span.nt', item.text),
    action ? h('button.btn.small', { onclick: () => { action.fn(); close(); } }, action.label)
      : item.sid ? h('button.btn.small', { onclick: () => { openFn(item.sid); close(); } }, t('열기')) : null,
    h('button.icon-btn.sm.nx', { title: t('닫기'), onclick: close }, icon('x')));
  area.prepend(el);
  [...area.children].slice(ON_SCREEN).forEach((x) => x.remove());
  arm();
}

// ---------- 기록 창(종 단추 아래) ----------
function openPop() {
  pop = h('div.nb-pop', { onmousedown: (e) => e.stopPropagation() });
  document.body.appendChild(pop);
  renderPop();
  LS.set(SEEN, Date.now());
  syncBadge();
  setTimeout(() => document.addEventListener('mousedown', closePop, { once: true }), 0);
  addEventListener('keydown', escClose);
}

function closePop() {
  if (!pop) return;
  pop.remove();
  pop = null;
  removeEventListener('keydown', escClose);
}
const escClose = (e) => { if (e.key === 'Escape') closePop(); };

function renderPop() {
  const items = list();
  const r = bellEl.getBoundingClientRect();
  pop.style.top = (r.bottom + 6) + 'px';
  pop.style.right = Math.max(8, innerWidth - r.right) + 'px';
  pop.replaceChildren(
    h('div.nb-h', h('b', t('알림 기록')), h('span.faint', items.length ? t('최근 {0}개', items.length) : ''),
      items.length ? h('button.btn.ghost.small', { onclick: () => { LS.set(KEY, []); syncBadge(); renderPop(); } }, t('모두 지우기')) : null),
    items.length
      ? h('div.nb-list', items.map((n) => h('div.nb-item.' + n.kind, {
        title: n.sid ? t('누르면 그 세션을 엽니다') : '',
        onclick: () => { if (n.sid) { closePop(); openFn(n.sid); } },
      }, icon(ICON[n.kind] || 'info'), h('div.grow', h('div.nt', n.text), h('small.faint', ago(n.ts / 1000)))))
      )
      : h('p.nb-empty', L('아직 알림이 없습니다', 'No notifications yet')));
}
