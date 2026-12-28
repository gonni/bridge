// 가운데: 세션 대화 화면(기록 + 실시간 흐름 + 권한·질문·계획 카드 + 입력창), 첫 화면, 새 세션 초안
import { h, icon, api, ago, clock, dur, tok, toast, toastErr, confirmDlg, promptDlg, lightbox, uuid, LS, $, U } from './util.js';
import { renderMd, setMd, splitAttachments } from './markdown.js';
import { toolCard, partialTool, thinkingEl, setCwd, rel, lineDiff, diffView } from './blocks.js';
import { S, on, emit, watch, runState, project, engine, engineKind, engineModel, engineName, engineChip, cleanModel, llmPaused } from './state.js';
import { Composer, dropZone, modeLabel, modelShort, modelLabel, engineModelLabel, CONTINUE_TEXT } from './composer.js';
import { sessMenu, markCurrent } from './sidebar.js';
import { ctxMeter, sessionUsage } from './usage.js';
import { openSummary } from './sumup.js';
import { openDecide } from './decide.js';
import { initNotices, bell } from './notices.js';
import { sessionChip } from './tasks.js';
import { schedChip, resumeBar, resumeBtn, schedDialog, pendingOf } from './sched.js';
import { cpMark, pickBar, autopickEl } from './rewind.js';
import { t, tn, L } from './i18n.js';

let A;
let main, headEl, statusEl, bodyEl, queueEl, schedBarEl, composer;
let V = null;   // 지금 보는 화면 {sid|draft|home, …}

export function initChat(actions) {
  A = actions;
  main = $('#main');
  headEl = h('div.head');
  statusEl = h('div.statusbar', { hidden: true });
  bodyEl = h('div.convo-wrap');
  queueEl = h('div.queue-area');
  schedBarEl = h('div.sched-bar-wrap', { hidden: true });   // 예약 지시 · 한도에 걸려 멈춤(sched.js resumeBar)
  composer = new Composer({ onSend: send, onStop: stop, onOpt: setOpt, onDecide: () => decide() });
  const noticeEl = initNotices({ open: (sid) => A.open(sid) });     // 다른 세션 알림 막대 — 머리줄 바로 아래(notices.js)
  main.replaceChildren(headEl, noticeEl, statusEl, bodyEl, queueEl, schedBarEl, composer.el);
  dropZone(main, (files) => { if (V && (V.sid || V.draft)) composer.addFiles(files); else toast(t('먼저 세션을 열거나 새로 만드세요'), { err: true }); });
  // 화면 밖에 떨어뜨려도 브라우저가 파일을 열지 않게
  addEventListener('dragover', (e) => e.preventDefault());
  addEventListener('drop', (e) => e.preventDefault());

  on('sev', onEvent);
  on('sess', ({ sid, sess }) => {
    if (V && V.sid === sid) {
      V.sess = sess;
      renderHead(); renderStatus(); syncComposer(); checkQueue();
    }
  });
  on('resync', () => { if (V && V.sid) openSession(V.sid); });
  on('models', () => { if (V && (V.sid || V.draft)) { syncComposer(); renderHead(); } });
  on('state', () => {
    if (V && V.home) showHome();
    else if (V && V.sid) { const s = S.sessions.get(V.sid); if (!s) A.home(); else { V.sess = s; renderHead(); } }
  });
  on('gpu', () => { if (V && (V.sid || V.draft)) syncNote(); });
  on('tasksBoard', () => { if (V && V.sid && V.sess) renderHead(); });
  on('sched', () => { if (V && V.sid && V.sess) { renderHead(); syncSched(); } });   // 예약 지시 칩·막대
  on('rate', () => syncSched());     // 한도 80% 넘으면 「한도 풀리면 이어 하기」 단추
  setInterval(tick, 1000);
  setInterval(() => { if (!document.hidden) syncSched(); }, 60000);   // 막대의 「n분 뒤」를 새로
}

const mdCtx = { onPath: (p) => A.openPath(p) };

// ======================================================================== 화면 틀

function leavePage() {
  if (V && V.page && V.onLeave) { try { V.onLeave(); } catch { } }
}

/** 대화가 아닌 화면(업무 지도 등)을 가운데에: 머리줄 도구·본문을 그대로 붙인다 */
export function showPage({ title, crumbs, tools, body, onLeave }) {
  if (!(V && V.page && V.body === body)) leavePage();
  S.cur = null;
  S.draft = null;
  markCurrent();
  V = { page: true, title, crumbs, tools, body, onLeave };
  renderHead();
  statusEl.hidden = true;
  queueEl.replaceChildren();
  composer.el.hidden = true;
  if (body.parentNode !== bodyEl) bodyEl.replaceChildren(body);
  emit('cur', null);
}

function newView(o) {
  leavePage();
  const inner = h('div.convo-inner');
  const ask = h('div.convo-inner', { style: { marginTop: '10px' } });
  const convo = h('div.convo', inner, ask);
  const toBtm = h('button.btn.small.to-bottom', { hidden: true, onclick: () => scrollBottom(true) }, icon('down'), t('맨 아래로'));
  const qpin = h('div.qpin', { hidden: true });
  convo.addEventListener('scroll', () => {
    if (!V || V.convo !== convo) return;
    V.stick = convo.scrollHeight - convo.scrollTop - convo.clientHeight < 140;
    toBtm.hidden = V.stick;
    if (convo.scrollTop < 200 && V.hasMore && !V.loadingMore) loadMore();
    pinSoon();
  });
  bodyEl.replaceChildren(convo, toBtm, qpin);
  queueEl.replaceChildren();
  V = { ...o, inner, ask, convo, toBtm, qpin, cards: new Map(), parts: new Map(), uuids: new Set(), midTypes: new Set(), asks: new Map(), queued: [], buf: [], stick: true, base: 0, commands: [], init: {} };
  return V;
}

// ---------- 지금 보고 있는 응답의 질의를 위에 고정(12-10 사용자 「현재 확인 중인 응답의 질의를 상단에 표시」)
let pinRaf = 0;
function pinSoon() { if (!pinRaf) pinRaf = requestAnimationFrame(() => { pinRaf = 0; updatePin(); }); }
function userEls() { return V && V.inner ? [...V.inner.querySelectorAll(':scope > .msg-user')] : []; }
function updatePin() {
  if (!V || !V.convo || !V.qpin) return;
  const top = V.convo.getBoundingClientRect().top;
  const us = userEls();
  let i = -1;
  for (let k = us.length - 1; k >= 0; k--) { if (us[k].getBoundingClientRect().top - top <= 12) { i = k; break; } }
  const el = us[i];
  // 그 질의가 아직 화면에 보이면(아래쪽 끝이 위에서 48px 안쪽) 띠가 필요 없다
  if (!el || el.getBoundingClientRect().bottom - top > 48) { V.qpin.hidden = true; V.pinIdx = -1; return; }
  if (V.pinIdx === i && !V.qpin.hidden) return;
  V.pinIdx = i;
  const txt = (el.querySelector('.bubble')?.textContent || '').trim() || (el.querySelector('.imgs') ? t('(그림)') : t('(첨부)'));
  const when = el.querySelector('.meta')?.textContent || '';
  const go = (k) => { const u = us[k]; if (u) V.convo.scrollTop += u.getBoundingClientRect().top - top - 10; };
  const long = txt.length > 140 || txt.split('\n').filter((l) => l.trim()).length > 2;
  const mode = long ? LS.get('qpinMode', 'sum') : 'raw';
  const setMode = (m) => { LS.set('qpinMode', m); V.pinIdx = -1; updatePin(); };
  V.qpin.replaceChildren(h('div.qpin-card' + (mode === 'full' ? '.full' : ''),
    h('span.qpin-n', { title: t('이 응답을 부른 질의') }, t('질의 {0}/{1}', i + 1, us.length)),
    qpinBody(txt, mode, () => go(i)),
    long ? h('div.seg.qpin-seg',
      h('button' + (mode === 'sum' ? '.on' : ''), { title: t('로컬 모델이 줄인 요점'), onclick: () => { QASK.add(txt); setMode('sum'); } }, t('요약')),
      h('button' + (mode === 'full' ? '.on' : ''), { title: t('질의 전체(길면 안에서 스크롤)'), onclick: () => setMode('full') }, L('전체', 'Full'))) : null,
    when ? h('span.qpin-t', when) : null,
    h('button.icon-btn.sm', { title: t('앞 질의'), disabled: i <= 0 ? true : null, onclick: () => go(i - 1) }, icon('chev')),
    h('button.icon-btn.sm', { title: t('다음 질의'), disabled: i >= us.length - 1 ? true : null, onclick: () => go(i + 1) }, icon('chev'))));
  V.qpin.hidden = false;
}

