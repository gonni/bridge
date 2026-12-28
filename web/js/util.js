// 공용 도구: DOM 만들기, 아이콘, API 호출, 알림·대화상자·메뉴, 형식 맞추기
import { t, L, LOCALE } from './i18n.js';

// 조건부 자식(null·false·배열)을 그대로 넘겨도 되게 — 'null' 글자가 찍히지 않도록
for (const m of ['replaceChildren', 'append', 'prepend']) {
  const orig = Element.prototype[m];
  Element.prototype[m] = function (...kids) { return orig.apply(this, kids.flat(Infinity).filter((k) => k != null && k !== false)); };
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** h('div.cls#id', {attrs/on…}, ...children) */
export function h(tag, attrs, ...kids) {
  let [name, ...rest] = tag.split(/(?=[.#])/);
  const el = document.createElement(name || 'div');
  for (const r of rest) {
    if (r[0] === '.') el.classList.add(r.slice(1));
    else if (r[0] === '#') el.id = r.slice(1);
  }
  if (attrs != null && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    kids.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) { el.addEventListener(k.slice(2).toLowerCase(), v); el.__on = true; }
    else if (k === 'class') el.className += ' ' + v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  add(el, kids);
  return el;
}
/** 주기적으로 다시 그리는 화면용: 새로 만든 자식들로 parent를 맞추되, 같은 부분은 기존 요소를 그대로 둔다.
 *  replaceChildren으로 통째로 바꾸면 마우스가 올라간 버튼이 매번 새 요소가 되어 hover 색 전환이 다시 일어나
 *  화면이 4초마다 움찔거린다(12-09 gpu2 탭 「최근 끝난 작업」). 이벤트가 달린 요소(h()의 on…)는 내용이
 *  같을 때만 남기고, 다르면 새 요소로 바꾼다(옛 처리기가 옛 자료를 붙잡지 않게). */
export function patch(parent, kids) {
  const list = [];
  add({ appendChild: (n) => list.push(n) }, kids);
  const old = [...parent.childNodes];
  for (let i = 0; i < list.length; i++) {
    const a = old[i], b = list[i];
    if (!a) parent.appendChild(b);
    else morph(a, b);
  }
  for (let i = list.length; i < old.length; i++) old[i].remove();
}
function morph(a, b) {
  if (a.isEqualNode(b)) return;
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName || a.nodeType !== 1 || b.__on || a.__on
      || a.tagName === 'svg') {
    if (a.nodeType === 3 && b.nodeType === 3) { a.nodeValue = b.nodeValue; return; }
    a.replaceWith(b);
    return;
  }
  const open = a.tagName === 'DETAILS' ? a.open : null;   // 사용자가 펼친 것은 그대로
  for (const at of [...a.attributes]) if (!b.hasAttribute(at.name)) a.removeAttribute(at.name);
  for (const at of [...b.attributes]) if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
  if (open != null) a.open = open;
  const ac = [...a.childNodes], bc = [...b.childNodes];
  for (let i = 0; i < bc.length; i++) {
    if (!ac[i]) a.appendChild(bc[i]);
    else morph(ac[i], bc[i]);
  }
  for (let i = bc.length; i < ac.length; i++) ac[i].remove();
}
function add(el, kids) {
  for (const k of kids) {
    if (k == null || k === false) continue;
    if (Array.isArray(k)) add(el, k);
    else if (k instanceof Node) el.appendChild(k);
    else el.appendChild(document.createTextNode(String(k)));
  }
}

// ---------- 아이콘(Lucide 계열 선) ----------
const P = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  folder: '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/>',
  file: '<path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><path d="M14 2v6h6"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>',
  clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  send: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/>',
  chev: '<path d="m9 18 6-6-6-6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
  search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  gear: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  term: '<path d="m4 17 6-6-6-6M12 19h8"/>',
  git: '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
  gpu: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="8" cy="12" r="2.5"/><circle cx="16" cy="12" r="2.5"/><path d="M6 18v2M10 18v2M14 18v2M18 18v2"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  checks: '<path d="m3 17 2 2 4-4"/><path d="m3 7 2 2 4-4"/><path d="M13 6h8"/><path d="M13 12h8"/><path d="M13 18h8"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  bash: '<path d="m7 15 3-3-3-3M12 15h4"/><rect x="3" y="4" width="18" height="16" rx="2"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  read: '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>',
  web: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
  bot: '<path d="M12 8V4H8"/><rect x="4" y="8" width="16" height="12" rx="2"/><path d="M2 14h2M20 14h2M15 13v2M9 13v2"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  plug: '<path d="M12 22v-5M9 8V2M15 8V2M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
  question: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3M12 17h.01"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  map: '<path d="M14.1 6.3 9.9 3.7a2 2 0 0 0-1.8 0L3.6 6A1 1 0 0 0 3 7v13l5.1-2.6a2 2 0 0 1 1.8 0l4.2 2.6a2 2 0 0 0 1.8 0L20.4 18a1 1 0 0 0 .6-.9V4l-5.1 2.6a2 2 0 0 1-1.8 0Z"/>',
  brain: '<path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/>',
  monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  power: '<path d="M12 2v10M18.4 6.6a9 9 0 1 1-12.77.04"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  pin: '<path d="M12 17v5M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>',
  archive: '<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>',
  trash: '<path d="M3 6h18M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
  move: '<path d="M5 9l-3 3 3 3M9 5l3-3 3 3M15 19l-3 3-3-3M19 9l3 3-3 3M2 12h20M12 2v20"/>',
  rename: '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  panel: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M15 3v18"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  zap: '<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  plan: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  sparkle: '<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/>',
  hash: '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  max: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  code: '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
  user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  brief: '<rect x="2" y="7" width="20" height="13" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2M2 13h20"/>',
  phone: '<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/>',
};
export function icon(name, cls) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('fill', 'none');
  s.setAttribute('stroke', 'currentColor');
  s.setAttribute('stroke-width', '2');
  s.setAttribute('stroke-linecap', 'round');
  s.setAttribute('stroke-linejoin', 'round');
  s.innerHTML = P[name] || P.info;
  if (cls) s.setAttribute('class', cls);
  return s;
}

// ---------- API ----------
export class HttpError extends Error {
  constructor(status, msg) { super(msg); this.status = status; }
}
// 하위 경로(example.com/code/)에서도 돌게: 서버가 <html data-base>에 접두사를 적어 준다
export const BASE = (document.documentElement.dataset.base || '').replace(/\/$/, '');
export const U = (p) => (p.startsWith('/') ? BASE + p : p);

/** 파일 하나 올리기(XHR — 진행률) → {status, data}. 끊기면 status 0.
 *  큰 파일은 조각으로 나눠 보낸다: Cloudflare를 거치면 요청 하나가 100MB를 넘을 때 413으로 막힌다. */
const PART = 32 * 1024 * 1024;
const sent = new WeakMap();   // 파일 → 다 올려 둔 조각 id(「이미 있음」 뒤 덮어쓰기에서 다시 올리지 않게)
function post(url, body, headers, onProg) {
  return new Promise((res) => {
    const x = new XMLHttpRequest();
    x.open('POST', U(url));
    x.setRequestHeader('X-Bridge', '1');
    for (const [k, v] of Object.entries(headers || {})) x.setRequestHeader(k, v);
    if (onProg) x.upload.onprogress = (e) => { if (e.lengthComputable) onProg(e.loaded); };
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch { } res({ status: x.status, data: d || {} }); };
    x.onerror = () => res({ status: 0, data: {} });
    x.send(body);
  });
}
export async function sendFile(url, file, headers, onProg) {
  if (file.size <= PART) return post(url, file, headers, onProg);
  let up = sent.get(file);
  if (!up) {
    up = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join('');
    for (let off = 0; off < file.size; off += PART) {
      let r;
      for (let i = 0; i < 3; i++) {     // 끊김·게이트웨이 오류는 그 조각만 다시
        if (i) await new Promise((ok) => setTimeout(ok, 1500 * i));
        r = await post(`/api/upload/part?up=${up}&off=${off}`, file.slice(off, off + PART), null, (n) => onProg(off + n));
        if (r.status && r.status < 500) break;
      }
      if (r.status !== 200) return r;
    }
  }
  const r = await post(`${url}${url.includes('?') ? '&' : '?'}up=${up}&size=${file.size}`, null, headers);
  if (r.status === 409) sent.set(file, up); else sent.delete(file);
  return r;
}

