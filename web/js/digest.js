// 오늘의 진행 현황(server/digest.py): 오늘 움직인 대화 세션마다 어디까지 왔나 · 내가 정할 것 · 남은 일.
// 기본은 로컬 Qwen4가 새로 늘어난 대화만 읽어 고친다. Qwen4를 쓸 수 없거나 「Claude」를 고르면 Claude가 분석한다.
// 가운데 화면(#/today) · 사이드바 한 줄 · 첫 화면 바로가기.
import { h, icon, api, ago, clock, dur, tok, toast, toastErr, menu, LS } from './util.js';
import { S, on, runState, engineChip, llmPaused } from './state.js';
import { t, tn, L } from './i18n.js';

let A = {};
const D = { data: null, range: LS.get('digest.range', 'today'), engine: LS.get('digest.engine', 'auto'), run: null, err: null,
  page: null, active: false, showDone: LS.get('digest.showDone', false), autoTried: {},
  view: LS.get('digest.view', 'glance'),          // glance = 프로젝트별 한눈에(12-15) · status = 상태별
  seenPrev: LS.get('digest.seenAt', 0) };          // 지난번에 이 화면을 본 시각 — 그 뒤에 움직인 세션을 「새로 움직임」으로
const RANGE_KO = { today: t('오늘'), '24h': t('24시간'), '3d': t('3일') };
const ENGINE_KO = { auto: t('자동 (Qwen4 우선)'), qwen: t('Qwen4만'), claude: 'Claude' };
const ST_KO = { waiting: t('결정 대기'), doing: t('진행 중'), blocked: L('막힘', 'Blocked'), done: t('끝남') };
const ENG_NAME = { qwen: 'Qwen4', 'claude-api': 'Claude API', claude: t('Claude(구독)') };
const ENG_TAG = (e) => (e || '').split('+').map((x) => ENG_NAME[x] || x).join('+');

// ======================================================================== 불러오기·실시간

export function initDigest(actions) {
  A = actions;
  on('digest', onEvent);
  on('resync', () => load());
  let t = 0;
  on('sess', ({ sess, prev }) => {   // 실시간 표시(작업 중·응답 대기)가 바뀌면 다시 가져오기(가벼움 — 모델은 안 부름)
    if (prev && runState(prev) === runState(sess)) return;
    clearTimeout(t); t = setTimeout(() => load(), 1500);
  });
  load();
  let n = 0;
  setInterval(() => { n++; if (!document.hidden && (D.run || n % 12 === 0)) load(); }, 5000);   // 분석 중 5초, 평소 1분
}

let loading = null;
async function load() {
  if (loading) return loading;
  loading = (async () => {
    try {
      D.data = await api('/api/digest?range=' + D.range);
      // 서버가 기준 — 끝남 알림을 놓쳐도(연결이 잠깐 끊김) 진행 표시가 남지 않게
      D.run = D.data.running ? { ...D.data.running, ...(D.run || {}), ...D.data.running } : null;
    } catch (e) { /* 로그인 전·서버 재시작 중 */ }
    finally { loading = null; }
    drawPill();
    if (D.active) { render(); maybeAuto(); }
  })();
  return loading;
}

function onEvent(ev) {
  if (ev.state === 'done') { D.run = null; D.err = null; load(); if (D.active && ev.note) toast(ev.note, { bar: true }); return; }
  if (ev.state === 'error') {
    D.run = null;
    D.err = ev;
    load();
    if (!D.active) toast(t('진행 현황 분석 실패: {0}', ev.error || ''), { err: true, bar: true });
    return;
  }
  D.run = { ...(D.run || {}), ...ev };
  drawPill();
  if (D.active) renderProgress();
}

async function refresh({ engine, sid, fresh, auto } = {}) {
  D.err = null;
  try {
    const r = await api('/api/digest', { range: D.range, engine: engine || D.engine, sid, fresh: !!fresh });
    D.run = r.running;
    if (!r.started && !auto) toast(t('이미 분석 중입니다'));
  } catch (e) { toastErr(e); }
  drawPill();
  if (D.active) render();
}

