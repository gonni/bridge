// 왼쪽: 메뉴 한 줄(업무 지도·오늘 진행·페르소나·MCP) · 찾기 · 프로젝트(세션 묶음)·세션 목록 — 활성 | 보관 영역
// GPU 한 줄·사용 한도·가져오기·설정은 아래 상태 표시줄(statusbar.js)로 옮겼다(12-15 — 목록 자리를 넓히려고).
import { h, icon, api, ago, agoShort, menu, promptDlg, confirmDlg, toast, toastErr, $, LS } from './util.js';
import { netBadge } from './net.js';
import { S, sessionsOf, runState, on, engineMark, engineKind, engineName } from './state.js';
import { sessionUsage } from './usage.js';
import { projectHub } from './projhub.js';
import { openArchive, archiveSession, reviveOpen } from './archive.js';
import { tasksPill, T as TK } from './tasks.js';
import { digestPill } from './digest.js';
import { personaPill } from './persona.js';
import { mcpPill } from './mcp.js';
import { openSummary, openHandoff } from './sumup.js';
import { fatigueTip } from './fatigue.js';
import { t, tn, L } from './i18n.js';
import { schedDialog, schedMark, pendingOf } from './sched.js';
import { rewindDialog } from './rewind.js';

let A = {};       // 앱이 넘겨주는 동작들
let scrollEl, barEl, instEl;

// ---------- 인스턴스 별칭(12-23): 같은 Bridge를 여러 원격에 띄울 때 어느 곳인지 로고 옆에 ----------
export const instName = () => ((S.settings && S.settings.instance_name) || '').trim();
function instHue(name) { let x = 0; for (const c of name) x = (x * 31 + c.codePointAt(0)) % 360; return x; }
// 색은 작업자 피로도(fatigue.js): 초록 → 보라(50분, 쉴 때) → 빨강(과로). 아직 못 받았으면 이름에서 나온 색.
function syncInst() {
  if (!instEl) return;
  const n = instName();
  instEl.hidden = !n;
  instEl.textContent = n;
  const f = S.fatigue;
  instEl.title = t('이 Bridge 인스턴스: {0}', n) + (f ? '\n\n' + fatigueTip(f) : '') + '\n\n' + t('눌러서 바꾸기 (설정에서도 고칠 수 있습니다)');
  instEl.setAttribute('style', n ? `--ih:${f ? f.hue : instHue(n)}` : '');
  instEl.classList.toggle('fatigue-rest', !!(f && f.level === 'rest'));
  instEl.classList.toggle('fatigue-danger', !!(f && f.level === 'danger'));
}
async function editInstName() {
  const v = await promptDlg(t('이 Bridge의 별칭'), instName(), { placeholder: t('예: 집 Mac, 회사, gpu2 — 비우면 숨김') });
  if (v == null) return;
  try { const r = await api('/api/settings', { instance_name: v }); S.settings = r.settings; syncInst(); document.dispatchEvent(new Event('bridge-title')); } catch (e) { toastErr(e); }
}

/** 메뉴 단추: 한 줄짜리 넓은 단추(.tk-side-pill)를 아이콘 + 짧은 이름으로 줄이고, 자세한 글은 풍선말로 */
function navBtn(pill, short) {
  const base = pill.title || short;
  const sync = () => {
    const lbl = pill.querySelector('.lbl');
    if (lbl && lbl.textContent !== short) lbl.textContent = short;
    const t = pill.querySelector('.txt');
    const tip = base + (t && t.textContent ? '\n' + t.textContent : '');
    if (pill.title !== tip) pill.title = tip;
    pill.classList.toggle('has-bad', !!pill.querySelector('.bad'));
    pill.classList.toggle('has-fresh', !!pill.querySelector('.fresh'));
  };
  new MutationObserver(sync).observe(pill, { childList: true, subtree: true, characterData: true });
  sync();
  return pill;
}

export function initSidebar(actions) {
  A = actions;
  const side = $('#side');
  const search = h('input', { placeholder: t('대화 찾기 — 보관된 것도  (⌘K 빠른 전환)'), value: S.filter, oninput: (e) => { S.filter = e.target.value; renderList(); } });
  scrollEl = h('div.side-scroll');
  barEl = h('div.list-bar');
  instEl = h('span.inst-name', { onclick: editInstName });
  syncInst();
  on('fatigue', syncInst);
  side.replaceChildren(
    h('div.side-head',
      h('div.brand', h('span.brand-mark'), h('span.brand-name', { title: t('눌러서 이 Bridge의 별칭 정하기'), onclick: editInstName }, 'Bridge'), instEl, netBadge('brand'), h('span.grow'),
        h('button.icon-btn', { title: t('새 프로젝트(폴더) 추가'), onclick: () => A.newProject() }, icon('plus'))),
      h('div.side-nav', navBtn(tasksPill(), t('업무 지도')), navBtn(digestPill(), t('한눈에')), navBtn(personaPill(), t('페르소나')), navBtn(mcpPill(), 'MCP')),
      h('div.search-box', icon('search'), search)),
    barEl,
    scrollEl);
  on('state', () => { syncInst(); renderList(); });
  on('sched', () => renderList());   // 예약 지시 시계 표시
  on('sess', ({ sid, prev, sess }) => {
    if (!prev || prev.project !== sess.project || prev.archived !== sess.archived || prev.pinned !== sess.pinned || runState(prev) !== runState(sess)) renderList();
    else updateItem(sid);
  });
  let lastSidx = '';
  on('tasksBoard', () => { const k = JSON.stringify(TK.board && TK.board.sidx); if (k !== lastSidx) { lastSidx = k; renderList(); } });
  setInterval(() => { if (!document.hidden) renderList(); }, 300000);   // 「3시간」 같은 때 표시가 낡지 않게
  renderList();
}