export async function api(path, body, opts = {}) {
  const init = { method: body === undefined && !opts.method ? 'GET' : (opts.method || 'POST'), headers: { 'X-Bridge': '1' }, credentials: 'same-origin' };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const r = await fetch(U(path), init);
  const ct = r.headers.get('Content-Type') || '';
  const data = ct.includes('json') ? await r.json().catch(() => ({})) : await r.text();
  if (!r.ok) {
    if (r.status === 401 && !opts.noAuthRedirect) window.dispatchEvent(new Event('bridge:unauth'));
    throw new HttpError(r.status, (data && data.error) || `HTTP ${r.status}`);
  }
  return data;
}

// ---------- 형식 ----------
export function ago(ts) {
  if (!ts) return '';
  const s = (Date.now() / 1000) - (typeof ts === 'string' ? Date.parse(ts) / 1000 : ts);
  if (s < 45) return t('방금');
  if (s < 3600) return t('{0}분 전', Math.round(s / 60));
  if (s < 86400) return t('{0}시간 전', Math.round(s / 3600));
  if (s < 86400 * 7) return t('{0}일 전', Math.round(s / 86400));
  const d = new Date((typeof ts === 'string' ? Date.parse(ts) : ts * 1000));
  return `${d.getMonth() + 1}/${d.getDate()}`;
}
/** 목록용 짧은 표기: 방금 · 5분 · 3시간 · 2일 · 12/3 */
export function agoShort(ts) {
  if (!ts) return '';
  const ms = typeof ts === 'string' ? Date.parse(ts) : ts * 1000;
  const s = (Date.now() - ms) / 1000;
  if (s < 45) return L('방금', 'now');
  if (s < 3600) return Math.round(s / 60) + L('분', 'm');
  if (s < 86400) return Math.round(s / 3600) + L('시간', 'h');
  if (s < 86400 * 7) return Math.round(s / 86400) + L('일', 'd');
  const d = new Date(ms);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}
