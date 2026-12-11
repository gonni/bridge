// 업무 지도: 업무를 노드 그래프로(순차 = 화살표, 병렬 = 세로로 나란히), 노드 ↔ 대화 세션 연결,
// 로컬 Qwen4가 대화를 읽고 자동으로 자리 정하기·진행 동기화·그래프 짜기(server/tasksync.py).
// 가운데 화면(#/tasks[/노드]) · 오른쪽 판 「업무」 탭(지금 대화의 업무) · 사이드바 한 줄 · 세션 머리줄 표시.
import { h, icon, api, ago, toast, toastErr, confirmDlg, modal, LS, narrow } from './util.js';
import { S, on, emit } from './state.js';
import * as TX from './tasktext.js';

const ST = ['todo', 'doing', 'blocked', 'done', 'drop'];
const STK = { todo: '대기', doing: '진행', blocked: '막힘', done: '완료', drop: '보류' };
const LEAF_W = 210, LEAF_H = 74, HEAD = 40, PAD = 16, MIN_GW = 330, GX = 56, GY = 18, PACK_GAP = 28;
const JOB_KO = { queued: '줄 섬', running: '분석 중', applied: '적용함', ready: '검토 대기', nochange: '바뀐 것 없음', error: '실패',
  reverted: '되돌림', dismissed: '덮음', linked: '연결함', created: '새 업무', ignored: '관리 안 함', skipped: '건너뜀' };
const KIND_KO = { sync: '진행 동기화', build: '그래프 짜기', place: '자리 정하기', prompt: '프롬프트' };

export const T = { sideOpen: LS.get('tasks.side', false), board: null, rev: -1, fh: '', view: null, sel: null, depth: LS.get('tasks.depth', 1),
  tf: { x: 40, y: 40, k: 1 }, fitNext: true, layout: null, rects: {}, meta: {}, page: null,
  textOpen: LS.get('tasks.textPane', true), tx: { fmt: LS.get('tasks.textFmt2', 'json'), edit: false, baseRev: 0, err: '' }, pj: null };
