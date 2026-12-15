// 업무 페르소나(server/persona.py): 지금까지의 대화 세션 전체에서 내가 일하는 방식·선택할 때의 사고 흐름·질의 형태를 모델로 만든다.
// 수치(활동 리듬·글 길이·질문 카드 선택·중단)는 대화 기록에서 바로 뽑고, 행위 분류·결정·교정·원칙·초상은 로컬 Qwen4가 읽는다(Claude 선택지 없음).
// 가운데 화면(#/persona) · 사이드바 한 줄.
import { h, icon, api, ago, dur, tok, toast, toastErr, menu, confirmDlg } from './util.js';
import { S, on } from './state.js';

let A = {};
const D = { data: null, run: null, err: null, page: null, active: false, open: {}, allPrin: false };
const WD = ['월', '화', '수', '목', '금', '토', '일'];
const LEN_LB = ['~20', '~50', '~100', '~200', '~400', '~800', '~2천', '2천+'];
const GAP_LB = ['30초 안', '2분 안', '10분 안', '1시간 안', '6시간 안', '그 뒤'];
const LEVEL = { auto: ['check', '맡겨도 됨', 'ok'], suggest: ['sparkle', '제안 뒤 확인', 'warn'], ask: ['question', '직접 결정', 'bad'] };
const STRENGTH = { high: '근거 탄탄', mid: '근거 보통', low: '근거 적음' };
const EV_KO = { d: '결정', c: '교정', r: '규칙' };
const pct = (a, b) => (b ? Math.round(100 * a / b) : 0);
const num = (n) => (n == null ? '–' : Number(n).toLocaleString('ko-KR'));
const day = (t) => { const d = new Date(t * 1000); return `${d.getMonth() + 1}/${d.getDate()}`; };

// ======================================================================== 불러오기·실시간

export function initPersona(actions) {
  A = actions;
  on('persona', onEvent);
  on('resync', () => load());
  load();
  let n = 0;
  setInterval(() => { n++; if (!document.hidden && (D.run || (D.active && n % 12 === 0))) load(); }, 5000);
}

let loading = null;
async function load() {
  if (loading) return loading;
  loading = (async () => {
    try {
      D.data = await api('/api/persona');
      D.run = D.data.running ? { ...(D.run || {}), ...D.data.running } : null;
    } catch (e) { /* 로그인 전·서버 재시작 중 */ }
    finally { loading = null; }
    drawPill();
    if (D.active) render();
  })();
  return loading;
}

function onEvent(ev) {
  if (ev.state === 'done') {
    D.run = null; D.err = null; load();
    if (D.active) toast(`페르소나 분석 끝 — 세션 ${ev.analyzed}개 읽음 · ${dur(ev.elapsed)}`, { ms: 5000 });
    return;
  }
  if (ev.state === 'error') { D.run = null; D.err = ev; load(); if (!D.active) toast('페르소나 분석 실패: ' + (ev.error || ''), { err: true }); return; }
  D.run = { ...(D.run || {}), ...ev };
  drawPill();
  if (D.active) renderProgress();
}

async function analyze(fresh) {
  if (D.run) return;
  if (fresh && !await confirmDlg('처음부터 다시 분석', '지금까지 모은 관찰·원칙을 버리고 남아 있는 대화 기록 전체를 Qwen4로 다시 읽습니다. 이미 지워진 오래된 대화의 관찰은 사라집니다.', { ok: '다시 분석', danger: true })) return;
  D.err = null;
  try {
    const r = await api('/api/persona', { fresh: !!fresh });
    D.run = r.running;
    drawPill(); render();
  } catch (e) { toastErr(e); }
}

// ======================================================================== 사이드바 한 줄

let pillEl = null;
export function personaPill() {
  pillEl = h('button.tk-side-pill.ps-pill', { onclick: () => A.openPersona(), title: '업무 페르소나 — 내 일하는 방식·결정 흐름·질의 형태를 대화 기록에서 모델로' });
  drawPill();
  return pillEl;
}
function drawPill() {
  if (!pillEl) return;
  const d = D.data;
  const p = d && d.portrait;
  pillEl.replaceChildren(icon('brain'), h('span.lbl', '내 페르소나'),
    h('span.txt', !d ? '' : p ? [p.archetype || '분석됨', d.pending ? h('span.fresh', ` · 새 글 ${d.pending_msgs}`) : null] : (d.stats ? `분석 전 · 세션 ${d.stats.kpi.sessions}` : '대화 없음')),
    D.run ? h('span.tk-spin') : null);
}

// ======================================================================== 그림 도구

const NS = 'http://www.w3.org/2000/svg';
function sv(tag, attrs, ...kids) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
  for (const k of kids.flat()) if (k != null) e.append(k);
  return e;
}

