// 왼쪽: 프로젝트(세션 묶음)·세션 목록·gpu2 한 줄 상태
import { h, icon, api, ago, menu, promptDlg, confirmDlg, toast, toastErr, $, LS } from './util.js';
import { S, sessionsOf, runState, on } from './state.js';
import { netBadge } from './net.js';
import { projectUsage, sessionUsage } from './usage.js';
import { openArchive, archiveSession } from './archive.js';
import { tasksPill, T as TK } from './tasks.js';
import { openSummary, openHandoff } from './sumup.js';

let A = {};       // 앱이 넘겨주는 동작들
let scrollEl, pillEl, rateEl;

export function initSidebar(actions) {
  A = actions;
  const side = $('#side');
  const search = h('input', { placeholder: '세션 찾기  (⌘K 빠른 전환)', value: S.filter, oninput: (e) => { S.filter = e.target.value; renderList(); } });
  pillEl = h('button.gpu-pill', { onclick: () => A.openPanel('gpu'), title: 'GPU 작업 줄 보기' });
  scrollEl = h('div.side-scroll');
  rateEl = h('div.rate');
  side.replaceChildren(
    h('div.side-head',
      h('div.brand', h('span.brand-mark'), h('span.grow', 'Bridge'), netBadge(),
        h('button.icon-btn', { title: '새 프로젝트(폴더) 추가', onclick: () => A.newProject() }, icon('plus'))),
      pillEl,
      tasksPill(),
      h('div.search-box', icon('search'), search)),
    scrollEl,
    h('div.side-foot', rateEl,
      h('div.foot-btns',
        h('button.btn.ghost.small', { onclick: () => A.importSessions(), title: '데스크톱·터미널에서 만든 Claude 세션 가져오기' }, icon('inbox'), '가져오기'),
        h('span.grow'),
        h('button.icon-btn', { title: '보관함 — SSD로 옮긴 세션', onclick: () => openArchive(A.open) }, icon('archive')),
        h('button.icon-btn', { title: '설정', onclick: () => A.settings() }, icon('gear')))));
  on('state', renderList);
  on('sess', ({ sid, quiet, prev, sess }) => {
    if (!prev || prev.project !== sess.project || prev.archived !== sess.archived || prev.pinned !== sess.pinned || prev.title !== sess.title || runState(prev) !== runState(sess)) renderList();
    else updateItem(sid);
  });
  on('rate', renderRate);
  on('gpu', renderPill);
  let lastSidx = '';
  on('tasksBoard', () => { const k = JSON.stringify(TK.board && TK.board.sidx); if (k !== lastSidx) { lastSidx = k; renderList(); } });
  renderList();
  renderRate();
  renderPill();
}

function matches(s) {
  const f = S.filter.trim().toLowerCase();
  if (!f) return true;
  return (s.title || '').toLowerCase().includes(f) || (s.summary || '').toLowerCase().includes(f) || s.id.startsWith(f);
}