// 화면을 열었을 때 새 내용이 있으면 Qwen4로만 조용히 고친다(Claude는 사용자가 누를 때만)
function maybeAuto() {
  const d = D.data;
  if (!d || D.run || d.running || !d.stale) return;
  if (S.settings && S.settings.auto_refresh === false) return;   // 자동 갱신 전체 끔 — 「새로 고침」 단추로
  if (llmPaused('digest')) return;                                 // 진행 현황에 정한 로컬 모델이 꺼짐 — 켜지면 다음 읽기 때
  const key = d.range + ':' + d.items.filter((x) => x.stale).map((x) => x.sid).join(',');
  if (D.autoTried[key] || (D.err && D.err.qwen_down)) return;
  D.autoTried[key] = true;
  refresh({ engine: 'qwen', auto: true });
}

// ======================================================================== 분류

function groupOf(it) {
  const lv = it.live || {};
  if (lv.pending && lv.pending.length) return 'waiting';
  const st = (it.state || {}).status;
  if (lv.state === 'busy' || lv.state === 'starting') return st === 'done' ? 'doing' : (st || 'doing');
  return st || 'new';
}
function counts() {
  const c = { waiting: 0, doing: 0, blocked: 0, done: 0, new: 0 };
  for (const it of (D.data && D.data.items) || []) c[groupOf(it)]++;
  return c;
}

// ======================================================================== 사이드바 한 줄

let pillEl = null;
export function digestPill() {
  pillEl = h('button.tk-side-pill.dg-pill', { onclick: () => A.openDigest(), title: t('진행 현황 한눈에 — 프로젝트마다 가장 최근 세션이 어디까지 왔고 무엇을 정해야 하는지') });
  drawPill();
  return pillEl;
}
function drawPill() {
  if (!pillEl) return;
  const d = D.data;
  if (!d) { pillEl.replaceChildren(icon('list'), h('span.lbl', t('오늘 진행'))); return; }
  const c = counts();
  const running = !!(D.run || d.running);
  pillEl.replaceChildren(icon('list'), h('span.lbl', t('오늘 진행')),
    h('span.txt', d.items.length ? [
      c.waiting ? h('span.bad', t('결정 {0}', c.waiting)) : null,
      c.waiting && (c.doing || c.blocked) ? ' · ' : '',
      c.doing ? t('진행 {0}', c.doing) : '',
      c.blocked ? h('span.bad', ' · ' + t('막힘 {0}', c.blocked)) : null,
      !c.waiting && !c.doing && !c.blocked ? tn(d.items.length, '세션 {0}', '{0} session', '{0} sessions') : '',
      d.stale ? h('span.fresh', ' · ' + t('새 {0}', d.stale)) : null] : t('움직인 세션 없음')),
    running ? h('span.tk-spin') : null);
}

// ======================================================================== 가운데 화면

export function showDigestPage() {
  if (!D.page) buildPage();
  D.seenPrev = LS.get('digest.seenAt', 0);
  A.showPage({ title: t('진행 현황 한눈에'), crumbs: D.page.crumbs, tools: D.page.tools, body: D.page.root,
    onLeave: () => { D.active = false; LS.set('digest.seenAt', Date.now() / 1000); } });
  D.active = true;
  render();
  load();
}