let tipEl = null;
function tipShow(x, y, content) {
  if (!tipEl) { tipEl = h('div.ps-tip'); document.body.append(tipEl); }
  tipEl.replaceChildren(...[content].flat().filter(Boolean));
  tipEl.hidden = false;
  const r = tipEl.getBoundingClientRect();
  tipEl.style.left = Math.max(6, Math.min(innerWidth - r.width - 6, x + 14)) + 'px';
  tipEl.style.top = Math.max(6, (y + 16 + r.height > innerHeight ? y - r.height - 10 : y + 16)) + 'px';
}
const tipHide = () => { if (tipEl) tipEl.hidden = true; };
/** 값이 앞, 이름이 뒤 — rows: [[값, 이름, 색(선택)]] */
function tipRows(title, rows, foot) {
  return [title ? h('div.t', title) : null,
    ...rows.map(([v, l, c]) => h('div.r', c ? h('i.k', { style: { background: c } }) : null, h('b', String(v)), h('span', l))),
    foot ? h('div.f', foot) : null];
}
/** 마우스·키보드 초점 모두에서 같은 내용을 띄운다 */
function hover(el, make) {
  el.tabIndex = 0;
  el.classList.add('ps-hit');
  el.addEventListener('pointerenter', (e) => tipShow(e.clientX, e.clientY, make()));
  el.addEventListener('pointermove', (e) => tipShow(e.clientX, e.clientY, make()));
  el.addEventListener('pointerleave', tipHide);
  el.addEventListener('focus', () => { const r = el.getBoundingClientRect(); tipShow(r.left + r.width / 2, r.bottom - 8, make()); });
  el.addEventListener('blur', tipHide);
  return el;
}

function tableEl(t) {
  return h('div.ps-table-wrap', h('table.ps-table',
    h('thead', h('tr', t.cols.map((c) => h('th', c)))),
    h('tbody', t.rows.map((r) => h('tr', r.map((c, i) => h(i ? 'td' : 'th', c == null ? '–' : String(c))))))));
}

/** 그래프 카드 — 제목·설명 + 「표」로 바꿔 보기(모든 그래프의 표 짝) */
function card(key, cls, title, sub, chart, table, extra) {
  const showT = !!D.open['t:' + key];
  return h('figure.ps-card' + (cls || ''),
    h('figcaption', h('div.cap', h('b', title), sub ? h('span', sub) : null),
      table ? h('button.ps-tbtn' + (showT ? '.on' : ''), { title: showT ? '그래프로 보기' : '표로 보기', onclick: () => { D.open['t:' + key] = !showT; render(); } }, showT ? '그래프' : '표') : null),
    h('div.ps-plot', showT && table ? tableEl(table) : chart), extra || null);
}
const empty = (t) => h('div.ps-none', t);
const legend = (items) => h('div.ps-legend', items.map(([c, l]) => h('span', h('i', { style: { background: c } }), l)));

/** 가로 막대(순위) — items: [{label, n, tip, onclick}] */
function hbars(items, { fmt = num, max } = {}) {
  const m = max || Math.max(1, ...items.map((x) => x.n));
  return h('div.ps-hbars', items.map((x) => {
    const row = h('div.row' + (x.onclick ? '.click' : ''), { onclick: x.onclick || null },
      h('span.lb', { title: x.label }, x.label),
      h('span.tr', h('i', { style: { width: Math.max(x.n ? 1.5 : 0, 100 * x.n / m) + '%' } })),
      h('span.v', fmt(x.n, x)));
    return hover(row, () => x.tip || tipRows(null, [[fmt(x.n, x), x.label]]));
  }));
}

function niceMax(v) {
  if (v <= 5) return 5;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const k of [1, 2, 2.5, 5, 10]) if (v <= k * p) return k * p;
  return 10 * p;
}

/** 세로 막대 — items: [{label(축 글자, 비우면 안 씀), n, tip}] */
function columns(items, { height = 132, every = 1 } = {}) {
  const top = niceMax(Math.max(1, ...items.map((x) => x.n)));
  return h('div.ps-cols', { style: `--h:${height}px` },
    h('div.y', [top, top / 2, 0].map((v) => h('span', num(v)))),
    h('div.area',
      h('div.grid', h('i'), h('i'), h('i')),
      h('div.bars', items.map((x) => hover(h('div.col', h('i', { style: { height: (100 * x.n / top) + '%' } })), () => x.tip))),
      h('div.x', items.map((x, i) => h('span', i % every === 0 ? x.label : '')))));
}

/** 색 진하기(한 색, 적음 → 많음). 밝은 화면은 옅음 → 진함, 어두운 화면은 어두움 → 밝음 */
const heatBg = (v, max) => (v ? `color-mix(in oklab, var(--ps-seq) ${Math.round(14 + 86 * Math.pow(v / max, 0.7))}%, var(--ps-zero))` : 'var(--ps-zero)');
const scaleLegend = (a, b) => h('div.ps-scale', h('span', a), h('i'), h('span', b));

// ======================================================================== 가운데 화면