let A = {};
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SVGNS = 'http://www.w3.org/2000/svg';
const svgEl = (tag, attrs = {}) => { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };
const short = (p) => { p = p || ''; if (S.pathStrip && p.startsWith(S.pathStrip)) return p.slice(S.pathStrip.length); return p.replace(/^\/(Users|home)\/[^/]+\//, '~/'); };

// ======================================================================== 불러오기·실시간

export function initTasks(actions) {
  A = actions;
  on('tasks', () => loadBoard());
  on('tasksJob', onJob);
  on('resync', () => loadBoard(true));
  loadBoard(true);
}

let loading = null;
export async function loadBoard(force) {
  if (loading) return loading;
  loading = (async () => {
    try {
      const d = await api(`/api/tasks/board?since=${force ? '' : T.rev}&fh=${T.fh}`);
      if (d.same) return;
      T.base = d; T.rev = d.rev; T.fh = d.fh;
      T.board = d;
      if (T.pv) { T.pv = null; refreshPreview(); }   // 텍스트를 고치는 중이면 새 보드 위에 다시 미리보기
      if (T.view && !d.nodes[T.view]) T.view = null;
      if (T.sel && T.sel.type === 'node' && !d.nodes[T.sel.id]) T.sel = null;
      emit('tasksBoard');
      if (T.page) renderPage();
    } catch (e) { /* 로그인 전·서버 재시작 중 */ }
    finally { loading = null; }
  })();
  return loading;
}

const SEEN = new Map();   // 프롬프트 작업의 최근 알림 — 보내기 응답보다 끝남 알림이 먼저 올 수 있다(1~2초 작업)
function onJob(j) {
  if (!j) return;
  if (T.page && T.sel && T.sel.type === 'node' && j.node === T.sel.id) loadJobs(j.node);
  if (j.kind === 'prompt') { SEEN.set(j.id, j); if (SEEN.size > 20) SEEN.delete(SEEN.keys().next().value); }
  if (j.kind === 'prompt' && T.pj && j.id === T.pj.id) {
    T.pj = { ...T.pj, ...j };
    renderDock();
    if (tasksPageActive() && T.view === j.node) return;   // 화면의 프롬프트 칸이 보여 준다
  }
  if (!['applied', 'ready', 'linked', 'created', 'error'].includes(j.state)) return;
  const title = j.title || (T.board && T.board.nodes[j.node] && T.board.nodes[j.node].title) || '';
  if (j.state === 'nochange' || (j.state === 'applied' && !j.n_applied && j.trigger === 'turn')) return;   // 조용히
  const txt = j.state === 'ready' ? `업무 지도 · 「${title}」 변경안 ${j.n_ops}건 — 검토 대기`
    : j.state === 'applied' ? `업무 지도 · 「${title}」 ${KIND_KO[j.kind]} ${j.n_applied || 0}건 반영`
      : j.state === 'error' ? `업무 지도 · ${KIND_KO[j.kind]} 실패: ${j.error || ''}` : `업무 지도 · ${j.summary || ''}`;
  toast(txt, { ms: 7000, err: j.state === 'error', action: j.node ? { label: '보기', fn: () => j.state === 'ready' || j.state === 'error' ? openJob(j.id) : A.openTasks(T.board.nodes[j.node]?.parent ?? null, false, j.node) } : null });
}

// ======================================================================== 트리 도우미

const N = (id) => T.board.nodes[id];
const AG = (id) => T.board.agg[id];
function kids(pid) {
  return Object.values(T.board.nodes).filter((n) => (n.parent ?? null) === (pid ?? null))
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || String(a.created).localeCompare(String(b.created)));
}
function ancestors(id) { const out = []; let c = N(id)?.parent; while (c) { out.push(c); c = N(c)?.parent; } return out; }
function descendants(id) { const out = []; const st = [id]; while (st.length) { const c = st.pop(); for (const k of kids(c)) { out.push(k.id); st.push(k.id); } } return out; }
const preds = (id) => T.board.edges.filter((e) => e.to === id).map((e) => e.from);
const succs = (id) => T.board.edges.filter((e) => e.from === id).map((e) => e.to);
const isReady = (id) => T.board.ready.includes(id);
const pathOf = (id) => [...ancestors(id).reverse(), id].map((a) => N(a).title).join(' › ');

async function ops(list, note) {
  try {
    const r = await api('/api/tasks/ops', { ops: list, note });
    await loadBoard(true);
    return r;
  } catch (e) { toastErr(e); throw e; }
}

// ======================================================================== 배치(층 = 선행 관계, 같은 층 세로 = 병렬)

function dag(ids, edges, size) {
  const P = {}, Q = {}; ids.forEach((i) => { P[i] = []; Q[i] = []; });
  edges.forEach((e) => { P[e.to].push(e.from); Q[e.from].push(e.to); });
  const layer = {}, indeg = {}; ids.forEach((i) => { indeg[i] = P[i].length; });
  const q = ids.filter((i) => !indeg[i]); q.forEach((i) => { layer[i] = 0; });
  for (let qi = 0; qi < q.length; qi++) {
    const u = q[qi];
    for (const v of Q[u]) { layer[v] = Math.max(layer[v] ?? 0, layer[u] + 1); if (--indeg[v] === 0) q.push(v); }
  }
  ids.forEach((i) => { if (layer[i] == null) layer[i] = 0; });
  for (const i of ids) if (!P[i].length && Q[i].length) layer[i] = Math.max(layer[i], Math.min(...Q[i].map((s) => layer[s])) - 1);
  const L = Math.max(0, ...ids.map((i) => layer[i])) + 1;
  const cols = Array.from({ length: L }, () => []);
  ids.forEach((i) => cols[layer[i]].push(i));
  const pos = {}; const setPos = () => cols.forEach((c) => c.forEach((id, k) => { pos[id] = k; }));
  const bary = (id, nb) => nb[id].length ? nb[id].reduce((s, x) => s + pos[x], 0) / nb[id].length : pos[id];
  setPos();
  for (let it = 0; it < 4; it++) {
    for (let l = 1; l < L; l++) { cols[l].sort((a, b) => bary(a, P) - bary(b, P)); setPos(); }
    for (let l = L - 2; l >= 0; l--) { cols[l].sort((a, b) => bary(a, Q) - bary(b, Q)); setPos(); }
  }
  const X = {}, Y = {}; let x = 0;
  cols.forEach((c) => { const w = Math.max(0, ...c.map((i) => size[i].w)); c.forEach((i) => { X[i] = x; }); x += w + GX; });
  cols.forEach((c) => { let y = 0; c.forEach((i) => { Y[i] = y; y += size[i].h + GY; }); });
  const cy = (i) => Y[i] + size[i].h / 2, avg = (a) => a.reduce((s, v) => s + v, 0) / a.length;
  const place = (c, want) => { let prev = -Infinity; c.forEach((i) => { const y = Math.max(want[i] - size[i].h / 2, prev); Y[i] = y; prev = y + size[i].h + GY; }); };
  for (let it = 0; it < 3; it++) {
    for (let l = 1; l < L; l++) { const w = {}; cols[l].forEach((i) => { w[i] = P[i].length ? avg(P[i].map(cy)) : cy(i); }); place(cols[l], w); }
    for (let l = L - 2; l >= 0; l--) { const w = {}; cols[l].forEach((i) => { w[i] = Q[i].length ? avg(Q[i].map(cy)) : cy(i); }); place(cols[l], w); }
  }
  const minY = ids.length ? Math.min(...ids.map((i) => Y[i])) : 0;
  ids.forEach((i) => { Y[i] -= minY; });
  return { X, Y, W: Math.max(0, x - GX), H: Math.max(0, ...ids.map((i) => Y[i] + size[i].h)) };
}

// 맨 바깥: 서로 이어지지 않은 덩어리(업무)들을 화면 비율에 맞게 여러 단으로
function pack(ids, edges, size, aspect) {
  const comp = {}; const find = (i) => (comp[i] === i ? i : (comp[i] = find(comp[i])));
  ids.forEach((i) => { comp[i] = i; });
  edges.forEach((e) => { comp[find(e.from)] = find(e.to); });
  const groups = [], seen = {};
  ids.forEach((i) => { const r = find(i); if (!(r in seen)) { seen[r] = groups.length; groups.push([]); } groups[seen[r]].push(i); });
  if (groups.length <= 1) return dag(ids, edges, size);
  const parts = groups.map((g) => { const set = new Set(g); return { g, L: dag(g, edges.filter((e) => set.has(e.from)), size) }; });
  const area = parts.reduce((s, p) => s + (p.L.W + PACK_GAP) * (p.L.H + PACK_GAP), 0);
  // 두 방식(세로 단 채우기 · 가로 줄 채우기)을 여러 목표 크기로 해 보고, 화면 비율에서 가장 크게 보이는 것을 고른다
  const colPack = (targetH) => {
    const X = {}, Y = {}; let cx = 0, cy = 0, colW = 0, W = 0, H = 0;
    for (const p of parts) {
      if (cy > 0 && cy + p.L.H > targetH) { cx += colW + PACK_GAP * 2; cy = 0; colW = 0; }
      p.g.forEach((i) => { X[i] = cx + p.L.X[i]; Y[i] = cy + p.L.Y[i]; });
      colW = Math.max(colW, p.L.W); cy += p.L.H + PACK_GAP;
      W = Math.max(W, cx + p.L.W); H = Math.max(H, cy - PACK_GAP);
    }
    return { X, Y, W, H };
  };
  const rowPack = (targetW) => {
    const X = {}, Y = {}; let cx = 0, cy = 0, rowH = 0, W = 0, H = 0;
    for (const p of [...parts].sort((a, b) => b.L.W - a.L.W)) {
      if (cx > 0 && cx + p.L.W > targetW) { cy += rowH + PACK_GAP * 2; cx = 0; rowH = 0; }
      p.g.forEach((i) => { X[i] = cx + p.L.X[i]; Y[i] = cy + p.L.Y[i]; });
      rowH = Math.max(rowH, p.L.H); cx += p.L.W + PACK_GAP * 2;
      W = Math.max(W, cx - PACK_GAP * 2); H = Math.max(H, cy + p.L.H);
    }
    return { X, Y, W, H };
  };
  const maxW = Math.max(...parts.map((p) => p.L.W)), maxH = Math.max(...parts.map((p) => p.L.H));
  const base = Math.sqrt(area * aspect);
  let best = null, bestK = -1;
  for (const f of [0.6, 0.8, 1, 1.25, 1.6, 2]) {
    for (const L of [colPack(Math.max(maxH, (area / base) * f) * 1.02), rowPack(Math.max(maxW, base * f) * 1.02)]) {
      const k = Math.min(aspect / L.W, 1 / L.H);
      if (k > bestK) { bestK = k; best = L; }
    }
  }
  return best;
}

function layoutLevel(pid, depthLeft, aspect) {
  const ids = kids(pid).map((n) => n.id);
  const set = new Set(ids);
  const edges = T.board.edges.filter((e) => set.has(e.from) && set.has(e.to));
  const size = {}, inner = {};
  for (const id of ids) {
    if (depthLeft > 0 && kids(id).length) {
      const L = layoutLevel(id, depthLeft - 1, 0);
      inner[id] = L;
      size[id] = { w: Math.max(L.w + PAD * 2, MIN_GW), h: L.h + HEAD + PAD };
    } else size[id] = { w: LEAF_W, h: LEAF_H };
  }
  const { X, Y, W, H } = aspect ? pack(ids, edges, size, aspect) : dag(ids, edges, size);
  return { items: ids.map((id) => ({ id, x: X[id], y: Y[id], w: size[id].w, h: size[id].h, inner: inner[id] })), edges, w: W, h: H };
}

// ======================================================================== 그리기(가운데 화면·작은 지도 공용)

const anchorY = (r) => r.y + (r.h > LEAF_H + 4 ? HEAD / 2 : r.h / 2);

function drawLevel(L, ox, oy, g, rects, sel) {
  for (const it of L.items) {
    const x = ox + it.x, y = oy + it.y;
    rects[it.id] = { x, y, w: it.w, h: it.h };
    const isSel = sel && sel.type === 'node' && sel.id === it.id;
    if (it.inner) {
      g.groups.appendChild(svgEl('rect', { x, y, width: it.w, height: it.h, rx: 12, class: 'tk-grp' + (isSel ? ' sel' : ''), 'data-id': it.id }));
      const w = svgEl('g', { class: 'tk-n', 'data-id': it.id });
      const fo = svgEl('foreignObject', { x, y, width: it.w, height: HEAD });
      fo.innerHTML = groupHead(it.id, isSel);
      w.appendChild(fo);
      w.appendChild(svgEl('circle', { cx: x + it.w, cy: y + HEAD / 2, r: 6, class: 'tk-handle', 'data-handle': it.id }));
      g.nodes.appendChild(w);
      drawLevel(it.inner, x + Math.max(PAD, (it.w - it.inner.w) / 2), y + HEAD, g, rects, sel);
    } else {
      const w = svgEl('g', { class: 'tk-n', 'data-id': it.id });
      const fo = svgEl('foreignObject', { x, y, width: it.w, height: it.h });
      fo.innerHTML = leafCard(it.id, isSel);
      w.appendChild(fo);
      w.appendChild(svgEl('circle', { cx: x + it.w, cy: y + it.h / 2, r: 6, class: 'tk-handle', 'data-handle': it.id }));
      g.nodes.appendChild(w);
    }
  }
  const selId = sel && sel.type === 'node' ? sel.id : null;
  for (const e of L.edges) {
    const a = rects[e.from], b = rects[e.to];
    const ya = anchorY(a), yb = anchorY(b);
    const x1 = a.x + a.w, x2 = b.x - 2, dx = Math.max(30, (x2 - x1) / 2);
    const d = `M${x1},${ya} C${x1 + dx},${ya} ${x2 - dx},${yb} ${x2},${yb}`;
    const hi = selId && (e.from === selId || e.to === selId);
    const selE = sel && sel.type === 'edge' && sel.from === e.from && sel.to === e.to;
    const done = ['done', 'drop'].includes(AG(e.from).status);
    g.edges.appendChild(svgEl('path', { d, class: 'tk-edge' + (done ? ' done' : '') + (hi ? ' hi' : '') + (selE ? ' sel' : ''), 'marker-end': hi ? 'url(#tkArrowHi)' : 'url(#tkArrow)' }));
    g.edges.appendChild(svgEl('path', { d, class: 'tk-edge-hit', 'data-from': e.from, 'data-to': e.to }));
  }
}

function badges(id) {
  const b = [];
  if ((T.board.busy || []).includes(id)) b.push('<b class="tk-badge busy">Qwen</b>');
  if (isReady(id)) b.push('<b class="tk-badge ready">지금</b>');
  if (T.board.fresh[id]) b.push('<b class="tk-badge fresh">새 대화</b>');
  return b.join('');
}
function leafCard(id, sel) {
  const n = N(id), a = AG(id), ses = (n.sessions || []).length;
  return `<div xmlns="http://www.w3.org/1999/xhtml" class="tk-card st-${a.status}${sel ? ' sel' : ''}" title="${esc(n.title)}${n.detail ? '\n\n' + esc(n.detail) : ''}">
    <div class="bar"></div><div class="ttl">${esc(n.title)}</div>
    <div class="meta"><span class="tk-pill st-${a.status}">${STK[a.status]}</span>
      ${a.children ? `<span>하위 ${a.done}/${a.leaves} ▸</span>` : ''}${ses ? `<span title="연결된 대화">💬${ses}</span>` : ''}${badges(id)}</div>
    ${a.children ? `<div class="tk-prog"><i style="width:${a.pct}%"></i></div>` : ''}</div>`;
}
function groupHead(id, sel) {
  const n = N(id), a = AG(id), ses = (n.sessions || []).length;
  return `<div xmlns="http://www.w3.org/1999/xhtml" class="tk-ghead${sel ? ' sel' : ''}" title="두 번 눌러 들어가기">
    <span class="tk-pill st-${a.status}">${STK[a.status]}</span><span class="gt">${esc(n.title)}</span>
    <div class="tk-prog gp"><i style="width:${a.pct}%"></i></div><span class="gn">${a.pct}% · ${a.done}/${a.leaves}</span>
    ${ses ? `<span title="연결된 대화">💬${ses}</span>` : ''}${badges(id)}</div>`;
}

function newSvg(cls) {
  const s = svgEl('svg', { class: cls });
  s.innerHTML = `<defs>
    <marker id="tkArrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="tk-ah"/></marker>
    <marker id="tkArrowHi" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="tk-ah hi"/></marker></defs>`;
  const world = svgEl('g'); const g = { groups: svgEl('g'), edges: svgEl('g'), nodes: svgEl('g'), temp: svgEl('g') };
  world.append(g.groups, g.edges, g.nodes, g.temp);
  s.appendChild(world);
  return { svg: s, world, g };
}

// ======================================================================== 가운데 화면

export function showTasksPage(viewId) {
  if (!T.page) buildPage();
  if (viewId !== undefined && viewId !== T.view) { T.view = viewId; T.fitNext = true; }
  A.showPage({ title: '업무 지도', crumbs: T.page.crumbs, tools: T.page.tools, body: T.page.root, onLeave: () => { T.page.active = false; } });
  T.page.active = true;
  if (!T.board) loadBoard(true); else renderPage();
}
export function tasksPageActive() { return !!(T.page && T.page.active); }

function buildPage() {
  const { svg, world, g } = newSvg('tk-svg');
  const stage = h('div.tk-stage', svg,
    h('div.tk-zoom', h('button.btn.small', { onclick: () => zoomBy(1.2) }, '+'), h('button.btn.small', { onclick: () => zoomBy(1 / 1.2) }, '−'),
      h('button.btn.small', { onclick: fit }, '맞춤')),
    h('div.tk-legend', ...ST.map((s) => h('span', h('i.tk-dot.st-' + s), STK[s])), h('span.sep'),
      h('span', '→ 순차'), h('span', '세로로 나란히 = 병렬'), h('span.sep'),
      h('span', h('b.tk-badge.ready', '지금'), '시작 가능'), h('span', h('b.tk-badge.fresh', '새 대화'), '동기화 전'), h('span', h('b.tk-badge.busy', 'Qwen'), '분석 중')));
  const empty = h('div.tk-empty', { hidden: true }, h('p'), h('button.btn.primary', { onclick: () => addDialog({ parent: T.view }) }, '+ 추가'));
  const topics = h('div.tk-topics');
  const grid = h('div.tk-grid', { hidden: true });
  const dock = buildDock();
  stage.append(empty, topics, grid, h('div.tk-pv-badge', '미리보기 · 텍스트대로 그린 모습(저장 전)'));
  const side = h('div.tk-side');
  const text = buildText();
  // 주제 화면: 위 그래프 · 가운데 텍스트(JSON·Markdown) · 아래 프롬프트 (12-09 사용자 그림대로)
  const main = h('div.tk-main', stage, text.root, dock.root);
  const root = h('div.tk-page', main, side);
  const crumbs = h('div.tk-crumbs');
  const depth = h('div.tk-seg', { title: '몇 단계 아래까지 펼쳐 볼지' }, [0, 1, 2].map((d) => h('button', { dataset: { d }, onclick: () => { T.depth = d; LS.set('tasks.depth', d); T.fitNext = true; renderPage(); } }, ['접기', '1단계', '2단계'][d])));
  const tools = h('div.tools', depth,
    h('button.btn.small.primary', { onclick: () => addDialog({ parent: T.view }) }, icon('plus'), T.view ? '단계' : '업무'),
    h('button.icon-btn.tk-text-btn', { title: '그래프를 텍스트(Markdown · JSON)로 보기·고치기', onclick: toggleText }, icon('file')),
    h('button.icon-btn.tk-side-btn', { title: '요약 칸(진행·막힘·Qwen 작업) 열기/닫기', onclick: () => { const open = !(T.sideOpen || T.sel); T.sideOpen = open; T.sel = null; LS.set('tasks.side', open); renderPage(); } }, icon('panel')),
    h('button.icon-btn', { title: '자동화 설정(Qwen)', onclick: settingsDlg }, icon('sparkle')),
    h('button.icon-btn', { title: '변경 기록', onclick: historyDlg }, icon('clock')),
    h('button.icon-btn', { title: '되돌리기 (⌘Z)', onclick: undo }, icon('refresh')));
  T.page = { root, svg, world, g, stage, side, empty, crumbs, tools, depth, topics, grid, dock, text, active: false };
  wireStage();
  new ResizeObserver(() => { if (T.page.active) applyTf(); }).observe(stage);
}

function renderPage() {
  const P = T.page;
  if (!P || !P.active || !T.board) return;
  // 머리줄
  const chain = T.view ? [...ancestors(T.view).reverse(), T.view] : [];
  P.crumbs.replaceChildren(h('a' + (T.view ? '' : '.cur'), { onclick: () => A.openTasks(null) }, '전체'),
    ...chain.map((id) => [h('span.sl', '›'), h('a' + (id === T.view ? '.cur' : ''), { onclick: () => A.openTasks(id) }, N(id).title)]));
  P.depth.querySelectorAll('button').forEach((b) => b.classList.toggle('on', +b.dataset.d === T.depth));
  P.depth.hidden = !T.view;
  P.tools.querySelector('.btn.primary').lastChild.textContent = T.view ? '단계' : '업무';
  renderTopics();
  const overview = !T.view;
  P.stage.classList.toggle('overview', overview);
  P.grid.hidden = !overview;
  renderDock();
  renderText();
  if (overview) {
    renderGrid();
    P.empty.hidden = !!kids(null).length;
    if (!P.empty.hidden) { P.empty.querySelector('p').textContent = '아직 업무가 없습니다.'; P.empty.querySelector('button').textContent = '+ 첫 업무 등록'; }
    renderSide();
    return;
  }
  // 그래프
  const r = P.stage.getBoundingClientRect();
  const aspect = Math.max(0.8, (r.width || 1000) / Math.max(400, (r.height || 700) - 60));
  T.layout = layoutLevel(T.view, T.depth, aspect);
  T.rects = {};
  for (const k of ['groups', 'edges', 'nodes', 'temp']) P.g[k].textContent = '';
  drawLevel(T.layout, 0, 0, P.g, T.rects, T.sel);
  P.svg.classList.toggle('preview', !!T.pv);
  P.stage.classList.toggle('previewing', !!T.pv);
  if (T.pv) for (const id of T.pv.changed) P.g.nodes.querySelectorAll(`.tk-n[data-id="${CSS.escape(id)}"]`).forEach((n) => n.classList.add('tk-pv'));
  const none = !kids(T.view).length;
  P.empty.hidden = !none;
  if (none) {
    P.empty.querySelector('p').textContent = T.view ? `「${N(T.view).title}」에는 아직 하위 단계가 없습니다.` : '아직 업무가 없습니다.';
    P.empty.querySelector('button').textContent = T.view ? '+ 하위 단계 추가' : '+ 첫 업무 등록';
  }
  if (T.fitNext) { T.fitNext = false; requestAnimationFrame(fit); } else applyTf();
  renderSide();
}

// ---------- 주제 바(맨 위 업무를 탭처럼) · 전체 화면의 주제 카드

const topicOf = (id) => (id ? [id, ...ancestors(id)].pop() : null);
function topicList() {
  const done = (id) => ['done', 'drop'].includes(AG(id).status);
  return kids(null).map((n) => n.id).sort((a, b) => done(a) - done(b));
}

function renderTopics() {
  const P = T.page, cur = topicOf(T.view);
  const chip = (id) => {
    const a = id && AG(id);
    return h('button.tk-topic' + (cur === id ? '.on' : ''), { title: id ? pathOf(id) : '모든 주제', onclick: () => A.openTasks(id) },
      id ? h('i.tk-dot.st-' + a.status) : icon('map'), id ? N(id).title : '전체',
      id && a.leaves > 1 ? h('span.pct', a.pct + '%') : null,
      id && T.board.fresh[id] ? h('i.tk-fresh-dot', { title: '동기화 전 새 대화' }) : null);
  };
  const keep = P.topics.scrollLeft;
  P.topics.replaceChildren(chip(null), topicList().map(chip));
  P.topics.scrollLeft = keep;
  const on = P.topics.querySelector('.on');
  if (on && cur) { const r = on.getBoundingClientRect(), b = P.topics.getBoundingClientRect(); if (r.left < b.left || r.right > b.right) on.scrollIntoView({ inline: 'center', block: 'nearest' }); }
}

// 형제를 선후 순서대로(앞 단계 먼저, 같으면 등록 순서)
function orderedKids(pid) {
  const ks = kids(pid), ids = new Set(ks.map((k) => k.id));
  const indeg = {}; ks.forEach((k) => { indeg[k.id] = 0; });
  const es = T.board.edges.filter((e) => ids.has(e.from) && ids.has(e.to));
  es.forEach((e) => { indeg[e.to]++; });
  const out = [], q = ks.filter((k) => !indeg[k.id]).map((k) => k.id);
  while (q.length) {
    const u = q.shift(); out.push(u);
    for (const e of es) if (e.from === u && --indeg[e.to] === 0) q.push(e.to);
  }
  ks.forEach((k) => { if (!out.includes(k.id)) out.push(k.id); });
  return out;
}
function leavesInOrder(id) { const ks = orderedKids(id); return ks.length ? ks.flatMap(leavesInOrder) : [id]; }

function topicCard(id) {
  const n = N(id), a = AG(id);
  const leaves = a.children ? leavesInOrder(id) : [id];
  const doing = leaves.filter((x) => N(x).status === 'doing');
  const blocked = leaves.filter((x) => N(x).status === 'blocked');
  const ready = leaves.filter((x) => isReady(x));
  const ses = new Set(n.sessions || []); descendants(id).forEach((d) => (N(d).sessions || []).forEach((s) => ses.add(s)));
  const fresh = [id, ...descendants(id)].some((x) => T.board.fresh[x]);
  const busy = [id, ...descendants(id)].some((x) => (T.board.busy || []).includes(x));
  const pr = preds(id);
  const line = (cls, label, ids) => ids.length ? h('div.tk-tc-line.' + cls, h('b', label),
    h('span', ids.slice(0, 3).map((x) => N(x).title).join(' · '), ids.length > 3 ? ` 외 ${ids.length - 3}` : '')) : null;
  const strip = leaves.length > 1 ? h('div.tk-strip', { title: '단계(앞 → 뒤)' },
    leaves.slice(0, 40).map((x) => h('i.st-' + N(x).status + (isReady(x) ? '.ready' : ''), { title: N(x).title + ' — ' + STK[N(x).status] }))) : null;
  const sel = T.sel && T.sel.type === 'node' && T.sel.id === id;
  return h('div.tk-tc.st-' + a.status + (sel ? '.sel' : ''), { onclick: () => A.openTasks(id), title: '눌러서 이 주제의 그래프 보기' },
    h('div.tk-tc-head', h('span.tk-pill.st-' + a.status, STK[a.status]), h('div.tk-tc-t', n.title),
      h('button.icon-btn.sm', { title: '자세히(오른쪽 칸)', onclick: (e) => { e.stopPropagation(); select({ type: 'node', id }); } }, icon('more'))),
    n.detail ? h('div.tk-tc-d', n.detail) : null,
    a.children ? h('div.tk-tc-prog', h('div.tk-prog', h('i', { style: { width: a.pct + '%' } })), h('span', `${a.pct}% · ${a.done}/${a.leaves}단계`)) : null,
    strip,
    line('blocked', '막힘', blocked), line('doing', '진행', doing), doing.length ? null : line('ready', '다음', ready),
    pr.length ? h('div.tk-tc-line', h('b', '앞'), h('span', pr.map((x) => N(x).title).join(' · '))) : null,
    h('div.tk-tc-foot', ses.size ? h('span', `💬 대화 ${ses.size}`) : h('span.faint', '연결된 대화 없음'),
      fresh ? h('b.tk-badge.fresh', '새 대화') : null, busy ? h('b.tk-badge.busy', 'Qwen') : null,
      h('span.grow'), h('span.faint', ago(n.updated))));
}

function renderGrid() {
  const P = T.page, keep = P.grid.scrollTop;
  P.grid.replaceChildren(topicList().map(topicCard),
    h('button.tk-tc.add', { onclick: () => addDialog({ parent: null }) }, icon('plus'), '새 업무 주제'));
  P.grid.scrollTop = keep;
}

function applyTf() { if (T.page) T.page.world.setAttribute('transform', `translate(${T.tf.x},${T.tf.y}) scale(${T.tf.k})`); }
function fit() {
  const L = T.layout, r = T.page.stage.getBoundingClientRect();
  if (!L || !L.w || !r.width) { T.tf = { x: 30, y: 30, k: 1 }; return applyTf(); }
  // 너무 작아 글자가 안 읽히면 0.6배에서 멈추고 왼쪽 위부터 보여 준다(나머지는 끌어서)
  const top = 64, bot = 46;
  const k = Math.min(1.15, (r.width - 60) / L.w, (r.height - top - bot) / L.h);
  T.tf.k = Math.max(0.8, k);
  T.tf.x = L.w * T.tf.k > r.width - 40 ? 24 : (r.width - L.w * T.tf.k) / 2;
  T.tf.y = L.h * T.tf.k > r.height - top - bot ? top : Math.max(top, top + (r.height - top - bot - L.h * T.tf.k) / 2);
  applyTf();
}
function zoomAt(f, cx, cy) {
  const k = Math.min(2.5, Math.max(0.15, T.tf.k * f));
  T.tf.x = cx - (cx - T.tf.x) * (k / T.tf.k); T.tf.y = cy - (cy - T.tf.y) * (k / T.tf.k); T.tf.k = k; applyTf();
}
function zoomBy(f) { const r = T.page.stage.getBoundingClientRect(); zoomAt(f, r.width / 2, r.height / 2); }

function wireStage() {
  const svg = T.page.svg;
  const toWorld = (cx, cy) => { const r = svg.getBoundingClientRect(); return [(cx - r.left - T.tf.x) / T.tf.k, (cy - r.top - T.tf.y) / T.tf.k]; };
  svg.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = svg.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.01), e.clientX - r.left, e.clientY - r.top);
    else { T.tf.x -= e.deltaX; T.tf.y -= e.deltaY; applyTf(); }
  }, { passive: false });
  const ptrs = new Map();
  let drag = null;
  svg.addEventListener('pointerdown', (e) => {
    ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const hd = e.target.closest('[data-handle]');
    if (hd && e.pointerType === 'mouse') {
      e.preventDefault();
      const from = hd.dataset.handle, r = T.rects[from];
      drag = { kind: 'edge', from, x0: r.x + r.w, y0: anchorY(r) };
      svg.classList.add('connecting');
      svg.setPointerCapture(e.pointerId);
      return;
    }
    if (ptrs.size === 2) {   // 두 손가락 = 확대
      const [a, b] = [...ptrs.values()];
      drag = { kind: 'pinch', d0: Math.hypot(a.x - b.x, a.y - b.y), k0: T.tf.k, x0: T.tf.x, y0: T.tf.y, cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2 };
      return;
    }
    if (e.target.closest('.tk-n') && e.pointerType === 'mouse') return;
    drag = { kind: 'pan', sx: e.clientX, sy: e.clientY, tx: T.tf.x, ty: T.tf.y, moved: false, target: e.target };
    svg.classList.add('panning');
  });
  svg.addEventListener('pointermove', (e) => {
    if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (!drag) return;
    if (drag.kind === 'pan') {
      T.tf.x = drag.tx + e.clientX - drag.sx; T.tf.y = drag.ty + e.clientY - drag.sy;
      if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 4) drag.moved = true;
      applyTf();
    } else if (drag.kind === 'pinch' && ptrs.size >= 2) {
      const [a, b] = [...ptrs.values()];
      const r = svg.getBoundingClientRect();
      const k = Math.min(2.5, Math.max(0.15, drag.k0 * Math.hypot(a.x - b.x, a.y - b.y) / drag.d0));
      const cx = drag.cx - r.left, cy = drag.cy - r.top;
      T.tf.x = cx - (cx - drag.x0) * (k / drag.k0); T.tf.y = cy - (cy - drag.y0) * (k / drag.k0); T.tf.k = k; applyTf();
    } else if (drag.kind === 'edge') {
      const [x, y] = toWorld(e.clientX, e.clientY);
      const g = T.page.g.temp; g.textContent = '';
      g.appendChild(svgEl('path', { d: `M${drag.x0},${drag.y0} C${drag.x0 + 40},${drag.y0} ${x - 40},${y} ${x},${y}`, class: 'tk-temp' }));
      svg.querySelectorAll('.tk-card.conn-ok').forEach((c) => c.classList.remove('conn-ok'));
      const t = document.elementFromPoint(e.clientX, e.clientY)?.closest('.tk-n');
      if (t && t.dataset.id !== drag.from && N(t.dataset.id).parent === N(drag.from).parent) t.querySelector('.tk-card')?.classList.add('conn-ok');
    }
  });
  const end = async (e) => {
    ptrs.delete(e.pointerId);
    if (!drag) return;
    const d = drag;
    if (d.kind === 'pinch') { if (ptrs.size < 2) drag = null; return; }
    drag = null;
    svg.classList.remove('panning', 'connecting');
    if (d.kind === 'pan') {
      if (!d.moved) {   // 누르기
        const n = d.target.closest && d.target.closest('.tk-n');
        const eh = d.target.closest && d.target.closest('.tk-edge-hit');
        const gr = d.target.closest && d.target.closest('.tk-grp');
        if (n) select({ type: 'node', id: n.dataset.id });
        else if (eh) select({ type: 'edge', from: eh.dataset.from, to: eh.dataset.to });
        else select(gr ? { type: 'node', id: gr.dataset.id } : null);
      }
      return;
    }
    T.page.g.temp.textContent = '';
    const t = document.elementFromPoint(e.clientX, e.clientY)?.closest('.tk-n, .tk-grp');
    if (!t || t.dataset.id === d.from) return;
    const to = t.dataset.id;
    if (N(to).parent !== N(d.from).parent) return toast('연결선은 같은 단계(형제) 노드끼리만 이을 수 있습니다', { err: true });
    await ops([{ op: 'edge', from: d.from, to }]);
    toast(`「${N(d.from).title}」 다음에 「${N(to).title}」`);
  };
  svg.addEventListener('pointerup', end);
  svg.addEventListener('pointercancel', (e) => { ptrs.delete(e.pointerId); drag = null; svg.classList.remove('panning', 'connecting'); T.page.g.temp.textContent = ''; });
  svg.addEventListener('click', (e) => {   // 마우스로 노드를 누름(pointerdown에서 끌기를 시작하지 않은 경우)
    const n = e.target.closest('.tk-n');
    if (n && !e.target.closest('[data-handle]')) select({ type: 'node', id: n.dataset.id });
  });
  svg.addEventListener('dblclick', (e) => { const w = e.target.closest('.tk-n, .tk-grp'); if (w) A.openTasks(w.dataset.id); });
  addEventListener('keydown', (e) => {
    if (!tasksPageActive() || e.target.matches('input, textarea, select') || document.querySelector('.scrim')) return;
    if ((e.metaKey || e.ctrlKey) && e.key === 'z') { e.preventDefault(); undo(); return; }
    if (e.key === 'Escape') select(null);
    if ((e.key === 'Delete' || e.key === 'Backspace') && T.sel?.type === 'edge') { ops([{ op: 'unedge', from: T.sel.from, to: T.sel.to }]); T.sel = null; }
    if (e.key === 'Enter' && T.sel?.type === 'node') A.openTasks(T.sel.id);
  });
}