// ---------- 프로젝트 순서: 직접(끌어서) | 활동순(최근 많이 쓴 순) ----------
const sortMode = () => (S.settings && S.settings.project_sort) === 'activity' ? 'activity' : 'manual';
const HALF = 3;   // 활동 점수 반감기(일)
export function activityScore(p) {
  const now = Date.now() / 1000;
  let sc = 0;
  for (const [day, n] of Object.entries(p.activity || {})) {
    const age = (now - new Date(day + 'T12:00:00').getTime() / 1000) / 86400;
    sc += n * Math.pow(0.5, Math.max(0, age) / HALF);          // 보낸 메시지 수(날마다)
  }
  for (const s of S.sessions.values()) {
    if (s.project !== p.id || s.archived) continue;
    sc += 2 * Math.pow(0.5, Math.max(0, now - (s.updated || 0)) / 86400 / HALF);   // 최근에 움직인 세션
    if (ACTIVE.has(runState(s))) sc += 5;
  }
  return sc;
}
export function orderedProjects() {
  if (sortMode() !== 'activity') return S.projects;
  const sc = new Map(S.projects.map((p) => [p.id, activityScore(p)]));
  return [...S.projects].sort((a, b) => sc.get(b.id) - sc.get(a.id));
}
async function setSort(mode) {
  try { const r = await api('/api/settings', { project_sort: mode }); S.settings = r.settings; } catch (e) { toastErr(e); }
  renderList();
}
/** 순서 바꾸기 — 활동순으로 보던 중이면 지금 보이는 순서에서 출발해 「직접」으로 바뀐다 */
async function saveOrder(ids) {
  const byId = new Map(S.projects.map((p) => [p.id, p]));
  S.projects = ids.map((id) => byId.get(id)).filter(Boolean);
  const wasAct = sortMode() === 'activity';
  if (wasAct) S.settings = { ...S.settings, project_sort: 'manual' };
  renderList();
  try {
    await api('/api/projects/order', { order: ids });
    if (wasAct) { await api('/api/settings', { project_sort: 'manual' }); toast('순서를 직접 정하도록 바꿨습니다'); }
  } catch (e) { toastErr(e); }
}
function moveProject(pid, delta) {
  const ids = orderedProjects().map((p) => p.id);
  const i = ids.indexOf(pid), j = i + delta;
  if (i < 0 || j < 0 || j >= ids.length) return;
  ids.splice(j, 0, ids.splice(i, 1)[0]);
  saveOrder(ids);
}
let dragPid = null;
function dropOn(e, pid) {
  e.preventDefault();
  const el = e.currentTarget;
  el.classList.remove('drop-before', 'drop-after');
  if (!dragPid || dragPid === pid) return;
  const r = el.getBoundingClientRect();
  const after = e.clientY > r.top + r.height / 2;
  const ids = orderedProjects().map((p) => p.id).filter((x) => x !== dragPid);
  ids.splice(ids.indexOf(pid) + (after ? 1 : 0), 0, dragPid);
  dragPid = null;
  saveOrder(ids);
}

