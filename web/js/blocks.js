// 도구 호출 카드·차이(diff) 보기·생각 블록
import { h, icon, lightbox, size } from './util.js';
import { renderMd } from './markdown.js';
import { t, L } from './i18n.js';

let CWD = '';
export function setCwd(c) { CWD = c || ''; }
export function rel(p) {
  if (!p) return '';
  if (CWD && p.startsWith(CWD + '/')) return p.slice(CWD.length + 1);
  return p.replace(/^\/Users\/[^/]+/, '~');
}
const base = (p) => (p || '').split('/').pop();
const clip = (s, n = 140) => (s && s.length > n ? s.slice(0, n) + '…' : s || '');

// ---------- 줄 단위 차이 ----------
export function lineDiff(a, b) {
  const A = (a || '').split('\n'), B = (b || '').split('\n');
  if (A.length * B.length > 250000) {
    return [...A.map((t) => ({ t, k: 'del' })), ...B.map((t) => ({ t, k: 'add' }))];
  }
  const n = A.length, m = B.length;
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { out.push({ t: A[i], k: 'eq' }); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) { out.push({ t: A[i], k: 'del' }); i++; }
    else { out.push({ t: B[j], k: 'add' }); j++; }
  }
  while (i < n) out.push({ t: A[i++], k: 'del' });
  while (j < m) out.push({ t: B[j++], k: 'add' });
  return out;
}

export function diffView(rows, ctxLines = 3) {
  const el = h('div.diff');
  const keep = rows.map((r, i) => r.k !== 'eq' || rows.slice(Math.max(0, i - ctxLines), i + ctxLines + 1).some((x) => x.k !== 'eq'));
  let gap = false;
  rows.forEach((r, i) => {
    if (!keep[i]) { if (!gap) { el.appendChild(h('div.gap', '⋯')); gap = true; } return; }
    gap = false;
    el.appendChild(h('div.dl.' + r.k, h('span.g', r.k === 'add' ? '+' : r.k === 'del' ? '−' : ' '), r.t || ' '));
  });
  return el;
}

/** 통합 diff 글(git diff) → 색칠한 보기 */
export function unifiedView(text) {
  const el = h('div.diff');
  const lines = (text || '').split('\n');
  for (const l of lines.slice(0, 20000)) {
    let k = 'eq';
    if (l.startsWith('diff --git') || l.startsWith('index ')) { k = 'file'; if (l.startsWith('index ')) continue; }
    else if (l.startsWith('+++') || l.startsWith('---')) continue;
    else if (l.startsWith('@@')) k = 'hunk';
    else if (l.startsWith('+')) k = 'add';
    else if (l.startsWith('-')) k = 'del';
    const t = k === 'file' ? l.replace(/^diff --git a\/(.*?) b\/.*$/, '$1') : (k === 'add' || k === 'del' || k === 'eq') ? l.slice(1) : l;
    el.appendChild(h('div.dl.' + k, k === 'file' || k === 'hunk' ? null : h('span.g', k === 'add' ? '+' : k === 'del' ? '−' : ' '), t || ' '));
  }
  return el;
}

function stat(rows) {
  let a = 0, d = 0;
  for (const r of rows) { if (r.k === 'add') a++; else if (r.k === 'del') d++; }
  return h('span.stat', h('span.add', '+' + a), ' ', h('span.del', '−' + d));
}

// ---------- 결과 글 ----------
function resultText(res) {
  if (!res) return '';
  return (res.content || []).filter((c) => c.type === 'text').map((c) => c.text).join('\n');
}
function resultImages(res) {
  return (res && res.content || []).filter((c) => c.type === 'image');
}
function imgEl(c) {
  if (c.src) return h('img', { src: c.src, loading: 'lazy', onclick: () => lightbox(c.src), style: { cursor: 'zoom-in' } });
  return h('div.muted', c.bytes ? t('[그림 {0} — 너무 커서 생략]', size(c.bytes)) : t('[그림 — 너무 커서 생략]'));
}
function pre(text, cls = '') {
  const lines = (text || '').split('\n');
  const out = lines.length > 400 ? lines.slice(0, 400).join('\n') + '\n' + t('…({0}줄 더)', lines.length - 400) : text;
  return h('pre' + cls, out);
}