function matches(s) {
  const f = S.filter.trim().toLowerCase();
  if (!f) return true;
  return (s.title || '').toLowerCase().includes(f) || (s.summary || '').toLowerCase().includes(f) || s.id.startsWith(f);
}

// ---------- 프로젝트 순서는 직접(끌어서) 정한다. 보기: 전체(한 줄) | 그룹(사용자가 만든 범주별로 묶음) ----------
/** 보관 영역으로 보낸 프로젝트(12-15) — 활성 목록에서는 빠지고 보관 영역에 프로젝트째 보인다 */
const projArchived = (p) => !!(p && p.archived);
const sessArchived = (s) => !!s.archived || projArchived(S.projects.find((p) => p.id === s.project));
export function orderedProjects(withArchived = false) {
  return withArchived ? S.projects : S.projects.filter((p) => !projArchived(p));
}
const viewMode = () => (S.settings && S.settings.project_view) === 'group' ? 'group' : 'all';
export const projGroups = () => (S.settings && S.settings.project_groups) || [];
/** 프로젝트가 든 그룹 id — 없거나 지워진 그룹이면 ''(미분류) */
const groupOf = (p) => (p.group && projGroups().some((g) => g.id === p.group) ? p.group : '');
async function setView(mode) {
  S.settings = { ...S.settings, project_view: mode };
  renderList();
  try { const r = await api('/api/settings', { project_view: mode }); S.settings = r.settings; } catch (e) { toastErr(e); }
}
async function saveGroups(gs) {
  S.settings = { ...S.settings, project_groups: gs };
  renderList();
  try { const r = await api('/api/settings', { project_groups: gs }); S.settings = r.settings; } catch (e) { toastErr(e); }
}
const newGid = () => 'g' + Math.random().toString(36).slice(2, 10);
export async function newGroup(thenPid) {
  const name = ((await promptDlg(t('새 그룹'), '', { placeholder: t('예: 앱, 게임, devops'), ok: t('만들기') })) || '').trim();
  if (!name) return null;
  const g = { id: newGid(), name, collapsed: false };
  await saveGroups([...projGroups(), g]);
  if (S.settings.project_view !== 'group') await setView('group');
  if (thenPid) await setGroup(S.projects.find((p) => p.id === thenPid), g.id);
  return g;
}
async function setGroup(p, gid) {
  if (!p || (p.group || '') === gid) return;
  p.group = gid;
  renderList();
  await api(`/api/projects/${p.id}`, { group: gid }).catch(toastErr);
}
function groupMenuFor(e, g) {
  const gs = projGroups(), i = gs.findIndex((x) => x.id === g.id);
  menu(e, [
    { head: g.name },
    { icon: 'rename', label: t('이름 바꾸기'), fn: async () => { const v = ((await promptDlg(t('그룹 이름'), g.name)) || '').trim(); if (v) saveGroups(gs.map((x) => (x.id === g.id ? { ...x, name: v } : x))); } },
    i > 0 ? { icon: 'move', label: t('위로 옮기기'), fn: () => { const a = [...gs]; a.splice(i - 1, 0, a.splice(i, 1)[0]); saveGroups(a); } } : null,
    i < gs.length - 1 ? { icon: 'move', label: t('아래로 옮기기'), fn: () => { const a = [...gs]; a.splice(i + 1, 0, a.splice(i, 1)[0]); saveGroups(a); } } : null,
    '-',
    { icon: 'trash', label: t('그룹 지우기'), danger: true, fn: async () => {
      const n = S.projects.filter((p) => p.group === g.id).length;
      if (n && !await confirmDlg(t('그룹 지우기'), t('「{0}」 그룹을 지웁니다. 안에 있던 프로젝트 {1}개는 「그룹 없음」으로 옮겨집니다(프로젝트·대화는 그대로).', g.name, n), { ok: L('지우기', 'Remove'), danger: true })) return;
      saveGroups(gs.filter((x) => x.id !== g.id));
      for (const p of S.projects.filter((x) => x.group === g.id)) { p.group = ''; api(`/api/projects/${p.id}`, { group: '' }).catch(() => { }); }
    } },
  ]);
}
/** 상위 폴더 이름으로 한 번에 묶기 — 예: …/apps/x → 「apps」, …/games/y → 「games」. 이미 그룹이 있는 프로젝트는 건드리지 않는다 */
async function groupByFolder() {
  const gs = [...projGroups()];
  const byName = new Map(gs.map((g) => [g.name, g]));
  const todo = [];
  for (const p of S.projects) {
    if (groupOf(p)) continue;
    const parts = (p.path || '').split('/').filter(Boolean);
    const name = parts.length >= 2 ? parts[parts.length - 2] : '';
    if (!name) continue;
    if (!byName.has(name)) { const g = { id: newGid(), name, collapsed: false }; byName.set(name, g); gs.push(g); }
    todo.push([p, byName.get(name).id]);
  }
  if (!todo.length) { toast(t('묶을 프로젝트가 없습니다')); return; }
  if (!await confirmDlg(t('상위 폴더 이름으로 묶기'), t('그룹이 없는 프로젝트 {0}개를 상위 폴더 이름으로 묶습니다:\n{1}\n\n나중에 이름을 바꾸거나 프로젝트를 끌어 옮길 수 있습니다.', todo.length,
    [...new Set(todo.map(([, gid]) => gs.find((g) => g.id === gid).name))].join(', ')), { ok: t('묶기') })) return;
  await saveGroups(gs);
  for (const [p, gid] of todo) p.group = gid;
  renderList();
  await Promise.all(todo.map(([p, gid]) => api(`/api/projects/${p.id}`, { group: gid }).catch(() => { })));
  if (viewMode() !== 'group') setView('group');
}
/** 순서 바꾸기 */
async function saveOrder(ids) {
  ids = [...ids, ...S.projects.filter((p) => projArchived(p) && !ids.includes(p.id)).map((p) => p.id)];   // 보관된 것은 뒤에 그대로
  const byId = new Map(S.projects.map((p) => [p.id, p]));
  S.projects = ids.map((id) => byId.get(id)).filter(Boolean);
  renderList();
  try { await api('/api/projects/order', { order: ids }); } catch (e) { toastErr(e); }
}
function moveProject(pid, delta) {
  const all = orderedProjects();
  const me = all.find((p) => p.id === pid);
  if (!me) return;
  // 그룹 보기에서는 같은 그룹 안의 이웃과 자리를 바꾼다
  const peers = viewMode() === 'group' ? all.filter((p) => groupOf(p) === groupOf(me)) : all;
  const k = peers.indexOf(me), other = peers[k + delta];
  if (!other) return;
  const ids = all.map((p) => p.id).filter((x) => x !== pid);
  ids.splice(ids.indexOf(other.id) + (delta > 0 ? 1 : 0), 0, pid);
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
  // 그룹 보기에서 다른 그룹의 프로젝트 옆에 놓으면 그 그룹으로 옮긴다
  if (viewMode() === 'group') {
    const target = S.projects.find((p) => p.id === pid), moving = S.projects.find((p) => p.id === dragPid);
    if (target && moving && groupOf(target) !== groupOf(moving)) setGroup(moving, groupOf(target));
  }
  dragPid = null;
  saveOrder(ids);
}