function select(sel) { T.sel = sel; renderPage(); }

async function undo() {
  try { await api('/api/tasks/undo', {}); await loadBoard(true); toast('되돌렸습니다'); } catch (e) { toastErr(e); }
}

// ======================================================================== 오른쪽 칸(가운데 화면 안)

function renderSide() {
  const side = T.page.side;
  const keep = side.scrollTop;
  const open = !!T.sel || T.sideOpen;
  side.classList.toggle('open', open);
  T.page.tools.querySelector('.tk-side-btn').classList.toggle('on', open);
  if (!open) { side.replaceChildren(); return; }
  const close = h('button.icon-btn.sm.tk-side-x', { title: '닫기', onclick: () => { T.sel = null; T.sideOpen = false; LS.set('tasks.side', false); renderPage(); } }, icon('x'));
  if (T.sel?.type === 'edge') side.replaceChildren(close, edgeSide());
  else if (T.sel?.type === 'node' && N(T.sel.id)) side.replaceChildren(close, nodeDetail(T.sel.id, { inPage: true }));
  else side.replaceChildren(close, overviewSide());
  side.scrollTop = keep;
}

function nodeItem(id) {
  return h('div.tk-item.click', { onclick: () => { const par = N(id).parent ?? null; if (!par) return A.openTasks(id); T.view = par; T.fitNext = true; select({ type: 'node', id }); A.openTasks(par, true); } },
    h('div.grow', h('div.t', N(id).title), h('div.s', ancestors(id).reverse().map((a) => N(a).title).join(' › ') || '맨 위')),
    h('span.tk-pill.st-' + AG(id).status, STK[AG(id).status]));
}