export function showPersonaPage() {
  if (!D.page) buildPage();
  A.showPage({ title: '업무 페르소나', crumbs: D.page.crumbs, tools: D.page.tools, body: D.page.root, onLeave: () => { D.active = false; tipHide(); } });
  D.active = true;
  render();
  load();
}

function buildPage() {
  const go = h('button.btn.small.primary', { onclick: () => analyze(false), title: '새로 늘어난 글만 Qwen4로 읽어 모델을 고칩니다' }, icon('refresh'), h('span.lbl', '분석'));
  const more = h('button.icon-btn', { title: '더 보기', onclick: (e) => menu(e, [
    { label: '새 글만 분석', icon: 'refresh', fn: () => analyze(false) },
    { label: '처음부터 다시 분석', icon: 'trash', fn: () => analyze(true) },
  ]) }, icon('more'));
  const tools = h('div.tools.dg-tools', go, more);
  const crumbs = h('span.ell.dg-crumbs');
  const prog = h('div.dg-prog', { hidden: true });
  const body = h('div.ps-body');
  D.page = { root: h('div.dg-page.ps-page', prog, body), tools, crumbs, prog, body, go };
}

function renderProgress() {
  const P = D.page;
  if (!P) return;
  const r = D.run;
  P.go.disabled = !!r;
  if (!r) { P.prog.hidden = true; return; }
  P.prog.hidden = false;
  const p = r.total ? Math.round(100 * (r.done || 0) / r.total) : 4;
  const sec = r.t0 ? Math.round(Date.now() / 1000 - r.t0) : null;
  P.prog.replaceChildren(h('span.spin'), h('span', `Qwen4가 읽는 중 — ${r.note || ''}${r.total ? ` · ${r.done || 0}/${r.total}` : ''}${sec != null ? ` · ${dur(sec)}` : ''}`),
    h('div.su-bar', h('i', { style: { width: p + '%' } })));
}
setInterval(() => { if (D.active && D.run) renderProgress(); }, 1000);

async function openSess(sid) {
  if (S.sessions.has(sid)) { A.open(sid); return; }
  try { await api('/api/sessions/import', { sid }); await A.reload(); A.open(sid); } catch (e) { toastErr(e); }
}

function render() {
  const P = D.page;
  if (!P) return;
  tipHide();
  renderProgress();
  const d = D.data;
  if (!d) { P.body.replaceChildren(h('div.dg-empty', h('span.spin'), ' 대화 기록을 확인하는 중…')); return; }
  const st = d.stats;
  if (!st) { P.body.replaceChildren(h('div.dg-empty', '아직 읽을 대화 기록이 없습니다.')); P.crumbs.textContent = ''; return; }
  const k = st.kpi;
  P.crumbs.textContent = `${k.first} ~ ${k.last} · 세션 ${k.sessions}개 · 내 글 ${num(k.msgs)}개`;
  const out = [];
  if (D.err) out.push(h('div.dg-banner.bad', icon('alert'), h('span.grow', D.err.qwen_down ? `Qwen4에 닿지 않습니다 (${D.err.error || ''}) — 페르소나 분석은 Qwen4만 씁니다` : `분석 실패: ${D.err.error || ''}`)));
  if (d.pending && !D.run) {
    out.push(h('div.ps-banner', icon('info'),
      h('span.grow', d.portrait ? `분석 뒤에 새로 늘어난 글이 있습니다 — 세션 ${d.pending}개 · 글 ${d.pending_msgs}개` : `아직 Qwen4가 읽지 않았습니다 — 세션 ${d.pending}개 · 글 ${num(d.pending_msgs)}개. 아래 수치 그래프는 대화 기록에서 바로 뽑은 것입니다.`),
      h('button.btn.small.primary', { onclick: () => analyze(false) }, icon('refresh'), d.portrait ? '새 글 분석' : '분석 시작')));
  }
  out.push(heroEl(d), h('div.ps-grid',
    traitsCard(st), flowCard(d),
    heatCard(st), dailyCard(st),
    actsCard(st), weeklyActsCard(st), transCard(st),
    lensCard(st), gapsCard(st), flagsCard(st),
    askCard(st), askListCard(st),
    fixesCard(st), trendCard(st),
    principlesCard(d), playbookCard(d), notesCard(d), whereCard(st)), metaEl(d));
  P.body.replaceChildren(...out.filter(Boolean));
}

// ---------------------------------------------------------------- 맨 위: 초상 + 숫자

const tile = (value, label, sub) => h('div.ps-tile', h('span.l', label), h('b', value), sub ? h('span.s', sub) : null);