function setMode(m) { S.listMode = m; renderList(); }

/** 묶음(프로젝트)의 상태 — 급한 것부터: 응답 필요 > 처리 중 > 오류 > 완료(확인 전) */
function groupState(list) {
  const has = new Set(list.map(runState));
  return ['ask', 'busy', 'error', 'unread'].find((k) => has.has(k)) || (has.has('idle') ? 'idle' : 'stopped');
}

function renderBar() {
  const f = S.filter.trim();
  let nAct = 0, nArc = 0;
  for (const s of S.sessions.values()) { if (sessArchived(s)) nArc++; else nAct++; }
  const vm = viewMode(), lm = S.listMode;
  const days = (S.settings && S.settings.auto_archive_days) || 0;
  barEl.replaceChildren(
    h('div.seg',
      h('button' + (lm === 'active' && !f ? '.on' : ''), { title: t('지금 쓰는 대화'), onclick: () => setMode('active') }, t('활성') + ' ', h('i', nAct)),
      h('button' + (lm === 'archive' && !f ? '.on' : ''), {
        title: t('보관 영역 — 보관한 프로젝트와 대화.') + ' ' + (days ? t('{0}일 넘게 열지 않은 대화가 저절로 옮겨집니다(고정·작업 중인 것은 빼고).', days) : t('자동 보관은 꺼져 있습니다.')) + '\n' + t('대화 기록은 그대로이고 목록에서만 물러납니다. 찾기(⌘K)로 열면 활성으로 돌아옵니다.'),
        onclick: () => setMode('archive'),
      }, L('보관', 'Archive') + ' ', h('i', nArc))),
    f ? h('span.faint', t('찾는 중 — 보관 포함')) : null,
    h('span.grow'),
    !f && lm === 'active' && orderedProjects().length > 1 ? h('div.seg',
      h('button' + (vm === 'all' ? '.on' : ''), { title: t('모든 프로젝트를 한 줄로 — 순서는 끌어 옮기거나 메뉴의 위로/아래로'), onclick: () => vm !== 'all' && setView('all') }, L('전체', 'All')),
      h('button' + (vm === 'group' ? '.on' : ''), { title: t('그룹(범주)별로 묶어 보기 — 프로젝트를 그룹 머리줄로 끌어 옮기거나 프로젝트 메뉴의 「그룹」'), onclick: () => vm !== 'group' && setView('group') }, L('그룹', 'Groups'))) : null,
    !f && lm === 'active' && vm === 'group' ? h('button.icon-btn.sm', { title: t('새 그룹'), onclick: () => newGroup() }, icon('plus')) : null,
    !f && lm === 'archive' ? h('button.btn.ghost.small', { title: t('대화 기록 파일을 SSD로 옮겨 둔 세션 — 용량·경로'), onclick: () => openArchive(A.open) }, icon('archive'), 'SSD') : null);
}