function overviewSide() {
  const scope = T.view ? new Set([T.view, ...descendants(T.view)]) : null;
  const inScope = (id) => !scope || scope.has(id);
  const all = Object.keys(T.board.nodes).filter(inScope);
  const doing = all.filter((id) => !AG(id).children && N(id).status === 'doing');
  const blocked = all.filter((id) => N(id).status === 'blocked');
  const ready = T.board.ready.filter(inScope);
  const fresh = Object.keys(T.board.fresh).filter(inScope);
  const sec = (t, ids, empty) => [h('h4', t, ids.length ? h('span.chip', ids.length) : null),
    ids.length ? h('div.tk-list', ids.slice(0, 30).map(nodeItem)) : h('div.tk-note', empty)];
  const st = T.board.settings || {};
  const jobsBox = h('div.tk-list');
  api('/api/tasks/jobs?n=' + (scope ? 60 : 10)).then((list) => {
    if (scope) list = list.filter((j) => j.node && scope.has(j.node)).slice(0, 10);
    jobsBox.replaceChildren(list.length ? list.map(jobItem) : h('div.tk-note', '아직 없음'));
  }).catch(() => { });
  return h('div.tk-pad',
    h('h3', T.view ? N(T.view).title : '전체 업무'),
    h('div.tk-note', '노드를 누르면 자세히 보고 고칩니다. 두 번 누르면 안으로 들어갑니다. 노드 오른쪽 끝 동그라미를 끌어 다른 노드에 놓으면 순차 연결입니다.'),
    T.view ? h('div.tk-acts', { style: { marginTop: '8px' } }, h('button.btn.small', { onclick: () => select({ type: 'node', id: T.view }) }, '이 업무 편집')) : null,
    h('div.tk-auto', icon('sparkle'), h('span', 'Qwen 자동화: ',
      [st.auto_place && '새 대화 자리 정하기', st.auto_sync && '턴 끝 동기화', st.auto_build && '새 업무 그래프'].filter(Boolean).join(' · ') || '꺼짐',
      st.auto_apply ? ' (바로 적용)' : ' (변경안 검토)'), h('a', { onclick: settingsDlg }, '설정')),
    ...sec('진행 중', doing, '없음'), ...sec('막힘', blocked, '없음'),
    ...sec('지금 시작할 수 있는 일', ready, '선행 단계가 끝난 대기 노드가 없습니다'),
    ...sec('동기화 전 새 대화가 있는 업무', fresh, '없음'),
    h('h4', '최근 Qwen 작업'), jobsBox);
}

function edgeSide() {
  const { from, to } = T.sel;
  return h('div.tk-pad', h('h3', '연결선'),
    h('p', `「${N(from).title}」이(가) 끝나야 「${N(to).title}」을(를) 시작합니다.`),
    h('div.tk-acts',
      h('button.btn.small.danger', { onclick: async () => { await ops([{ op: 'unedge', from, to }]); select(null); } }, '연결 끊기 (Delete)'),
      h('button.btn.small', { onclick: () => ops([{ op: 'unedge', from, to }, { op: 'edge', from: to, to: from }]) }, '방향 바꾸기')));
}