export function clock(ts) {
  const d = new Date(typeof ts === 'string' ? Date.parse(ts) : ts * 1000);
  return d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
}
export function dur(s) {
  if (s == null) return '';
  s = Math.max(0, Math.round(s));
  if (s < 60) return t('{0}초', s);
  if (s < 3600) return t('{0}분 ', Math.floor(s / 60)) + (s % 60 ? t('{0}초', s % 60) : '');
  return t('{0}시간 {1}분', Math.floor(s / 3600), Math.floor((s % 3600) / 60));
}
export function size(n) {
  if (n == null) return '';
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
  if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
  return (n / 1073741824).toFixed(2) + ' GB';
}
export function tok(n) {
  if (!n) return '0';
  if (n < 1000) return String(n);
  if (n < 1e6) return (n / 1000).toFixed(n < 10000 ? 1 : 0) + 'K';
  if (n < 1e9) return (n / 1e6).toFixed(n < 1e7 ? 2 : 1) + 'M';
  return (n / 1e9).toFixed(2) + 'B';
}
export const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
export const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, () => (Math.random() * 16 | 0).toString(16)));
export const isTouch = () => matchMedia('(hover: none)').matches;
export const narrow = () => matchMedia('(max-width: 860px)').matches;

// ---------- 알림 ----------
// opts.bar: 배경 작업 알림(업무 지도·진행 현황 등) — 머리줄 아래 막대로(notices.js 가 setBarSink 로 받는 곳을 정함)
let barSink = null;
export function setBarSink(fn) { barSink = fn; }
export function toast(msg, opts = {}) {
  if (opts.bar && barSink) { barSink(msg, opts); return; }
  const el = h('div.toast' + (opts.err ? '.err' : ''), msg);
  if (opts.action) el.appendChild(h('a.ta', { onclick: () => { opts.action.fn(); el.remove(); } }, opts.action.label));
  document.getElementById('toasts').appendChild(el);
  setTimeout(() => el.remove(), opts.ms || (opts.err ? 6000 : 2800));
}
export const toastErr = (e) => toast(e && e.message ? e.message : String(e), { err: true });