export function renderList() {
  if (!scrollEl) return;
  renderBar();
  const f = S.filter.trim();
  if (!f && S.listMode === 'archive') return renderArchive();
  const frag = [];
  if (!S.projects.length) {
    frag.push(h('div.side-empty', h('p', t('아직 프로젝트가 없습니다.')), h('button.btn.primary', { onclick: () => A.newProject() }, icon('folder'), t('폴더 추가')),
      h('p', { style: { marginTop: '14px' } }, h('a', { href: '#', onclick: (e) => { e.preventDefault(); A.importSessions(); } }, t('기존 Claude 세션 가져오기')))));
  }
  if (!f && viewMode() === 'group') renderGroups(frag);
  else for (const p of orderedProjects(!!f)) { const el = projBlock(p, f); if (el) frag.push(el); }
  const orphans = [...S.sessions.values()].filter((s) => (!s.project || !S.projects.find((p) => p.id === s.project)) && (f || !s.archived) && matches(s));
  if (orphans.length) frag.push(h('div.proj', h('div.proj-head', h('span.name', t('프로젝트 없음'))), h('div.sess-list', orphans.map(item))));
  if (f && !frag.length) frag.push(h('div.side-empty', t('맞는 대화가 없습니다')));
  scrollEl.replaceChildren(...frag);
}

const openTodos = (p) => (p.todos || []).filter((x) => !x.done).length;

/** 프로젝트 한 덩어리(머리줄 + 보이는 세션). 찾기에 안 맞으면 null */
function projBlock(p, f) {
    const list = sessionsOf(p.id, f ? 'all' : false).filter(matches);
    if (f && !list.length && !p.name.toLowerCase().includes(f.toLowerCase())) return null;
    const cnt = { busy: 0, ask: 0, unread: 0, error: 0 };
    for (const s of list) { const st = runState(s); if (st in cnt) cnt[st]++; }
    const gs = groupState(list.filter((s) => !s.archived));
    const nTodo = openTodos(p);
    // 이름을 누르면 토큰 사용량, 나머지(화살표·빈 곳)를 누르면 접기/펴기
    const head = h('div.proj-head', {
      title: p.path + '\n' + t('이름: 프로젝트 창(기획서·할 일·메모·문서·주소) · 화살표: 접기/펴기 · 끌어서 순서 바꾸기') + (p.note ? '\n\n' + t('메모: {0}', p.note) : ''),
      draggable: f ? 'false' : 'true', onclick: () => toggle(p), oncontextmenu: (e) => { e.preventDefault(); projMenu(e, p); },
      ondragstart: (e) => { dragPid = p.id; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.name); },
      ondragend: () => { dragPid = null; },
    },
      icon('down', 'caret'), h('span.st-dot.grp.' + gs, { title: t('이 프로젝트의 상태: {0}', stLabel(gs)) }),
      projArchived(p) ? icon('archive', 'arc-ic') : null,
      h('span.name', { onclick: (e) => { e.stopPropagation(); projectHub(p.id, A); } }, h('span.nm', p.name)),
      p.note || p.roadmap ? h('span.pnote', { title: [p.roadmap ? t('추가 개발 예정') + '\n' + p.roadmap : '', p.note ? t('메모') + '\n' + p.note : ''].filter(Boolean).join('\n\n'), onclick: (e) => { e.stopPropagation(); projectHub(p.id, A, 'memo'); } }, icon('edit')) : null,
      nTodo ? h('span.ptodo', { title: tn(nTodo, '남은 할 일 {0}개', '{0} open to-do', '{0} open to-dos'), onclick: (e) => { e.stopPropagation(); projectHub(p.id, A, 'todo'); } }, icon('check'), nTodo) : null,
      h('span.cnt', cnt.busy ? h('span.pc.busy', { title: t('처리 중') }, h('i'), cnt.busy) : null,
        cnt.ask ? h('span.pc.ask', { title: t('응답 필요') }, '!', cnt.ask) : null,
        cnt.error ? h('span.pc.error', { title: t('오류') }, '×', cnt.error) : null,
        cnt.unread ? h('span.pc.unread', { title: t('완료 — 아직 확인 안 함') }, '✓', cnt.unread) : null,
        cnt.busy + cnt.ask + cnt.error + cnt.unread ? null : h('span.pc', list.length || '')),
      h('span.acts',
        h('button.icon-btn.sm', { title: t('새 세션'), onclick: (e) => { e.stopPropagation(); A.newDraft(p.id); } }, icon('plus')),
        h('button.icon-btn.sm', { title: t('프로젝트 메뉴'), onclick: (e) => { e.stopPropagation(); projMenu(e, p); } }, icon('more'))));
    // 보이는 세션(12-09 사용자 요청): 가장 최근 대화 하나 + 활성(작업 중·응답 필요·오류·확인 안 한 결과) + 고정 + 지금 연 것.
    // 나머지는 「N개 더 보기」로. 프로젝트를 접어도 활성 세션은 보인다. 찾기 중이면 모두(보관된 것까지).
    const collapsed = p.collapsed && !f;
    const open = !!(LS.get('sideExpanded', {})[p.id]);
    const latest = list.reduce((a, s) => (!a || (s.updated || 0) > (a.updated || 0) ? s : a), null);
    // 예약 지시가 걸린 대화도 활성처럼 늘 보인다(시계 표시로 예약이 있음을 알리려고)
    const keep = (s) => ACTIVE.has(runState(s)) || pendingOf(s.id).length > 0 || (!collapsed && (s === latest || s.pinned || s.id === S.cur));
    const shown = f || (open && !collapsed) ? list : list.filter(keep);
    const items = h('div.sess-list', shown.map(item));
    const more = list.length - shown.length;
    if (!collapsed && !f && more > 0) items.appendChild(h('div.sess-more', { onclick: () => expand(p.id, true) }, icon('down'), tn(more, '{0}개 더 보기', 'Show {0} more', 'Show {0} more')));
    else if (!collapsed && !f && open && list.filter(keep).length < list.length) items.appendChild(h('div.sess-more.less', { onclick: () => expand(p.id, false) }, icon('down'), L('접기', 'Show less')));
    if (!list.length && !f) items.appendChild(h('div.sess', { onclick: () => A.newDraft(p.id) }, h('div.body', h('div.t.faint', '+ ' + t('첫 세션 시작')))));
    return h('div.proj' + (collapsed ? '.collapsed' : ''), {
      dataset: { pid: p.id },
      ondragover: (e) => {
        if (!dragPid) return;
        e.preventDefault();
        const r = e.currentTarget.getBoundingClientRect(), after = e.clientY > r.top + r.height / 2;
        e.currentTarget.classList.toggle('drop-before', !after); e.currentTarget.classList.toggle('drop-after', after);
      },
      ondragleave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.classList.remove('drop-before', 'drop-after'); },
      ondrop: (e) => dropOn(e, p.id),
    }, head, items);
}