// 긴 질의: 「요약」 = 로컬 모델이 줄인 요점(서버 /api/qsum, 같은 글은 저장해 둔 것), 「전체」 = 원문 전부
const kofixOn = () => (S.helper.kofix ?? S.helper.mode === 'llm');   // 한국어 정제에 쓸 로컬 모델을 정해 두었나
const QS = new Map();   // 원문 → {sum} | {err, t} | {busy}
const QASK = new Set();  // 자동 갱신이 꺼져 있을 때 「요약」을 눌러 직접 부탁한 질의
const llmDown = () => llmPaused('qsum');   // 긴 질의 요약에 정한 로컬 모델이 꺼져 있음
on('llm', () => { if (V && V.qpin) { V.pinIdx = -1; updatePin(); } });   // 로컬 모델이 다시 켜지면 띠를 다시 그려 요약을 부른다
const cleanQ = (s) => s.split('\n').map((l) => l.trim()).filter((l) => l && !/^[-=_*]{3,}$/.test(l)).join(' · ').replace(/\s+/g, ' ');
function qpinBody(txt, mode, onGo) {
  const q = (kids, cls = '') => h('div.qpin-q' + cls, { title: t('눌러서 그 질의로'), onclick: onGo }, kids);
  if (mode === 'raw') return q(txt);
  if (mode === 'full') return q(txt, '.full');
  const hit = QS.get(txt);
  if (hit && hit.sum) {
    const s = hit.sum;
    return q([s.title ? h('b.qpin-st', s.title) : null, s.points && s.points.length ? h('ul.qpin-pts', s.points.map((p) => h('li', p))) : null], '.sum');
  }
  const prev = cleanQ(txt);
  const autoOff = S.settings && S.settings.auto_refresh === false && !QASK.has(txt);
  if (autoOff || (llmDown() && !hit)) {    // 부르지 않고 앞부분만 — 무엇을 하면 되는지 알린다
    return q([h('span.qpin-prev', prev), h('span.qpin-note', autoOff ? t(' (자동 요약 꺼짐 — 「요약」을 누르면 이 질의만)') : t(' (로컬 모델 꺼짐 — 켜지면 요약)'))], '.sum');
  }
  if (!hit || (hit.err && Date.now() - hit.t > 60000)) {
    QS.set(txt, { busy: true });
    api('/api/qsum', { text: txt }).then((r) => { QS.set(txt, r.summary ? { sum: r.summary } : { err: t('빈 답'), t: Date.now() }); })
      .catch((e) => QS.set(txt, { err: e.message, t: Date.now() }))
      .finally(() => { if (V) { V.pinIdx = -1; updatePin(); } });
  }
  const st = QS.get(txt);
  return q([h('span.qpin-prev', prev), st && st.err ? h('span.qpin-note', t(' (요약 못 함 — 「전체」로 보기)')) : h('span.qpin-note', h('span.spin'), t(' 요약 중'))], '.sum');
}

function scrollBottom(force) {
  if (!V || !V.convo) return;
  if (force || V.stick) {
    V.stick = true;
    V.toBtm.hidden = true;
    requestAnimationFrame(() => { if (V && V.convo) V.convo.scrollTop = V.convo.scrollHeight; });
  }
}

// ======================================================================== 첫 화면

export function showHome() {
  leavePage();
  S.cur = null;
  S.draft = null;
  markCurrent();
  V = { home: true };
  renderHead();
  statusEl.hidden = true;
  queueEl.replaceChildren();
  composer.el.hidden = true;
  const qa = (ic, ttl, s, fn) => h('button.qa', { onclick: fn }, h('b', icon(ic), ttl), h('span', s));
  const recent = [...S.sessions.values()].filter((s) => !s.archived).sort((a, b) => (b.updated || 0) - (a.updated || 0)).slice(0, 8);
  const busy = [...S.sessions.values()].filter((s) => ['busy', 'ask'].includes(runState(s)));
  bodyEl.replaceChildren(h('div.empty', { style: { position: 'absolute', inset: '0' } }, h('div.empty-card',
    h('h2', t('무엇을 할까요?')),
    h('p.lead', busy.length ? tn(busy.length, '지금 {0}개 세션이 작업 중입니다.', '{0} session is working right now.', '{0} sessions are working right now.') : t('{0} 가운데 골라 프로젝트 폴더에서 바로 작업합니다.', (S.engines || []).filter((e) => e.ok !== false).map((e) => e.label).join(' · ') || 'Claude')),
    h('div.qa-grid',
      qa('plus', t('새 세션'), S.projects.length ? t('프로젝트를 골라 대화를 시작') : t('먼저 프로젝트 폴더를 추가하세요'), (e) => S.projects.length ? A.pickProject(e) : A.newProject()),
      qa('folder', t('프로젝트 추가'), t('Mac의 작업 폴더를 묶음으로 등록'), () => A.newProject()),
      qa('inbox', t('기존 세션 가져오기'), t('데스크톱 앱·터미널에서 하던 대화 이어 하기'), () => A.importSessions()),
      qa('list', t('오늘의 진행 현황'), t('세션마다 어디까지 왔고 내가 무엇을 정해야 하는지'), () => A.openDigest()),
      qa('plug', t('MCP 서버'), t('세션에 붙는 바깥 도구 — 등록·연결 시험·도구 목록'), () => A.openMcp()),
      qa('map', t('업무 지도'), t('업무 그래프 · 대화 연결 · 자동 동기화'), () => A.openTasks(null)),
      S.gpuOn ? qa('gpu', t('{0} 상태', S.gpuName), t('GPU 사용률과 돌고 있는 작업 보기'), () => A.openPanel('gpu'))
        : qa('gear', t('환경 설정'), t('대화 모델 · 자동 정리 모델 · GPU 등록'), () => A.envSetup()),
      qa('term', t('터미널'), t('프로젝트 폴더에서 셸 열기'), (e) => S.projects.length ? A.pickProject(e, (pid) => A.openTerminal(pid)) : A.newProject())),
    recent.length ? h('div.recent-list', h('h3', t('최근 세션')),
      recent.map((s) => h('div.sess', { onclick: () => A.open(s.id) },
        h('span.st', h('span.st-dot.' + runState(s))),
        h('div.body', h('div.t', s.title || t('새 세션')),
          h('div.sub', engineChip(s), h('span.ell', (project(s.project) || {}).name || ''), h('span.faint', { style: { marginLeft: 'auto' } }, ago(s.updated))))))) : null)));
}

// ======================================================================== 새 세션 초안

export function openDraft(pid, opts = {}) {
  const p = project(pid);
  if (!p) { A.home(); return; }
  const d = p.defaults || {};
  const st = S.settings || {};
  S.draft = {
    id: uuid(), project: pid,
    backend: opts.backend || d.backend || st.default_backend || 'claude',
    model: d.model != null && d.model !== '' ? d.model : (st.default_model || ''),
    mode: d.mode || st.default_mode || 'bypassPermissions',
    effort: d.effort || st.default_effort || '',
    worktree: false,
  };
  S.draft.model = cleanModel(S.draft.backend, S.draft.model);   // 기본 모델이 이 엔진의 것이 아니면 엔진 기본으로
  S.cur = null;
  markCurrent();
  newView({ draft: true, pid });
  setCwd(p.path);
  const wt = h('input', { type: 'checkbox', onchange: (e) => { S.draft.worktree = e.target.checked; } });
  V.inner.appendChild(h('div.draft-intro',
    h('h2', p.name),
    h('div.path', p.path),
    h('p', t('첫 메시지를 보내면 세션이 시작됩니다. 파일은 아래 입력창에 끌어 놓으세요.')),
    h('label.check', { style: { justifyContent: 'center', marginTop: '10px' } }, wt, t('따로 떨어진 git worktree에서 작업 (--worktree)'))));
  renderHead();
  renderStatus();
  syncComposer();
  composer.focus();
}

// ======================================================================== 세션 열기