// ---------- 도구 정의 ----------
function mcpName(n) {
  const m = n.match(/^mcp__(.+?)__(.+)$/);
  return m ? `${m[1]} · ${m[2]}` : n;
}
const T = {
  Bash: { ic: 'bash', nm: t('명령'), dt: (i) => i.description ? i.description : i.command, plain: (i) => !!i.description },
  BashOutput: { ic: 'bash', nm: t('명령 출력'), dt: (i) => i.bash_id || '' },
  KillShell: { ic: 'bash', nm: t('명령 멈춤'), dt: (i) => i.shell_id || '' },
  Read: { ic: 'read', nm: L('읽기', 'Read'), dt: (i) => rel(i.file_path) + (i.offset ? ` :${i.offset}` : '') },
  Edit: { ic: 'edit', nm: t('고치기'), dt: (i) => rel(i.file_path) },
  MultiEdit: { ic: 'edit', nm: t('고치기'), dt: (i) => rel(i.file_path) },
  Write: { ic: 'file', nm: t('쓰기'), dt: (i) => rel(i.file_path) },
  NotebookEdit: { ic: 'edit', nm: t('노트북'), dt: (i) => rel(i.notebook_path) },
  Grep: { ic: 'search', nm: t('찾기'), dt: (i) => i.pattern + (i.path ? '  ' + rel(i.path) : '') },
  Glob: { ic: 'search', nm: t('파일 찾기'), dt: (i) => i.pattern },
  LS: { ic: 'folder', nm: t('목록'), dt: (i) => rel(i.path) },
  WebSearch: { ic: 'web', nm: t('웹 검색'), dt: (i) => i.query, plain: () => true },
  WebFetch: { ic: 'web', nm: t('웹 읽기'), dt: (i) => i.url },
  Task: { ic: 'bot', nm: t('하위 에이전트'), dt: (i) => i.description || '', plain: () => true },
  Agent: { ic: 'bot', nm: t('하위 에이전트'), dt: (i) => i.description || '', plain: () => true },
  TodoWrite: { ic: 'list', nm: t('할 일'), dt: (i) => { const td = i.todos || []; return t('{0}/{1} 완료', td.filter((x) => x.status === 'completed').length, td.length); }, plain: () => true },
  AskUserQuestion: { ic: 'question', nm: t('질문'), dt: (i) => ((i.questions || [])[0] || {}).question || '', plain: () => true },
  ExitPlanMode: { ic: 'plan', nm: t('계획 제출'), dt: () => '', plain: () => true },
  EnterPlanMode: { ic: 'plan', nm: t('계획 모드'), dt: () => '', plain: () => true },
  Skill: { ic: 'sparkle', nm: t('스킬'), dt: (i) => i.skill || i.name || '' },
  ToolSearch: { ic: 'search', nm: t('도구 찾기'), dt: (i) => i.query || '' },
  Monitor: { ic: 'clock', nm: t('지켜보기'), dt: (i) => i.description || i.command || '', plain: (i) => !!i.description },
};
function def(name) {
  if (T[name]) return T[name];
  if (name && name.startsWith('mcp__')) return { ic: 'plug', nm: mcpName(name), dt: (i) => { const v = Object.values(i || {}).find((x) => typeof x === 'string'); return v || ''; } };
  return { ic: 'zap', nm: name || t('도구'), dt: (i) => { const v = Object.values(i || {}).find((x) => typeof x === 'string'); return v || ''; } };
}

export function todoList(todos) {
  return h('div.todo', (todos || []).map((td) => h('div.it.' + (td.status === 'completed' ? 'done' : td.status === 'in_progress' ? 'doing' : 'todo'),
    h('span.bx', td.status === 'completed' ? icon('check') : null), h('span', td.status === 'in_progress' && td.activeForm ? td.activeForm : td.content))));
}