/** 그룹 보기: 그룹마다 머리줄(접기·상태 합계·메뉴) + 그 안 프로젝트, 끝에 「그룹 없음」. 프로젝트를 그룹 머리줄로 끌어 놓으면 그 그룹으로 */
function renderGroups(frag) {
  const gs = projGroups(), projs = orderedProjects();
  if (!gs.length) {
    frag.push(h('div.grp-empty',
      h('p', t('아직 그룹이 없습니다 — 앱 · 게임 · devops처럼 범주를 만들어 프로젝트를 묶어 보세요.')),
      h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } },
        h('button.btn.small.primary', { onclick: () => newGroup() }, icon('plus'), t('새 그룹')),
        h('button.btn.small', { title: t('예: …/apps/x → 「apps」, …/games/y → 「games」'), onclick: groupByFolder }, icon('folder'), t('상위 폴더 이름으로 묶기')))));
  }
  const sections = [...gs.map((g) => [g, projs.filter((p) => groupOf(p) === g.id)]), [null, projs.filter((p) => !groupOf(p))]];
  for (const [g, list] of sections) {
    if (!g && (!list.length || !gs.length)) { if (!gs.length) list.forEach((p) => { const el = projBlock(p, ''); if (el) frag.push(el); }); continue; }
    const closed = g ? !!g.collapsed : !!LS.get('sideNoGroupClosed', false);
    const cnt = { busy: 0, ask: 0, unread: 0, error: 0 };
    for (const p of list) for (const s of sessionsOf(p.id, false)) { const st = runState(s); if (st in cnt) cnt[st]++; }
    const toggleG = () => {
      if (g) saveGroups(projGroups().map((x) => (x.id === g.id ? { ...x, collapsed: !x.collapsed } : x)));
      else { LS.set('sideNoGroupClosed', !closed); renderList(); }
    };
    const head = h('div.grp-head' + (g ? '' : '.none'), {
      title: (g ? g.name : t('그룹 없음')) + '\n' + t('눌러서 접기/펴기 · 프로젝트를 여기로 끌어 놓으면 이 그룹으로'),
      onclick: toggleG,
      oncontextmenu: g ? (e) => { e.preventDefault(); groupMenuFor(e, g); } : null,
      ondragover: (e) => { if (dragPid) { e.preventDefault(); e.currentTarget.classList.add('drop-in'); } },
      ondragleave: (e) => e.currentTarget.classList.remove('drop-in'),
      ondrop: (e) => { e.preventDefault(); e.currentTarget.classList.remove('drop-in'); const mv = S.projects.find((x) => x.id === dragPid); dragPid = null; if (mv) setGroup(mv, g ? g.id : ''); },
    },
      icon('down', 'caret'), h('span.gname', g ? g.name : t('그룹 없음')),
      h('span.gcnt', list.length),
      h('span.cnt', cnt.busy ? h('span.pc.busy', { title: t('처리 중') }, h('i'), cnt.busy) : null,
        cnt.ask ? h('span.pc.ask', { title: t('응답 필요') }, '!', cnt.ask) : null,
        cnt.error ? h('span.pc.error', { title: t('오류') }, '×', cnt.error) : null,
        cnt.unread ? h('span.pc.unread', { title: t('완료 — 아직 확인 안 함') }, '✓', cnt.unread) : null),
      g ? h('button.icon-btn.sm.gmore', { title: t('그룹 메뉴'), onclick: (e) => { e.stopPropagation(); groupMenuFor(e, g); } }, icon('more')) : null);
    const inner = closed ? [] : list.map((p) => projBlock(p, '')).filter(Boolean);
    if (!closed && !list.length) inner.push(h('div.grp-drop.faint', t('프로젝트를 여기로 끌어 놓거나 프로젝트 메뉴의 「그룹」에서 고르세요')));
    frag.push(h('div.grp' + (closed ? '.collapsed' : ''), head, h('div.grp-body', inner)));
  }
}