function heroEl(d) {
  const p = d.portrait, k = d.stats.kpi, a = d.stats.asks;
  return h('section.ps-hero',
    h('div.who',
      p ? [h('div.arch', icon('brain'), h('h2', p.archetype || '업무 페르소나')), p.tagline ? h('p.tag', p.tagline) : null, h('p.por', p.portrait)]
        : [h('div.arch', icon('brain'), h('h2', '아직 분석 전')), h('p.por', '「분석」을 누르면 Qwen4가 대화 기록을 읽어 일하는 유형·사고 흐름·원칙을 정리합니다. 처음에는 몇 분 걸리고, 그 뒤로는 새로 늘어난 글만 읽습니다.')]),
    h('div.ps-tiles',
      tile(num(k.sessions), '세션', `활동 ${k.days}일`),
      tile(num(k.msgs), '내가 쓴 글', `세션당 중앙값 ${k.per_session_med}개`),
      tile(`${k.len_med}자`, '글 길이 중앙값', `긴 쪽 10%는 ${num(k.len_p90)}자 넘음`),
      tile(k.gap_med == null ? '–' : dur(k.gap_med), '답 받고 다음 글까지', '중앙값'),
      tile(a.with_rec ? pct(a.accept, a.with_rec) + '%' : '–', '추천안 수락', a.with_rec ? `질문 카드 ${a.with_rec}건 가운데 ${a.accept}건` : '질문 카드 없음'),
      tile(k.fix_pct == null ? '–' : k.fix_pct + '%', '교정·방향 전환', k.fix_pct == null ? 'Qwen4 분석 뒤 표시' : '내 글 가운데 비율'),
      tile(String(k.conc_max), '같은 시간 최대 세션', `보통 ${k.conc_med}개`),
      tile(String(k.interrupts), '도중에 멈춤', `도구 실행 거절 ${k.rejects}회`)));
}

// ---------------------------------------------------------------- 성향 · 사고 흐름

function traitsCard(st) {
  const rows = st.traits;
  const any = rows.some((t) => t.n);
  const pos = (v) => 50 + v * 25;
  const chart = any ? h('div.ps-spec',
    h('div.axis', h('span'), h('div.ticks', ['', '', '가운데', '', ''].map((t) => h('span', t))), h('span')),
    rows.map((t) => {
      if (!t.n) return h('div.row.none', h('span.l', t.left), h('div.track'), h('span.r', t.right));
      const lo = Math.max(-2, t.mean - t.sd), hi = Math.min(2, t.mean + t.sd);
      const track = h('div.track',
        h('i.band', { style: { left: pos(lo) + '%', width: Math.max(1, pos(hi) - pos(lo)) + '%' } }),
        h('i.dot', { style: { left: pos(t.mean) + '%' } }));
      return hover(h('div.row', h('span.l' + (t.mean <= -0.4 ? '.on' : ''), t.left), track, h('span.r' + (t.mean >= 0.4 ? '.on' : ''), t.right)), () => tipRows(`${t.left} ↔ ${t.right}`,
        [[(t.mean > 0 ? '+' : '') + t.mean.toFixed(1), '평균(−2 ~ +2)'], [t.n, '근거가 있는 세션'], ['±' + t.sd.toFixed(1), '세션 사이 흩어짐']],
        t.examples.slice(0, 2).map((e) => e.why).join(' / ')));
    })) : empty('Qwen4 분석 뒤에 표시됩니다.');
  return card('traits', '.w7', '성향 스펙트럼', '세션마다 Qwen4가 매긴 점수의 평균(점)과 흩어짐(띠)', chart, any ? {
    cols: ['축(왼쪽 ↔ 오른쪽)', '평균', '세션 수', '흩어짐', '−2', '−1', '0', '+1', '+2'],
    rows: rows.map((t) => [`${t.left} ↔ ${t.right}`, t.mean == null ? null : t.mean.toFixed(2), t.n, t.sd, ...t.hist]) } : null);
}

function flowCard(d) {
  const p = d.portrait;
  const steps = (p && p.thinking_flow) || [];
  return card('flow', '.w5', '선택할 때의 사고 흐름', '결정 사례에서 되풀이된 순서',
    steps.length ? h('ol.ps-flow', steps.map((s, i) => h('li', h('i', String(i + 1)), h('div', h('b', s.step), h('span', s.desc))))) : empty('Qwen4 분석 뒤에 표시됩니다.'));
}

// ---------------------------------------------------------------- 활동 리듬

function heatCard(st) {
  const max = Math.max(1, ...st.heat.flat());
  const chart = h('div.ps-heat',
    h('div.hrs', h('span'), [...Array(24)].map((_, i) => h('span', i % 3 === 0 ? String(i) : ''))),
    st.heat.map((row, w) => h('div.r', h('span.wd', WD[w]),
      row.map((v, hr) => hover(h('i', { style: { background: heatBg(v, max) } }), () => tipRows(`${WD[w]}요일 ${hr}시대`, [[v, '내가 쓴 글']]))))),
    scaleLegend('적음', '많음'));
  return card('heat', '.w7', '활동 리듬', '요일·시간대별 내가 쓴 글 수', chart,
    { cols: ['요일', ...[...Array(24)].map((_, i) => i + '시')], rows: st.heat.map((r, w) => [WD[w], ...r]) });
}