export async function openSession(sid) {
  const s = S.sessions.get(sid);
  if (!s) { A.home(); return; }
  S.cur = sid;
  S.draft = null;
  markCurrent();
  emit('cur', sid);
  const v = newView({ sid, sess: s, loading: true });
  const p = project(s.project);
  setCwd(s.cwd || (p && p.path) || '');
  v.inner.appendChild(h('div.empty-s', { style: { textAlign: 'center' } }, h('span.spin'), t(' 대화를 불러오는 중…')));
  renderHead();
  renderStatus();
  syncComposer();
  let wseq = 0;
  try { wseq = await watch(sid); } catch { }
  let hist;
  const kofixP = s.backend === 'qwen' && kofixOn() ? api(`/api/sessions/${sid}/kofix`).catch(() => ({})) : null;   // 정제해 둔 답
  try { hist = await api(`/api/sessions/${sid}/history`); }
  catch (e) {
    if (V !== v) return;
    v.inner.replaceChildren(h('div.msg-note.error', t('불러오지 못했습니다: ') + e.message));
    v.loading = false;
    return;
  }
  if (V !== v) return;
  v.loading = false;
  linkImgs(sid, hist.messages);
  if (hist.session) { v.sess = hist.session; S.sessions.set(sid, hist.session); }
  if (v.sess.cwd) setCwd(v.sess.cwd);
  const live = hist.live;
  v.base = live ? live.seq : wseq;
  v.start = hist.start || 0;
  v.hasMore = !!hist.has_more;
  v.elsewhere = !!hist.elsewhere;
  if (live) {
    v.commands = live.commands || [];
    v.init = live.init || {};
    if (v.commands.length) { S.commands = v.commands; LS.set('commands', v.commands); }
  }
  v.kofix = kofixP ? await kofixP : null;
  if (V !== v) return;
  v.inner.replaceChildren();
  if (v.hasMore) v.inner.appendChild(moreBtn());
  setCps(hist.cps);
  for (const m of hist.messages || []) applyMsg(m, v.inner);
  askAgain();
  if (!(hist.messages || []).length) {
    v.inner.appendChild(h('div.draft-intro', h('h2', v.sess.title || t('새 세션')), h('div.path', v.sess.cwd || ''),
      h('p', hist.found ? t('보여 줄 메시지가 없습니다.') : t('아직 대화가 없습니다. 첫 메시지를 보내세요.'))));
  }
  if (live) {
    for (const pt of live.partial || []) {
      // 이미 기록(대화 파일)에 들어간 블록은 다시 「준비 중」으로 그리지 않는다
      if (pt.ptu || (pt.done && v.midTypes.has(pt.mid + ':' + pt.type))) continue;
      makePart(pt.mid, pt.idx, pt.type, pt.name, pt.text || '', pt.n || 0, pt.id);
    }
    for (const q of live.pending || []) addAsk(q);
    if (live.queued > 0) queueEl.appendChild(h('div.qlabel', tn(live.queued, '보낸 메시지 {0}개가 차례를 기다립니다', '{0} sent message is waiting its turn', '{0} sent messages are waiting their turn')));
  }
  const buf = v.buf;
  v.buf = [];
  for (const ev of buf) apply(ev);
  renderHead();
  renderStatus();
  syncComposer();
  scrollBottom(true);
  setTimeout(() => { scrollBottom(); pinSoon(); }, 60);    // 그림이 늦게 그려져 높이가 바뀌는 것 보정
  composer.focus();
}

// 기록 응답의 그림은 열쇠(ref)만 온다(server/transcript.py norm_image) → 따로 받는 주소로. 브라우저가 캐시한다.
function linkImgs(sid, msgs) {
  const fix = (b) => { if (b && b.type === 'image' && b.ref && !b.src) b.src = U(`/api/sessions/${sid}/img/${b.ref}`); };
  for (const m of msgs || []) for (const b of m.blocks || []) {
    fix(b);
    if (b.type === 'tool_result') for (const c of b.content || []) fix(c);
  }
  return msgs;
}

function moreBtn() {
  return h('button.btn.small.more-hist', { onclick: loadMore }, icon('clock'), t('이전 대화 더 보기'));
}

async function loadMore() {
  const v = V;
  if (!v || !v.sid || !v.hasMore || v.loadingMore) return;
  v.loadingMore = true;
  try {
    const hist = await api(`/api/sessions/${v.sid}/history?before=${v.start}`);
    if (V !== v) return;
    linkImgs(v.sid, hist.messages);
    const tmp = h('div');
    for (const m of hist.messages || []) applyMsg(m, tmp, true);
    const btn = v.inner.querySelector('.more-hist');
    if (btn) btn.remove();
    const oldH = v.convo.scrollHeight, oldT = v.convo.scrollTop;
    const first = v.inner.firstChild;
    while (tmp.firstChild) v.inner.insertBefore(tmp.firstChild, first);
    v.start = hist.start || 0;
    v.hasMore = !!hist.has_more;
    if (v.hasMore) v.inner.insertBefore(moreBtn(), v.inner.firstChild);
    v.convo.scrollTop = oldT + (v.convo.scrollHeight - oldH);
  } catch (e) { toastErr(e); }
  finally { v.loadingMore = false; }
}

// ======================================================================== 사건 적용

function onEvent(ev) {
  if (!V || ev.sid !== V.sid) return;
  if (V.loading) { V.buf.push(ev); return; }
  apply(ev);
}

function apply(ev) {
  try { apply1(ev); } catch (e) { console.error('사건 적용 실패', e, ev); }   // i18n-ok 콘솔 기록
}

function apply1(ev) {
  const old = ev.seq && ev.seq <= V.base;   // 이미 기록·스냅숏에 들어 있는 사건
  switch (ev.t) {
    case 'msg': applyMsg(ev.msg, V.inner); break;
    case 'blk': if (!old && !ev.ptu) makePart(ev.mid, ev.idx, ev.type, ev.name, '', 0, ev.id); break;
    case 'd': if (!old) deltaPart(ev); break;
    case 'think': {
      const p = [...V.parts.values()].reverse().find((x) => x.type === 'thinking');
      if (p && ev.n) p.th.setLabel(t('생각 중… {0} 토큰', tok(ev.n)));
      break;
    }
    case 'perm': addAsk(ev.req); break;
    case 'cp': if (!old) { setCps(ev.cps); for (const c of V.cps) if (!V.marks.has(c.id) && c.ts * 1000 > Date.now() - 60000) addMark(c, V.inner); } break;
    case 'rewound': if (!old) { if (ev.to && ev.to !== V.sid) A.open(ev.to); else openSession(V.sid); } break;
    case 'perm_done': doneAsk(ev.rid, ev.behavior); break;
    case 'perm_auto': if (!old) V.inner.appendChild(h('div.msg-note.info', { title: t('CLI의 안전 확인을 Bridge가 대신 허용했습니다(설정에서 끌 수 있음)') }, icon('shield'), t('자동 허용 · ') + (ev.why || ''))); break;
    case 'result': if (!old) addResult(ev); break;
    case 'note': if (!old) V.inner.appendChild(h('div.msg-note.' + (ev.level === 'error' ? 'error' : 'warn'), icon('alert'), ev.text)); break;
    case 'init': V.init = ev.init || {}; renderHead(); syncComposer(); break;
    case 'commands':
      V.commands = ev.commands || [];
      if (V.commands.length) { S.commands = V.commands; LS.set('commands', V.commands); }
      syncComposer();
      break;
    case 'partial_clear': clearParts(); break;
    case 'deep':   // 울트라 갈래를 멈춰 메시지를 보내지 않음
      if (!old && ev.op === 'cancel') for (const el of V.queued) { const m = el.querySelector('.meta'); if (m) m.textContent = ULTRA_STOPPED; }
      break;
  }
  scrollBottom();
}

// ---------- 메시지 ----------

const ULTRA_STOPPED = t('울트라 분석을 멈춰 보내지 않았습니다');

function group(target) {
  const last = target.lastElementChild;
  if (last && last.classList.contains('msg-asst')) return last;
  const g = h('div.msg-asst');
  target.appendChild(g);
  return g;
}

function applyMsg(m, target, older) {
  // 메시지 하나가 그리다 실패해도 나머지 대화는 보이게
  try { applyMsg1(m, target, older); }
  catch (e) {
    console.error('메시지 그리기 실패', e, m);   // i18n-ok 콘솔 기록
    target.appendChild(h('div.msg-note.warn', icon('alert'), t('이 메시지를 그리지 못했습니다: ') + e.message));
  }
}

// ---------- 되돌릴 지점(rewind.js) ----------

function setCps(cps) { V.cps = cps || []; V.marks = V.marks || new Set(); }
function addMark(c, target) {
  V.marks.add(c.id);
  const el = cpMark(V.sid, c);
  if (el) target.appendChild(el);
}
/** 페르소나가 답한 질문 카드로 되돌렸으면 그 질문을 다시 띄운다 — 고른 답은 메시지로 보낸다(카드 자체는 이미 지나간 요청) */
function askAgain() {
  const w = V.sess && V.sess.rewind_ask;
  if (w && w.input) addAsk({ rid: 'again-' + w.cp, kind: 'question', input: w.input, again: true });
}