/** 보관 영역: 프로젝트마다 보관된 대화 전부(최근 것부터). 누르면 그 자리에서 읽고, 「꺼내기」나 메시지 보내기로 활성 목록에 돌아온다 */
function renderArchive() {
  const frag = [];
  const arcProjs = S.projects.filter(projArchived).sort((a, b) => (b.archived || 0) - (a.archived || 0));
  const groups = [...arcProjs.map((p) => [p, sessionsOf(p.id, 'all')]),
    ...S.projects.filter((p) => !projArchived(p)).map((p) => [p, sessionsOf(p.id, true)]),
    [null, [...S.sessions.values()].filter((s) => s.archived && (!s.project || !S.projects.find((p) => p.id === s.project)))]];
  for (const [p, list] of groups) {
    const whole = projArchived(p);
    if (!list.length && !whole) continue;
    list.sort((a, b) => (b.updated || 0) - (a.updated || 0));
    const key = 'arc:' + (p ? p.id : '');
    const closed = !!LS.get('sideArcClosed', {})[key];
    frag.push(h('div.proj' + (closed ? '.collapsed' : ''),
      h('div.proj-head' + (whole ? '.whole' : ''), {
        title: (p ? p.path : '') + (whole ? '\n' + t('프로젝트째 보관됨 · {0}', ago(p.archived)) : ''),
        oncontextmenu: p ? (e) => { e.preventDefault(); projMenu(e, p); } : null,
        onclick: () => { const m = LS.get('sideArcClosed', {}); if (closed) delete m[key]; else m[key] = 1; LS.set('sideArcClosed', m); renderList(); } },
        icon('down', 'caret'), icon('archive', 'arc-ic'), h('span.name', h('span.nm', p ? p.name : t('프로젝트 없음'))),
        whole ? h('span.tag', L('프로젝트', 'Project')) : null,
        h('span.cnt', h('span.pc', list.length)),
        whole ? h('button.btn.small.out', { title: t('프로젝트를 활성 목록으로 되돌리기'), onclick: (e) => { e.stopPropagation(); setProjArchived(p, false); } }, t('꺼내기')) : null),
      closed ? null : h('div.sess-list', list.length ? list.map(item) : h('div.sess-more', t('대화 없음')))));
  }
  if (!frag.length) {
    const days = (S.settings && S.settings.auto_archive_days) || 0;
    frag.push(h('div.side-empty', h('p', t('보관된 대화가 없습니다.')),
      h('p.faint', days ? t('{0}일 넘게 열지 않은 대화는 저절로 여기로 옵니다(고정·작업 중인 것은 빼고).', days) : t('자동 보관은 꺼져 있습니다 — 설정에서 켤 수 있습니다.'))));
  }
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
  const el = h('div.sess', { dataset: { sid: s.id }, onclick: () => openItem(s.id), oncontextmenu: (e) => { e.preventDefault(); sessMenu(e, s.id); } });
  fill(el, s);
  return el;
}

/** 누르기: 찾기 결과에서 고른 보관 대화는 활성 목록으로 되돌리고 연다. 보관 영역을 둘러볼 때는 그 자리에서 읽기만 */
function openItem(sid) {
  const s = S.sessions.get(sid);
  if (s && s.archived && S.filter.trim()) reviveOpen(sid, A.open);
  else A.open(sid);
}