function buildPage() {
  const rangeSeg = h('div.tk-seg', { title: t('어느 기간에 움직인 세션을 볼지') }, Object.keys(RANGE_KO).map((k) =>
    h('button', { dataset: { k }, onclick: () => { D.range = k; LS.set('digest.range', k); D.data = null; render(); load(); } }, RANGE_KO[k])));
  const engSel = h('select.dg-eng', { title: t('분석에 쓸 모델 — 자동은 Qwen4로 하고, Qwen4에 닿지 않으면 Claude로. Claude는 API(크레딧)를 먼저, 안 되면 구독(claude -p)으로'), onchange: (e) => { D.engine = e.target.value; LS.set('digest.engine', D.engine); } },
    Object.entries(ENGINE_KO).map(([k, v]) => h('option', { value: k }, v)));
  const go = h('button.btn.small.primary', { onclick: () => refresh(), title: t('새 내용이 있는 세션만 다시 읽어 고칩니다') }, icon('refresh'), h('span.lbl', t('새로 고침')));
  const more = h('button.icon-btn', { title: t('더 보기'), onclick: (e) => menu(e, [
    { head: t('분석 모델') },
    ...Object.entries(ENGINE_KO).map(([k, v]) => ({ label: (D.engine === k ? '✓ ' : '') + v, fn: () => { D.engine = k; LS.set('digest.engine', k); render(); } })),
    '-',
    { label: t('모두 처음부터 다시 분석'), icon: 'refresh', fn: () => refresh({ fresh: true }) },
    { label: t('Claude로 모두 처음부터'), icon: 'sparkle', fn: () => refresh({ engine: 'claude', fresh: true }) },
    { label: D.showDone ? t('끝난 세션 접기') : t('끝난 세션 펼치기'), icon: 'check', fn: () => { D.showDone = !D.showDone; LS.set('digest.showDone', D.showDone); render(); } },
  ]) }, icon('more'));
  const viewSeg = h('div.tk-seg', { title: t('보기 — 프로젝트별(가장 최근 세션 중심으로 한눈에) | 상태별(결정 대기·진행 중…)') },
    [['glance', t('프로젝트별')], ['status', t('상태별')]].map(([k, v]) =>
      h('button', { dataset: { k }, onclick: () => { D.view = k; LS.set('digest.view', k); render(); } }, v)));
  const tools = h('div.tools.dg-tools', viewSeg, rangeSeg, engSel, go, more);
  const crumbs = h('span.ell.dg-crumbs');
  const prog = h('div.dg-prog', { hidden: true });
  const body = h('div.dg-body');
  const root = h('div.dg-page', prog, body);
  D.page = { root, tools, crumbs, prog, body, rangeSeg, engSel, go, viewSeg };
}

function renderProgress() {
  const P = D.page;
  if (!P) return;
  const r = D.run;
  P.go.disabled = !!r;
  if (!r) { P.prog.hidden = true; return; }
  P.prog.hidden = false;
  const pct = r.total ? Math.round(100 * (r.done || 0) / r.total) : 5;
  const who = ENG_NAME[r.engine_now] || (r.engine === 'claude' ? 'Claude' : 'Qwen4');
  const sec = r.t0 ? Math.round(Date.now() / 1000 - r.t0) : null;
  P.prog.replaceChildren(h('span.spin'),
    h('span', t('{0}가 읽는 중 — {1}', who, r.note || '') + (r.total ? ` · ${Math.min(r.done || 0, r.total - 1)}/${r.total - 1}` : '') + (sec != null ? ' · ' + t('{0}초', sec) : '')),
    h('div.su-bar', h('i', { style: { width: pct + '%' } })));
}
setInterval(() => { if (D.active && D.run) renderProgress(); }, 1000);

