// 토큰 사용량 창: 세션(맥락 크기 + 입출력 합계) · 프로젝트(세션별 + 폴더 전체 합계).
// 숫자는 서버가 Claude Code 대화 기록(jsonl)의 응답별 usage를 더한 것(server/usage.py).
import { h, icon, api, modal, ago, tok, toastErr, size } from './util.js';
import { S, engine, engineKind, engineModel, engineName } from './state.js';
import { t, tn, L, LOCALE } from './i18n.js';

const comma = (n) => (n || 0).toLocaleString(LOCALE);
const inSum = (u) => (u.input || 0) + (u.cache_write || 0) + (u.cache_read || 0);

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
    st.textContent = t('저장 중…');
    try { await save(v); last = v; st.textContent = t('저장됨'); } catch (e) { st.textContent = t('저장 못 함'); toastErr(e); }
  };
  ta.addEventListener('input', () => { grow(); st.textContent = t('고치는 중'); clearTimeout(timer); timer = setTimeout(flush, 800); });
  ta.addEventListener('blur', flush);
  ta.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });   // 단축키(⌘K 등)에 먹히지 않게 — Esc는 창 닫기로
  setTimeout(grow, 0);
  return h('div.memo-wrap', h('div.memo-h', h('b', t('메모')), st), ta);
}

/** 세션의 맥락 한도: CLI가 알려 준 값 → 정해 둔 한도(BRIDGE_QWEN_CTX 등) → 없으면 [1m] 모델만 100만 → 모름(0) */
export function ctxWindow(s, model) {
  if (!s) return 0;
  if (s.ctx_window) return s.ctx_window;
  const m = (model || '').replace(/\[1m\]$/i, '');
  if (m && S.ctxWin && S.ctxWin[m]) return S.ctxWin[m];   // 정한 한도(관문 모델 포함)는 1M 폴백보다 앞선다
  if (S.ctxWin && S.ctxWin['*']) return S.ctxWin['*'];    // *= 로 정한 「나머지 모델」 한도
  if (/\[1m\]$/i.test(model || '')) return 1e6;
  if (/\[1m\]$/i.test(s.model || '')) return 1e6;
  return 0;
}

/** 머리줄의 맥락 크기 표시(막대 + 숫자). 누르면 세션 사용량 창 */
export function ctxMeter(s, model) {
  const used = s.ctx_tokens || 0;
  const win = ctxWindow(s, model);
  const r = win ? Math.min(1, used / win) : 0;
  const lv = !win ? '' : r >= 0.9 ? '.bad' : r >= 0.7 ? '.warn' : '';
  const title = t('대화 맥락 크기(지난 요청에 들어간 입력) {0} 토큰', comma(used)) + (win ? ' / ' + t('한도 {0} ({1}%)', comma(win), Math.round(r * 100)) : '') +
    '\n' + t('한도에 가까워지면 Claude Code가 앞부분을 요약(압축)합니다') + '\n' + t('눌러서 이 세션의 입출력 토큰 합계 보기');
  return h('button.ctx-meter' + lv, { type: 'button', title, onclick: (e) => { e.stopPropagation(); sessionUsage(s.id); } },
    win ? h('span.bar', h('i', { style: { width: (r * 100).toFixed(1) + '%' } })) : null,
    h('span', t('맥락') + ' ' + tok(used) + (win ? ' / ' + tok(win) : '')));
}

function totals(tt, sub, opts = {}) {
  const cells = [
    [t('입력 합계'), inSum(tt), t('새 입력 + 캐시 쓰기 + 캐시 읽기 — 모델이 실제로 읽은 양')],
    [t('출력'), tt.output, t('모델이 쓴 양(생각 포함)')],
    [t('응답 수'), tt.calls, t('API 응답(도구를 쓸 때마다 한 번씩)'), true],
  ];
  return h('div.u-cards',
    cells.map(([k, v, hint, count]) => h('div.u-card', { title: hint + '\n' + comma(v) }, h('div.k', k), h('div.v', count ? comma(v) : tok(v)))),
    h('div.u-split',
      h('span', { title: comma(tt.input) }, t('새 입력') + ' ', h('b', tok(tt.input))),
      h('span', { title: comma(tt.cache_write) }, t('캐시 쓰기') + ' ', h('b', tok(tt.cache_write))),
      h('span', { title: comma(tt.cache_read) }, t('캐시 읽기') + ' ', h('b', tok(tt.cache_read))),
      sub && sub.calls ? h('span', { title: t('서브에이전트(Task 도구 등)가 쓴 몫 — 위 합계에 들어 있음') }, t('그중 서브에이전트') + ' ', h('b', tok(inSum(sub)) + ' / ' + tok(sub.output))) : null,
      opts.extra || null));
}