function fill(el, s) {
  const st = runState(s);
  const r = s.run || {};
  // 한 줄: 상태 점 · 제목 · 때. 둘째 줄은 지금 움직이는 것(처리 중·응답 필요·오류)에만 — 줄 간격을 줄이려고(12-15)
  let sub = null;
  if (st === 'busy') sub = r.activity || t('처리 중');
  else if (st === 'ask') sub = r.activity || t('응답이 필요합니다');
  else if (st === 'error') sub = t('오류: {0}', (r.exit_info || '').split('\n')[0]);
  el.className = 'sess s-' + st + (S.cur === s.id ? ' cur' : '') + (s.unread ? ' unread' : '') + (s.archived ? ' arch' : '');
  el.title = [s.title || t('새 세션'), `${stLabel(st)} · ${ago(s.updated)}` + (s.archived ? ' · ' + (s.archive ? t('SSD 보관') : s.auto_archived ? t('자동 보관') : t('보관')) : ''),
    s.needs_action || s.summary || '', s.note ? t('메모: {0}', s.note) : ''].filter(Boolean).join('\n');
  el.replaceChildren(
    h('span.st-dot.' + st),
    h('div.body',
      h('div.t', s.pinned ? icon('pin', 'pin') : null, TK.board && TK.board.sidx && TK.board.sidx[s.id] ? icon('map', 'pin') : null, s.note ? icon('edit', 'pin') : null,
        s.archived ? icon('archive', 'pin') : null, h('span.tt', s.title || t('새 세션'))),
      sub ? h('div.sub', h('span.ell', sub)) : null),
    engineMark(s) ? h('span.q4m' + (engineKind(s.backend) === 'codex' ? '.cx' : ''), { title: t('{0} 세션', engineName(s)) }, engineMark(s)) : null,
    schedMark(s.id),   // 예약 지시가 걸린 대화: 시계 + 보낼 시각
    h('span.when', agoShort(s.updated)),
    s.archived && !S.filter.trim() ? h('button.btn.small.out', { title: t('활성 목록으로 되돌리기'), onclick: (e) => { e.stopPropagation(); unarchive(s.id); } }, t('꺼내기')) : null,
    h('button.icon-btn.sm.more', { title: t('메뉴'), onclick: (e) => { e.stopPropagation(); sessMenu(e, s.id); } }, icon('more')));
}

const unarchive = (sid) => api(`/api/sessions/${sid}`, { archived: false }).then(() => toast(t('활성 목록으로 꺼냈습니다'))).catch(toastErr);

function stLabel(st) {
  return { busy: t('처리 중'), ask: t('응답 필요'), error: t('오류'), unread: t('완료 — 아직 확인 안 함'), idle: t('쉼(프로세스 켜짐)'), stopped: L('꺼짐', 'Stopped') }[st] || st;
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
    { icon: 'plus', label: t('새 세션'), fn: () => A.newDraft(p.id) },
    { icon: 'clock', label: t('이전 대화 이어 하기 (/resume)'), fn: () => A.resume(p.id) },
    { icon: 'inbox', label: t('이 폴더의 기존 세션 가져오기'), fn: () => A.importSessions(p.id) },
    { icon: 'term', label: t('터미널 열기 (아래 도크)'), fn: () => A.openTerminal(p.id) },
    { icon: 'folder', label: t('파일 보기'), fn: () => A.openPanel('files', p.id) },
    { icon: 'plan', label: t('기획서 보기·검토'), fn: () => projectHub(p.id, A, 'plan') },
    { icon: 'check', label: t('할 일·문서·주소 (프로젝트 창)'), fn: () => projectHub(p.id, A, 'todo') },
    { icon: 'edit', label: p.note || p.roadmap ? t('추가 개발 예정·메모 보기') : t('추가 개발 예정·메모 남기기'), fn: () => projectHub(p.id, A, 'memo') },
    { icon: 'zap', label: t('토큰 사용량'), fn: () => projectHub(p.id, A, 'usage') },
    { icon: 'list', label: t('그룹: {0}', (projGroups().find((g) => g.id === groupOf(p)) || {}).name || t('없음')), fn: () => groupPick(e, p) },
    '-',
    { icon: 'move', label: t('위로 옮기기'), fn: () => moveProject(p.id, -1) },
    { icon: 'move', label: t('아래로 옮기기'), fn: () => moveProject(p.id, 1) },
    '-',
    { icon: 'gear', label: t('프로젝트 설정'), fn: () => A.projectSettings(p) },
    projArchived(p) ? { icon: 'archive', label: t('보관 영역에서 꺼내기'), fn: () => setProjArchived(p, false) }
      : { icon: 'archive', label: t('프로젝트를 보관 영역으로'), fn: () => setProjArchived(p, true) },
    { icon: 'trash', label: t('목록에서 지우기'), danger: true, fn: async () => {
      if (!await confirmDlg(t('프로젝트 지우기'), t('「{0}」을 목록에서 지웁니다.\n폴더와 Claude 대화 기록은 그대로 남습니다(세션은 보관함으로).', p.name), { ok: L('지우기', 'Remove'), danger: true })) return;
      await api(`/api/projects/${p.id}/delete`, {}).catch(toastErr);
    } },
  ]);
}

/** 프로젝트째 보관 영역으로 / 꺼내기 — 폴더·대화 기록은 그대로, 목록에서만. 그 안 대화에 이어 쓰면 서버가 저절로 꺼낸다 */
async function setProjArchived(p, on) {
  if (on) {
    const live = sessionsOf(p.id, false).filter((s) => ['busy', 'ask'].includes(runState(s)));
    if (live.length && !await confirmDlg(t('프로젝트 보관'), t('「{0}」에 지금 작업 중이거나 답을 기다리는 대화가 {1}개 있습니다.\n그래도 보관 영역으로 보낼까요? (작업은 멈추지 않습니다)', p.name, live.length), { ok: t('보관') })) return;
  }
  try {
    await api(`/api/projects/${p.id}`, { archived: on });
    p.archived = on ? Date.now() / 1000 : false;
    renderList();
    if (on) toast(t('「{0}」을 보관 영역으로 옮겼습니다', p.name), { action: { label: t('되돌리기'), fn: () => setProjArchived(p, false) } });
    else toast(t('「{0}」을 활성 목록으로 꺼냈습니다', p.name));
  } catch (e) { toastErr(e); }
}