function render() {
  const P = D.page;
  if (!P) return;
  for (const b of P.rangeSeg.children) b.classList.toggle('on', b.dataset.k === D.range);
  for (const b of P.viewSeg.children) b.classList.toggle('on', b.dataset.k === D.view);
  P.engSel.value = D.engine;
  renderProgress();
  const d = D.data;
  if (!d) { P.body.replaceChildren(h('div.dg-empty', h('span.spin'), ' ' + t('대화 목록을 확인하는 중…'))); P.crumbs.textContent = ''; return; }
  const c = counts();
  P.crumbs.textContent = t('{0} 움직인 세션 {1}개', RANGE_KO[d.range], d.items.length) + (d.skipped_auto ? ' · ' + t('자동 실행 대화 {0}개 뺌', d.skipped_auto) : '');
  const out = [];
  if (D.err) {
    out.push(h('div.dg-banner.bad', icon('alert'),
      h('span.grow', D.err.qwen_down ? t('Qwen4에 닿지 않습니다 ({0})', D.err.error || '') : t('분석 실패: {0}', D.err.error || '')),
      h('button.btn.small', { onclick: () => refresh({ engine: 'claude' }) }, icon('sparkle'), t('Claude로 분석'))));
  }
  out.push(overallEl(d, c));
  if (!d.items.length) {
    out.push(h('div.dg-empty', t('{0} 사람과 도우미가 글을 주고받은 세션이 없습니다.', RANGE_KO[d.range])));
    P.body.replaceChildren(...out);
    return;
  }
  if (D.view === 'glance') {
    out.push(...glanceEls(d));
    P.body.replaceChildren(...out.filter(Boolean));
    return;
  }
  const groups = { waiting: [], blocked: [], doing: [], new: [], done: [] };
  for (const it of d.items) groups[groupOf(it)].push(it);
  const sec = (k, title, hint, collapsed) => {
    const list = groups[k];
    if (!list.length) return null;
    return h('section.dg-sec.g-' + k,
      h('h3', h('i.dg-dot.st-' + k), title, h('span.n', list.length), hint ? h('span.hint', hint) : null,
        collapsed != null ? h('button.btn.ghost.small', { onclick: () => { D.showDone = !D.showDone; LS.set('digest.showDone', D.showDone); render(); } }, collapsed ? t('펼치기') : t('접기')) : null),
      collapsed ? null : h('div.dg-cards', list.map(cardEl)));
  };
  out.push(sec('waiting', t('내 결정·답을 기다림'), t('이 세션들은 내가 정해 줘야 다음으로 넘어갑니다')),
    sec('blocked', L('막힘', 'Blocked'), t('오류·외부 요인으로 멈춤')),
    sec('doing', t('진행 중'), t('결정 없이 이어 갈 수 있음')),
    sec('new', t('아직 분석 전'), t('새로 고침을 누르면 읽습니다')),
    sec('done', t('끝남'), null, !D.showDone));
  P.body.replaceChildren(...out.filter(Boolean));
}

function overallEl(d, c) {
  const ov = d.overall || {};
  const lr = ov.last_run || {};
  const sessT = (sid) => { const it = d.items.find((x) => x.sid === sid); return it ? ((it.state || {}).topic || it.title) : sid.slice(0, 8); };
  const u = lr.usage || {};
  const meta = lr.t ? [
    t('{0} 분석({1})', clock(lr.t), ago(lr.t)),
    (lr.engines || []).length ? (lr.engines || []).map(ENG_TAG).join('+') : t('모델 안 부름'),
    u.calls ? t('호출 {0}회 · 입력 {1} · 출력 {2}', u.calls, tok(u.prompt), tok(u.completion)) : null,
    u.cost ? `$${u.cost.toFixed(3)}` : null,
    lr.elapsed != null ? dur(lr.elapsed) : null,
  ].filter(Boolean).join(' · ') : t('아직 분석한 적이 없습니다');
  const pri = (ov.priorities || []).filter((p) => d.items.some((x) => x.sid === p.sid));
  return h('div.dg-overall',
    h('div.dg-stats',
      stat(c.waiting, t('결정 대기'), 'bad'), stat(c.blocked, L('막힘', 'Blocked'), 'bad'), stat(c.doing, t('진행 중'), ''), stat(c.done, t('끝남'), 'ok'),
      d.stale ? stat(d.stale, t('새 내용'), 'fresh') : null),
    ov.headline ? h('p.dg-headline', ov.headline) : null,
    pri.length ? h('div.dg-pri', h('h4', t('먼저 볼 것')),
      h('ol', pri.map((p) => h('li', { title: t('세션 열기: {0}', (d.items.find((x) => x.sid === p.sid) || {}).title || ''), onclick: () => openItem(d.items.find((x) => x.sid === p.sid)) },
        h('b', sessT(p.sid)), h('span.what', p.what), p.why ? h('span.why', p.why) : null)))) : null,
    h('div.dg-meta', meta, lr.note ? h('span.warn', ' · ' + lr.note) : null,
      (lr.errors || []).length ? h('span.bad', { title: lr.errors.map((e) => e.sid.slice(0, 8) + ': ' + e.error).join('\n') }, ' · ' + tn(lr.errors.length, '실패 {0}개', '{0} failure', '{0} failures')) : null));
}
const stat = (n, label, cls) => h('div.dg-stat' + (cls ? '.' + cls : '') + (n ? '' : '.zero'), h('b', String(n)), h('span', label));