// 노드 자세히 — 가운데 화면의 오른쪽 칸과 오른쪽 판 「업무」 탭이 함께 쓴다
export function nodeDetail(id, { inPage } = {}) {
  const n = N(id), a = AG(id);
  const par = n.parent ?? null;
  const pr = preds(id), sc = succs(id);
  const title = h('input.tk-title', { value: n.title, onkeydown: (e) => { if (e.key === 'Enter') e.target.blur(); },
    onblur: (e) => { const v = e.target.value.trim(); if (v && v !== n.title) ops([{ op: 'update', id, title: v }]); } });
  const detail = h('textarea.tk-ta', { placeholder: '무엇을, 어디까지 하면 끝인지', onblur: (e) => { if (e.target.value !== (n.detail || '')) ops([{ op: 'update', id, detail: e.target.value }]); } }, n.detail || '');
  const chip = (x, rm) => h('span.tk-chip', N(x).title, h('button.x', { title: '연결 끊기', onclick: () => ops([rm]) }, '×'));
  const sibSel = (onPick) => {
    const sib = kids(par).filter((s) => s.id !== id);
    if (!sib.length) return null;
    return h('select.tk-sel', { onchange: (e) => { if (e.target.value) onPick(e.target.value); } }, h('option', { value: '' }, '+ 추가…'), sib.map((s) => h('option', { value: s.id }, s.title)));
  };
  const sesBox = h('div.tk-list'), jobsBox = h('div.tk-list');
  const logIn = h('input.tk-in', { placeholder: '한 일, 결정, 막힌 이유… (Enter)', onkeydown: (e) => {
    if (e.key === 'Enter' && !e.isComposing && e.target.value.trim()) { ops([{ op: 'log', id, text: e.target.value.trim() }]); e.target.value = ''; } } });
  const el = h('div.tk-pad',
    h('div.tk-path', h('a', { onclick: () => A.openTasks(null) }, '전체'), ancestors(id).reverse().map((p) => [' › ', h('a', { onclick: () => A.openTasks(p) }, N(p).title)])),
    title,
    h('div.tk-st', ST.map((s) => h('button.btn.small.st-' + s + (n.status === s ? '.on' : ''), { onclick: () => ops([{ op: 'update', id, status: s }]) }, STK[s]))),
    a.children ? [h('div.tk-note', `하위 ${a.children}개 · 잎 노드 ${a.done}/${a.leaves} 완료 (${a.pct}%) · 표시 상태 `, h('b', STK[a.status])),
      h('div.tk-prog', { style: { margin: '6px 0' } }, h('i', { style: { width: a.pct + '%' } }))] : null,
    isReady(id) ? h('div.tk-note', h('b.tk-badge.ready', '지금'), ' 선행 단계가 모두 끝나 바로 시작할 수 있습니다.') : null,
    h('h4', '설명'), detail,
    h('h4', 'Qwen ', (T.board.busy || []).includes(id) ? h('span.chip.accent', '분석 중') : null),
    h('div.tk-acts',
      h('button.btn.small' + (T.board.fresh[id] ? '.primary' : ''), { title: '연결된 대화를 읽고 상태·기록·새 단계를 반영', onclick: () => runJob(id, 'sync') }, icon('refresh'), '진행 동기화'),
      h('button.btn.small', { title: '설명·대화로 하위 단계를 짬', onclick: () => runJob(id, 'build') }, icon('sparkle'), '하위 그래프 짜기')),
    jobsBox,
    h('h4', '노드 더하기'),
    h('div.tk-acts',
      h('button.btn.small', { onclick: () => addDialog({ parent: id }) }, '+ 하위'),
      h('button.btn.small', { title: '바로 다음(뒤 단계 사이에 끼움)', onclick: () => addDialog({ parent: par, after: [id], before: sc, pre: sc.map((s) => ({ op: 'unedge', from: id, to: s })), title: '다음 단계' }) }, '+ 다음'),
      h('button.btn.small', { title: '같은 앞뒤를 갖는 병렬 단계', onclick: () => addDialog({ parent: par, after: pr, before: sc, title: '병렬 단계' }) }, '+ 병렬'),
      h('button.btn.small', { onclick: () => addDialog({ parent: par, after: pr, before: [id], pre: pr.map((s) => ({ op: 'unedge', from: s, to: id })), title: '앞 단계' }) }, '+ 앞')),
    h('h4', '순서'),
    h('div.tk-note', '먼저 끝나야 하는 것'),
    h('div.tk-chips', pr.map((x) => chip(x, { op: 'unedge', from: x, to: id })), pr.length ? null : h('span.tk-note', '없음 — 바로 시작 가능'), sibSel((v) => ops([{ op: 'edge', from: v, to: id }]))),
    h('div.tk-note', { style: { marginTop: '6px' } }, '이것이 끝나야 하는 것'),
    h('div.tk-chips', sc.map((x) => chip(x, { op: 'unedge', from: id, to: x })), sc.length ? null : h('span.tk-note', '없음'), sibSel((v) => ops([{ op: 'edge', from: id, to: v }]))),
    h('h4', '연결된 대화 · 폴더'), sesBox,
    h('div.tk-acts', { style: { marginTop: '6px' } },
      S.cur && !(n.sessions || []).includes(S.cur) ? h('button.btn.small.primary', { onclick: () => ops([{ op: 'link', id, session: S.cur }]) }, '지금 대화 연결') : null,
      h('button.btn.small', { onclick: () => sessionPicker(id) }, '+ 대화'), h('button.btn.small', { onclick: () => projectPicker(id) }, '+ 폴더')),
    h('h4', '진행 기록'), logIn,
    h('div', { style: { marginTop: '8px' } }, (n.log || []).slice().reverse().slice(0, 40).map((l) => h('div.tk-log', h('div', l.text),
      h('div.lt', (l.t || '').replace('T', ' ').slice(0, 16) + ' · ' + srcLabel(l.src)))), (n.log || []).length ? null : h('div.tk-note', '기록 없음')),
    h('h4', '그 밖'),
    h('div.tk-acts',
      inPage ? null : h('button.btn.small', { onclick: () => A.openTasks(par, false, id) }, '업무 지도에서 보기'),
      h('button.btn.small', { onclick: () => A.openTasks(id) }, '안으로 들어가기'),
      h('button.btn.small', { onclick: () => moveDialog(id) }, '옮기기'),
      h('button.btn.small.danger', { onclick: async () => {
        const k = descendants(id).length;
        if (!await confirmDlg('노드 삭제', `「${n.title}」${k ? ` 과 하위 ${k}개` : ''}를 지울까요? 되돌리기로 살릴 수 있습니다.`, { ok: '삭제', danger: true })) return;
        await ops([{ op: 'remove', id }]); if (inPage) select(null);
      } }, '삭제')),
    h('div.tk-note', { style: { marginTop: '8px' } }, `id ${id} · 고친 때 ${(n.updated || '').replace('T', ' ')}`));
  fillSessions(id, sesBox);
  loadJobs(id, jobsBox);
  return el;
}

const srcLabel = (s) => !s ? '' : s.startsWith('qwen') ? 'Qwen 자동' : s.startsWith('web') ? '화면' : s.startsWith('claude') ? 'Claude(tb)' : s;

async function fillSessions(id, box) {
  const n = N(id);
  const ids = n.sessions || [];
  const need = ids.filter((s) => !(s in T.meta));
  if (need.length) { try { Object.assign(T.meta, await api('/api/tasks/session-meta?ids=' + need.join(','))); } catch { } }
  const sizes = (n.analyzed || {}).sizes || {};
  box.replaceChildren(
    ids.map((s) => {
      const m = T.meta[s];
      const grown = m && m.size > (sizes[s] || 0);
      const inBridge = S.sessions.has(s);
      return h('div.tk-item', h('div.grow', h('div.t', '💬 ', m ? m.title : s.slice(0, 8)),
        h('div.s', m ? `${short(m.cwd)} · ${ago(m.last_t)}` : '기록 파일 없음')),
      grown ? h('b.tk-badge.fresh', '새') : null,
      inBridge ? h('button.btn.small', { onclick: () => A.open(s) }, '열기') : h('button.btn.small', { onclick: () => viewTranscript(s) }, '보기'),
      h('button.x', { title: '연결 끊기', onclick: () => ops([{ op: 'unlink', id, session: s }]) }, '×'));
    }),
    (n.projects || []).map((p) => h('div.tk-item', h('div.grow', h('div.t', '📁 ', short(p)), h('div.s', '이 폴더의 최근 대화도 동기화에 씁니다')),
      h('button.x', { title: '연결 끊기', onclick: () => ops([{ op: 'unlink', id, project: p }]) }, '×'))),
    ids.length || (n.projects || []).length ? null : h('div.tk-note', '없음 — 대화를 연결하면 Qwen이 그 내용으로 진행 상황을 맞춥니다'));
}

async function loadJobs(id, box) {
  box = box || document.querySelector('.tk-side .tk-jobs-for-' + CSS.escape(id));
  if (!box) return;
  box.classList.add('tk-jobs-for-' + id);
  let list = [];
  try { list = await api('/api/tasks/jobs?n=5&node=' + encodeURIComponent(id)); } catch { return; }
  box.replaceChildren(list.map(jobItem));
}

function jobItem(j) {
  const live = ['queued', 'running'].includes(j.state);
  return h('div.tk-item.click', { onclick: () => openJob(j.id) },
    h('div.grow', h('div.t', `${KIND_KO[j.kind] || j.kind} · ${JOB_KO[j.state] || j.state}`,
      j.state === 'applied' ? ` ${j.n_applied || 0}건` : '', live ? h('span.tk-spin') : null,
      j.trigger === 'turn' || j.trigger === 'first' ? h('span.chip', { style: { marginLeft: '6px' } }, '자동') : null),
    h('div.s', j.summary || j.error || (j.title ? `「${j.title}」` : ''))),
    h('span.tk-note', (j.created || '').slice(5, 16).replace('T', ' ')));
}

async function runJob(id, kind) {
  try {
    await api('/api/tasks/run', { node: id, kind });
    toast(`Qwen이 「${N(id).title}」 ${KIND_KO[kind]}을 시작했습니다 — 보통 10~40초`);
    loadBoard(true);
  } catch (e) { toastErr(e); }
}

// ======================================================================== 프롬프트 칸(그래프 아래) — 지시대로 Qwen이 그래프를 고친다

function buildDock() {
  const ta = h('textarea.tk-pin', { rows: 1, placeholder: '바꿀 점을 적으세요 — 예: 「빌드 점검」 완료, 「출시」 다음에 「보도자료」 추가',
    title: 'Enter 보내기 · Shift+Enter 줄바꿈 · 빈 칸에서 ↑ = 직전 지시',
    oninput: () => grow(), onkeydown: (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendPrompt(); }
      if (e.key === 'ArrowUp' && !ta.value && T.pjLast) { e.preventDefault(); ta.value = T.pjLast; grow(); }
      if (e.key === 'Escape') ta.blur();
    } });
  const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 160) + 'px'; };
  const send = h('button.btn.primary.tk-psend', { title: '보내기 (Enter)', onclick: () => sendPrompt() }, icon('send'));
  const target = h('div.tk-ptarget');
  const status = h('div.tk-pstatus', { hidden: true });
  const root = h('div.tk-dock', { hidden: true }, status, h('div.tk-prow', target, ta, send));
  return { root, ta, send, target, status, grow };
}

async function sendPrompt() {
  const D = T.page.dock;
  const text = D.ta.value.trim();
  if (!text || !T.view || (T.pj && ['queued', 'running'].includes(T.pj.state))) return;
  const focus = T.sel?.type === 'node' && N(T.sel.id) ? T.sel.id : null;
  try {
    const r = await api('/api/tasks/prompt', { node: T.view, text, focus });
    T.pj = { ...r, ...(SEEN.get(r.id) || {}), text, t0: Date.now() };
    T.pjLast = text;
    D.ta.value = ''; D.grow();
    renderDock();
  } catch (e) { toastErr(e); }
}