export function sessMenu(e, sid) {
  const s = S.sessions.get(sid);
  if (!s) return;
  const alive = s.run && s.run.pid;
  menu(e, [
    { icon: 'rename', label: t('이름 바꾸기'), fn: async () => { const v = await promptDlg(t('세션 이름'), s.title || ''); if (v != null) api(`/api/sessions/${sid}`, { title: v }).catch(toastErr); } },
    { icon: 'sparkle', label: s.title_by === 'user' ? t('제목을 자동으로 되돌리기') : t('제목 다시 짓기(자동)'), fn: () => api(`/api/sessions/${sid}`, { title_auto: true }).then(() => toast(t('대화 내용에 맞춰 제목을 다시 짓는 중입니다 — 몇 초 뒤 바뀝니다'))).catch(toastErr) },
    { icon: 'info', label: s.note ? t('세션 정보·메모') : t('세션 정보·메모 남기기'), fn: () => sessionUsage(sid) },
    { icon: 'pin', label: s.pinned ? t('고정 풀기') : t('맨 위에 고정'), fn: () => api(`/api/sessions/${sid}`, { pinned: !s.pinned }).catch(toastErr) },
    { icon: 'move', label: t('다른 프로젝트로 옮기기'), fn: () => moveMenu(e, s) },
    { icon: 'monitor', label: t('Mac 데스크톱 앱에서 열기'), fn: () => A.handoff(sid) },
    { icon: 'copy', label: t('터미널에서 이어 하는 명령 복사'), fn: () => A.copyResume(sid) },
    { icon: 'clock', label: t('이 폴더의 이전 대화 이어 하기 (/resume)'), fn: () => A.resume(s.project, sid) },
    { icon: 'clock', label: t('예약 지시 (한도 초기화 뒤·정한 시각에 보내기)'), fn: () => schedDialog(sid) },
    { icon: 'refresh', label: t('되돌릴 지점 (코드 · 대화)'), fn: () => rewindDialog(sid) },
    '-',
    { icon: 'list', label: t('대화 흐름 요약'), fn: () => openSummary(sid) },
    { icon: 'ext', label: t('맥락 이어 새 세션'), fn: () => openHandoff(sid) },
    alive ? { icon: 'power', label: t('프로세스 끄기(대화는 남음)'), fn: () => api(`/api/sessions/${sid}/stop`, {}).catch(toastErr) } : null,
    '-',
    s.archived ? { icon: 'archive', label: t('보관 영역에서 꺼내기'), fn: () => unarchive(sid) }
      : { icon: 'archive', label: t('보관 영역으로 (목록에서만)'), fn: () => api(`/api/sessions/${sid}`, { archived: true, light: true }).then(() => toast(t('보관 영역으로 옮겼습니다'), { action: { label: t('되돌리기'), fn: () => unarchive(sid) } })).catch(toastErr) },
    s.archived ? null : { icon: 'download', label: t('SSD로 옮겨 보관 (기록 파일 이동)'), fn: () => archiveSession(sid, confirmDlg) },
    { icon: 'trash', label: t('목록에서 지우기'), danger: true, fn: async () => {
      if (!await confirmDlg(t('세션 지우기'), t('이 세션을 Bridge 목록에서 지웁니다(메모·요약 연결도 사라짐).\nClaude 대화 기록 파일은 남아 있어 「가져오기」로 다시 불러올 수 있습니다.\n\n나중에 다시 볼 수도 있다면 「보관 영역으로」가 낫습니다 — 목록에서만 물러나고 찾기로 언제든 되돌릴 수 있습니다.'), { ok: L('지우기', 'Remove'), danger: true })) return;
      await api(`/api/sessions/${sid}/delete`, {}).catch(toastErr);
      if (S.cur === sid) A.home();
    } },
  ]);
}

function groupPick(e, p) {
  const cur = groupOf(p);
  setTimeout(() => menu(e, [{ head: t('그룹') },
    ...projGroups().map((g) => ({ icon: g.id === cur ? 'check' : 'folder', label: g.name, fn: () => setGroup(p, g.id) })),
    '-',
    { icon: 'plus', label: t('새 그룹…'), fn: () => newGroup(p.id) },
    cur ? { icon: 'x', label: t('그룹에서 빼기'), fn: () => setGroup(p, '') } : null]), 10);
}

function moveMenu(e, s) {
  setTimeout(() => menu(e, [{ head: t('옮길 프로젝트') }, ...S.projects.filter((p) => p.id !== s.project).map((p) => ({ icon: 'folder', label: p.name, fn: () => api(`/api/sessions/${s.id}`, { project: p.id }).catch(toastErr) }))]), 10);
}