function applyMsg1(m, target, older) {
  if (!m) return;
  if (m.uuid) {
    if (V.uuids.has(m.uuid)) return;
    V.uuids.add(m.uuid);
  }
  if (m.role === 'assistant') {
    if (m.ptu) {   // 하위 에이전트의 걸음 → 부모 카드에 한 줄씩
      const card = V.cards.get(m.ptu);
      if (card) for (const b of m.blocks) if (b.type === 'tool_use') card.addSub(b);
      return;
    }
    for (const b of m.blocks) {
      if (m.mid) V.midTypes.add(m.mid + ':' + b.type);
      const el = asstBlock(b);
      const pt = older ? null : takePart(m.mid, b.type);
      if (pt) { if (el) pt.el.replaceWith(el); else pt.el.remove(); }
      else if (el) group(target).appendChild(el);
    }
    if (!older) unstream();
    for (const c of V.cps || []) if (c.at === m.uuid && !V.marks.has(c.id)) addMark(c, target);
    return;
  }
  if (m.role === 'user') {
    if (m.ptu) return;
    const results = m.blocks.filter((b) => b.type === 'tool_result');
    if (results.length && results.length === m.blocks.length) {
      for (const b of results) { const c = V.cards.get(b.tool_use_id); if (c) c.setResult(b); }
      return;
    }
    if (m.echo && !older) popQueued();
    const el = userEl(m);
    if (el) target.appendChild(el);
    return;
  }
  if (m.role === 'system') {
    const tx = (m.blocks[0] || {}).text || '';
    if (m.kind === 'compact') target.appendChild(h('div.msg-note', h('span.line'), icon('archive'), tx, h('span.line')));
    else if (m.kind === 'error') target.appendChild(h('div.msg-note.error', tx));
    else if (m.kind === 'command_output') target.appendChild(h('div.out-pre', { style: { alignSelf: 'stretch' } }, cleanOut(tx)));
  }
}

function asstBlock(b) {
  if (b.type === 'text') {
    if (!b.text || !b.text.trim()) return null;
    const md = renderMd(b.text, mdCtx);
    return V && V.sess && V.sess.backend === 'qwen' && kofixOn() && foreignCount(b.text) ? kofixWrap(b.text, md) : md;
  }
  if (b.type === 'thinking') return b.text && b.text.trim() ? thinkingEl(b.text, false).el : null;
  if (b.type === 'tool_use') {
    if (V.cards.has(b.id)) return null;
    const c = toolCard(b, mdCtx);
    V.cards.set(b.id, c);
    return c.el;
  }
  if (b.type === 'image') return b.src ? h('img', { src: b.src, loading: 'lazy', style: { maxWidth: '100%', borderRadius: '8px', cursor: 'zoom-in' }, onclick: () => lightbox(b.src) }) : null;
  return null;
}