function renderDock() {
  const P = T.page;
  if (!P) return;
  const D = P.dock;
  const on = !!T.view && P.active;
  D.root.hidden = !on;
  if (!on) return;
  const sel = T.sel?.type === 'node' && N(T.sel.id) ? T.sel.id : null;
  D.target.replaceChildren(sel
    ? h('span.chip.tk-pchip', { title: '지시에 대상을 적지 않으면 이 노드를 뜻합니다' }, '대상: ' + N(sel).title,
      h('button.icon-btn.sm', { title: '선택 풀기', onclick: () => select(null) }, icon('x')))
    : h('span.chip.tk-pchip.all', '대상: 이 업무 전체'));
  const j = T.pj && T.pj.node === T.view ? T.pj : null;
  const busy = j && ['queued', 'running'].includes(j.state);
  D.send.disabled = !!busy;
  D.ta.disabled = !!busy;
  clearInterval(T.pjTimer);
  if (!j) { D.status.hidden = true; return; }
  D.status.hidden = false;
  const x = h('button.icon-btn.sm', { title: '닫기', onclick: () => { T.pj = null; renderDock(); } }, icon('x'));
  const q = h('div.tk-pq', h('b', '지시'), j.text || '');
  if (busy) {
    const sec = h('span.tk-note');
    let n = 0;
    const tick = () => {
      sec.textContent = Math.round((Date.now() - (j.t0 || Date.now())) / 1000) + '초';
      if (++n % 4 === 0) api('/api/tasks/job?id=' + j.id).then((x) => {   // 알림을 놓쳤을 때를 위한 확인
        if (T.pj?.id === j.id && x.state !== T.pj.state) { T.pj = { ...T.pj, ...x }; renderDock(); if (!['queued', 'running'].includes(x.state)) loadBoard(true); }
      }).catch(() => {});
    };
    tick(); T.pjTimer = setInterval(tick, 1000);
    D.status.className = 'tk-pstatus busy';
    D.status.replaceChildren(q, h('div.tk-pres', h('span.tk-spin'), h('span', j.state === 'queued' ? '줄에서 기다리는 중' : 'Qwen이 그래프를 고치는 중'), sec));
    return;
  }
  const n = j.n_applied || 0;
  const head = j.state === 'error' ? h('b.err', '실패') : j.state === 'applied' ? h('b.ok', `${n}건 반영`)
    : j.state === 'reverted' ? h('b', '되돌림') : h('b', '바뀐 것 없음');
  D.status.className = 'tk-pstatus ' + j.state;
  D.status.replaceChildren(q,
    h('div.tk-pres', head, h('span.grow', j.error || j.summary || ''),
      h('button.btn.small', { onclick: () => openJob(j.id) }, '자세히'),
      j.state === 'applied' && n ? h('button.btn.small', { onclick: async () => {
        try { await api('/api/tasks/job/revert', { id: j.id }); T.pj = { ...j, state: 'reverted' }; await loadBoard(true); renderDock(); toast('되돌렸습니다'); } catch (e) { toastErr(e); }
      } }, '되돌리기') : null, x));
}

// ======================================================================== 텍스트 칸(Markdown · JSON) — 그래프와 함께 바뀌고, 고쳐서 적용할 수 있다

function buildText() {
  // 늘 고칠 수 있다 — 고치는 동안 그래프는 미리보기로 다시 그려지고, 「적용」(⌘Enter)으로 저장(12-09 사용자 「텍스트를 토대로 그래프가 다시 그려지게」)
  const ta = h('textarea.tk-tx', { spellcheck: false, oninput: () => {
    if (!T.tx.edit) { T.tx.edit = true; T.tx.baseRev = T.rev; }
    T.tx.err = '';
    schedulePreview();
  }, onkeydown: (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); applyText(); }
    if (e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); document.execCommand('insertText', false, '  '); }
  } });
  const seg = h('div.tk-seg', ['md', 'json'].map((f) => h('button', { dataset: { f }, onclick: () => {
    if (T.tx.edit && T.tx.dirty() && !confirm('고친 내용을 버리고 형식을 바꿀까요?')) return;
    T.tx.fmt = f; LS.set('tasks.textFmt2', f); endEdit();
  } }, f === 'md' ? 'Markdown' : 'JSON')));
  const acts = h('div.tk-tx-acts');
  const note = h('div.tk-tx-note');
  const fold = h('button.icon-btn.sm.tk-tx-fold', { title: '텍스트 칸 접기/펴기', onclick: toggleText }, icon('down'));
  const split = h('div.tk-split', { title: '끌어서 높이 조절', onpointerdown: (e) => {
    e.preventDefault();
    const main = T.page.root.querySelector('.tk-main').getBoundingClientRect();
    const dockH = T.page.dock.root.offsetHeight;
    const move = (ev) => {
      const hgt = Math.round(Math.max(110, Math.min(main.height - dockH - 180, main.bottom - dockH - ev.clientY)));
      root.style.height = hgt + 'px';
    };
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); LS.set('tasks.textH', parseInt(root.style.height, 10)); T.fitNext = true; renderPage(); };
    addEventListener('pointermove', move); addEventListener('pointerup', up);
  } });
  const root = h('div.tk-text', { hidden: true },
    split, h('div.tk-tx-head', fold, h('b', '텍스트'), seg, h('span.grow'), acts), note, ta);
  const hs = LS.get('tasks.textH', 0);
  if (hs) root.style.height = hs + 'px';
  T.tx.dirty = () => ta.value !== T.tx.shown;
  return { root, ta, seg, acts, note };
}

// ---------- 미리보기: 고친 텍스트 → ops → 보드 사본 → 그래프를 그 사본으로 그린다(저장 안 함)
let pvTimer = 0;
function schedulePreview() { clearTimeout(pvTimer); pvTimer = setTimeout(refreshPreview, 250); renderText(); }
function refreshPreview() {
  if (!T.page || !T.tx.edit || !T.base || !T.view) { clearPreview(); return; }
  try {
    const d = TX.diff(T.base, T.view, TX.parseText(T.tx.fmt, T.page.text.ta.value));
    T.tx.diff = d;
    T.tx.err = '';
    T.pv = d.ops.length ? TX.applyOps(T.base, d.ops) : null;
  } catch (e) {
    T.tx.err = e.message;   // 틀린 동안은 앞 미리보기를 그대로 둔다
    renderText();
    return;
  }
  T.board = T.pv || T.base;
  renderPage();
}
function clearPreview() {
  clearTimeout(pvTimer);
  T.tx.diff = null;
  if (!T.pv) return;
  T.pv = null;
  T.board = T.base;
  renderPage();
}
function endEdit() {
  T.tx.edit = false; T.tx.err = ''; T.tx.shown = null;
  if (T.pv) clearPreview(); else renderText();
}

function toggleText() {
  if (T.textOpen && T.tx.edit && T.tx.dirty()) { toast('고친 텍스트가 있습니다 — 적용하거나 취소한 뒤 접으세요'); return; }
  T.textOpen = !T.textOpen; LS.set('tasks.textPane', T.textOpen); T.fitNext = true; renderPage();
}

function renderText() {
  const P = T.page;
  if (!P) return;
  const X = P.text;
  const base = T.base || T.board;
  const on = !!T.view && !!base && !!base.nodes[T.view];
  X.root.hidden = !on;
  X.root.classList.toggle('collapsed', !T.textOpen);
  P.tools.querySelector('.tk-text-btn').classList.toggle('on', !!T.textOpen);
  P.tools.querySelector('.tk-text-btn').hidden = !T.view;
  if (!on) return;
  if (!T.textOpen) { X.acts.replaceChildren(); X.note.replaceChildren(); return; }
  X.seg.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.f === T.tx.fmt));
  if (T.tx.view !== T.view) { T.tx.view = T.view; T.tx.edit = false; T.tx.shown = null; T.tx.err = ''; if (T.pv) { T.pv = null; T.board = T.base; } }
  if (!T.tx.edit) {
    const fresh = T.tx.fmt === 'json' ? TX.toJSON(base, T.view) : TX.toMarkdown(base, T.view);
    if (X.ta.value !== fresh) { const st = X.ta.scrollTop; X.ta.value = fresh; X.ta.scrollTop = st; }
    T.tx.shown = fresh; T.tx.baseRev = T.rev;
  }
  X.root.classList.toggle('editing', T.tx.edit);
  const stale = T.tx.edit && T.tx.baseRev !== T.rev;
  const dirty = T.tx.edit && T.tx.dirty();
  const d = T.tx.diff;
  X.note.replaceChildren(
    T.tx.err ? h('div.err', T.tx.err) : null,
    stale ? h('div.tk-tx-stale', '고치는 사이 그래프가 바뀌었습니다 — 적용하면 지금 텍스트 기준으로 맞춥니다. ',
      h('a', { onclick: endEdit }, '새로 불러오기')) : null,
    dirty && d && d.ops.length ? h('div.tk-tx-pv', h('b', '미리보기'), ` 위 그래프는 고친 텍스트대로 그린 모습입니다(아직 저장 안 됨) — ${TX.describe(d.counts)}`,
      d.counts.flow ? ' · 옮긴 줄은 앞뒤 단계 사이로 끼우고 화살표를 맞췄습니다' : '', ' · ⌘Enter 적용') : null,
    !dirty ? h('div.tk-note', T.tx.fmt === 'md'
      ? '바로 고치면 위 그래프가 따라 그려집니다(「적용」을 눌러야 저장). 한 줄 = 노드 「- [상태] 제목 {#id} ← 앞 단계」, 들여쓰기 = 하위, 「> 」 = 설명. 줄을 옮기면 흐름에서 그 자리로 옮깁니다.'
      : '바로 고치면 위 그래프가 따라 그려집니다(「적용」을 눌러야 저장). id · title · status(todo·doing·blocked·done·drop) · detail · after(앞 단계 id) · children.') : null);
  X.acts.replaceChildren(...(dirty ? [
    h('button.btn.small', { onclick: () => { if (!confirm('고친 내용을 버릴까요?')) return; endEdit(); } }, '취소'),
    h('button.btn.small.primary', { title: '⌘Enter', onclick: applyText }, '적용'),
  ] : [
    h('button.btn.small', { title: '복사', onclick: () => { navigator.clipboard?.writeText(X.ta.value).then(() => toast('복사했습니다')); } }, icon('copy')),
  ]));
}

async function applyText() {
  const X = T.page.text;
  if (!T.tx.edit) return;
  let d;
  try { d = TX.diff(T.base, T.view, TX.parseText(T.tx.fmt, X.ta.value)); TX.applyOps(T.base, d.ops); } catch (e) {
    T.tx.err = e.message; renderText(); return;
  }
  if (!d.ops.length) { endEdit(); toast('바뀐 것이 없습니다'); return; }
  const desc = TX.describe(d.counts);
  if (d.removed.length) {
    const list = d.removed.map((r) => `· ${r.title}${r.under ? ` (하위 ${r.under}개 포함)` : ''}`).join('\n');
    if (!await confirmDlg('노드 지우기', `텍스트에서 빠진 노드를 지웁니다:\n${list}\n\n바꿀 것: ${desc}\n(되돌리기로 되살릴 수 있습니다)`, { ok: '지우고 적용', danger: true })) return;
  }
  try {
    const r = await api('/api/tasks/ops', { ops: d.ops, note: `텍스트로 고침「${N(T.view).title}」 — ${desc}`, src: '텍스트' });
    T.tx.edit = false; T.tx.err = ''; T.tx.shown = null; T.tx.diff = null;
    T.pv = null;
    await loadBoard(true);
    T.board = T.base;
    renderPage();
    toast(`텍스트대로 바꿨습니다 — ${desc}${r.skipped?.length ? ` · 건너뜀 ${r.skipped.length}` : ''}`, { action: { label: '되돌리기', fn: undo } });
  } catch (e) { T.tx.err = '적용 실패: ' + e.message; renderText(); }
}

// ======================================================================== 대화상자