function liveBadge(it) {
  const lv = it.live;
  if (!lv) return h('span.chip', { title: t('터미널·데스크톱 앱에서 쓴 대화(Bridge 세션 아님)') }, t('터미널·데스크톱'));
  if (lv.pending && lv.pending.length) return h('span.chip.bad', { title: lv.pending.map((p) => p.text).join('\n') }, icon('bell'), lv.pending[0].kind === 'question' ? t('질문 카드 대기') : lv.pending[0].kind === 'plan' ? t('계획 승인 대기') : t('권한 요청 대기'));
  if (lv.state === 'busy' || lv.state === 'starting') return h('span.chip.accent', { title: lv.activity || '' }, h('span.spin'), t('작업 중'));
  if (lv.state === 'error') return h('span.chip.bad', t('멈춤·오류'));
  if (lv.unread) return h('span.chip.warn', t('안 읽음'));
  return null;
}

function cardEl(it) {
  const st = it.state || {};
  const g = groupOf(it);
  const decs = st.decisions || [];
  const lv = it.live || {};
  const pend = (lv.pending || []).filter((p) => p.kind === 'question');
  const doneOpen = LS.get('digest.done.' + it.sid, false);
  return h('div.dg-card.g-' + g,
    h('div.dg-card-h',
      h('i.dg-dot.st-' + g),
      h('div.ttl', { onclick: () => openItem(it), title: t('세션 열기') }, h('b', it.title), h('span.sub', it.project || '', ' · ', ago(it.last_ts), engineChip(it))),
      liveBadge(it),
      it.stale ? h('span.chip.fresh', { title: t('분석 뒤에 대화가 더 늘었습니다') }, t('새 내용')) : null,
      h('button.icon-btn.sm', { title: t('더 보기'), onclick: (e) => menu(e, [
        { label: it.bridge ? t('세션 열기') : t('가져와 열기'), icon: 'ext', fn: () => openItem(it) },
        { label: t('이 세션 처음부터 다시 분석'), icon: 'refresh', fn: () => refresh({ sid: it.sid, fresh: true }) },
        { label: t('Claude로 이 세션 다시 분석'), icon: 'sparkle', fn: () => refresh({ sid: it.sid, fresh: true, engine: 'claude' }) },
      ]) }, icon('more'))),
    st.topic || st.goal ? h('div.dg-goal', st.topic ? h('b', st.topic) : null, st.goal ? h('span', st.goal) : null) : null,
    st.now ? h('p.dg-now', st.now) : (!it.state ? h('p.dg-now.faint', t('아직 분석하지 않았습니다.')) : null),
    pend.length ? h('div.dg-dec.live', h('h5', icon('bell'), t('지금 떠 있는 질문 카드')), h('ul', pend.map((p) => h('li', p.text)))) : null,
    decs.length ? h('div.dg-dec', h('h5', icon('question'), t('내가 정할 것')),
      h('ul', decs.map((x) => h('li', h('span.q', x.q),
        (x.options || []).length ? h('span.opts', x.options.map((o) => h('span.opt', o))) : null,
        x.why ? h('span.why', x.why) : null)))) : null,
    (st.next || []).length ? h('div.dg-list', h('h5', t('남은 일')), h('ol', st.next.map((x) => h('li', x)))) : null,
    (st.issues || []).length ? h('div.dg-list.issues', h('h5', icon('alert'), t('알아 둘 것')), h('ul', st.issues.map((x) => h('li', x)))) : null,
    (it.done || []).length ? h('div.dg-list.done',
      h('h5', { onclick: () => { LS.set('digest.done.' + it.sid, !doneOpen); render(); } }, icon(doneOpen ? 'down' : 'chev'), t('{0} 끝낸 일 {1}', RANGE_KO[D.data.range], it.done.length)),
      doneOpen ? h('ul', it.done.map((x) => h('li', x.t, h('span.faint', ' ' + clock(x.at))))) : null) : null,
    it.updated ? h('div.dg-foot', t('{0} · {1} 분석', ENG_TAG(it.engine), ago(it.updated))) : null);
}

