// 업무 지도 ↔ 텍스트(Markdown · JSON). 화면 「텍스트」 칸이 쓰고, 고친 텍스트를 ops로 바꿔 /api/tasks/ops로 보낸다.
// DOM을 쓰지 않는 순수 함수만 — node로 바로 시험할 수 있다(tests/tasktext_test.mjs).
//
// Markdown 형식(한 줄 = 노드 하나, 들여쓰기 2칸 = 하위):
//   # 업무 제목 [진행] {#id}
//   > 설명(여러 줄이면 > 를 여러 줄)
//   - [완료] 기획 정리 {#a1}
//   - [진행] 빌드 준비 {#a2} ← 기획 정리
//     - [대기] 하위 단계 {#b1}
//   - [대기] 새로 적은 줄은 새 노드 ← 빌드 준비, 기획 정리
// {#id}를 지우면 새 노드가 되고, 줄을 지우면 그 노드(와 하위)가 지워진다. 「← 앞 단계」는 같은 단계의 제목이나 #id.
//
// 화면 언어: 브라우저에서만 i18n.js를 부른다(node 시험에는 document가 없어 한국어 그대로).
// Markdown의 상태 칸은 되읽는 형식이라 영어 화면에서는 상태 코드(todo·doing·blocked·done·drop)를 그대로 적는다 —
// ALIAS가 한국어·영어 표기를 모두 받으므로 어느 언어로 쓴 텍스트든 되읽힌다.
const I18N = typeof document !== 'undefined' ? await import('./i18n.js') : null;
const t = I18N ? I18N.t : (s, ...a) => (a.length ? s.replace(/\{(\d+)\}/g, (m, i) => (a[i] !== undefined ? String(a[i]) : m)) : s);
const EN_FMT = !!(I18N && I18N.EN_UI);

export const STK = { todo: '대기', doing: '진행', blocked: '막힘', done: '완료', drop: '보류' };   // i18n-ok — 텍스트 형식의 상태 표기(되읽음)
const stWord = (s) => { const k = STK[s] ? s : 'todo'; return EN_FMT ? k : STK[k]; };
const ALIAS = { 대기: 'todo', 진행: 'doing', 막힘: 'blocked', 완료: 'done', 보류: 'drop', 취소: 'drop', 중단: 'drop',   // i18n-ok — 읽는 쪽 표기
  대기중: 'todo', 진행중: 'doing', 끝: 'done', ' ': 'todo', '': 'todo', x: 'done', X: 'done',   // i18n-ok
  todo: 'todo', doing: 'doing', blocked: 'blocked', done: 'done', drop: 'drop' };
export const normStatus = (s) => (s == null ? null : ALIAS[String(s).trim()] ?? ALIAS[String(s).trim().toLowerCase()] ?? undefined);

// ---------------------------------------------------------------- 보드 → 텍스트

export function kidsOf(board, pid) {
  return Object.values(board.nodes).filter((n) => (n.parent ?? null) === (pid ?? null))
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || String(a.created).localeCompare(String(b.created)));
}
const predsOf = (board, id) => board.edges.filter((e) => e.to === id).map((e) => e.from);
// 화면에 보이는 상태 = 집계(하위가 있으면 하위로 정해짐). 텍스트도 이 값을 쓰고 비교한다.
const shown = (board, id) => board.agg?.[id]?.status || board.nodes[id].status || 'todo';