function addDialog({ parent = null, after = [], before = [], pre = [], title }) {
  const st = (T.board && T.board.settings) || {};
  const t = h('input.input', { placeholder: '짧게', autofocus: true });
  const d = h('textarea.input', { rows: 4, placeholder: '무엇을, 어디까지 — Qwen이 하위 그래프를 짤 때 이 설명을 씁니다' });
  const s = h('select.input', ST.map((x) => h('option', { value: x }, STK[x])));
  const build = h('input', { type: 'checkbox', checked: !!st.auto_build && !parent ? true : null });
  const more = h('input', { type: 'checkbox' });
  const rel = [after.length ? '앞: ' + after.map((x) => N(x).title).join(', ') : '', before.length ? '뒤: ' + before.map((x) => N(x).title).join(', ') : ''].filter(Boolean).join(' · ');
  const go = async () => {
    const tt = t.value.trim(); if (!tt) return t.focus();
    const r = await ops([...pre, { op: 'add', ref: 'new', parent, title: tt, detail: d.value, status: s.value, after, before }]);
    const nid = r.refs.new;
    if (build.checked && nid) runJob(nid, 'build');
    if (more.checked) { t.value = ''; d.value = ''; t.focus(); return; }
    m.close();
    if (nid && T.page && T.page.active) { if (parent !== T.view && !(T.depth && parent && N(parent)?.parent === T.view)) { T.view = parent; T.fitNext = true; } select({ type: 'node', id: nid }); }
  };
  t.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); go(); } });
  const m = modal({
    title: title || (parent ? `「${N(parent).title}」 안에 새 단계` : '새 업무'),
    body: h('div.tk-form', h('div.tk-note', parent ? '위치: ' + pathOf(parent) : '맨 위 업무로 등록합니다'), rel ? h('div.tk-note', rel) : null,
      h('label', '제목'), t, h('label', '설명 (선택)'), d, h('label', '상태'), s,
      h('label.tk-check', build, ' Qwen이 하위 그래프 짜기'), h('label.tk-check', more, ' 저장 뒤 같은 자리에 하나 더')),
    foot: [h('button.btn', { onclick: () => m.close() }, '취소'), h('button.btn.primary', { onclick: go }, '추가')],
  });
}

function moveDialog(id) {
  const bad = new Set([id, ...descendants(id)]);
  const opts = Object.values(T.board.nodes).filter((n) => !bad.has(n.id)).map((n) => ({ id: n.id, label: pathOf(n.id) })).sort((a, b) => a.label.localeCompare(b.label));
  const sel = h('select.input', h('option', { value: '' }, '(맨 위 업무)'), opts.map((o) => h('option', { value: o.id }, o.label)));
  const m = modal({ title: '옮기기', body: h('div.tk-form', h('div.tk-note', `「${N(id).title}」을(를) 어디 아래로 옮길까요? 지금 이어진 연결선은 끊깁니다.`), sel),
    foot: [h('button.btn.primary', { onclick: async () => { await ops([{ op: 'move', id, parent: sel.value || null }]); m.close(); } }, '옮기기')] });
}

async function sessionPicker(id, cwd) {
  const n = N(id);
  const projs = [...new Set([cwd, ...(n.projects || []), ...ancestors(id).flatMap((a) => N(a).projects || [])].filter(Boolean))];
  let tab = projs.length ? 'cwd:' + projs[0] : 'all';
  const q = h('input.input', { placeholder: '검색 (제목·첫 요청·폴더)' });
  const list = h('div.tk-list', { style: { marginTop: '8px' } });
  const tabs = h('div.tk-tabs', projs.map((p) => h('button.btn.small', { dataset: { tab: 'cwd:' + p } }, '📁 ' + p.split('/').pop())), h('button.btn.small', { dataset: { tab: 'all' } }, '최근 전체'));
  const load = async () => {
    tabs.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab && !q.value.trim()));
    const qq = q.value.trim();
    const url = qq ? '/api/tasks/sessions?limit=80&q=' + encodeURIComponent(qq) : tab === 'all' ? '/api/tasks/sessions?limit=80' : '/api/tasks/sessions?cwd=' + encodeURIComponent(tab.slice(4));
    list.replaceChildren(h('span.tk-spin'));
    const items = await api(url);
    const linked = new Set(N(id).sessions || []);
    list.replaceChildren(items.map((s) => h('div.tk-item', h('div.grow', h('div.t', s.title), h('div.s', `${short(s.cwd)} · ${ago(s.last_t)}`), h('div.s', (s.first || '').slice(0, 140))),
      h('button.btn.small', { onclick: () => viewTranscript(s.id) }, '보기'),
      linked.has(s.id) ? h('button.btn.small', { disabled: true }, '연결됨') : h('button.btn.small.primary', { onclick: async () => { await ops([{ op: 'link', id, session: s.id }]); delete T.meta[s.id]; load(); } }, '연결'))));
    if (!items.length) list.replaceChildren(h('div.tk-note', '없음'));
  };
  tabs.addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) { tab = b.dataset.tab; q.value = ''; load(); } });
  let tq; q.addEventListener('input', () => { clearTimeout(tq); tq = setTimeout(load, 250); });
  modal({ title: `「${n.title}」에 대화 연결`, body: h('div', tabs, q, list), cls: 'lg' });
  load();
}

async function projectPicker(id) {
  const q = h('input.input', { placeholder: '걸러 보기' });
  const list = h('div.tk-list', { style: { marginTop: '8px' } }, h('span.tk-spin'));
  const pth = h('input.input', { placeholder: '/path/to/project' });
  const link = async (p) => { await ops([{ op: 'link', id, project: p }]); m.close(); };
  const m = modal({ title: '폴더 연결', body: h('div.tk-form', h('div.tk-note', '연결한 폴더에서 돈 최근 대화도 진행 동기화에 씁니다.'), q, list,
    h('label', '직접 입력'), h('div.tk-row', pth, h('button.btn', { onclick: () => pth.value.trim() && link(pth.value.trim()) }, '연결'))) });
  const items = await api('/api/tasks/projects');
  const draw = () => {
    const f = q.value.trim().toLowerCase();
    list.replaceChildren(items.filter((p) => !f || p.cwd.toLowerCase().includes(f)).map((p) => h('div.tk-item', h('div.grow', h('div.t', '📁 ' + short(p.cwd)), h('div.s', `대화 ${p.sessions}개 · 최근 ${ago(p.mtime)}`)),
      h('button.btn.small.primary', { onclick: () => link(p.cwd) }, '연결'))));
  };
  q.addEventListener('input', draw); draw();
}

async function viewTranscript(sid, since) {
  const body = h('div', h('span.tk-spin'));
  const m = modal({ title: '대화 기록', body, cls: 'lg' });
  try {
    const t = await api(`/api/tasks/transcript?id=${sid}&chars=80000&since=${since || 0}`);
    m.box.querySelector('h3').textContent = '💬 ' + t.info.title;
    body.replaceChildren(h('div.tk-note', `${short(t.info.cwd)} · ${sid}${t.truncated ? ' · 앞부분 생략(최근 내용만)' : ''}`),
      t.messages.map((x) => h('div.tk-msg.' + x.role + (x.new ? '.new' : ''), h('div.who', (x.role === 'user' ? '사용자' : 'Claude') + ' · ' + ago(x.t)), x.text)));
  } catch (e) { body.textContent = e.message; }
}

let REFS = {};
function opNode(op) {
  const t = (id) => N(id)?.title ? `「${N(id).title}」` : REFS[id] ? `「${REFS[id]}」(새)` : `「${id}」`;
  switch (op.op) {
    case 'status': return [h('b', '상태 '), `${t(op.id)} ${STK[N(op.id)?.status] || ''} → `, h('b', STK[op.status] || op.status), op.note ? ' — ' + op.note : ''];
    case 'log': return [h('b', '기록 '), `${t(op.id)}: ${op.text}`];
    case 'add': return [h('b', '추가 '), h('b', op.title), ` (${STK[op.status] || '대기'}) · 아래: ${t(op.parent)}`, (op.after || []).length ? ' · 앞: ' + op.after.map(t).join(', ') : '', op.detail ? h('div.why', op.detail) : null];
    case 'update': return [h('b', '고침 '), t(op.id), op.title ? ' 제목 → ' + op.title : '', op.detail ? h('div.why', '설명 → ' + op.detail) : null];
    case 'edge': return [h('b', '연결 '), `${t(op.from)} → ${t(op.to)}`];
    case 'unedge': return [h('b', '끊기 '), `${t(op.from)} ↛ ${t(op.to)}`];
    default: return JSON.stringify(op);
  }
}

export async function openJob(jid) {
  let j;
  try { j = await api('/api/tasks/job?id=' + jid); } catch (e) { return toastErr(e); }
  const ready = j.state === 'ready';
  REFS = {}; (j.ops || []).forEach((o) => { if (o.op.op === 'add' && o.op.ref) REFS[o.op.ref] = o.op.title; });
  const boxes = (j.ops || []).map((o, i) => {
    const cb = h('input', { type: 'checkbox', disabled: !ready || !!o.error, checked: ready ? !o.error : (j.applied || []).includes(i) });
    cb.dataset.i = i;
    return h('label.tk-op' + (o.error ? '.bad' : ''), cb, h('div', opNode(o.op), o.why ? h('div.why', '근거: ' + o.why) : null,
      o.error ? h('div.err', o.error) : null, o.fixed ? h('div.why', '🔧 ' + o.fixed) : null));
  });
  const meta = `${KIND_KO[j.kind]} · ${j.title ? '「' + j.title + '」 · ' : ''}${j.model || ''} · ${j.elapsed ?? '…'}초 · ${j.kind === 'prompt' ? '' : `읽은 대화 ${(j.sessions || []).length}개`}${j.prompt_chars ? ' · 입력 ' + Math.round(j.prompt_chars / 1000) + '천 자' : ''}${j.trigger === 'turn' ? ' · 턴 끝 자동' : j.trigger === 'first' ? ' · 새 대화 자동' : ''}`;
  const dec = j.decision ? h('div.tk-note', `판단: ${({ link: '기존 업무에 연결', new: '새 업무 등록', ignore: '관리하지 않음' })[j.decision.action] || j.decision.action} — ${j.decision.why || ''}`) : null;
  const foot = [];
  if (ready) {
    foot.push(h('span.tk-note', { style: { marginRight: 'auto' } }, '고를 것만 체크 — 적용 뒤에도 되돌리기 가능'),
      h('button.btn', { onclick: async () => { await api('/api/tasks/job/dismiss', { id: jid }); m.close(); loadBoard(true); } }, '덮기'),
      h('button.btn.primary', { onclick: async () => {
        const idx = [...m.box.querySelectorAll('input[data-i]:checked')].map((c) => +c.dataset.i);
        try { const r = await api('/api/tasks/job/apply', { id: jid, indexes: idx }); m.close(); await loadBoard(true); toast(`적용 ${idx.length}건${r.skipped?.length ? ` · 건너뜀 ${r.skipped.length}` : ''}`); }
        catch (e) { toastErr(e); }
      } }, '선택 적용'));
  } else if (j.state === 'applied' && j.applied_rev) {
    foot.push(h('span.tk-note', { style: { marginRight: 'auto' } }, `${(j.created || '').replace('T', ' ')} 자동 적용`),
      h('button.btn.danger', { onclick: async () => { try { await api('/api/tasks/job/revert', { id: jid }); m.close(); await loadBoard(true); toast('되돌렸습니다'); } catch (e) { toastErr(e); } } }, '이 작업 되돌리기'));
  }
  if (j.kind === 'place' && j.sid) foot.push(h('button.btn', { onclick: async () => { await api('/api/tasks/place', { sid: j.sid }); m.close(); toast('Qwen이 다시 판단합니다'); } }, '다시 판단'));
  const m = modal({ title: `Qwen ${KIND_KO[j.kind] || ''} — ${JOB_KO[j.state] || j.state}`, cls: 'lg',
    body: h('div', h('div.tk-note', meta), j.text ? h('div.tk-pq', h('b', '지시'), j.text) : null, dec, j.error ? h('div.err', j.error) : null, j.summary ? h('p', { style: { lineHeight: 1.6 } }, j.summary) : null,
      boxes.length ? boxes : (j.kind !== 'place' && !j.error ? h('div.tk-note', '바꿀 것이 없다고 판단했습니다.') : null),
      j.skipped && j.skipped.length ? h('div.tk-note', '적용하지 못한 것: ' + j.skipped.join(' / ')) : null),
    foot: foot.length ? foot : null });
}