// ======================================================================== 프로젝트별 한눈에(12-15)
// 동시에 여러 프로젝트를 돌리다 돌아왔을 때: 프로젝트마다 가장 최근에 움직인 세션을 중심으로
// 「지금 어디까지 · 내가 정할 것 · 다음」을 한 화면에. 맨 위 표 한 줄 = 프로젝트 하나, 가장 최근 프로젝트는 펼쳐서.
const G_KO = { ...ST_KO, new: t('분석 전') };
const G_ORDER = { waiting: 0, blocked: 1, doing: 2, new: 3, done: 4 };

function projGroups(d) {
  const by = new Map();
  for (const it of d.items) {
    const k = it.pid || 'n:' + (it.project || it.cwd || '?');
    if (!by.has(k)) by.set(k, { key: k, name: it.project || t('(폴더 없음)'), items: [] });
    by.get(k).items.push(it);
  }
  const gs = [...by.values()];
  for (const g of gs) {
    g.items.sort((a, b) => (b.last_ts || 0) - (a.last_ts || 0));
    g.main = g.items[0];                                             // 가장 최근에 움직인 세션
    g.last = g.main.last_ts || 0;
    g.worst = g.items.map(groupOf).sort((a, b) => G_ORDER[a] - G_ORDER[b])[0];   // 프로젝트에서 가장 급한 상태
    g.decisions = g.items.reduce((n, it) => n + ((it.state || {}).decisions || []).length + ((it.live || {}).pending || []).length, 0);
    g.fresh = g.items.filter((it) => (it.last_ts || 0) > D.seenPrev).length;
  }
  gs.sort((a, b) => b.last - a.last);
  return gs;
}