function dailyCard(st) {
  const items = st.daily.map((x) => ({ label: x.day.slice(5).replace('-', '/').replace(/^0/, ''), n: x.msgs,
    tip: tipRows(x.day, [[x.msgs, '내가 쓴 글'], [x.sessions, '움직인 세션'], [x.conc, '같은 시간 최대 세션']]) }));
  return card('daily', '.w5', '날마다 쓴 글', `활동한 ${st.daily.length}일`, columns(items, { every: Math.ceil(items.length / 6) }),
    { cols: ['날짜', '내 글', '세션', '같은 시간 최대 세션', '글자 수'], rows: st.daily.map((x) => [x.day, x.msgs, x.sessions, x.conc, x.chars]) });
}

// ---------------------------------------------------------------- 질의 형태 · 흐름

function actsCard(st) {
  const a = st.acts;
  if (!a.n) return card('acts', '.w4', '내 글의 행위', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  return card('acts', '.w4', '내 글의 행위', `분석한 글 ${num(a.n)}개`, hbars(a.mix.map((x) => ({ label: x.label, n: x.n, tip: tipRows(x.label, [[pct(x.n, a.n) + '%', '비율'], [x.n, '글']]) })), { fmt: (n) => pct(n, a.n) + '%' }),
    { cols: ['행위', '글 수', '비율'], rows: a.mix.map((x) => [x.label, x.n, pct(x.n, a.n) + '%']) });
}

const SER = (i) => `var(--ps-s${i + 1})`;

function weeklyActsCard(st) {
  const g = st.acts.groups;
  const wk = st.weekly.filter((w) => w.groups.reduce((a, b) => a + b, 0) >= 5);
  if (!wk.length) return card('wacts', '.w4', '주마다 행위 구성', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  const chart = h('div.ps-stack',
    h('div.bars', wk.map((w) => {
      const tot = w.groups.reduce((a, b) => a + b, 0);
      const tipc = () => tipRows(`${w.label} · 글 ${tot}개`, g.map((x, i) => [pct(w.groups[i], tot) + '%', x.label, SER(i)]));
      return h('div.col', hover(h('div.st', w.groups.map((n, i) => (n ? h('i', { style: { flex: String(n), background: SER(i) } }) : null))), tipc), h('span', w.label.replace(' 주', '')));
    })),
    legend(g.map((x, i) => [SER(i), x.label])));
  return card('wacts', '.w4', '주마다 행위 구성', '한 주의 글을 100%로', chart,
    { cols: ['주', ...g.map((x) => x.label)], rows: wk.map((w) => { const tot = w.groups.reduce((a, b) => a + b, 0); return [w.label, ...w.groups.map((n) => pct(n, tot) + '%')]; }) });
}

function transCard(st) {
  const g = st.acts.groups, m = st.acts.trans;
  const rowsum = m.map((r) => r.reduce((a, b) => a + b, 0));
  if (!rowsum.some(Boolean)) return card('trans', '.w4', '글의 흐름', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  const pmax = Math.max(1, ...m.flatMap((r, i) => r.map((v) => pct(v, rowsum[i]))));
  const chart = h('div.ps-trans', { style: `--n:${g.length}` },
    h('div.r.head', h('span.c', '앞 ↓ 다음 →'), g.map((x) => h('span', x.label))),
    m.map((row, i) => h('div.r', h('span.c', g[i].label),
      row.map((v, j) => { const p = pct(v, rowsum[i]); return hover(h('i' + (p >= 0.62 * pmax ? '.hi' : ''), { style: { background: heatBg(p, pmax) } }, rowsum[i] ? p + '%' : ''), () => tipRows(`${g[i].label} 다음에 ${g[j].label}`, [[p + '%', '비율'], [v, '번']])); }))));
  return card('trans', '.w4', '글의 흐름', '한 세션 안에서 앞 글 다음에 어떤 글이 왔나', chart,
    { cols: ['앞 글', ...g.map((x) => '→ ' + x.label)], rows: m.map((r, i) => [g[i].label, ...r]) });
}

function hist(key, w, title, sub, data, labels, unit) {
  const tot = data.n.reduce((a, b) => a + b, 0);
  if (!tot) return card(key, w, title, sub, empty('자료가 없습니다.'));
  return card(key, w, title, sub, columns(data.n.map((n, i) => ({ label: labels[i], n, tip: tipRows(labels[i], [[n, unit], [pct(n, tot) + '%', '비율']]) })), { height: 116 }),
    { cols: ['구간', unit, '비율'], rows: data.n.map((n, i) => [labels[i], n, pct(n, tot) + '%']) });
}
const lensCard = (st) => hist('lens', '.w4', '글 길이', `글자 수 구간 · 중앙값 ${st.kpi.len_med}자`, st.lens, LEN_LB, '글');
const gapsCard = (st) => hist('gaps', '.w4', '답을 받고 다음 글까지', st.kpi.gap_med == null ? '' : `중앙값 ${dur(st.kpi.gap_med)} · 도우미가 멈춘 뒤부터`, st.gaps, GAP_LB, '번');

function flagsCard(st) {
  const tot = st.kpi.msgs || 1;
  const items = [...st.flags].sort((a, b) => b.n - a.n);
  return card('flags', '.w4', '글의 생김새', '해당하는 글의 비율', hbars(items.map((x) => ({ label: x.label, n: x.n, tip: tipRows(x.label, [[pct(x.n, tot) + '%', '비율'], [x.n, '글']]) })), { fmt: (n) => pct(n, tot) + '%' }),
    { cols: ['생김새', '글 수', '비율'], rows: items.map((x) => [x.label, x.n, pct(x.n, tot) + '%']) });
}

// ---------------------------------------------------------------- 결정

function askCard(st) {
  const a = st.asks;
  if (!a.n) return card('ask', '.w5', '질문 카드에서 고른 것', '', empty('도우미가 띄운 질문 카드가 아직 없습니다.'));
  const parts = [['추천안 그대로', a.accept], ['다른 선택지', a.other], ['직접 적음', a.custom]];
  const tot = a.with_rec || 1;
  const bar = a.with_rec ? h('div.ps-seg', parts.map(([l, n], i) => (n ? hover(h('i', { style: { flex: String(n), background: SER(i) } }, pct(n, tot) >= 9 ? h('span' + (i === 0 ? '' : '.d'), pct(n, tot) + '%') : null),
    () => tipRows(l, [[n, '건'], [pct(n, tot) + '%', '비율']])) : null))) : null;
  const wt = a.waits.n.reduce((x, y) => x + y, 0);
  const chart = h('div.ps-ask',
    h('div.ps-tiles.two', tile(a.with_rec ? pct(a.accept, a.with_rec) + '%' : '–', '추천안 수락', `추천이 있던 ${a.with_rec}건`), tile(a.wait_med == null ? '–' : dur(a.wait_med), '답하는 데 걸린 시간', '중앙값')),
    bar, bar ? legend(parts.map(([l], i) => [SER(i), l])) : null,
    wt ? [h('div.ps-subh', '카드가 뜨고 답하기까지'), columns(a.waits.n.map((n, i) => ({ label: GAP_LB[i], n, tip: tipRows(GAP_LB[i], [[n, '건'], [pct(n, wt) + '%', '비율']]) })), { height: 84 })] : null);
  return card('ask', '.w5', '질문 카드에서 고른 것', `도우미가 선택지를 내민 ${a.n}건`, chart, {
    cols: ['항목', '건수'],
    rows: [['질문 카드 모두', a.n], ['추천안이 있던 것', a.with_rec], ['추천안 그대로', a.accept], ['다른 선택지', a.other], ['직접 적음', a.custom], ['추천 표시 없던 것', a.no_rec], ['여러 개 고르기', a.multi],
      ...a.by_pos.map((n, i) => [i < 4 ? `${i + 1}번째 선택지를 고름` : '선택지 밖 답', n]), ...a.waits.n.map((n, i) => ['답하기까지 ' + GAP_LB[i], n])] });
}

function askListCard(st) {
  const rows = st.asks.recent;
  const HOW = { rec: ['추천안', 'accent'], other: ['다른 선택지', 'warn'], custom: ['직접 적음', 'bad'], plain: ['선택', ''] };
  return card('asklist', '.w7', '최근 결정', '질문과 내가 고른 답', rows.length ? h('div.ps-list.scroll', rows.map((r) =>
    h('div.it.click', { onclick: () => openSess(r.sid), title: '세션 열기' },
      h('div.q', r.q), h('div.a', h('span.chip' + (HOW[r.how][1] ? '.' + HOW[r.how][1] : ''), HOW[r.how][0]), h('b', r.ans),
        h('span.m', day(r.t) + (r.wait != null ? ' · ' + dur(r.wait) + ' 만에' : '')))))) : empty('아직 없습니다.'));
}

// ---------------------------------------------------------------- 교정 · 변화

function fixesCard(st) {
  const f = st.fixes;
  if (!f.n) return card('fixes', '.w5', '바로잡은 까닭', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  const kinds = f.kinds.filter((x) => x.n);
  const sel = D.open.fix && kinds.find((x) => x.key === D.open.fix);
  const chart = h('div',
    hbars(kinds.map((x) => ({ label: x.label, n: x.n, onclick: () => { D.open.fix = D.open.fix === x.key ? null : x.key; render(); },
      tip: tipRows(x.label, [[x.n, '건'], [pct(x.n, f.n) + '%', '비율']], '누르면 사례') }))),
    sel ? h('div.ps-list', h('div.ps-subh', `「${sel.label}」 최근 사례`), sel.examples.map((e) => h('div.it.click', { onclick: () => openSess(e.sid), title: '세션 열기' },
      h('div.q', e.did), h('div.a', h('b', '→ ' + e.wanted), h('span.m', day(e.t)))))) : h('div.ps-hint', '막대를 누르면 사례가 나옵니다'));
  return card('fixes', '.w5', '바로잡은 까닭', `도우미를 바로잡은 ${f.n}건`, chart,
    { cols: ['까닭', '건수', '비율'], rows: kinds.map((x) => [x.label, x.n, pct(x.n, f.n) + '%']) });
}

/** 작은 꺾은선 하나 — pts: [{label, v(null 가능)}] */
function spark(title, pts, fmt) {
  const ok = pts.filter((p) => p.v != null);
  if (ok.length < 2) return h('div.ps-spark', h('div.h', h('span', title), h('b', ok.length ? fmt(ok[ok.length - 1].v) : '–')), h('div.ps-none.small', '두 주 이상 쌓이면 표시'));
  const W = 240, H = 64, pad = 8;
  const lo = Math.min(...ok.map((p) => p.v)), hi = Math.max(...ok.map((p) => p.v));
  const x = (i) => pad + (pts.length === 1 ? 0 : i * (W - 2 * pad) / (pts.length - 1));
  const y = (v) => (hi === lo ? H / 2 : H - pad - (v - lo) * (H - 2 * pad) / (hi - lo));
  const path = pts.map((p, i) => (p.v == null ? null : [x(i), y(p.v)])).filter(Boolean).map((c, i) => (i ? 'L' : 'M') + c[0].toFixed(1) + ' ' + c[1].toFixed(1)).join(' ');
  const lastI = pts.map((p) => p.v != null).lastIndexOf(true);
  const cross = sv('line', { class: 'cross', y1: 2, y2: H - 2, x1: 0, x2: 0, visibility: 'hidden' });
  const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'none', role: 'img', 'aria-label': title },
    sv('line', { class: 'base', x1: 0, x2: W, y1: H - 1, y2: H - 1 }), cross, sv('path', { class: 'ln', d: path }));
  const wrap = h('div.plot', svg, h('i.end', { style: { left: (100 * x(lastI) / W) + '%', top: (100 * y(pts[lastI].v) / H) + '%' } }));
  const at = (e) => { const r = wrap.getBoundingClientRect(); return Math.max(0, Math.min(pts.length - 1, Math.round((e.clientX - r.left) / r.width * (pts.length - 1)))); };
  wrap.addEventListener('pointermove', (e) => { const i = at(e); cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible'); tipShow(e.clientX, e.clientY, tipRows(pts[i].label, [[pts[i].v == null ? '자료 적음' : fmt(pts[i].v), title]])); });
  wrap.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tipHide(); });
  return h('div.ps-spark', h('div.h', h('span', title), h('b', fmt(pts[lastI].v))), wrap, h('div.x', h('span', pts[0].label), h('span', pts[pts.length - 1].label)));
}

function trendCard(st) {
  const w = st.weekly;
  const P = (f) => w.map((x) => ({ label: x.label, v: f(x) }));
  const chart = h('div.ps-sparks',
    spark('내가 쓴 글', P((x) => x.msgs), (v) => num(v) + '개'),
    spark('교정·방향 전환 비율', P((x) => x.fix_pct), (v) => v + '%'),
    spark('추천안 수락률', P((x) => x.rec_pct), (v) => v + '%'),
    spark('글 길이 중앙값', P((x) => x.len_med), (v) => v + '자'),
    spark('다음 글까지 걸린 시간', P((x) => x.gap_med), (v) => dur(v)),
    spark('도중에 멈춤', P((x) => x.interrupts), (v) => v + '회'));
  return card('trend', '.w7', '주마다의 변화', '오른쪽 숫자는 가장 최근 주 · 그래프마다 눈금이 다릅니다', chart, {
    cols: ['주', '내 글', '세션', '교정·전환 %', '추천 수락 %', '글 길이 중앙값', '다음 글까지(초)', '멈춤'],
    rows: w.map((x) => [x.label, x.msgs, x.sessions, x.fix_pct, x.rec_pct, x.len_med, x.gap_med, x.interrupts]) });
}

// ---------------------------------------------------------------- 원칙 · 자동화 후보

function principlesCard(d) {
  const all = d.principles || [];
  if (!all.length) return card('prin', '.w12', '일하는 원칙', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  const strong = all.filter((p) => p.sessions >= 2);
  const top = (strong.length ? strong : all).slice(0, 12);
  const list = D.allPrin ? all : top;
  const max = Math.max(...all.map((p) => p.sessions));
  const body = h('div.ps-prin', list.map((p) => {
    const open = !!D.open['p:' + p.id];
    return h('div.p' + (open ? '.open' : ''),
      h('div.h', { onclick: () => { D.open['p:' + p.id] = !open; render(); }, title: '근거 보기' },
        h('div.t', h('b', p.title), h('span.chip', p.kind_ko), h('span.st.' + p.strength, STRENGTH[p.strength])),
        h('div.s', p.statement),
        hover(h('div.m', h('span.tr', h('i', { style: { width: (100 * p.sessions / max) + '%' } })), h('span.v', `세션 ${p.sessions}`)),
          () => tipRows(p.title, [[p.sessions, '근거가 나온 세션'], [p.n, '근거(결정 ' + p.by.d + ' · 교정 ' + p.by.c + ' · 규칙 ' + p.by.r + ')']], `${day(p.first)} ~ ${day(p.last)}`))),
      open ? h('div.ev', p.evidence.map((e) => h('div.e.click', { onclick: () => openSess(e.sid), title: '세션 열기' },
        h('span.chip', EV_KO[e.k]), h('span.x', e.text), h('span.m', (e.title || e.sid.slice(0, 8)) + ' · ' + day(e.t)))),
        p.n > p.evidence.length ? h('div.ps-hint', `근거 ${p.n}건 가운데 최근 ${p.evidence.length}건`) : null) : null);
  }), all.length > top.length ? h('button.btn.ghost.small', { onclick: () => { D.allPrin = !D.allPrin; render(); } }, D.allPrin ? `위 ${top.length}개만` : `나머지 ${all.length - top.length}개 더 보기(근거가 적은 것 포함)`) : null);
  return card('prin', '.w12', '일하는 원칙', `결정·교정·직접 말한 규칙 ${all.reduce((a, p) => a + p.n, 0)}건을 묶음 · 막대는 근거가 나온 세션 수`, body,
    { cols: ['원칙', '종류', '문장', '세션', '근거', '결정', '교정', '규칙', '처음', '최근'], rows: all.map((p) => [p.title, p.kind_ko, p.statement, p.sessions, p.n, p.by.d, p.by.c, p.by.r, day(p.first), day(p.last)]) });
}

function playbookCard(d) {
  const pb = (d.portrait && d.portrait.playbook) || [];
  if (!pb.length) return card('pb', '.w12', '자동화 후보', '', empty('Qwen4 분석 뒤에 표시됩니다.'));
  const cnt = (l) => pb.filter((x) => x.level === l).length;
  return card('pb', '.w12', '자동화 후보', `도우미가 갈림길에 닿았을 때 나라면 이렇게 — 맡겨도 됨 ${cnt('auto')} · 제안 뒤 확인 ${cnt('suggest')} · 직접 결정 ${cnt('ask')}`,
    h('div.ps-pb', pb.map((x) => { const [ic, lb, c] = LEVEL[x.level] || LEVEL.ask; return h('div.r',
      h('span.chip.' + c, icon(ic), lb), h('div.w', h('span.k', '이럴 때'), x.when), h('div.t', h('span.k', '이렇게'), h('b', x.then)), h('div.b', x.basis)); })),
    null, h('div.ps-hint', '검토용입니다 — 아직 Bridge의 동작에는 쓰이지 않습니다.'));
}

function notesCard(d) {
  const p = d.portrait;
  if (!p) return null;
  const col = (t, items) => (items && items.length ? h('div.c', h('h4', t), h('ul', items.map((x) => h('li', x)))) : null);
  return card('notes', '.w12', '질의 방식 · 중시하는 것 · 거슬리는 것', '',
    h('div.ps-notes', col('질의·지시 방식', p.request_style), col('중시하는 것', p.values), col('바로잡게 되는 것', p.friction),
      p.evolution && p.evolution.length ? h('div.c', h('h4', '시간에 따른 변화'), h('ul.evo', p.evolution.map((e) => h('li', h('b', e.period), e.note)))) : null));
}

function whereCard(st) {
  const one = (t, items, unit) => h('div.c', h('h4', t), hbars(items.map((x) => ({ label: x.name, n: x.n })), { fmt: (n) => num(n) + unit }));
  return card('where', '.w12', '어디서 일했나', '', h('div.ps-where', one('폴더별 내 글', st.projects, '개'), one('세션을 연 곳', st.entries, '개'), one('세션의 주도 모델', st.backends, '개')),
    { cols: ['구분', '이름', '수'], rows: [...st.projects.map((x) => ['폴더(글)', x.name, x.n]), ...st.entries.map((x) => ['연 곳(세션)', x.name, x.n]), ...st.backends.map((x) => ['모델(세션)', x.name, x.n])] });
}

function metaEl(d) {
  const lr = d.last_run;
  if (!lr) return h('div.dg-meta.ps-meta', 'Qwen4 분석 기록 없음 · 수치는 대화 기록에서 바로 뽑습니다(대화 파일이 지워져도 뽑아 둔 수치와 관찰은 남습니다)');
  const u = lr.usage || {};
  return h('div.dg-meta.ps-meta', `${ago(lr.t)} 분석 · Qwen4 · 세션 ${lr.analyzed}개 읽음 · 관찰 ${lr.folded}건 묶음 · 호출 ${u.calls || 0}회 · 입력 ${tok(u.prompt)} · 출력 ${tok(u.completion)} · ${dur(lr.elapsed)}`,
    (lr.errors || []).length ? h('span.bad', { title: lr.errors.map((e) => e.sid.slice(0, 8) + ': ' + e.error).join('\n') }, ` · 실패 ${lr.errors.length}개`) : null);
}