// ---------- 한국어 정제(Qwen 답에 섞인 한자·가나 등 → 한국어, server/kofix.py) ----------
// 코드 블록·인라인 코드·주소는 빼고 센다(서버와 같은 기준). 그리스 문자(μ·Δ)는 셈에서 뺀다.
const FOREIGN = /[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3040-\u30ff\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff\u0e00-\u0e7f\u0900-\u097f]+/g;
function foreignCount(text) {
  const prose = text.replace(/^\s*(```|~~~)[\s\S]*?^\s*\1.*$/gm, ' ').replace(/`[^`\n]+`|https?:\/\/\S+/g, ' ');
  return new Set(prose.match(FOREIGN) || []).size;
}
function kofixKey(text) {   // 서버 kofix.key 와 같은 값
  let hv = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) { hv ^= text.charCodeAt(i); hv = Math.imul(hv, 0x01000193) >>> 0; }
  return `${text.length}-${hv.toString(16).padStart(8, '0')}`;
}
function kofixWrap(text, md) {
  const key = kofixKey(text);
  const st = { fixed: null, showing: 'orig' };
  const body = h('div.kofix-body', md);
  const btn = h('button.btn.small.ghost.kofix-btn', { title: t('답에 섞인 한자·간체자·가나 등을 로컬 모델로 한국어 낱말로 바꿔 보여 줍니다(코드·주소는 그대로). 원문은 그대로 남습니다') });
  const info = h('span.kofix-info');
  const show = (which) => {
    st.showing = which;
    body.replaceChildren(renderMd(which === 'fixed' ? st.fixed.text : text, mdCtx));
    wrap.classList.toggle('fixed', which === 'fixed');
    btn.replaceChildren(icon(which === 'fixed' ? 'refresh' : 'sparkle'), which === 'fixed' ? t('원문 보기') : st.fixed ? t('정제본 보기') : t('한국어 정제'));
    info.textContent = which === 'fixed' ? t('정제됨 · 낱말 {0}개', st.fixed.found) + (st.fixed.left ? t(' · {0}개 못 고침', st.fixed.left) : '') : t('외국 문자 낱말 {0}개', foreignCount(text));
  };
  btn.addEventListener('click', async () => {
    if (st.fixed) { show(st.showing === 'fixed' ? 'orig' : 'fixed'); return; }
    btn.disabled = true;
    btn.replaceChildren(h('span.spin'), t('정제 중…'));
    try {
      st.fixed = await api(`/api/sessions/${V.sid}/kofix`, { text });
      if (V.kofix) V.kofix[key] = st.fixed;
      show('fixed');
    } catch (e) { toastErr(e); show('orig'); }
    finally { btn.disabled = false; }
  });
  const wrap = h('div.kofix', body, h('div.kofix-bar', btn, info));
  wrap.__kofix = { key, apply: (rec) => { if (!st.fixed) { st.fixed = rec; show('fixed'); } } };
  const have = V && V.kofix && V.kofix[key];
  if (have) { st.fixed = have; show('fixed'); } else show('orig');
  return wrap;
}

function cleanOut(s) {
  return (s || '').replace(/<\/?local-command-(stdout|stderr)>/g, '').replace(/\x1b\[[0-9;]*[A-Za-z]/g, '').trim() || t('(출력 없음)');
}

function userEl(m) {
  let texts = m.blocks.filter((b) => b.type === 'text').map((b) => b.text).join('\n');
  if (m.kind === 'command') {
    const name = (texts.match(/<command-name>([\s\S]*?)<\/command-name>/) || [])[1] || '';
    const args = (texts.match(/<command-args>([\s\S]*?)<\/command-args>/) || [])[1] || '';
    return h('div.msg-cmd', (name.startsWith('/') ? name : '/' + name) + (args ? ' ' + args : ''));
  }
  if (m.kind === 'command_output') return h('div.out-pre', { style: { alignSelf: 'stretch' } }, cleanOut(texts));
  if (m.kind === 'interrupted') return h('div.msg-note.warn', icon('stop'), t('사용자가 중단했습니다'));
  if (m.kind === 'compact_summary') {
    const th = thinkingEl(texts, false);
    th.setLabel(t('이전 대화 요약'));
    return th.el;
  }
  const rw = /^\s*<bridge-rewind>\[([\s\S]*?)\]<\/bridge-rewind>\n?/.exec(texts);   // 앞 지점으로 되돌린 뒤 첫 메시지 → 딱지
  if (rw) texts = texts.slice(rw[0].length);
  const auto = autopickEl(texts.replace(/^\s*<bridge-readonly(-off)?>[\s\S]*?<\/bridge-readonly(?:-off)?>\n?/, ''), m.ts);
  if (auto) return auto;
  if (/^\s*<bridge-review>/.test(texts)) {   // 심층: Bridge가 자동으로 보낸 검토 요청
    return h('details.thinking.deep-note', h('summary', icon('search'), t('심층 검토 — Bridge가 자동으로 요청함')),
      h('div.tx', texts.replace(/<\/?bridge-review>/g, '').trim()));
  }
  const ho = /^\s*<bridge-handoff from="([^"]*)" title="([^"]*)">([\s\S]*?)<\/bridge-handoff>\s*/.exec(texts);
  let raw = ho ? texts.slice(ho[0].length) : texts, drafts = '';
  const ro = /^\s*<bridge-readonly(-off)?>[\s\S]*?<\/bridge-readonly(?:-off)?>\n?/.exec(raw);   // 「검토만」 꼬리표 → 딱지
  if (ro) raw = raw.slice(ro[0].length);
  const dm = raw.match(/\n*<bridge-drafts>([\s\S]*?)<\/bridge-drafts>\s*$/);
  if (dm) { drafts = dm[1].trim(); raw = raw.slice(0, dm.index); }
  const nDrafts = (drafts.match(/^## 초안 /gm) || []).length;   // i18n-ok 서버(deep.py)가 쓴 머리글
  const sp = splitAttachments(raw);
  const files = sp.files;
  // 다른 대화 참조(@세션…): 서버가 글 뒤에 붙인 참고 자료 묶음은 떼고 딱지로만 보여 준다
  let text = sp.text;
  const refs = [];
  const rm = text.match(/\n*<bridge-session-refs>([\s\S]*?)<\/bridge-session-refs>\s*$/);
  if (rm) {
    text = text.slice(0, rm.index);
    for (const x of rm[1].matchAll(/<ref sid="([0-9a-f-]{36})" title="([^"]*)" mode="(\w+)"/g)) refs.push({ sid: x[1], title: x[2], mode: x[3] });
  }
  const imgs = m.blocks.filter((b) => b.type === 'image');
  const docs = m.blocks.filter((b) => b.type === 'document');
  const showFiles = files.filter((f) => !/^image\//.test(f.mime) || !imgs.length);
  if (!text.trim() && !imgs.length && !showFiles.length && !docs.length && !ho) return null;
  return h('div.msg-user',
    ho ? h('details.thinking.handoff-note', h('summary', icon('ext'), t('이전 대화에서 이어옴 — 「{0}」', ho[2])),
      S.sessions.has(ho[1]) ? h('button.btn.small', { style: { margin: '6px 0' }, onclick: () => A.open(ho[1]) }, t('원래 대화 열기')) : null,
      renderMd(ho[3].trim(), mdCtx)) : null,
    imgs.length ? h('div.imgs', imgs.map((b) => b.src ? h('img', { src: b.src, loading: 'lazy', onclick: () => lightbox(b.src) }) : h('span.chip', t('그림(큼)')))) : null,
    text.trim() ? h('div.bubble', text.trim()) : null,
    showFiles.length || docs.length ? attChips(showFiles, docs) : null,
    refs.length ? h('div.ref-chips', refs.map((r) => h('button.ref-chip' + (r.mode === 'error' ? '.err' : ''), {
      title: (r.mode === 'full' ? t('이 대화의 글 전체를 참고 자료로 붙여 보냄') : r.mode === 'error' ? t('참고 자료를 읽지 못했습니다') : t('이 대화의 요약을 참고 자료로 붙여 보냄')) + t('\n누르면 그 대화를 엽니다'),
      onclick: () => (S.sessions.has(r.sid) ? A.open(r.sid) : toast(t('목록에 없는 대화입니다'), { err: true })),
    }, icon('chat'), h('span.n', r.title || r.sid.slice(0, 8)), h('span.m', r.mode === 'full' ? L('전체', 'Full') : r.mode === 'error' ? t('실패') : t('요약'))))) : null,
    ro ? (ro[1] ? h('div.ro-chip.off', { title: t('「검토만」을 풀고 보낸 첫 메시지 — 이제 파일을 고칠 수 있다고 알림') }, icon('edit'), t('검토만 풀림'))
      : h('div.ro-chip', { title: t('「검토만」(읽기 전용) 방식으로 보냄 — 파일을 고치지 않고 검토 의견만') }, icon('read'), t('검토만'))) : null,
    rw ? h('div.ro-chip.off', { title: rw[1] }, icon('refresh'), t('되돌린 지점에서 이어감')) : null,
    drafts ? h('details.thinking.deep-drafts', h('summary', icon('sparkle'), t('울트라 — 갈래 초안 {0}개', nDrafts)), renderMd(drafts, mdCtx)) : null,
    h('div.meta', m.ts ? clock(m.ts) : ''));
}

function attChips(files, docs = []) {
  return h('div.att-list',
    files.map((f) => {
      const mm = (f.path || '').match(/\/uploads\/([0-9a-f-]{36})\/([^/]+)$/);
      const url = mm ? U(`/api/uploads/${mm[1]}/${encodeURIComponent(mm[2])}`) : null;
      const name = (f.name || (f.path || '').split('/').pop()).replace(/^\d{4}-\d{6}-/, '');
      return h('a.att-chip', {
        href: url || '#', target: '_blank', rel: 'noopener', title: f.path,
        onclick: (e) => { if (!url) { e.preventDefault(); return; } if (/^image\//.test(f.mime || '')) { e.preventDefault(); lightbox(url); } },
      }, icon(/^image\//.test(f.mime || '') ? 'image' : /pdf/.test(f.mime || '') ? 'read' : 'file'), h('span.n', name), f.size ? h('span.faint', f.size) : null);
    }),
    docs.map((d) => h('span.att-chip', icon('read'), h('span.n', d.title || t('문서')))));
}

// ---------- 흐르는 중인 블록 ----------

function makePart(mid, idx, type, name, text, n, id) {
  const key = mid + ':' + idx;
  if (V.parts.has(key) || (id && V.cards.has(id))) return;
  let p;
  if (type === 'text') {
    const el = h('div.md');
    p = { type, el, text: text || '' };
    if (p.text) setMd(el, p.text, mdCtx);
    group(V.inner).classList.add('streaming');
  } else if (type === 'thinking') {
    const th = thinkingEl(text || '', true);
    p = { type, el: th.el, th };
  } else if (type === 'tool_use') {
    const pt = partialTool(name || '');
    if (n) pt.setN(n);
    p = { type, el: pt.el, pt };
  } else return;
  p.mid = mid; p.idx = idx; p.key = key;
  V.parts.set(key, p);
  group(V.inner).appendChild(p.el);
}

function deltaPart(ev) {
  const p = V.parts.get(ev.mid + ':' + ev.idx);
  if (!p) return;
  if (p.type === 'tool_use') { p.pt.setN(ev.n || 0); return; }
  if (p.type === 'thinking') { p.th.add(ev.text || ''); return; }
  p.text += ev.text || '';
  if (!p.timer) p.timer = setTimeout(() => { p.timer = null; setMd(p.el, p.text, mdCtx); scrollBottom(); }, 70);
}

function takePart(mid, type) {
  let best = null;
  for (const p of V.parts.values()) if (p.mid === mid && p.type === type && (!best || p.idx < best.idx)) best = p;
  if (best) { V.parts.delete(best.key); clearTimeout(best.timer); }
  return best;
}

function unstream() {
  if ([...V.parts.values()].some((p) => p.type === 'text')) return;
  for (const g of V.inner.querySelectorAll('.msg-asst.streaming')) g.classList.remove('streaming');
}

function clearParts() {
  for (const p of V.parts.values()) { clearTimeout(p.timer); p.el.remove(); }
  V.parts.clear();
  unstream();
}

// ---------- 한 차례 끝 ----------

function addResult(ev) {
  clearParts();
  // 사용자가 방금 중단한 차례는 오류가 아니라 「중단함」으로 보인다
  const stopped = ev.is_error && V.stopAt && Date.now() - V.stopAt < 120000;
  if (stopped) { V.stopAt = 0; ev = { ...ev, is_error: false, result: '' }; }
  const bits = [icon(stopped ? 'stop' : ev.is_error ? 'alert' : 'check')];
  const add = (x) => { if (bits.length > 1) bits.push(h('span.sep')); bits.push(x); };
  if (ev.duration_ms != null) add(dur(ev.duration_ms / 1000));
  if (ev.usage && ev.usage.output_tokens) add(t('출력 {0} 토큰', tok(ev.usage.output_tokens)));
  if (ev.cost) add('$' + ev.cost.toFixed(ev.cost < 1 ? 3 : 2));
  if (stopped) add(t('중단함'));
  if (ev.is_error) add(ev.subtype === 'error_max_turns' ? t('최대 횟수 도달') : ev.subtype === 'error_during_execution' ? t('실행 중 오류') : t('오류'));
  V.inner.appendChild(h('div.turn-foot' + (ev.is_error ? '.err' : ''), bits));
  if (ev.is_error && ev.result) V.inner.appendChild(h('div.msg-note.error', ev.result));
  if (ev.denials && ev.denials.length) {
    V.inner.appendChild(h('div.msg-note.warn', icon('shield'), t('거부된 도구: ') + [...new Set(ev.denials.map((d) => d.tool_name))].join(', ')));
  }
}

// ======================================================================== 권한·질문·계획 카드

function addAsk(q) {
  if (!q || V.asks.has(q.rid)) return;
  const card = q.kind === 'question' ? questionCard(q) : q.kind === 'plan' ? planCard(q) : toolAsk(q);
  V.asks.set(q.rid, card);
  V.ask.appendChild(card);
  scrollBottom(true);
}

function doneAsk(rid) {
  const c = V.asks.get(rid);
  if (c) { c.remove(); V.asks.delete(rid); }
}

async function respond(q, body, card) {
  const btns = [...card.querySelectorAll('button')];
  btns.forEach((b) => { b.disabled = true; });
  if (q.again) {
    if (body.behavior !== 'allow') { doneAsk(q.rid); return; }
    const a = Object.entries(body.answers);
    try { await send(a.map(([k, v], i) => (a.length > 1 ? `${i + 1}. ` : '') + `${k}\n→ ${v}`).join('\n'), []); doneAsk(q.rid); }
    catch { btns.forEach((b) => { b.disabled = false; }); }
    return;
  }
  try {
    await api(`/api/sessions/${V.sid}/respond`, { rid: q.rid, ...body });
    doneAsk(q.rid);
  } catch (e) {
    toastErr(e);
    if (e.status === 409) doneAsk(q.rid);
    else btns.forEach((b) => { b.disabled = false; });
  }
}

function toolAsk(q) {
  const inp = q.input || {};
  let detail;
  if (q.tool === 'Bash') detail = h('pre', inp.command || '');
  else if (q.tool === 'Edit') detail = h('div', h('div.desc.mono', rel(inp.file_path)), diffView(lineDiff(inp.old_string, inp.new_string)));
  else if (q.tool === 'MultiEdit') detail = h('div', h('div.desc.mono', rel(inp.file_path)), (inp.edits || []).map((e) => diffView(lineDiff(e.old_string, e.new_string))));
  else if (q.tool === 'Write') detail = h('div', h('div.desc.mono', rel(inp.file_path)), h('pre', (inp.content || '').split('\n').slice(0, 80).join('\n')));
  else if (q.tool === 'WebFetch') detail = h('pre', inp.url || '');
  else detail = h('pre', JSON.stringify(inp, null, 2).slice(0, 6000));
  const msg = h('input.input', { placeholder: t('거부하면서 대신 할 일을 알려 주기(선택)'), style: { flex: '1', minWidth: '160px' } });
  const card = h('div.ask-card',
    h('h4', icon('shield'), t('권한 요청 · {0}', q.tool.startsWith('mcp__') ? q.tool.replace(/^mcp__(.+?)__/, '$1 · ') : q.tool)),
    q.description && q.description !== inp.file_path && rel(q.description) !== rel(inp.file_path) ? h('div.desc', q.description) : null,
    q.blocked_path ? h('div.desc', icon('alert'), t(' 작업 폴더 밖 경로: '), h('span.mono', q.blocked_path)) : null,
    q.reason_type === 'safetyCheck' ? h('div.desc', icon('alert'), t(' 「모두 허용」에서도 CLI가 묻는 안전 확인'), q.auto_why ? t(' · 자동 허용하지 않은 까닭: {0}', q.auto_why) : '') : null,
    detail,
    h('div.acts',
      h('button.btn.primary', { onclick: () => respond(q, { behavior: 'allow' }, card) }, icon('check'), L('허용', 'Allow')),
      (q.suggestions || []).length ? h('button.btn', { onclick: () => respond(q, { behavior: 'allow', always: true }, card), title: t('이 세션 동안 같은 종류는 묻지 않습니다') }, t('이 세션에서 항상 허용')) : null,
      msg,
      h('button.btn.danger', { onclick: () => respond(q, { behavior: 'deny', message: msg.value.trim() }, card) }, icon('x'), t('거부'))));
  return card;
}

function askerName() {               // 질문한 쪽 — 세션 엔진(관문 모델 세션도 Claude Code CLI가 돌리지만 답을 만드는 건 그 모델)
  const s = V && (V.sess || (V.sid && S.sessions.get(V.sid)));
  return s ? engineName(s) : 'Claude';
}

const SKIP_ANSWER = t('답하지 않기');
function questionCard(q) {
  const qs = (q.input || {}).questions || [];
  const st = qs.map(() => ({ sel: new Set(), other: '' }));
  const blocks = qs.map((qq, i) => {
    const name = `q-${q.rid}-${i}`;
    const multi = !!qq.multiSelect;
    const opts = (qq.options || []).map((o) => {
      const inp = h('input', { type: multi ? 'checkbox' : 'radio', name });
      const row = h('label.qopt', inp, h('div', h('div.ol', o.label), o.description ? h('div.od', o.description) : null));
      inp.addEventListener('change', () => {
        if (!multi) { st[i].sel.clear(); st[i].other = ''; otherInp.value = ''; }
        if (inp.checked) st[i].sel.add(o.label); else st[i].sel.delete(o.label);
        for (const r of row.parentElement.querySelectorAll('.qopt')) r.classList.toggle('sel', r.querySelector('input').checked);
      });
      return row;
    });
    const otherInp = h('input.input', {
      placeholder: t('기타 — 직접 적기'), oninput: () => {
        st[i].other = otherInp.value.trim();
        if (!multi && st[i].other) {
          st[i].sel.clear();
          for (const r of otherInp.closest('.qblock').querySelectorAll('.qopt')) { r.querySelector('input').checked = false; r.classList.remove('sel'); }
        }
      },
    });
    return h('div.qblock', qq.header ? h('div.qh', qq.header) : null, h('div.qq', qq.question), opts, h('div', { style: { marginTop: '6px' } }, otherInp));
  });
  const card = h('div.ask-card.q',
    h('h4', icon('question'), t('{0}가 묻습니다', askerName())),
    blocks,
    h('div.acts',
      h('button.btn.primary', {
        onclick: () => {
          const answers = {};
          for (let i = 0; i < qs.length; i++) {
            const parts = [...st[i].sel];
            if (st[i].other) parts.push(st[i].other);
            if (!parts.length) { toast(t('「{0}」에 답을 고르세요', qs[i].header || qs[i].question), { err: true }); return; }
            answers[qs[i].question] = parts.join(', ');
          }
          respond(q, { behavior: 'allow', answers }, card);
        },
      }, icon('send'), t('답 보내기')),
      h('span.grow'),
      h('button.btn.ghost', { onclick: () => respond(q, { behavior: 'deny', message: '사용자가 답하지 않고 넘겼습니다' }, card) }, SKIP_ANSWER)));   // i18n-ok 거부 까닭은 모델에 가는 문장
  return card;
}

const PLAN_MORE = t('계획 계속');
function planCard(q) {
  const msg = h('input.input', { placeholder: t('고칠 점을 적고 「계획 계속」'), style: { flex: '1', minWidth: '180px' } });
  const card = h('div.ask-card.plan',
    h('h4', icon('plan'), t('계획을 승인할까요?')),
    h('div.plan-md', renderMd((q.input || {}).plan || '', mdCtx)),
    h('div.acts',
      h('button.btn.primary', { onclick: () => respond(q, { behavior: 'allow', mode: 'acceptEdits' }, card), title: t('파일 고치기는 묻지 않고 진행') }, icon('check'), t('승인 · 편집 자동')),
      h('button.btn', { onclick: () => respond(q, { behavior: 'allow', mode: 'bypassPermissions' }, card), title: t('모든 도구를 묻지 않고 진행') }, t('승인 · 모두 허용')),
      h('button.btn', { onclick: () => respond(q, { behavior: 'allow', mode: 'default' }, card), title: t('도구마다 묻기') }, t('승인 · 매번 묻기'))),
    h('div.acts', msg,
      h('button.btn', { onclick: () => respond(q, { behavior: 'deny', message: msg.value.trim() || '계획을 더 다듬어 주세요' }, card) }, PLAN_MORE)));   // i18n-ok 거부 까닭은 모델에 가는 문장
  return card;
}

// ======================================================================== 머리·상태 줄

const ST_LABEL = { busy: L('처리 중', 'Working'), ask: L('응답 필요', 'Needs you'), error: t('오류'), unread: t('완료 — 아직 확인 안 함'), idle: t('쉼(프로세스 켜짐)'), stopped: L('꺼짐', 'Stopped') };

function renderHead() {
  const menuBtn = h('button.icon-btn.menu-btn', { title: t('목록'), onclick: () => A.toggleSide() }, icon('menu'));
  const tools = (pid) => h('div.tools',
    h('button.icon-btn', { title: t('파일'), onclick: () => A.openPanel('files', pid) }, icon('folder')),
    h('button.icon-btn', { title: t('바뀐 파일(git)'), onclick: () => A.openPanel('git', pid) }, icon('git')),
    h('button.icon-btn', { title: t('터미널 — 아래에 열기/닫기 (Ctrl+`)'), onclick: () => A.toggleTerm(pid) }, icon('term')));
  if (V && V.page) {
    headEl.replaceChildren(menuBtn, h('div.ttl', h('div.t', { style: { cursor: 'default' } }, V.title), V.crumbs ? h('div.s', V.crumbs) : null), V.tools || null, bell());
    return;
  }
  if (!V || V.home) {
    const countLine = tn(S.projects.length, '프로젝트 {0}개', '{0} project', '{0} projects') + ' · ' + tn(S.sessions.size, '세션 {0}개', '{0} session', '{0} sessions');
    headEl.replaceChildren(menuBtn, h('div.ttl', h('div.t', { style: { cursor: 'default' } }, 'Bridge'), h('div.s', h('span.ell', countLine))),
      h('div.tools', h('button.icon-btn', { title: t('터미널 — 아래에 열기/닫기 (Ctrl+`)'), onclick: () => A.toggleTerm() }, icon('term'))), bell());
    return;
  }
  if (V.draft) {
    const p = project(V.pid) || {};
    headEl.replaceChildren(menuBtn,
      h('div.ttl', h('div.t', { style: { cursor: 'default' } }, t('새 세션')), h('div.s', icon('folder'), h('span.ell', p.name || ''))),
      tools(V.pid), bell());
    return;
  }
  const s = V.sess;
  const p = project(s.project) || {};
  const r = s.run || {};
  const kind = engineKind(s.backend);
  const gwModel = kind === 'gateway' ? ((engineModel(s.backend, s.model) || {}).value || s.model || '') : '';   // 관문 모델 id(맥락 크기를 찾는 열쇠)
  const model = kind === 'gateway' ? gwModel
    : kind === 'codex' ? (r.model_now || V.init.model || engineModelLabel(s.backend, s.model || ''))
      : (r.model_now || V.init.model ? modelShort(r.model_now || V.init.model) : modelLabel(s.model || ''));
  const st = runState(s);
  const sub = [h('span.st-dot.' + st, { title: ST_LABEL[st] || st }), h('span', p.name || '')];
  if (kind !== 'claude') sub.push(h('span.chip.' + (kind === 'codex' ? 'cx' : 'q4'), kind === 'codex' ? 'Codex' : engineName(s)));
  sub.push(h('span.faint', model));
  if (s.worktree) sub.push(h('span.chip', { title: s.cwd }, icon('git'), s.worktree));
  if (s.ctx_tokens || s.ctx_window) sub.push(ctxMeter(s, kind === 'gateway' ? gwModel : (r.model_now || V.init.model || s.ctx_model || s.model)));
  const tk = sessionChip(s.id);
  if (tk) sub.push(tk);
  const sc = schedChip(s.id);       // 예약 지시(한도 초기화 뒤 이어 하기 등)
  if (sc) sub.push(sc);
  if (s.archive) sub.push(h('span.chip.arch', { title: t('SSD 보관 폴더에서 읽는 중 — {0}\n메시지를 보내면 원래 자리로 꺼내 이어 씁니다', s.archive.path), onclick: () => sessionUsage(s.id) }, icon('archive'), L('보관됨', 'Archived')));
  else if (s.archived) sub.push(h('span.chip.arch', { title: t('보관 영역에 있는 대화 — 누르면 활성 목록으로 꺼냅니다(메시지를 보내도 저절로 돌아옵니다)'), onclick: () => api(`/api/sessions/${s.id}`, { archived: false }).then(() => toast(t('활성 목록으로 꺼냈습니다'))).catch(toastErr) }, icon('archive'), t('보관됨 · 꺼내기')));
  if (s.note) sub.push(h('span.chip.note', { title: t('메모\n') + s.note, onclick: () => sessionUsage(s.id) }, icon('edit'), t('메모')));
  if (s.cost) sub.push(h('span.faint', { title: t('Bridge에서 쓴 비용(추정, 구독이면 실제 청구 아님)') }, '$' + s.cost.toFixed(2)));
  headEl.replaceChildren(menuBtn,
    h('div.ttl',
      h('div.t', { title: s.title_by === 'user' ? t('이름 바꾸기 — 직접 정한 제목이라 자동으로 바뀌지 않습니다') : t('이름 바꾸기 — 지금은 대화 내용에 맞춰 자동으로 짓습니다(직접 정하면 고정)'), onclick: rename }, s.title || t('새 세션')),
      h('div.s', { title: s.cwd || '' }, sub)),
    tools(s.project),
    h('button.icon-btn', { title: t('대화 흐름 요약 · 맥락 이어 새 세션'), onclick: () => openSummary(s.id) }, icon('list')),
    h('button.icon-btn' + (pendingOf(s.id).length ? '.sched-on' : ''), { title: t('예약 지시 — 한도 초기화 뒤·정한 시각에 이 세션에 보낼 메시지'), onclick: () => schedDialog(s.id) }, icon('clock')),
    bell(),
    h('span.sep'),
    h('button.icon-btn', { title: t('세션 메뉴'), onclick: (e) => sessMenu(e, s.id) }, icon('more')));
}

async function rename() {
  if (!V || !V.sid) return;
  const nt = await promptDlg(t('세션 이름'), V.sess.title || '');
  if (nt != null) api(`/api/sessions/${V.sid}`, { title: nt }).catch(toastErr);
}

function renderStatus() {
  if (!V || !V.sid) { statusEl.hidden = true; return; }
  const s = V.sess, r = s.run || {};
  const st = runState(s);
  if (st === 'busy') {
    statusEl.hidden = false;
    statusEl.className = 'statusbar busy';
    V.timerEl = h('span.faint', elapsed(r));
    statusEl.replaceChildren(h('span.spin'), h('span.act', r.state === 'starting' ? t('Claude Code 시작 중…') : (r.activity || t('작업 중'))), V.timerEl,
      r.queued ? h('span.chip', t('대기 {0}', r.queued)) : null,
      h('button.btn.small', { onclick: stop, title: 'Esc' }, icon('stop'), t('중단')));
  } else if (st === 'ask') {
    statusEl.hidden = false;
    statusEl.className = 'statusbar ask';
    statusEl.replaceChildren(icon('alert'), h('span.act', t('응답이 필요합니다 — ') + (r.activity || '').replace(/^(응답 기다림|Waiting for response): /, '')),   // i18n-ok 서버 runner.py의 활동 글(두 언어)
      h('button.btn.small', { onclick: () => { scrollBottom(true); const c = V.ask.lastElementChild; c && c.scrollIntoView({ block: 'center' }); } }, t('보기')));
  } else if (st === 'error') {
    statusEl.hidden = false;
    statusEl.className = 'statusbar error';
    statusEl.replaceChildren(icon('alert'), h('span.act', { title: r.exit_info || '' }, t('Claude Code가 멈췄습니다 — ') + ((r.exit_info || '').split('\n').filter(Boolean).pop() || t('까닭 모름'))),
      h('span.faint', t('다음 메시지를 보내면 다시 시작합니다')),
      h('button.btn.small.primary', { onclick: () => continueTurn(), title: t('「{0}」를 보냅니다 (/continue)', CONTINUE_TEXT) }, L('이어 하기', 'Continue')));
  } else {
    statusEl.hidden = true;
    V.timerEl = null;
  }
}

async function continueTurn() {
  if (!V || !V.sid) return;
  try { await send(CONTINUE_TEXT, []); } catch { }
}

function elapsed(r) {
  return r.turn_started ? dur(Date.now() / 1000 - r.turn_started) : '';
}

function tick() {
  if (V && V.timerEl && V.sess) V.timerEl.textContent = elapsed(V.sess.run || {});
}

// ======================================================================== 입력창 연결

function syncComposer() {
  if (!V || V.home || V.page) { composer.el.hidden = true; syncSched(); return; }
  composer.el.hidden = false;
  if (V.draft) {
    const d = S.draft;
    composer.setTarget(d.id, { ...d, started: false, uploadSid: d.id, commands: S.commands });
    composer.setBusy(false);
    composer.setCtxInfo('');
  } else {
    const s = V.sess, r = s.run || {};
    composer.setTarget(s.id, { backend: s.backend, model: s.model, mode: s.mode, effort: s.effort, started: !!s.started, uploadSid: s.id, sid: s.id, commands: V.commands, modelNow: r.model_now || V.init.model });
    composer.setBusy(r.state === 'busy' || r.state === 'starting');
    composer.setCtxInfo(s.ctx_tokens ? t('맥락 {0}', tok(s.ctx_tokens)) : '');
  }
  syncNote();
  syncSched();
}

/** 예약 지시 막대(대화와 입력창 사이) · 입력창의 「한도 풀리면 이어 하기」 단추 */
function syncSched() {
  const s = V && V.sid && !V.page && !V.home ? V.sess : null;
  const bars = s ? [pickBar(s), resumeBar(s)].filter(Boolean) : [];
  schedBarEl.hidden = !bars.length;
  schedBarEl.replaceChildren(...bars);
  composer.setExtra(s ? resumeBtn(s) : null);
}

function syncNote() {
  if (!V) return;
  const backend = V.draft ? S.draft && S.draft.backend : V.sess && V.sess.backend;
  const eng = engine(backend);
  if (eng.ok === false && eng.why) {      // 열쇠 파일이 없거나 Codex 로그인 전 — 보내기 전에 알린다
    composer.setNote('warn', `${eng.label}: ${eng.why}`, { label: t('환경 설정'), fn: () => A.envSetup() });
    return;
  }
  const q4 = S.gpu && S.gpu.residents && S.gpu.residents.qwen4;
  if (backend === 'qwen' && S.gpuOn && S.gpu && S.gpu.queue !== false && (!S.gpu.ok || (q4 && (q4.evicted || q4.state !== 'up')))) {
    composer.setNote('warn', !S.gpu.ok ? t('{0} 작업 줄에 닿지 않습니다 — Qwen4 응답이 없을 수 있습니다', S.gpuName) : t('{0}의 Qwen4가 지금 내려가 있습니다(다른 작업이 GPU를 쓰는 중). 다시 올라올 때까지 응답이 멈출 수 있습니다', S.gpuName),
      { label: t('{0} 보기', S.gpuName), fn: () => A.openPanel('gpu') });
    return;
  }
  if (V.sid && V.elsewhere) {
    composer.setNote('warn', t('이 대화는 방금까지 다른 곳(데스크톱 앱·터미널)에서 쓰였습니다. 그쪽을 멈춘 뒤 이어 보내세요 — 둘이 함께 쓰면 기록이 갈라집니다.'));
    return;
  }
  if (V.sid && V.sess.handoff) {
    composer.setNote('info', t('Mac 데스크톱 앱으로 넘긴 대화입니다. 여기서 다시 보내면 이 화면에서 이어집니다(데스크톱 쪽은 멈춰 주세요).'));
    return;
  }
  composer.setNote(null);
}

async function setOpt(key, value) {
  if (!V) return;
  if (V.draft) {
    S.draft[key] = value;
    if (key === 'backend') S.draft.model = '';       // 모델 목록이 엔진마다 다르다 — 엔진 기본으로
    syncComposer();
    return;
  }
  try {
    const s = await api(`/api/sessions/${V.sid}`, { [key]: value });
    if (s && s.id) { V.sess = s; S.sessions.set(s.id, s); syncComposer(); renderHead(); }
    if (key === 'mode') toast(t('권한 방식: ') + modeLabel(value));
    if (key === 'effort') toast(t('생각 세기를 바꿨습니다 — 다음 메시지부터'));
    if (key === 'model') toast(t('모델: {0} — 다음 요청부터', value ? engineModelLabel(V.sess.backend, value) : t('기본')));
  } catch (e) { toastErr(e); syncComposer(); }
}

async function send(text, atts, force) {
  if (!V) return;
  for (const rid of [...V.asks.keys()]) if (rid.startsWith('again-')) doneAsk(rid);      // 되돌린 질문에 직접 써서 답함
  const cmd = (text || '').trim();
  if (cmd === '/resume' && !atts.length) {   // Bridge가 처리: 이 폴더의 이전 대화 고르기
    const pid = V.draft ? (S.draft || {}).project : (V.sess || {}).project;
    A.resume(pid, V.sid || null);
    return;
  }
  if (/^\/btw(\s|$)/.test(cmd)) {   // 곁 질문: 본 작업을 멈추지 않고 오른쪽 판에서 답
    const q = cmd.replace(/^\/btw\s*/, '');
    if (V.draft) { toast(t('곁 질문은 대화를 시작한 뒤에 할 수 있습니다'), { err: true }); throw new Error('draft'); }
    if (!q) { A.openPanel('btw'); return; }
    await A.askBtw(q);
    return;
  }
  if (cmd === '/decide' && !atts.length) {   // 결정 도우미: 마지막 답에서 정할 것을 별도 창에(대화에는 고른 것만 보낸다)
    if (V.draft) { toast(t('결정 도우미는 답이 온 뒤에 쓸 수 있습니다'), { err: true }); throw new Error('draft'); }
    decide();
    return;
  }
  if (cmd === '/continue' && !atts.length) {
    if (V.draft) { toast(t('이어 갈 앞 턴이 없습니다 — 새 세션입니다'), { err: true }); throw new Error('no turn'); }
    text = CONTINUE_TEXT;
  }
  if (V.draft) {
    const d = S.draft;
    const s = await api('/api/sessions', { project: d.project, id: d.id, backend: d.backend, model: d.model, mode: d.mode, effort: d.effort, worktree: d.worktree || undefined, title: d.title || undefined });
    S.sessions.set(s.id, s);
    composer.moveKey(d.id, s.id);
    S.draft = null;
    S.cur = s.id;
    V.draft = false;
    V.sid = s.id;
    V.sess = s;
    V.base = 0;
    V.inner.replaceChildren();
    history.replaceState(null, '', '#/s/' + s.id);
    try { await watch(s.id); } catch { }
    markCurrent();
    renderHead();
    syncComposer();
  }
  const sid = V.sid;
  try {
    await api(`/api/sessions/${sid}/send`, { text, attachments: atts.map((a) => ({ file: a.file })), force: !!force });
  } catch (e) {
    if (e.status === 409 && !force) {
      if (await confirmDlg(t('다른 곳에서 쓰던 대화'), e.message, { ok: t('그래도 보내기') })) return send(text, atts, true);
    } else toastErr(e);
    throw e;
  }
  V.elsewhere = false;
  syncNote();
  addQueued(text, atts);
}

/** 그 대화의 입력창에 글을 넣는다(보내지는 않음). 다른 화면이면 그 대화를 열고, 다 불러온 뒤에 */
export function fillSession(sid, text) {
  const here = () => V && V.sid === sid;
  if (here()) { composer.setText(text); return; }
  A.open(sid);
  let n = 0;
  const iv = setInterval(() => {
    if (here() && !V.loading) { clearInterval(iv); composer.setText(text); }
    else if (++n > 50) { clearInterval(iv); toast(t('다른 대화로 옮겨 가서 입력창에 넣지 못했습니다'), { err: true }); }
  }, 100);
}
/** 그 프로젝트의 새 대화를 열고 입력창에 글을 넣는다 */
export function fillDraft(pid, text) {
  A.newDraft(pid);
  let n = 0;
  const iv = setInterval(() => {
    if (V && V.draft && V.pid === pid) { clearInterval(iv); composer.setText(text); } else if (++n > 50) clearInterval(iv);
  }, 50);
}

/** 결정 도우미 — 입력창의 단추 · /decide. sid 를 주면 그 세션, 없으면 지금 보는 세션 */
function decide(target) {
  const sid = target || (V && V.sid);
  if (!sid) return;
  const here = () => V && V.sid === sid;      // 창을 연 사이 다른 대화로 옮겼으면 그 세션에 직접 보낸다
  openDecide(sid, {
    send: (text) => here() ? send(text, [], false) : api(`/api/sessions/${sid}/send`, { text, attachments: [] }).catch((e) => { toastErr(e); throw e; }),
    fill: (text) => fillSession(sid, text),
    setup: () => A.envSetup(),
  });
}

function addQueued(text, atts) {
  const lbl = queueEl.querySelector('.qlabel');
  if (lbl) lbl.remove();
  const el = h('div.msg-user',
    text.trim() ? h('div.bubble.queued', text.trim()) : null,
    atts.length ? attChips(atts.map((a) => ({ path: a.path, mime: a.type, name: a.name }))) : null,
    h('div.meta', t('보냄 · 차례를 기다리는 중')));
  V.queued.push(el);
  queueEl.appendChild(el);
  scrollBottom(true);
}

function popQueued() {
  const el = V.queued.shift();
  if (el) el.remove();
  else { const l = queueEl.querySelector('.qlabel'); if (l) l.remove(); }
}

function checkQueue() {
  const r = (V.sess && V.sess.run) || {};
  if ((r.state === 'error' || r.state === 'stopped') && V.queued.length) {
    for (const el of V.queued) { const m = el.querySelector('.meta'); if (m) m.textContent = t('전달되지 않았을 수 있습니다 — 다시 보내 주세요'); }
  } else if (r.state === 'busy' && V.queued.length) {
    // 무엇을 기다리는지: 턴 도중 보낸 글은 지금 도구가 끝나는 대로 끼워 넣어지고, 압축 중이면 압축이 끝나야 전달된다
    const a = r.activity || '';
    const compacting = /^(대화 압축 중|Compacting conversation)/.test(a), sentOnly = a === '요청 보냄' || a === 'Request sent';   // i18n-ok 서버 runner.py의 활동 글(두 언어)
    const msg = compacting ? t('보냄 · {0} — 끝나면 전달됩니다', a)
      : a && !sentOnly ? t('보냄 · 지금 하는 일({0})이 끝나는 대로 전달됩니다', a.length > 60 ? a.slice(0, 60) + '…' : a)
      : t('보냄 · 차례를 기다리는 중');
    for (const el of V.queued) { const m = el.querySelector('.meta'); if (m && m.textContent !== ULTRA_STOPPED) m.textContent = msg; }
  }
  if (r.state === 'idle' && !r.queued) { const l = queueEl.querySelector('.qlabel'); if (l) l.remove(); }
}

async function stop() {
  if (!V || !V.sid) return;
  V.stopAt = Date.now();
  try { await api(`/api/sessions/${V.sid}/interrupt`, {}); toast(t('중단을 요청했습니다')); }
  catch (e) { toastErr(e); }
}

export function current() { return V; }

/** 새 세션을 만들고 첫 메시지를 바로 보낸다(맥락 이어 새 세션) */
export async function startSession({ pid, backend, model, mode, effort, title, text }) {
  openDraft(pid, { backend });
  Object.assign(S.draft, { backend, model: cleanModel(backend, model ?? S.draft.model), mode: mode || S.draft.mode, effort: effort ?? S.draft.effort, title });
  syncComposer();
  await send(text, []);
}
export function focusComposer() { composer.focus(); }
