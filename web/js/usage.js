// 토큰 사용량 창: 세션(맥락 크기 + 입출력 합계) · 프로젝트(세션별 + 폴더 전체 합계).
// 숫자는 서버가 Claude Code 대화 기록(jsonl)의 응답별 usage를 더한 것(server/usage.py).
import { h, api, modal, ago, tok, toastErr, size } from './util.js';
import { S } from './state.js';

const comma = (n) => (n || 0).toLocaleString('ko-KR');
const inSum = (t) => (t.input || 0) + (t.cache_write || 0) + (t.cache_read || 0);

/** 메모 칸 — 입력을 멈추고 0.8초 뒤·칸을 벗어날 때 저장. save(text) → Promise */
export function memoBox(value, save, placeholder) {
  const st = h('span.memo-st');
  let last = value || '', timer = null;
  const ta = h('textarea.input.memo', { placeholder, rows: 3 });
  ta.value = last;
  const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(320, Math.max(64, ta.scrollHeight + 2)) + 'px'; };
  const flush = async () => {
    clearTimeout(timer);
    const v = ta.value;
    if (v === last) return;
    st.textContent = '저장 중…';
    try { await save(v); last = v; st.textContent = '저장됨'; } catch (e) { st.textContent = '저장 못 함'; toastErr(e); }
  };
  ta.addEventListener('input', () => { grow(); st.textContent = '고치는 중'; clearTimeout(timer); timer = setTimeout(flush, 800); });
  ta.addEventListener('blur', flush);
  ta.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });   // 단축키(⌘K 등)에 먹히지 않게 — Esc는 창 닫기로
  setTimeout(grow, 0);
  return h('div.memo-wrap', h('div.memo-h', h('b', '메모'), st), ta);
}

/** 세션의 맥락 한도: CLI가 알려 준 값 → 없으면 [1m] 모델은 100만 → 모름(0) */
export function ctxWindow(s, model) {
  if (!s) return 0;
  if (s.ctx_window) return s.ctx_window;
  const m = (model || '').replace(/\[1m\]$/i, '');
  if (/\[1m\]$/i.test(model || '')) return 1e6;
  if (m && S.ctxWin && S.ctxWin[m]) return S.ctxWin[m];
  if (/\[1m\]$/i.test(s.model || '')) return 1e6;
  return 0;
}

/** 머리줄의 맥락 크기 표시(막대 + 숫자). 누르면 세션 사용량 창 */
export function ctxMeter(s, model) {
  const used = s.ctx_tokens || 0;
  const win = ctxWindow(s, model);
  const r = win ? Math.min(1, used / win) : 0;
  const lv = !win ? '' : r >= 0.9 ? '.bad' : r >= 0.7 ? '.warn' : '';
  const title = `대화 맥락 크기(지난 요청에 들어간 입력) ${comma(used)} 토큰` + (win ? ` / 한도 ${comma(win)} (${Math.round(r * 100)}%)` : '') +
    '\n한도에 가까워지면 Claude Code가 앞부분을 요약(압축)합니다\n눌러서 이 세션의 입출력 토큰 합계 보기';
  return h('button.ctx-meter' + lv, { type: 'button', title, onclick: (e) => { e.stopPropagation(); sessionUsage(s.id); } },
    win ? h('span.bar', h('i', { style: { width: (r * 100).toFixed(1) + '%' } })) : null,
    h('span', '맥락 ' + tok(used) + (win ? ' / ' + tok(win) : '')));
}

function totals(t, sub, opts = {}) {
  const cells = [
    ['입력 합계', inSum(t), '새 입력 + 캐시 쓰기 + 캐시 읽기 — 모델이 실제로 읽은 양'],
    ['출력', t.output, '모델이 쓴 양(생각 포함)'],
    ['응답 수', t.calls, 'API 응답(도구를 쓸 때마다 한 번씩)'],
  ];
  return h('div.u-cards',
    cells.map(([k, v, hint]) => h('div.u-card', { title: hint + '\n' + comma(v) }, h('div.k', k), h('div.v', k === '응답 수' ? comma(v) : tok(v)))),
    h('div.u-split',
      h('span', { title: comma(t.input) }, '새 입력 ', h('b', tok(t.input))),
      h('span', { title: comma(t.cache_write) }, '캐시 쓰기 ', h('b', tok(t.cache_write))),
      h('span', { title: comma(t.cache_read) }, '캐시 읽기 ', h('b', tok(t.cache_read))),
      sub && sub.calls ? h('span', { title: '서브에이전트(Task 도구 등)가 쓴 몫 — 위 합계에 들어 있음' }, '그중 서브에이전트 ', h('b', tok(inSum(sub)) + ' / ' + tok(sub.output))) : null,
      opts.extra || null));
}

function modelTable(models) {
  const rows = Object.entries(models || {}).sort((a, b) => inSum(b[1]) + b[1].output - inSum(a[1]) - a[1].output);
  if (!rows.length) return null;
  return h('table.u-tbl',
    h('tr', h('th', '모델'), h('td', '입력 합계'), h('td', '그중 캐시 읽기'), h('td', '출력'), h('td', '응답')),
    rows.map(([m, t]) => h('tr', h('th', m), h('td', { title: comma(inSum(t)) }, tok(inSum(t))), h('td', { title: comma(t.cache_read) }, tok(t.cache_read)),
      h('td', { title: comma(t.output) }, tok(t.output)), h('td', comma(t.calls)))));
}