function modelTable(models) {
  const rows = Object.entries(models || {}).sort((a, b) => inSum(b[1]) + b[1].output - inSum(a[1]) - a[1].output);
  if (!rows.length) return null;
  return h('table.u-tbl',
    h('tr', h('th', t('모델')), h('td', t('입력 합계')), h('td', t('그중 캐시 읽기')), h('td', t('출력')), h('td', t('응답'))),
    rows.map(([m, x]) => h('tr', h('th', m), h('td', { title: comma(inSum(x)) }, tok(inSum(x))), h('td', { title: comma(x.cache_read) }, tok(x.cache_read)),
      h('td', { title: comma(x.output) }, tok(x.output)), h('td', comma(x.calls)))));
}

export async function sessionUsage(sid) {
  const s = S.sessions.get(sid);
  const body = h('div.u-dlg', h('p.faint', t('대화 기록을 세는 중…')));
  const info = s ? sessInfo(s) : null;
  modal({ title: t('세션 정보'), body: h('div.u-dlg', info, body), cls: 'lg' });
  let u;
  try { u = await api(`/api/sessions/${sid}/usage`); } catch (e) { body.replaceChildren(h('p', t('못 읽었습니다: ') + e.message)); return; }
  const win = u.ctx_window || ctxWindow(s);
  const r = win ? Math.min(1, u.ctx / win) : 0;
  body.replaceChildren(
    h('div.u-ctx',
      h('div.k', t('지금 맥락 크기')),
      h('div.v', tok(u.ctx), win ? h('span.faint', ` / ${tok(win)} (${Math.round(r * 100)}%)`) : null),
      win ? h('div.u-bar' + (r >= 0.9 ? '.bad' : r >= 0.7 ? '.warn' : ''), h('i', { style: { width: (r * 100).toFixed(1) + '%' } })) : null,
      h('p.faint', t('지난 요청 하나에 들어간 입력(대화 전체 + 도구 결과 + 지시문). 한도에 가까워지면 Claude Code가 앞부분을 압축합니다.') +
        ' ' + t('도구를 쓸 때마다 대화가 통째로 다시 입력되므로 아래 누적 입력 합계는 지금 맥락보다 훨씬 커집니다.') +
        (win ? '' : ' ' + t('한도는 이 세션이 Bridge에서 한 번 응답하면 알 수 있습니다.')))),
    h('h4', t('이 세션의 누적 사용량')),
    totals(u.tot, u.sub),
    modelTable(u.models),
    !u.found ? h('p.faint', t('대화 기록 파일을 아직 찾지 못했습니다(첫 메시지 전).')) : null);
}