export function renderList() {
  if (!scrollEl) return;
  const frag = [];
  if (S.projects.length > 1 && !S.filter.trim()) {
    const md = sortMode();
    frag.push(h('div.proj-sort',
      h('span', '프로젝트'),
      h('span.grow'),
      h('div.seg',
        h('button' + (md === 'manual' ? '.on' : ''), { title: '직접 정한 순서 — 프로젝트 줄을 끌어 옮기거나 메뉴의 위로/아래로', onclick: () => md !== 'manual' && setSort('manual') }, '직접'),
        h('button' + (md === 'activity' ? '.on' : ''), { title: `최근 많이 쓴 순 — 날마다 보낸 메시지 수와 최근에 움직인 세션(${HALF}일마다 절반으로 줄임), 작업 중이면 위로`, onclick: () => md !== 'activity' && setSort('activity') }, '활동순'))));
  }
  if (!S.projects.length) {
    frag.push(h('div.side-empty', h('p', '아직 프로젝트가 없습니다.'), h('button.btn.primary', { onclick: () => A.newProject() }, icon('folder'), '폴더 추가'),
      h('p', { style: { marginTop: '14px' } }, h('a', { href: '#', onclick: (e) => { e.preventDefault(); A.importSessions(); } }, '기존 Claude 세션 가져오기'))));
  }
  for (const p of orderedProjects()) {
    const list = sessionsOf(p.id).filter(matches);
    const f = S.filter.trim();
    if (f && !list.length && !p.name.toLowerCase().includes(f.toLowerCase())) continue;
    const cnt = { busy: 0, ask: 0, unread: 0, error: 0 };
    for (const s of list) { const st = runState(s); if (st in cnt) cnt[st]++; }
    // 이름을 누르면 토큰 사용량, 나머지(화살표·빈 곳)를 누르면 접기/펴기
    const head = h('div.proj-head', {
      title: p.path + '\n이름: 메모·토큰 사용량 · 화살표: 접기/펴기 · 끌어서 순서 바꾸기' + (p.note ? '\n\n메모: ' + p.note : ''),
      draggable: f ? 'false' : 'true', onclick: () => toggle(p), oncontextmenu: (e) => { e.preventDefault(); projMenu(e, p); },
      ondragstart: (e) => { dragPid = p.id; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.name); },
      ondragend: () => { dragPid = null; },
    },
      icon('down', 'caret'), h('span.sw', { style: { background: p.color } }),
      h('span.name', { onclick: (e) => { e.stopPropagation(); projectUsage(p.id, A.open); } }, p.name),
      p.note ? h('span.pnote', { title: '메모\n' + p.note, onclick: (e) => { e.stopPropagation(); projectUsage(p.id, A.open); } }, icon('edit')) : null,
      h('span.cnt', cnt.busy ? h('span.pc.busy', { title: '작업 중' }, h('i'), cnt.busy) : null,
        cnt.ask ? h('span.pc.ask', { title: '응답 필요' }, '!', cnt.ask) : null,
        cnt.error ? h('span.pc.error', { title: '오류' }, '×', cnt.error) : null,
        cnt.unread ? h('span.pc.unread', { title: '끝남 — 아직 확인 안 함' }, '✓', cnt.unread) : null,
        cnt.busy + cnt.ask + cnt.error + cnt.unread ? null : h('span.pc', list.length || '')),
      h('span.acts',
        h('button.icon-btn.sm', { title: '새 세션', onclick: (e) => { e.stopPropagation(); A.newDraft(p.id); } }, icon('plus')),
        h('button.icon-btn.sm', { title: '프로젝트 메뉴', onclick: (e) => { e.stopPropagation(); projMenu(e, p); } }, icon('more'))));
    // 보이는 세션(12-09 사용자 요청): 가장 최근 대화 하나 + 활성(작업 중·응답 필요·오류·확인 안 한 결과) + 고정 + 지금 연 것.
    // 나머지는 「N개 더 보기」로. 프로젝트를 접어도 활성 세션은 보인다. 찾기 중이면 모두.
    const collapsed = p.collapsed && !f;
    const open = !!(LS.get('sideExpanded', {})[p.id]);
    const latest = list.reduce((a, s) => (!a || (s.updated || 0) > (a.updated || 0) ? s : a), null);
    const keep = (s) => ACTIVE.has(runState(s)) || (!collapsed && (s === latest || s.pinned || s.id === S.cur));
    const shown = f || (open && !collapsed) ? list : list.filter(keep);
    const items = h('div.sess-list', shown.map(item));
    const more = list.length - shown.length;
    if (!collapsed && !f && more > 0) items.appendChild(h('div.sess-more', { onclick: () => expand(p.id, true) }, icon('down'), `${more}개 더 보기`));
    else if (!collapsed && !f && open && list.filter(keep).length < list.length) items.appendChild(h('div.sess-more.less', { onclick: () => expand(p.id, false) }, icon('down'), '접기'));
    if (!list.length && !f) items.appendChild(h('div.sess', { onclick: () => A.newDraft(p.id) }, h('span.body', h('div.sub', icon('plus'), '첫 세션 시작'))));
    frag.push(h('div.proj' + (collapsed ? '.collapsed' : ''), {
      dataset: { pid: p.id },
      ondragover: (e) => {
        if (!dragPid) return;
        e.preventDefault();
        const r = e.currentTarget.getBoundingClientRect(), after = e.clientY > r.top + r.height / 2;
        e.currentTarget.classList.toggle('drop-before', !after); e.currentTarget.classList.toggle('drop-after', after);
      },
      ondragleave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.classList.remove('drop-before', 'drop-after'); },
      ondrop: (e) => dropOn(e, p.id),
    }, head, items));
  }
  const orphans = [...S.sessions.values()].filter((s) => (!s.project || !S.projects.find((p) => p.id === s.project)) && (S.showArchived || !s.archived) && matches(s));
  if (orphans.length) frag.push(h('div.proj', h('div.proj-head', h('span.name', '프로젝트 없음')), h('div.sess-list', orphans.map(item))));
  scrollEl.replaceChildren(...frag);
}