export async function sessionUsage(sid) {
  const s = S.sessions.get(sid);
  const body = h('div.u-dlg', h('p.faint', '대화 기록을 세는 중…'));
  const info = s ? sessInfo(s) : null;
  modal({ title: '세션 정보', body: h('div.u-dlg', info, body), cls: 'lg' });
  let u;
  try { u = await api(`/api/sessions/${sid}/usage`); } catch (e) { body.replaceChildren(h('p', '못 읽었습니다: ' + e.message)); return; }
  const win = u.ctx_window || ctxWindow(s);
  const r = win ? Math.min(1, u.ctx / win) : 0;
  body.replaceChildren(
    h('div.u-ctx',
      h('div.k', '지금 맥락 크기'),
      h('div.v', tok(u.ctx), win ? h('span.faint', ` / ${tok(win)} (${Math.round(r * 100)}%)`) : null),
      win ? h('div.u-bar' + (r >= 0.9 ? '.bad' : r >= 0.7 ? '.warn' : ''), h('i', { style: { width: (r * 100).toFixed(1) + '%' } })) : null,
      h('p.faint', '지난 요청 하나에 들어간 입력(대화 전체 + 도구 결과 + 지시문). 한도에 가까워지면 Claude Code가 앞부분을 압축합니다.' +
        (win ? '' : ' 한도는 이 세션이 Bridge에서 한 번 응답하면 알 수 있습니다.'))),
    h('h4', '이 세션의 누적 사용량'),
    totals(u.tot, u.sub),
    modelTable(u.models),
    !u.found ? h('p.faint', '대화 기록 파일을 아직 찾지 못했습니다(첫 메시지 전).') : null);
}

function sessInfo(s) {
  const p = S.projects.find((x) => x.id === s.project);
  const a = s.archive;
  const d = (t) => t ? new Date(t * 1000).toLocaleString('ko-KR', { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–';
  const rows = [
    ['프로젝트', p ? p.name : '(없음)'],
    ['엔진', s.backend === 'qwen' ? `Qwen4 (${S.where})` : 'Claude' + (s.model ? ' · ' + s.model.replace(/^claude-/, '') : '')],
    ['만든 때', d(s.created)], ['마지막 활동', d(s.updated)],
    ['작업 폴더', s.cwd || (p && p.path) || ''],
    ['세션 id', s.id],
    a ? ['보관', `${d(a.ts)} · ${size(a.bytes || 0)} · ${a.path}`] : s.archived ? ['보관', '목록에서만 숨김(대화 기록 없음)'] : null,
  ].filter(Boolean);
  return h('div.u-dlg',
    h('div.u-head', h('b', s.title || '새 세션')),
    h('table.u-info', rows.map(([k, v]) => h('tr', h('th', k), h('td', { title: v }, v)))),
    memoBox(s.note, (v) => api(`/api/sessions/${s.id}`, { note: v }).then((r) => { s.note = v; return r; }), '이 대화에 남길 메모 — 왜 시작했는지, 남은 일, 주의할 점…'));
}

export async function projectUsage(pid, open) {
  const p = S.projects.find((x) => x.id === pid) || {};
  const body = h('div.u-dlg', h('p.faint', '대화 기록을 세는 중… (처음에는 큰 기록이면 몇 초 걸립니다)'));
  const memo = memoBox(p.note, (v) => api(`/api/projects/${pid}`, { note: v }).then((r) => { p.note = v; return r; }), '이 프로젝트에 남길 메모 — 목표, 규칙, 할 일, 주소…');
  const m = modal({ title: '프로젝트', body: h('div.u-dlg', h('div.u-head', h('span.sw', { style: { background: p.color } }), h('b', p.name || ''), h('span.faint.mono', p.path || '')), memo, body), cls: 'lg' });
  let u;
  try { u = await api(`/api/projects/${pid}/usage`); } catch (e) { toastErr(e); m.close(); return; }
  const rows = u.sessions.map((r) => h('tr.click', { onclick: () => { m.close(); open && open(r.id); }, title: '이 세션 열기' },
    h('th', h('span.ell', r.title || '(제목 없음)'), h('small', [r.backend === 'qwen' ? 'Qwen4' : (r.model || '').replace(/^claude-/, ''), r.archived ? '보관함' : '', ago(r.updated)].filter(Boolean).join(' · '))),
    h('td', { title: r.ctx_window ? `${comma(r.ctx)} / ${comma(r.ctx_window)}` : comma(r.ctx) }, r.ctx ? [tok(r.ctx), r.ctx_window ? h('small', Math.round(100 * r.ctx / r.ctx_window) + '%') : null] : '–'),
    h('td', { title: comma(inSum(r.tot)) }, tok(inSum(r.tot))),
    h('td', { title: comma(r.tot.output) }, tok(r.tot.output)),
    h('td', comma(r.tot.calls))));
  const o = u.outside;
  body.replaceChildren(
    h('h4', '폴더 전체(Bridge 세션 + Bridge 밖에서 쓴 대화)'),
    totals(u.all.tot, u.all.sub),
    h('h4', `Bridge 세션 ${u.sessions.length}개`),
    h('table.u-tbl',
      h('tr', h('th', '세션'), h('td', '지금 맥락'), h('td', '입력 합계'), h('td', '출력'), h('td', '응답')),
      rows.length ? rows : h('tr', h('th.faint', '아직 세션이 없습니다'))),
    o.n ? h('p.faint', `Bridge 밖(터미널·데스크톱)에서 이 폴더로 쓴 대화 ${o.n}개: 입력 ${tok(inSum(o.tot))} · 출력 ${tok(o.tot.output)} · 응답 ${comma(o.tot.calls)} — 위 폴더 전체 합계에 들어 있습니다.`) : null,
    h('h4', '모델별(폴더 전체)'),
    modelTable(u.all.models),
    h('p.faint', '대화 기록(~/.claude/projects)의 응답별 usage를 더한 값입니다. 캐시 읽기는 요금이 새 입력의 약 1/10이라 양이 커도 비용은 작습니다. 숫자에 마우스를 올리면 정확한 값.'));
}