// ---------- 대화상자 ----------
export function modal({ title, body, foot, cls = '', onClose, dismiss = true, focus = true }) {   // focus: false = 첫 입력칸으로 내려가지 않고 창 맨 위에서 시작
  const root = document.getElementById('modal-root');
  const close = () => { scrim.remove(); document.removeEventListener('keydown', onKey); onClose && onClose(); };
  const onKey = (e) => { if (e.key === 'Escape' && dismiss) { e.stopPropagation(); close(); } };
  const box = h('div.modal' + (cls ? '.' + cls : ''),
    title ? h('div.modal-h', h('h3', title), h('button.icon-btn', { onclick: close, title: t('닫기') }, icon('x'))) : null,
    h('div.modal-b', body),
    foot ? h('div.modal-f', foot) : null);
  const scrim = h('div.scrim', { onmousedown: (e) => { if (e.target === scrim && dismiss) close(); } }, box);
  root.appendChild(scrim);
  document.addEventListener('keydown', onKey);
  if (focus) setTimeout(() => { const f = box.querySelector('[autofocus], input, textarea, select'); f && f.focus(); }, 30);
  else { box.tabIndex = -1; box.focus({ preventScroll: true }); }
  return { close, box };
}
export function confirmDlg(title, text, { ok = L('확인', 'OK'), danger = false } = {}) {
  return new Promise((res) => {
    let done = false;
    const m = modal({
      title, body: h('p', { style: { margin: '0', whiteSpace: 'pre-wrap' } }, text),
      foot: [h('button.btn', { onclick: () => { done = true; m.close(); res(false); } }, L('취소', 'Cancel')),
        h('button.btn' + (danger ? '.danger.solid' : '.primary'), { onclick: () => { done = true; m.close(); res(true); } }, ok)],
      onClose: () => { if (!done) res(false); },
    });
  });
}
export function promptDlg(title, value = '', { ok = L('확인', 'OK'), placeholder = '' } = {}) {
  return new Promise((res) => {
    let done = false;
    const inp = h('input.input', { value, placeholder, autofocus: true, onkeydown: (e) => { if (e.key === 'Enter' && !e.isComposing) go(); } });
    const go = () => { done = true; m.close(); res(inp.value); };
    const m = modal({ title, body: inp, foot: [h('button.btn', { onclick: () => { done = true; m.close(); res(null); } }, L('취소', 'Cancel')), h('button.btn.primary', { onclick: go }, ok)], onClose: () => { if (!done) res(null); } });
    setTimeout(() => inp.select(), 40);
  });
}

// ---------- 메뉴 ----------
let curMenu = null;
export function menu(anchorOrEvent, items) {
  closeMenu();
  const el = h('div.menu');
  for (const it of items) {
    if (!it) continue;
    if (it === '-') { el.appendChild(h('div.ms')); continue; }
    if (it.head) { el.appendChild(h('div.mh', it.head)); continue; }
    el.appendChild(h('div.mi' + (it.danger ? '.danger' : ''), { onclick: (e) => { e.stopPropagation(); closeMenu(); it.fn(); } }, it.icon ? icon(it.icon) : null, it.label));
  }
  document.body.appendChild(el);
  let x, y;
  if (anchorOrEvent instanceof Event && anchorOrEvent.clientX) { x = anchorOrEvent.clientX; y = anchorOrEvent.clientY; }
  else {
    const r = (anchorOrEvent.currentTarget || anchorOrEvent.target || anchorOrEvent).getBoundingClientRect();
    x = r.left; y = r.bottom + 4;
  }
  const mw = el.offsetWidth, mh = el.offsetHeight;
  x = Math.min(x, innerWidth - mw - 8); y = y + mh > innerHeight - 8 ? Math.max(8, y - mh - 30) : y;
  el.style.left = Math.max(8, x) + 'px'; el.style.top = y + 'px';
  curMenu = el;
  setTimeout(() => document.addEventListener('mousedown', outside, true), 0);
  return el;
}
function outside(e) { if (curMenu && !curMenu.contains(e.target)) closeMenu(); }
export function closeMenu() {
  if (curMenu) { curMenu.remove(); curMenu = null; }
  document.removeEventListener('mousedown', outside, true);
}

export function lightbox(src) {
  const el = h('div.lightbox', { onclick: () => el.remove() }, h('img', { src }));
  document.body.appendChild(el);
}

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast(t('복사했습니다')); }
  catch { const ta = h('textarea', { style: { position: 'fixed', opacity: '0' } }); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast(t('복사했습니다')); }
}

export function shq(s) { return /^[A-Za-z0-9_\/.:@%+=,-]+$/.test(s) ? s : "'" + s.replace(/'/g, "'\\''") + "'"; }

export const LS = {
  get(k, d) { try { const v = localStorage.getItem('bridge.' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('bridge.' + k, JSON.stringify(v)); } catch { } },
  del(k) { try { localStorage.removeItem('bridge.' + k); } catch { } },
};