const ACTIVE = new Set(['busy', 'ask', 'error', 'unread']);
function expand(pid, on) {
  const m = LS.get('sideExpanded', {});
  if (on) m[pid] = 1; else delete m[pid];
  LS.set('sideExpanded', m);
  renderList();
}

function item(s) {
  const el = h('div.sess', { dataset: { sid: s.id }, onclick: () => A.open(s.id), oncontextmenu: (e) => { e.preventDefault(); sessMenu(e, s.id); } });
  fill(el, s);
  return el;
}

function fill(el, s) {
  const st = runState(s);
  const r = s.run || {};
  let sub;
  if (st === 'busy') sub = r.activity || '작업 중';
  else if (st === 'ask') sub = r.activity || '응답이 필요합니다';
  else if (st === 'error') sub = '오류: ' + (r.exit_info || '').split('\n')[0];
  else sub = s.needs_action || s.summary || '';
  el.className = 'sess s-' + st + (S.cur === s.id ? ' cur' : '') + (s.unread ? ' unread' : '');
  const chip = { busy: '작업 중', ask: '응답 필요', error: '오류', unread: '완료' }[st];
  el.replaceChildren(
    h('span.st', h('span.st-dot.' + st, { title: stLabel(st) })),
    h('div.body',
      h('div.t', s.pinned ? icon('pin', 'pin') : null, TK.board && TK.board.sidx && TK.board.sidx[s.id] ? h('span', { title: '업무 지도에 연결된 대화' }, icon('map', 'pin')) : null, s.note ? h('span', { title: '메모\n' + s.note }, icon('edit', 'pin')) : null, ' ', s.title || '새 세션'),
      h('div.sub', chip ? h('span.stc.' + st, chip) : null, s.backend === 'qwen' ? h('span.chip.q4', 'Q4') : null, h('span.ell', sub), st === 'idle' || st === 'stopped' || st === 'unread' ? h('span.faint', { style: { marginLeft: 'auto', flex: 'none' } }, ago(s.updated)) : null)),
    h('button.icon-btn.sm.more', { title: '메뉴', onclick: (e) => { e.stopPropagation(); sessMenu(e, s.id); } }, icon('more')));
}

function stLabel(st) {
  return { busy: '작업 중', ask: '응답 필요', error: '오류', unread: '끝남 — 아직 확인 안 함', idle: '쉼(프로세스 켜짐)', stopped: '꺼짐' }[st] || st;
}

export function updateItem(sid) {
  const el = scrollEl && scrollEl.querySelector(`.sess[data-sid="${sid}"]`);
  const s = S.sessions.get(sid);
  if (el && s) fill(el, s);
  else renderList();
}

export function markCurrent() {
  if (!scrollEl) return;
  for (const el of scrollEl.querySelectorAll('.sess')) el.classList.toggle('cur', el.dataset.sid === S.cur);
}

async function toggle(p) {
  p.collapsed = !p.collapsed;
  renderList();
  api(`/api/projects/${p.id}`, { collapsed: p.collapsed }).catch(() => { });
}

function projMenu(e, p) {
  menu(e, [
    { head: p.path },
    { icon: 'plus', label: '새 세션', fn: () => A.newDraft(p.id) },
    { icon: 'clock', label: '이전 대화 이어 하기 (/resume)', fn: () => A.resume(p.id) },
    { icon: 'inbox', label: '이 폴더의 기존 세션 가져오기', fn: () => A.importSessions(p.id) },
    { icon: 'term', label: '터미널 열기', fn: () => A.openTerminal(p.id) },
    { icon: 'folder', label: '파일 보기', fn: () => A.openPanel('files', p.id) },
    { icon: 'edit', label: p.note ? '메모 보기·고치기' : '메모 남기기', fn: () => projectUsage(p.id, A.open) },
    { icon: 'zap', label: '토큰 사용량', fn: () => projectUsage(p.id, A.open) },
    '-',
    { icon: 'move', label: '위로 옮기기', fn: () => moveProject(p.id, -1) },
    { icon: 'move', label: '아래로 옮기기', fn: () => moveProject(p.id, 1) },
    '-',
    { icon: 'gear', label: '프로젝트 설정', fn: () => A.projectSettings(p) },
    { icon: 'trash', label: '목록에서 지우기', danger: true, fn: async () => {
      if (!await confirmDlg('프로젝트 지우기', `「${p.name}」을 목록에서 지웁니다.\n폴더와 Claude 대화 기록은 그대로 남습니다(세션은 보관함으로).`, { ok: '지우기', danger: true })) return;
      await api(`/api/projects/${p.id}/delete`, {}).catch(toastErr);
    } },
  ]);
}