async function historyDlg() {
  const list = await api('/api/tasks/history?n=80');
  modal({ title: '업무 지도 변경 기록', cls: 'lg',
    body: h('div', list.map((x) => h('div.tk-log', h('div', x.note || (x.ops || []).map((o) => `${o.op} ${o.title || (T.board.nodes[o.id] || {}).title || o.id || ''}`).join(', ')),
      h('div.lt', `판 ${x.rev} · ${(x.t || '').replace('T', ' ')} · ${srcLabel(x.src)}`)))),
    foot: [h('button.btn', { onclick: undo }, '마지막 변경 되돌리기')] });
}

function settingsDlg() {
  const st = { ...(T.board.settings || {}) };
  const row = (k, t, s) => h('label.tk-setting', h('input', { type: 'checkbox', checked: st[k] ? true : null, onchange: (e) => { st[k] = e.target.checked; } }), h('div', h('b', t), h('div.tk-note', s)));
  const iv = h('select.input', [1, 3, 5, 10, 30].map((m) => h('option', { value: m * 60, selected: (st.min_interval || 180) === m * 60 ? true : null }, m + '분')));
  const m = modal({ title: 'Qwen 자동화', body: h('div.tk-form',
    h('div.tk-note', `${S.where} Qwen4가 대화를 읽고 업무 지도를 맞춥니다. 작업은 한 번에 하나씩 차례로 돕니다.`),
    row('auto_place', '새 대화 자리 정하기', 'Bridge 새 세션의 첫 턴이 끝나면 기존 업무에 연결하거나, 새 업무로 등록하고 그래프를 짜거나, 일회성 대화면 그냥 둡니다.'),
    row('auto_sync', '턴 끝 진행 동기화', '업무에 연결된 대화의 턴이 끝나면 상태·진행 기록·새로 드러난 단계를 반영합니다.'),
    row('auto_build', '새 업무 그래프 짜기', '업무를 등록할 때 「Qwen이 하위 그래프 짜기」를 기본으로 켭니다.'),
    row('auto_apply', '바로 적용', '끄면 변경안만 만들고, 알림에서 골라 적용합니다. 켜 두어도 작업마다 되돌릴 수 있습니다.'),
    h('label', '같은 업무 동기화 최소 간격'), iv),
    foot: [h('button.btn', { onclick: () => m.close() }, '취소'), h('button.btn.primary', { onclick: async () => {
      try { await api('/api/tasks/settings', { ...st, min_interval: +iv.value }); m.close(); await loadBoard(true); toast('저장했습니다'); } catch (e) { toastErr(e); }
    } }, '저장')] });
}

// ======================================================================== 오른쪽 판 「업무」 탭 — 지금 대화의 업무

export async function renderTasksTab(box) {
  const sid = S.cur;
  if (!sid) {
    box.replaceChildren(h('div.tk-pad', h('div.tk-note', '세션을 열면 그 대화가 연결된 업무를 보여 줍니다.'), h('button.btn.small', { onclick: () => A.openTasks(null) }, '업무 지도 열기')));
    return;
  }
  if (!T.board) await loadBoard(true);
  let info;
  try { info = await api('/api/tasks/for-session?sid=' + sid); } catch (e) { box.replaceChildren(h('div.tk-pad', h('div.err', e.message))); return; }
  if (S.cur !== sid) return;
  const jobs = info.jobs.length ? h('div', h('h4', '이 대화의 Qwen 작업'), h('div.tk-list', info.jobs.map(jobItem))) : null;
  if (!info.nodes.length) {
    const pl = info.placement;
    const why = !pl ? (info.settings.auto_place ? '첫 턴이 끝나면 Qwen이 이 대화의 자리를 정합니다.' : '자동 배치가 꺼져 있습니다.')
      : pl.action === 'ignore' ? 'Qwen이 일회성 대화로 보고 업무에 넣지 않았습니다. 대화가 이어지면 다시 봅니다.' : '연결이 끊겨 있습니다.';
    box.replaceChildren(h('div.tk-pad', h('h3', '이 대화의 업무'), h('div.tk-note', why),
      h('div.tk-acts', { style: { marginTop: '10px' } },
        h('button.btn.small.primary', { onclick: async () => { await api('/api/tasks/place', { sid }); toast('Qwen이 자리를 정합니다 — 10~30초'); } }, icon('sparkle'), 'Qwen에게 맡기기'),
        h('button.btn.small', { onclick: () => pickNodeFor(sid) }, '직접 고르기'),
        h('button.btn.small', { onclick: () => newTaskFromSession(sid) }, '새 업무로 등록')),
      jobs));
    return;
  }
  const parts = [];
  for (const nd of info.nodes) {
    const mini = miniMap(nd.root, nd.id);
    parts.push(h('div.tk-card-box',
      h('div.tk-path', nd.path.slice(0, -1).join(' › ') || '맨 위 업무'),
      h('div.tk-row', h('b.grow', nd.title), h('span.tk-pill.st-' + nd.status, STK[nd.status])),
      nd.children ? h('div.tk-prog', { style: { margin: '6px 0' } }, h('i', { style: { width: nd.pct + '%' } })) : null,
      mini,
      h('div.tk-acts', { style: { marginTop: '8px' } },
        h('button.btn.small.primary', { onclick: () => runJob(nd.id, 'sync') }, icon('refresh'), '지금 동기화'),
        h('button.btn.small', { onclick: () => A.openTasks(T.board.nodes[nd.id].parent ?? null, false, nd.id) }, '업무 지도에서 보기'),
        h('button.btn.small', { onclick: () => ops([{ op: 'unlink', id: nd.id, session: sid }]).then(() => renderTasksTab(box)) }, '연결 끊기'))));
  }
  box.replaceChildren(h('div.tk-pad', h('h3', '이 대화의 업무'), parts, jobs,
    h('details.tk-more', h('summary', '노드 자세히 보기·고치기'), T.board.nodes[info.nodes[0].id] ? nodeDetail(info.nodes[0].id) : null)));
}

// 업무 하나(root)의 작은 지도 — 이 대화의 노드(hl)를 강조, 누르면 업무 지도로
function miniMap(root, hl) {
  if (!T.board || !T.board.nodes[root]) return null;
  const L = layoutLevel(root, 1, 0);
  if (!L.items.length) return null;
  const { svg, world, g } = newSvg('tk-mini');
  const rects = {};
  drawLevel(L, 0, 0, g, rects, { type: 'node', id: hl });
  const W = 400, k = Math.min(1, W / Math.max(1, L.w)), H = Math.min(260, L.h * k + 8);
  svg.setAttribute('viewBox', `0 0 ${L.w + 8} ${L.h + 8}`);
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  svg.style.height = H + 'px';
  world.setAttribute('transform', 'translate(4,4)');
  svg.addEventListener('click', (e) => { const n = e.target.closest('.tk-n, .tk-grp'); A.openTasks(root, false, n ? n.dataset.id : hl); });
  return h('div.tk-mini-wrap', { title: '눌러서 업무 지도에서 보기' }, svg);
}

function pickNodeFor(sid) {
  const opts = Object.values(T.board.nodes).map((n) => ({ id: n.id, label: pathOf(n.id) })).sort((a, b) => a.label.localeCompare(b.label));
  const q = h('input.input', { placeholder: '걸러 보기', autofocus: true });
  const list = h('div.tk-list', { style: { marginTop: '8px', maxHeight: '50vh', overflow: 'auto' } });
  const draw = () => {
    const f = q.value.trim().toLowerCase();
    list.replaceChildren(opts.filter((o) => !f || o.label.toLowerCase().includes(f)).slice(0, 80).map((o) => h('div.tk-item.click', { onclick: async () => {
      await ops([{ op: 'link', id: o.id, session: sid }]); m.close(); emit('tasksTab');
    } }, h('div.grow', h('div.t', o.label)), h('span.tk-pill.st-' + AG(o.id).status, STK[AG(o.id).status]))));
  };
  q.addEventListener('input', draw);
  const m = modal({ title: '이 대화를 연결할 업무', body: h('div', q, list), cls: 'lg' });
  draw();
}

async function newTaskFromSession(sid) {
  const s = S.sessions.get(sid) || {};
  const r = await ops([{ op: 'add', ref: 'new', parent: null, title: (s.title || '새 업무').slice(0, 80), status: 'doing', sessions: [sid], projects: s.cwd ? [s.cwd] : [] }]);
  if (r.refs.new) runJob(r.refs.new, 'build');
  emit('tasksTab');
}

// ======================================================================== 사이드바 한 줄 · 세션 머리줄

export function tasksPill() {
  const el = h('button.tk-side-pill', { onclick: () => A.openTasks(null), title: '업무 지도' });
  const draw = () => {
    if (!T.board) { el.replaceChildren(icon('map'), h('span.lbl', '업무 지도')); return; }
    const ids = Object.keys(T.board.nodes);
    const doing = ids.filter((id) => !T.board.agg[id].children && T.board.nodes[id].status === 'doing').length;
    const blocked = ids.filter((id) => T.board.nodes[id].status === 'blocked').length;
    const fresh = Object.keys(T.board.fresh).length;
    const busy = (T.board.busy || []).length;
    el.replaceChildren(icon('map'), h('span.lbl', '업무 지도'),
      h('span.txt', `진행 ${doing}`, blocked ? h('span.bad', ` · 막힘 ${blocked}`) : null, fresh ? h('span.fresh', ` · 새 대화 ${fresh}`) : null),
      busy ? h('span.tk-spin') : null);
  };
  on('tasksBoard', draw);
  draw();
  return el;
}

export function sessionChip(sid) {
  if (!T.board || !T.board.sidx) return null;
  const ids = T.board.sidx[sid];
  if (!ids || !ids.length) return null;
  const id = ids[0], a = T.board.agg[id];
  if (!a) return null;
  return h('span.chip.tk-sess-chip.st-' + a.status, { title: '업무: ' + pathOf(id) + '\n누르면 「업무」 탭', onclick: (e) => { e.stopPropagation(); A.openPanel('tasks'); } },
    icon('map'), N(id).title.slice(0, 24), a.children ? ` ${a.pct}%` : '');
}

export function tasksPageNode(id) { T.sel = id ? { type: 'node', id } : T.sel; }