function sessInfo(s) {
  const p = S.projects.find((x) => x.id === s.project);
  const a = s.archive;
  const d = (ts) => ts ? new Date(ts * 1000).toLocaleString(LOCALE, { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–';
  const rows = [
    [L('프로젝트', 'Project'), p ? p.name : t('(없음)')],
    [t('엔진'), engineKind(s.backend) === 'claude' ? 'Claude' + (s.model ? ' · ' + s.model.replace(/^claude-/, '') : '')
      : engine(s.backend).label + (engineKind(s.backend) === 'gateway' ? ` (${S.where})` : '') + ' · ' + ((engineModel(s.backend, s.model) || {}).displayName || s.model || t('기본'))],
    [t('만든 때'), d(s.created)], [t('마지막 활동'), d(s.updated)],
    [t('작업 폴더'), s.cwd || (p && p.path) || ''],
    [t('세션 id'), s.id],
    a ? [L('보관', 'Archived'), `${d(a.ts)} · ${size(a.bytes || 0)} · ${a.path}`] : s.archived ? [L('보관', 'Archived'), t('목록에서만 숨김(대화 기록 없음)')] : null,
  ].filter(Boolean);
  return h('div.u-dlg',
    h('div.u-head', h('b', s.title || t('새 세션'))),
    h('table.u-info', rows.map(([k, v]) => h('tr', h('th', k), h('td', { title: v }, v)))),
    memoBox(s.note, (v) => api(`/api/sessions/${s.id}`, { note: v }).then((r) => { s.note = v; return r; }), t('이 대화에 남길 메모 — 왜 시작했는지, 남은 일, 주의할 점…')));
}

export async function projectUsage(pid, open) {
  const p = S.projects.find((x) => x.id === pid) || {};
  const body = h('div.u-dlg', h('p.faint', t('대화 기록을 세는 중… (처음에는 큰 기록이면 몇 초 걸립니다)')));
  const memo = memoBox(p.note, (v) => api(`/api/projects/${pid}`, { note: v }).then((r) => { p.note = v; return r; }), t('이 프로젝트에 남길 메모 — 목표, 규칙, 할 일, 주소…'));
  const m = modal({ title: L('프로젝트', 'Project'), body: h('div.u-dlg', h('div.u-head', icon('folder'), h('b', p.name || ''), h('span.faint.mono', p.path || '')), memo, body), cls: 'lg' });
  let u;
  try { u = await api(`/api/projects/${pid}/usage`); } catch (e) { toastErr(e); m.close(); return; }
  const rows = u.sessions.map((r) => h('tr.click', { onclick: () => { m.close(); open && open(r.id); }, title: t('이 세션 열기') },
    h('th', h('span.ell', r.title || t('(제목 없음)')), h('small', [engineKind(r.backend) === 'claude' ? (r.model || '').replace(/^claude-/, '') : engineName(r), r.archived ? t('보관함') : '', ago(r.updated)].filter(Boolean).join(' · '))),
    h('td', { title: r.ctx_window ? `${comma(r.ctx)} / ${comma(r.ctx_window)}` : comma(r.ctx) }, r.ctx ? [tok(r.ctx), r.ctx_window ? h('small', Math.round(100 * r.ctx / r.ctx_window) + '%') : null] : '–'),
    h('td', { title: comma(inSum(r.tot)) }, tok(inSum(r.tot))),
    h('td', { title: comma(r.tot.output) }, tok(r.tot.output)),
    h('td', comma(r.tot.calls))));
  const o = u.outside;
  body.replaceChildren(
    h('h4', t('폴더 전체(Bridge 세션 + Bridge 밖에서 쓴 대화)')),
    totals(u.all.tot, u.all.sub),
    h('h4', tn(u.sessions.length, 'Bridge 세션 {0}개', '{0} Bridge session', '{0} Bridge sessions')),
    h('table.u-tbl',
      h('tr', h('th', t('세션')), h('td', t('지금 맥락')), h('td', t('입력 합계')), h('td', t('출력')), h('td', t('응답'))),
      rows.length ? rows : h('tr', h('th.faint', t('아직 세션이 없습니다')))),
    o.n ? h('p.faint', t('Bridge 밖(터미널·데스크톱)에서 이 폴더로 쓴 대화 {0}개: 입력 {1} · 출력 {2} · 응답 {3} — 위 폴더 전체 합계에 들어 있습니다.', o.n, tok(inSum(o.tot)), tok(o.tot.output), comma(o.tot.calls))) : null,
    h('h4', t('모델별(폴더 전체)')),
    modelTable(u.all.models),
    h('p.faint', t('대화 기록(~/.claude/projects)의 응답별 usage를 더한 값입니다. 캐시 읽기는 요금이 새 입력의 약 1/10이라 양이 커도 비용은 작습니다. 숫자에 마우스를 올리면 정확한 값.')));
}