export function sessMenu(e, sid) {
  const s = S.sessions.get(sid);
  if (!s) return;
  const alive = s.run && s.run.pid;
  menu(e, [
    { icon: 'rename', label: '이름 바꾸기', fn: async () => { const t = await promptDlg('세션 이름', s.title || ''); if (t != null) api(`/api/sessions/${sid}`, { title: t }).catch(toastErr); } },
    { icon: 'info', label: s.note ? '세션 정보·메모' : '세션 정보·메모 남기기', fn: () => sessionUsage(sid) },
    { icon: 'pin', label: s.pinned ? '고정 풀기' : '맨 위에 고정', fn: () => api(`/api/sessions/${sid}`, { pinned: !s.pinned }).catch(toastErr) },
    { icon: 'move', label: '다른 프로젝트로 옮기기', fn: () => moveMenu(e, s) },
    { icon: 'monitor', label: 'Mac 데스크톱 앱에서 열기', fn: () => A.handoff(sid) },
    { icon: 'copy', label: '터미널에서 이어 하는 명령 복사', fn: () => A.copyResume(sid) },
    { icon: 'clock', label: '이 폴더의 이전 대화 이어 하기 (/resume)', fn: () => A.resume(s.project, sid) },
    '-',
    { icon: 'list', label: '대화 흐름 요약 (Qwen)', fn: () => openSummary(sid) },
    { icon: 'ext', label: '맥락 이어 새 세션', fn: () => openHandoff(sid) },
    alive ? { icon: 'power', label: '프로세스 끄기(대화는 남음)', fn: () => api(`/api/sessions/${sid}/stop`, {}).catch(toastErr) } : null,
    '-',
    s.archived ? { icon: 'archive', label: '보관함에서 꺼내기', fn: () => api(`/api/sessions/${sid}`, { archived: false }).then(() => toast('꺼냈습니다')).catch(toastErr) }
      : { icon: 'archive', label: '보관하기 (SSD로 옮김)', fn: () => archiveSession(sid, confirmDlg) },
    { icon: 'trash', label: '목록에서 지우기', danger: true, fn: async () => {
      if (!await confirmDlg('세션 지우기', '이 세션을 Bridge 목록에서 지웁니다(메모·요약 연결도 사라짐).\nClaude 대화 기록 파일은 남아 있어 「가져오기」로 다시 불러올 수 있습니다.\n\n나중에 다시 볼 수도 있다면 「보관하기」가 낫습니다 — 대화 기록을 SSD로 옮겨 두고 보관함에서 열거나 꺼낼 수 있습니다.', { ok: '지우기', danger: true })) return;
      await api(`/api/sessions/${sid}/delete`, {}).catch(toastErr);
      if (S.cur === sid) A.home();
    } },
  ]);
}

function moveMenu(e, s) {
  setTimeout(() => menu(e, [{ head: '옮길 프로젝트' }, ...S.projects.filter((p) => p.id !== s.project).map((p) => ({ icon: 'folder', label: p.name, fn: () => api(`/api/sessions/${s.id}`, { project: p.id }).catch(toastErr) }))]), 10);
}