function predLabel(board, id) {
  const n = board.nodes[id];
  const same = kidsOf(board, n.parent ?? null).filter((k) => k.title === n.title).length;
  return same > 1 || /[,←#{}]/.test(n.title) ? '#' + id : n.title;
}

export function toMarkdown(board, rootId) {
  const r = board.nodes[rootId];
  const out = [`# ${r.title} [${stWord(shown(board, rootId))}] {#${r.id}}`];
  for (const l of (r.detail || '').split('\n').filter((x) => x.trim())) out.push('> ' + l);
  out.push('');
  const walk = (pid, depth) => {
    for (const n of kidsOf(board, pid)) {
      const pre = '  '.repeat(depth);
      const ps = predsOf(board, n.id).map((p) => predLabel(board, p));
      out.push(`${pre}- [${stWord(shown(board, n.id))}] ${n.title} {#${n.id}}${ps.length ? ' ← ' + ps.join(', ') : ''}`);
      for (const l of (n.detail || '').split('\n').filter((x) => x.trim())) out.push(`${pre}  > ${l}`);
      walk(n.id, depth + 1);
    }
  };
  walk(rootId, 0);
  return out.join('\n') + '\n';
}

export function toJSON(board, rootId) {
  const one = (n, top) => {
    const o = { id: n.id, title: n.title, status: shown(board, n.id) };
    if (n.detail) o.detail = n.detail;
    if (!top) { const p = predsOf(board, n.id); if (p.length) o.after = p; }
    const ks = kidsOf(board, n.id);
    if (ks.length) o.children = ks.map((k) => one(k, false));
    return o;
  };
  return JSON.stringify(one(board.nodes[rootId], true), null, 2) + '\n';
}

// ---------------------------------------------------------------- 텍스트 → 나무

class TextError extends Error {}
const fail = (line, msg) => { throw new TextError(line ? t('{0}번째 줄: {1}', line, msg) : msg); };

function parseHead(s, line) {
  // 「[상태] 제목 {#id} ← 앞, 앞」 — 상태·id는 앞뒤 어디에 있어도 받는다
  let body = s, after = [];
  const arrow = body.search(/\s*(←|<-)\s*/);
  if (arrow >= 0) {
    const rest = body.slice(arrow).replace(/^\s*(←|<-)\s*/, '');
    body = body.slice(0, arrow);
    after = rest.split(',').map((x) => x.trim()).filter(Boolean);
  }
  let id = null, status = null;
  body = body.replace(/\{#([\w-]+)\}/, (_, x) => { id = x; return ''; });
  body = body.replace(/\[([^\]]{0,7})\]/, (m, x) => {   // 7자 = 영어 상태 코드 「blocked」까지
    const st = normStatus(x);
    if (st === undefined) return m;   // 제목 안의 대괄호
    status = st; return '';
  });
  const title = body.replace(/\s+/g, ' ').trim();
  if (!title) fail(line, t('제목이 비었습니다'));
  return { id, status, title, after };
}

/** Markdown → {root:{id,title,status,detail}, items:[{key?,id,parent(item|null),title,status,detail,after,line}]} */
export function parseMarkdown(text) {
  const lines = text.replace(/\r/g, '').split('\n');
  let root = null;
  const items = [];
  const stack = [];   // {indent, item}
  let last = null;    // 설명(>)이 붙을 대상
  lines.forEach((raw, i) => {
    const ln = i + 1;
    if (!raw.trim() || /^\s*<!--.*-->\s*$/.test(raw)) return;
    let m;
    if ((m = raw.match(/^#\s+(.*)$/))) {
      if (root || items.length) fail(ln, t('# 줄(업무 제목)은 맨 처음에 한 번만'));
      root = { ...parseHead(m[1], ln), detail: [], line: ln };
      last = root;
      return;
    }
    if ((m = raw.match(/^(\s*)>\s?(.*)$/))) {
      if (!last) fail(ln, t('> 설명 앞에 노드 줄이 없습니다'));
      last.detail.push(m[2]);
      return;
    }
    if ((m = raw.match(/^(\s*)[-*+]\s+(.*)$/))) {
      const indent = m[1].replace(/\t/g, '  ').length;
      while (stack.length && stack[stack.length - 1].indent >= indent) stack.pop();
      const it = { ...parseHead(m[2], ln), parent: stack.length ? stack[stack.length - 1].item : null, detail: [], line: ln };
      items.push(it);
      stack.push({ indent, item: it });
      last = it;
      return;
    }
    fail(ln, t('알 수 없는 줄입니다(「- 」로 시작하는 노드, 「> 」 설명, 맨 위 「# 」 제목만)'));
  });
  for (const x of [root, ...items]) if (x) x.detail = x.detail.join('\n').trim();
  return { root, items };
}

/** JSON → parseMarkdown과 같은 모양 */
export function parseJSON(text) {
  let d;
  try { d = JSON.parse(text); } catch (e) { fail(0, t('JSON 문법 오류 — {0}', e.message)); }
  if (!d || typeof d !== 'object' || Array.isArray(d)) fail(0, t('맨 위는 업무 하나의 객체여야 합니다'));
  const items = [];
  const st = (v, where) => {
    if (v == null) return null;
    const s = normStatus(v);
    if (s === undefined) fail(0, t('{0}: 모르는 상태 「{1}」 (todo·doing·blocked·done·drop)', where, v));
    return s;
  };
  const walk = (arr, parent) => {
    if (arr == null) return;
    if (!Array.isArray(arr)) fail(0, t('children은 배열이어야 합니다'));
    for (const c of arr) {
      if (!c || typeof c !== 'object') fail(0, t('children 항목은 객체여야 합니다'));
      const title = String(c.title ?? '').trim();
      if (!title) fail(0, t('제목 없는 항목이 있습니다') + (c.id ? ' (' + c.id + ')' : ''));
      const it = { id: c.id ? String(c.id) : null, title, status: st(c.status, title), detail: String(c.detail ?? '').trim(),
        after: (Array.isArray(c.after) ? c.after : c.after ? [c.after] : []).map((x) => String(x).replace(/^#/, '')), parent, line: 0 };
      items.push(it);
      walk(c.children, it);
    }
  };
  const title = String(d.title ?? '').trim();
  const root = { id: d.id ? String(d.id) : null, title, status: st(d.status, I18N && I18N.EN_UI ? 'Task' : '업무'), detail: String(d.detail ?? '').trim(), line: 0 };   // i18n-ok
  if (!title) fail(0, t('업무 제목(title)이 비었습니다'));
  walk(d.children, null);
  return { root, items };
}

// ---------------------------------------------------------------- 나무 → ops

/**
 * 지금 보드의 rootId 아래와 텍스트를 비교해 ops를 만든다.
 * 돌려주는 값: {ops, counts:{add,update,status,move,remove,edge,unedge,reorder}, removed:[{id,title,under}]}
 */
export function diff(board, rootId, parsed) {
  const { root, items } = parsed;
  const old = new Set();
  (function walk(pid) { for (const k of kidsOf(board, pid)) { old.add(k.id); walk(k.id); } })(rootId);
  const ops = [];
  const counts = { add: 0, update: 0, status: 0, move: 0, flow: 0, remove: 0, edge: 0, unedge: 0, reorder: 0 };

  // 맨 위 업무
  if (root) {
    if (root.id && root.id !== rootId) fail(root.line, t('맨 위 업무 id가 다릅니다({0} — 이 화면은 {1})', root.id, rootId));
    const r = board.nodes[rootId];
    const up = {};
    if (root.title !== r.title) up.title = root.title;
    if ((root.detail || '') !== (r.detail || '').trim()) up.detail = root.detail;
    if (Object.keys(up).length) { ops.push({ op: 'update', id: rootId, ...up }); counts.update++; }
    if (root.status && root.status !== shown(board, rootId)) { ops.push({ op: 'status', id: rootId, status: root.status }); counts.status++; }
  }

  // 열쇠 정하기: 기존 id 또는 새 ref
  const seen = new Set();
  let nNew = 0;
  for (const it of items) {
    if (it.id) {
      if (it.id === rootId) fail(it.line, t('맨 위 업무 자신을 하위에 둘 수 없습니다'));
      if (!old.has(it.id)) fail(it.line, t('이 업무 아래에 없는 id: #{0} (새 노드면 {#…}를 지우세요)', it.id));
      if (seen.has(it.id)) fail(it.line, t('같은 id가 두 번 나옵니다: #{0}', it.id));
      seen.add(it.id);
      it.key = it.id;
      it.isNew = false;
    } else {
      it.key = 'new' + (++nNew);
      it.isNew = true;
    }
  }
  const parentKey = (it) => (it.parent ? it.parent.key : rootId);

  // 앞 단계 풀기(같은 단계의 제목 또는 id)
  const sibs = new Map();
  for (const it of items) { const p = parentKey(it); if (!sibs.has(p)) sibs.set(p, []); sibs.get(p).push(it); }
  const newEdges = new Set();
  for (const it of items) {
    for (const a of it.after) {
      const ref = a.replace(/^#/, '');
      const group = sibs.get(parentKey(it)) || [];
      let hit = group.filter((s) => s.id === ref);
      if (!hit.length) hit = group.filter((s) => s.title === a);
      if (!hit.length) fail(it.line, t('앞 단계 「{0}」를 같은 단계에서 찾지 못했습니다', a));
      if (hit.length > 1) fail(it.line, t('앞 단계 「{0}」가 여럿입니다 — #id로 적어 주세요', a));
      if (hit[0] === it) fail(it.line, t('자기 자신을 앞 단계로 둘 수 없습니다'));
      newEdges.add(hit[0].key + '\u0000' + it.key);
    }
  }

  // 0) 줄만 옮긴 노드 = 흐름에서 빼서 새 자리에 끼운다(12-09 사용자 「텍스트에서 앱 등록 위치를 바꿨는데 그래프가 그대로」).
  //    자기 줄의 「← 앞 단계」를 직접 고쳤으면 화살표를 그대로 따른다.
  const spliced = [];
  const E = newEdges;
  const key2 = (a, b) => a + '\u0000' + b;
  for (const [pk, group] of sibs) {
    const exist = group.filter((g) => !g.isNew && (board.nodes[g.id].parent ?? null) === pk);
    const oldOrder = kidsOf(board, pk).map((k) => k.id).filter((id) => exist.some((g) => g.id === id));
    const keep = lcs(oldOrder, exist.map((g) => g.id));
    const movedLines = exist.filter((g) => !keep.has(g.id));
    if (!movedLines.length || movedLines.length * 2 > exist.length) continue;   // 거의 다 바뀌면 순서 바꿈으로만 본다
    // 같은 단계에서 화살표를 하나라도 손으로 고쳤거나 새 줄이 있으면 화살표만 따른다(어느 줄을 옮겼는지 모호해짐)
    const txtPreds = (k) => [...E].filter((e) => e.endsWith('\u0000' + k)).map((e) => e.split('\u0000')[0]).sort().join();
    if (group.some((g) => g.isNew) || exist.some((g) => txtPreds(g.key) !== predsOf(board, g.id).filter((p) => old.has(p)).sort().join())) continue;
    for (const x of movedLines) {
      const P = [...E].filter((k) => k.endsWith('\u0000' + x.key)).map((k) => k.split('\u0000')[0]);
      const S = [...E].filter((k) => k.startsWith(x.key + '\u0000')).map((k) => k.split('\u0000')[1]);
      for (const p of P) E.delete(key2(p, x.key));
      for (const q of S) E.delete(key2(x.key, q));
      for (const p of P) for (const q of S) E.add(key2(p, q));      // 빠진 자리는 앞뒤를 바로 잇는다
      const i = group.indexOf(x);
      const A = group[i - 1]?.key, B = group[i + 1]?.key;
      if (A && B && E.has(key2(A, B))) { E.delete(key2(A, B)); E.add(key2(A, x.key)); E.add(key2(x.key, B)); }
      else if (A) E.add(key2(A, x.key));
      else if (B) E.add(key2(x.key, B));
      spliced.push(x.key);
    }
  }
  counts.flow = spliced.length;

  // 1) 추가(문서 순서 = 부모가 먼저)
  for (const it of items.filter((x) => x.isNew)) {
    const op = { op: 'add', ref: it.key, parent: parentKey(it), title: it.title, status: it.status || 'todo' };
    if (it.detail) op.detail = it.detail;
    ops.push(op); counts.add++;
  }
  // 2) 옮기기
  const moved = new Set();
  for (const it of items.filter((x) => !x.isNew)) {
    if ((board.nodes[it.id].parent ?? null) !== parentKey(it)) {
      ops.push({ op: 'move', id: it.id, parent: parentKey(it) }); counts.move++; moved.add(it.id);
    }
  }
  // 3) 고치기·상태 — 하위가 있는 노드를 완료로 바꾸면, 손대지 않은 하위(완료·보류 아님)도 완료로(집계가 완료로 보이게)
  const changedSt = (it) => !it.isNew && it.status && it.status !== shown(board, it.id);
  const cascade = new Set();
  const mark = (it) => { for (const c of items.filter((x) => x.parent === it)) { if (!changedSt(c)) cascade.add(c); mark(c); } };
  for (const it of items) if (changedSt(it) && it.status === 'done') mark(it);
  if (root && root.status === 'done' && root.status !== shown(board, rootId)) for (const it of items.filter((x) => !x.parent)) { if (!changedSt(it)) cascade.add(it); mark(it); }
  for (const it of items) {
    if (it.isNew) { if (cascade.has(it) && it.status !== 'drop') ops.find((o) => o.ref === it.key).status = 'done'; continue; }
    const n = board.nodes[it.id];
    const up = {};
    if (it.title !== n.title) up.title = it.title;
    if ((it.detail || '') !== (n.detail || '').trim()) up.detail = it.detail;
    if (Object.keys(up).length) { ops.push({ op: 'update', id: it.id, ...up }); counts.update++; }
    const cur = shown(board, it.id);
    let want = changedSt(it) ? it.status : null;
    if (!want && cascade.has(it) && !['done', 'drop'].includes(n.status || 'todo') && !kidsOf(board, it.id).length) want = 'done';
    if (want && want !== (kidsOf(board, it.id).length ? cur : (n.status || 'todo'))) { ops.push({ op: 'status', id: it.id, status: want }); counts.status++; }
  }
  // 4) 지우기(텍스트에서 빠진 줄 — 부모도 빠졌으면 부모만)
  const gone = [...old].filter((id) => !seen.has(id));
  const goneSet = new Set(gone);
  const removed = [];
  for (const id of gone) {
    if (goneSet.has(board.nodes[id].parent)) continue;
    ops.push({ op: 'remove', id }); counts.remove++;
    const under = (function cnt(p) { return kidsOf(board, p).filter((k) => goneSet.has(k.id)).reduce((s, k) => s + 1 + cnt(k.id), 0); })(id);
    removed.push({ id, title: board.nodes[id].title, under });
  }
  // 5) 순서(같은 단계 안 위아래)
  for (const [pk, group] of sibs) {
    const want = group.map((g) => g.key);
    const cur = (board.nodes[pk] ? kidsOf(board, pk).map((k) => k.id) : []).filter((id) => want.includes(id) && !moved.has(id));
    const expect = [...cur, ...want.filter((k) => !cur.includes(k))];
    if (want.join(',') !== expect.join(',')) {
      want.forEach((k, i) => ops.push({ op: 'reorder', id: k, order: i }));
      counts.reorder++;
    }
  }
  // 6) 연결
  const oldEdges = new Set(board.edges.filter((e) => old.has(e.from) && old.has(e.to)).map((e) => e.from + '\u0000' + e.to));
  for (const k of oldEdges) {
    const [a, b] = k.split('\u0000');
    if (newEdges.has(k) || goneSet.has(a) || goneSet.has(b) || moved.has(a) || moved.has(b)) continue;
    ops.push({ op: 'unedge', from: a, to: b }); counts.unedge++;
  }
  for (const k of newEdges) {
    const [a, b] = k.split('\u0000');
    if (oldEdges.has(k) && !moved.has(a) && !moved.has(b)) continue;
    ops.push({ op: 'edge', from: a, to: b });
    if (!oldEdges.has(k)) counts.edge++;
  }
  return { ops, counts, removed, spliced };
}

function lcs(a, b) {
  const m = a.length, n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0));
  for (let i = m - 1; i >= 0; i--) for (let j = n - 1; j >= 0; j--) dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const out = new Set();
  let i = 0, j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) { out.add(a[i]); i++; j++; } else if (dp[i + 1][j] >= dp[i][j + 1]) i++; else j++;
  }
  return out;
}

// ---------------------------------------------------------------- 미리보기: ops를 보드 사본에 적용(서버 tasks._apply_one과 같은 규칙)

export function applyOps(board, ops) {
  const nodes = JSON.parse(JSON.stringify(board.nodes));
  let edges = board.edges.map((e) => ({ ...e }));
  const refs = {};
  const rid = (x) => (x == null ? null : refs[x] ?? x);
  const kidsIn = (pid) => Object.values(nodes).filter((n) => (n.parent ?? null) === (pid ?? null));
  const nextOrder = (pid, skip) => Math.max(-1, ...kidsIn(pid).filter((k) => k.id !== skip).map((k) => k.order ?? 0)) + 1;
  const reach = (a, b) => {   // a에서 b로 갈 수 있나(순환 검사)
    const st = [a], seen = new Set();
    while (st.length) { const c = st.pop(); if (c === b) return true; if (seen.has(c)) continue; seen.add(c); for (const e of edges) if (e.from === c) st.push(e.to); }
    return false;
  };
  const addEdge = (a, b) => {
    if (!nodes[a] || !nodes[b]) throw new TextError(t('없는 노드 연결: {0} → {1}', a, b));
    if ((nodes[a].parent ?? null) !== (nodes[b].parent ?? null)) throw new TextError(t('연결선은 같은 단계끼리만: {0} → {1}', nodes[a].title, nodes[b].title));
    if (edges.some((e) => e.from === a && e.to === b)) return;
    if (reach(b, a)) throw new TextError(t('순환이 생깁니다: {0} → {1}', nodes[a].title, nodes[b].title));
    edges.push({ from: a, to: b });
  };
  const changed = new Set();
  for (const op of ops) {
    if (op.op === 'add') {
      const id = op.ref || op.id;
      const parent = rid(op.parent);
      nodes[id] = { id, parent, title: op.title, detail: op.detail || '', status: op.status || 'todo', order: nextOrder(parent), log: [], sessions: [], projects: [] };
      refs[op.ref] = id;
      for (const a of op.after || []) addEdge(rid(a), id);
      changed.add(id);
      continue;
    }
    const id = rid(op.id);
    const n = nodes[id];
    if (op.op === 'edge') { addEdge(rid(op.from), rid(op.to)); changed.add(rid(op.to)); }
    else if (op.op === 'unedge') { edges = edges.filter((e) => !(e.from === rid(op.from) && e.to === rid(op.to))); changed.add(rid(op.to)); }
    else if (!n) throw new TextError(t('없는 노드: {0}', op.id));
    else if (op.op === 'update' || op.op === 'status') {
      for (const f of ['title', 'detail', 'status']) if (op[f] != null) n[f] = op[f];
      changed.add(id);
    } else if (op.op === 'move') {
      n.parent = rid(op.parent);
      edges = edges.filter((e) => e.from !== id && e.to !== id);
      n.order = nextOrder(n.parent, id);
      changed.add(id);
    } else if (op.op === 'reorder') n.order = +op.order;
    else if (op.op === 'remove') {
      const gone = new Set([id]);
      let grew = true;
      while (grew) { grew = false; for (const k of Object.values(nodes)) if (!gone.has(k.id) && gone.has(k.parent)) { gone.add(k.id); grew = true; } }
      for (const g of gone) delete nodes[g];
      edges = edges.filter((e) => !gone.has(e.from) && !gone.has(e.to));
    }
  }
  const out = { ...board, nodes, edges };
  out.agg = rollup(out);
  out.ready = readyNodes(out);
  out.changed = [...changed].filter((x) => nodes[x]);
  return out;
}

// 서버 tasks.rollup·ready_nodes와 같은 계산
export function rollup(board) {
  const nodes = board.nodes, kids = {}, memo = {};
  for (const n of Object.values(nodes)) (kids[n.parent ?? ''] ||= []).push(n.id);
  const go = (id) => {
    if (memo[id]) return memo[id];
    const n = nodes[id], ks = kids[id] || [];
    let r;
    if (!ks.length) {
      const st = n.status || 'todo';
      r = { leaves: st === 'drop' ? 0 : 1, done: st === 'done' ? 1 : 0, doing: st === 'doing' ? 1 : 0, blocked: st === 'blocked' ? 1 : 0, status: st, children: 0 };
    } else {
      r = { leaves: 0, done: 0, doing: 0, blocked: 0, children: ks.length };
      for (const k of ks) { const c = go(k); for (const f of ['leaves', 'done', 'doing', 'blocked']) r[f] += c[f]; }
      const own = n.status || 'todo';
      r.status = ['drop', 'blocked'].includes(own) ? own : r.leaves && r.done === r.leaves ? 'done' : r.blocked ? 'blocked'
        : r.doing || r.done || ['doing', 'done'].includes(own) ? 'doing' : 'todo';
    }
    r.pct = r.leaves ? Math.round(100 * r.done / r.leaves) : (r.status === 'done' ? 100 : 0);
    return (memo[id] = r);
  };
  for (const id in nodes) go(id);
  return memo;
}

export function readyNodes(board) {
  const agg = board.agg || rollup(board), prev = {};
  for (const e of board.edges) (prev[e.to] ||= []).push(e.from);
  const out = [];
  for (const [id, n] of Object.entries(board.nodes)) {
    if (agg[id].children || (n.status || 'todo') !== 'todo') continue;
    let ok = true, cur = id;
    while (cur && ok) {
      for (const p of prev[cur] || []) if (!['done', 'drop'].includes(agg[p].status)) ok = false;
      cur = board.nodes[cur]?.parent;
    }
    if (ok) out.push(id);
  }
  return out;
}

export function parseText(fmt, text) {
  return fmt === 'json' ? parseJSON(text) : parseMarkdown(text);
}

export function describe(counts) {
  // 「이름 수」 한 덩어리를 열쇠로 — 짧은 낱말(추가·연결…)은 다른 화면의 단추 이름과 겹친다
  const L = { add: (v) => t('추가 {0}', v), update: (v) => t('고침 {0}', v), status: (v) => t('상태 {0}', v), move: (v) => t('옮김 {0}', v),
    flow: (v) => t('흐름 자리 바꿈 {0}', v), remove: (v) => t('지움 {0}', v), edge: (v) => t('연결 {0}', v), unedge: (v) => t('연결 끊음 {0}', v), reorder: (v) => t('순서 {0}', v) };
  return Object.entries(counts).filter(([, v]) => v).map(([k, v]) => L[k](v)).join(' · ');
}

export { TextError };