/** 도구 카드. 반환: {el, setResult(res), addSub(block)} */
export function toolCard(b, ctx = {}) {
  const inp = b.input || {};
  const d = def(b.name);
  let detail = '';
  try { detail = d.dt(inp) || ''; } catch { }
  const plain = d.plain ? (() => { try { return d.plain(inp); } catch { return false; } })() : false;
  const res = h('span.res', h('span.spin'));
  let statEl = h('span');
  const head = h('div.tool-h', h('span.ic', icon(d.ic)), h('span.nm', d.nm), h('span.dt' + (plain ? '.plain' : ''), { title: typeof detail === 'string' ? detail : '' }, clip(String(detail).split('\n')[0], 200)), statEl, res, icon('chev', 'chev'));
  const body = h('div.tool-b');
  const el = h('div.tool', head, body);
  head.addEventListener('click', () => el.classList.toggle('open'));
  let subs = null, subCount = 0;

  // 입력 쪽 몸통
  const name = b.name;
  if (name === 'Bash') {
    body.appendChild(pre(inp.command || '', '.cmd'));
  } else if (name === 'Edit') {
    const rows = lineDiff(inp.old_string, inp.new_string);
    statEl.replaceWith(statEl = stat(rows));
    body.appendChild(diffView(rows));
    if (ctx.openEdits) el.classList.add('open');
  } else if (name === 'MultiEdit') {
    let all = [];
    for (const e of inp.edits || []) { const r = lineDiff(e.old_string, e.new_string); all = all.concat(r); body.appendChild(diffView(r)); }
    statEl.replaceWith(statEl = stat(all));
  } else if (name === 'Write') {
    const rows = (inp.content || '').split('\n').map((t) => ({ t, k: 'add' }));
    statEl.replaceWith(statEl = h('span.stat', h('span.add', '+' + rows.length)));
    body.appendChild(diffView(rows.slice(0, 600), 1000));
  } else if (name === 'TodoWrite') {
    body.appendChild(todoList(inp.todos));
    el.classList.add('open');
  } else if (name === 'ExitPlanMode') {
    body.appendChild(renderMd(inp.plan || '', ctx));
    el.classList.add('open');
  } else if (name === 'AskUserQuestion') {
    for (const q of inp.questions || []) body.appendChild(h('div', h('b', q.question), h('div.muted', (q.options || []).map((o) => o.label).join(' · '))));
  } else if (name === 'Task' || name === 'Agent') {
    body.appendChild(h('div.lbl', L('지시', 'Instructions')));
    body.appendChild(renderMd(inp.prompt || '', ctx));
    subs = h('div.sub-steps');
    el.insertBefore(subs, body);
    subs.hidden = true;
  } else if (name === 'WebFetch') {
    body.appendChild(h('div', h('a', { href: inp.url, target: '_blank', rel: 'noopener' }, inp.url)));
    if (inp.prompt) body.appendChild(h('div.muted', inp.prompt));
  } else if (name === 'Read' || name === 'Glob' || name === 'Grep' || name === 'WebSearch') {
    // 결과만
  } else {
    const keys = Object.keys(inp);
    if (keys.length) body.appendChild(pre(JSON.stringify(inp, null, 2)));
  }
  if (ctx.onPath && (inp.file_path || inp.notebook_path)) {
    const fp = inp.file_path || inp.notebook_path;
    head.querySelector('.dt').addEventListener('click', (e) => { e.stopPropagation(); ctx.onPath(fp); });
    head.querySelector('.dt').style.cursor = 'pointer';
  }

  function setResult(r) {
    const isErr = r && r.is_error;
    res.className = 'res ' + (isErr ? 'err' : 'ok');
    res.replaceChildren(icon(isErr ? 'x' : 'check'));
    if (isErr) el.classList.add('err', 'open');
    const txt = resultText(r);
    const imgs = resultImages(r);
    if (name === 'TodoWrite' || name === 'ExitPlanMode' && !isErr) return;
    if (name === 'Edit' || name === 'MultiEdit' || name === 'Write') { if (isErr) body.appendChild(pre(txt)); return; }
    if (name === 'Task' || name === 'Agent') {
      body.appendChild(h('div.lbl', t('결과')));
      body.appendChild(renderMd(txt, ctx));
      if (subs) subs.hidden = true;
      return;
    }
    if (name === 'AskUserQuestion') {
      body.appendChild(h('div.lbl', t('답')));
      const pairs = [...txt.matchAll(/"([^"]+)"="([^"]*)"/g)];
      body.appendChild(pairs.length ? h('div', pairs.map((m) => h('div', h('span.muted', m[1] + ' → '), h('b', m[2])))) : h('div', txt));
      if (!isErr && pairs.length) statEl.replaceWith(statEl = h('span.stat', pairs.map((m) => m[2]).join(', ')));
      return;
    }
    if (txt) {
      if (name !== 'Bash') body.appendChild(h('div.lbl', t('결과')));
      body.appendChild(pre(txt));
    }
    for (const c of imgs) body.appendChild(imgEl(c));
    if (!txt && !imgs.length && name === 'Bash') body.appendChild(h('div.muted', t('(출력 없음)')));
  }

  function addSub(sb) {
    if (!subs) return;
    subs.hidden = false;
    subCount++;
    const sd = def(sb.name);
    let dt = '';
    try { dt = sd.dt(sb.input || {}) || ''; } catch { }
    subs.appendChild(h('div.ss', h('b', sd.nm), h('span', clip(String(dt).split('\n')[0], 120))));
    if (subs.children.length > 60) subs.firstChild.remove();
    subs.scrollTop = subs.scrollHeight;
  }

  return { el, setResult, addSub, name };
}

/** 스트리밍 중 아직 입력이 다 안 온 도구 자리 */
export function partialTool(name) {
  const d = def(name);
  const n = h('span.dt.plain', t('준비 중…'));
  const el = h('div.tool.partial', h('div.tool-h', h('span.ic', icon(d.ic)), h('span.nm', d.nm), n, h('span.res', h('span.spin'))));
  return { el, setN: (k) => { n.textContent = t('입력 만드는 중… {0}', size(k)); } };
}

export function thinkingEl(text, live) {
  const tx = h('div.tx', text || '');
  const lbl = h('span', live ? t('생각 중…') : t('생각'));
  const el = h('details.thinking', h('summary', icon('brain'), lbl), tx);
  return { el, add: (s) => { tx.textContent += s; }, setLabel: (s) => { lbl.textContent = s; } };
}