const WD = ['일', '월', '화', '수', '목', '금', '토'];
const p2 = (n) => String(n).padStart(2, '0');
function whenLabel(d) {           // 초기화 시각: 오늘/내일 HH:MM, 그 뒤는 M/D(요일) HH:MM
  const now = new Date(), hm = `${p2(d.getHours())}:${p2(d.getMinutes())}`;
  const day0 = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dd = Math.round((day0(d) - day0(now)) / 86400000);
  if (dd === 0) return `오늘 ${hm}`;
  if (dd === 1) return `내일 ${hm}`;
  return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]}) ${hm}`;
}
function leftLabel(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m < 60) return `${m}분`;
  if (m < 1440) return `${Math.floor(m / 60)}시간 ${m % 60}분`;
  return `${Math.floor(m / 1440)}일 ${Math.floor((m % 1440) / 60)}시간`;
}
export function fmtTok(n) {       // 3,531만 · 1.2억 처럼
  n = n || 0;
  if (n >= 1e8) return (n / 1e8).toFixed(n >= 1e9 ? 0 : 1) + '억';
  if (n >= 1e5) return Math.round(n / 1e4).toLocaleString('ko-KR') + '만';
  if (n >= 1e4) return (n / 1e4).toFixed(1) + '만';
  return n.toLocaleString('ko-KR');
}

function renderRate() {
  if (!rateEl) return;
  const r = S.rate || {};
  const bar = (lbl, w) => {
    if (!w) return null;
    const reset = w.resetsAt ? new Date(w.resetsAt * 1000) : null;
    const past = reset && reset.getTime() <= Date.now();
    const u = past ? 0 : Math.round((w.utilization || 0) * 100);
    const tip = !reset ? '' : past ? `${lbl} 한도 — ${reset.toLocaleString('ko-KR')}에 초기화됨(다음 Claude 응답 때 새 값)`
      : `${lbl} 한도 ${u}% · ${reset.toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', weekday: 'short', hour: '2-digit', minute: '2-digit' })}에 초기화 · ${leftLabel(reset - Date.now())} 남음`;
    return h('div.r', { title: tip },
      h('div', `${lbl} ${past ? '—' : u + '%'}`), h('div.bar', h('i' + (u >= 90 ? '.max' : u >= 70 ? '.hi' : ''), { style: { width: Math.min(100, u) + '%' } })),
      reset ? h('div.rst', past ? '초기화됨' : `${whenLabel(reset)} 초기화`) : null);
  };
  const a = bar('Claude 5시간', r.five_hour), b = bar('7일', r.seven_day);
  const rows = [];
  if (a || b) rows.push(h('div.rrow', ...[a, b].filter(Boolean)));
  const q = qwenRow();
  if (q) rows.push(q);
  rateEl.replaceChildren(...rows);
  rateEl.hidden = !rows.length;
}

function qwenCost(d, P) {           // 「API로 썼다면」 산정 비용(USD)
  if (!P || !d) return 0;
  const hit = Math.min(d.cached || 0, d.prompt || 0);
  return (((d.prompt || 0) - hit) * P.in + hit * P.cached + (d.gen || 0) * P.out) / 1e6;
}
const usd = (v) => '$' + (v >= 100 ? Math.round(v).toLocaleString('en-US') : v.toFixed(2));
const krw = (v, P) => '₩' + Math.round(v * ((P && P.krw) || 1450)).toLocaleString('ko-KR');