function glanceEls(d) {
  const gs = projGroups(d);
  const fresh = gs.reduce((n, g) => n + g.fresh, 0);
  const out = [];
  if (D.seenPrev) out.push(h('div.gl-away', icon('clock'),
    h('span', t('지난번에 본 때({0}) 이후 ', ago(D.seenPrev)), h('b', tn(fresh, '{0}개 세션', '{0} session', '{0} sessions')), L('이 움직였습니다', fresh === 1 ? ' has moved' : ' have moved'), fresh ? t(' — 「새로 움직임」 표시') : '')));
  // 한 줄 = 프로젝트 하나
  out.push(h('div.gl-table',
    h('div.gl-row.hd', h('span', t('프로젝트')), h('span', t('상태')), h('span', t('가장 최근 세션 — 지금')), h('span.r', t('정할 것')), h('span.r', t('마지막'))),
    gs.map((g) => {
      const st = g.main.state || {};
      return h('div.gl-row' + (g.fresh ? '.fresh' : ''), { onclick: () => { const el = D.page.body.querySelector(`[data-gk="${CSS.escape(g.key)}"]`); if (el) { el.classList.add('open'); el.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }, title: t('아래 카드로') },
        h('span.pn', g.name, g.items.length > 1 ? h('i', ` ${g.items.length}`) : null),
        h('span.gst', h('i.dg-dot.st-' + g.worst), G_KO[g.worst]),
        h('span.now', h('b', st.topic || g.main.title), st.now ? ' — ' + st.now : ''),
        h('span.r' + (g.decisions ? '.bad' : '.faint'), g.decisions ? String(g.decisions) : '–'),
        h('span.r.faint', ago(g.last)));
    })));
  gs.forEach((g, i) => out.push(projCard(g, i === 0)));
  return out;
}

function projCard(g, lead) {
  const it = g.main, st = it.state || {};
  const open = lead || LS.get('digest.gl.' + g.key, false);
  const others = g.items.slice(1);
  const decs = st.decisions || [];
  const pend = ((it.live || {}).pending || []);
  const body = open ? [
    st.topic || st.goal ? h('div.dg-goal', st.topic ? h('b', st.topic) : null, st.goal ? h('span', st.goal) : null) : null,
    st.now ? h('p.dg-now', st.now) : h('p.dg-now.faint', it.state ? '' : t('아직 분석하지 않았습니다 — 새로 고침을 누르면 읽습니다.')),
    pend.length ? h('div.dg-dec.live', h('h5', icon('bell'), t('지금 떠 있는 카드')), h('ul', pend.map((p) => h('li', p.text)))) : null,
    decs.length ? h('div.dg-dec', h('h5', icon('question'), t('내가 정할 것')),
      h('ul', decs.map((x) => h('li', h('span.q', x.q), (x.options || []).length ? h('span.opts', x.options.map((o) => h('span.opt', o))) : null, x.why ? h('span.why', x.why) : null)))) : null,
    (it.done || []).length ? h('div.dg-list.done', h('h5', t('최근 끝낸 일')), h('ul', it.done.slice(-4).map((x) => h('li', x.t, h('span.faint', ' ' + clock(x.at)))))) : null,
    (st.next || []).length ? h('div.dg-list', h('h5', t('다음')), h('ol', st.next.slice(0, 4).map((x) => h('li', x)))) : null,
    (st.issues || []).length ? h('div.dg-list.issues', h('h5', icon('alert'), t('알아 둘 것')), h('ul', st.issues.map((x) => h('li', x)))) : null,
  ] : [st.now ? h('p.dg-now.clip', st.now) : null];
  return h('section.gl-card.g-' + g.worst + (open ? '.open' : '') + (lead ? '.lead' : ''), { dataset: { gk: g.key } },
    h('div.gl-band', {
      onclick: lead ? null : () => { LS.set('digest.gl.' + g.key, !open); render(); }, title: lead ? t('가장 최근에 움직인 프로젝트') : (open ? t('접기') : t('펼치기')),
    },
      lead ? h('span.chip.accent', t('가장 최근')) : icon(open ? 'down' : 'chev'),
      h('b.pn', g.name), h('span.gst', h('i.dg-dot.st-' + g.worst), G_KO[g.worst]),
      g.decisions ? h('span.chip.bad', t('정할 것 {0}', g.decisions)) : null,
      g.fresh ? h('span.chip.fresh', t('새로 움직임')) : null,
      h('span.grow'), h('span.faint', ago(g.last))),
    h('div.gl-main',
      h('div.dg-card-h',
        h('i.dg-dot.st-' + groupOf(it)),
        h('div.ttl', { onclick: () => openItem(it), title: t('세션 열기') }, h('b', it.title), h('span.sub', ago(it.last_ts), engineChip(it))),
        liveBadge(it), it.stale ? h('span.chip.fresh', { title: t('분석 뒤에 대화가 더 늘었습니다') }, t('새 내용')) : null),
      ...body),
    others.length ? h('div.gl-others', h('h5', t('같은 프로젝트의 다른 세션 {0}', others.length)),
      others.map((o) => {
        const os = o.state || {}, og = groupOf(o);
        return h('div.gl-o', { onclick: () => openItem(o), title: (os.now || '') + '\n' + t('— 눌러서 세션 열기') },
          h('i.dg-dot.st-' + og), h('span.t', os.topic || o.title), h('span.n', os.now || ''),
          (os.decisions || []).length ? h('span.chip.bad', t('정할 것 {0}', os.decisions.length)) : null,
          liveBadge(o), (o.last_ts || 0) > D.seenPrev ? h('span.chip.fresh', t('새')) : null, h('span.faint', ago(o.last_ts)));
      })) : null);
}

async function openItem(it) {
  if (!it) return;
  if (it.bridge) { A.open(it.sid); return; }
  try {
    await api('/api/sessions/import', { sid: it.sid });
    await A.reload();
    A.open(it.sid);
  } catch (e) { toastErr(e); }
}