function qwenRow() {
  const Q = S.qwen;
  if (!Q || !Q.days) return null;
  const t = Q.days.find((d) => d.day === Q.today) || { req: 0, prompt: 0, gen: 0, cached: 0, hours: [], from: null };
  const P = Q.price;
  const md = (day) => { const d = new Date(day + 'T00:00:00'); return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]})`; };
  const tm = (ts) => { const d = new Date(ts * 1000); return `${p2(d.getHours())}:${p2(d.getMinutes())}`; };
  const total = (t.prompt || 0) + (t.gen || 0);
  const cost = qwenCost(t, P);
  const peak = Q.peak;                                   // 지난 날 최고 = 한도
  const over = !!peak && total > peak.total;
  const pct = peak ? Math.min(100, total / peak.total * 100) : 100;
  const hrs = t.hours && t.hours.length ? t.hours : new Array(24).fill([0, 0]);
  const curH = new Date().getHours();
  const max = Math.max(1, ...hrs.map((x) => x[1]));
  const lines = [
    `${Q.model} — 오늘 ${md(Q.today)} 00:00~24:00${t.from ? ` (${tm(t.from)}부터 기록)` : ''}`,
    'Bridge 밖에서 부른 호출 포함', '',
    `총 토큰 ${total.toLocaleString('ko-KR')} = 입력(맥락) ${fmtTok(t.prompt)} + 출력 ${fmtTok(t.gen)}`,
    `  입력 중 캐시 적중 ${fmtTok(t.cached)}${t.prompt ? ` (${Math.round(Math.min(t.cached, t.prompt) / t.prompt * 100)}%)` : ''}`,
    `호출 ${t.req.toLocaleString('ko-KR')}회`, '',
    `오늘 비용(산정) ${usd(cost)} ≈ ${krw(cost, P)}`,
    P ? `  단가 $/100만: 입력 ${P.in} · 캐시 적중 ${P.cached} · 출력 ${P.out} (${P.basis}, 1$=${P.krw.toLocaleString('ko-KR')}원)` : '',
    '  자체 장비라 실제 청구액이 아니라 같은 양을 API로 썼다면의 값', '',
    peak ? (over ? `한도(지난 최고) ${fmtTok(peak.total)} ${md(peak.day)} — 오늘 넘어서 최고 경신, 한도 없이 계속 셉니다`
      : `한도(지난 최고) ${fmtTok(peak.total)} ${md(peak.day)} 대비 ${Math.round(pct)}%`) : '한도: 지난 기록 없음',
    `막대 = 0~23시 시간대별 입력 토큰${t.hours_from ? ` (${tm(t.hours_from)}부터)` : ''}`, '', '최근 날짜 (총 토큰 · 산정 비용)',
    ...Q.days.slice().reverse().map((d) => `${md(d.day)}  ${fmtTok(d.prompt + d.gen)} · ${usd(qwenCost(d, P))} · ${d.req.toLocaleString('ko-KR')}회${d.from ? ` (${tm(d.from)}부터)` : ''}${peak && d.day === peak.day ? '  ← 최고' : ''}`),
  ].filter((x) => x !== null);
  return h('div.qrow', { title: lines.join('\n') },
    h('div.qt', h('span', 'Qwen 오늘'), h('b', `${fmtTok(total)} 토큰`), h('span', '·'), h('b', usd(cost)), h('span.qo', `≈${krw(cost, P)}`)),
    h('div.qlim',
      h('div.bar', h('i' + (over ? '.rec' : peak && pct >= 90 ? '.hi' : ''), { style: { width: (peak ? pct : 0) + '%' } })),
      h('span' + (over ? '.rec' : ''), !peak ? '한도 없음' : over ? `최고 경신 (이전 ${fmtTok(peak.total)})` : `한도 ${fmtTok(peak.total)} · ${Math.round(pct)}%`)),
    h('div.hbars', hrs.map((x, i) => h('i' + (i === curH ? '.now' : ''), { style: { height: (x[1] ? Math.max(2, Math.round(x[1] / max * 12)) : 1) + 'px' } }))));
}

export function renderPill() {
  if (!pillEl) return;
  const g = S.gpu;
  pillEl.hidden = !S.gpuOn;
  if (!g) { pillEl.replaceChildren(h('span.dot.down'), h('span.lbl', S.gpuName), h('span.txt', '확인 중…')); return; }
  const v = g.verdict || { level: 'down', text: '?' };
  const bars = h('span.bars', (g.hw || []).map((x) => h('i', { title: `GPU${x.index} ${x.util}%`, style: { height: Math.max(3, Math.round((x.util || 0) / 100 * 14)) + 'px', background: (x.util || 0) > 60 ? 'var(--ok)' : 'var(--line-2)' } })));
  pillEl.replaceChildren(h('span.dot.' + v.level), h('span.lbl', S.gpuName), h('span.txt', v.text), bars);
}
