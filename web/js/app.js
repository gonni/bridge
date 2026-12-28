// 시작: 로그인 → 상태 불러오기 → 화면 조립 → 실시간 연결 → 주소(#/s/<id>)에 따라 화면 열기
import { envSetup } from './setup.js';
import { h, api, toast, toastErr, confirmDlg, modal, copyText, shq, narrow, LS, $, U } from './util.js';
import { S, on, emit, loadState, connect, runState, project, engine, engineKind, engineModel } from './state.js';
import { initSidebar, renderList } from './sidebar.js';
import { initChat, openSession, openDraft, showHome, showPage, focusComposer, fillSession, fillDraft } from './chat.js';
import { initTasks, showTasksPage, T as TK } from './tasks.js';
import { initDigest, showDigestPage } from './digest.js';
import { initPersona, showPersonaPage } from './persona.js';
import { initMcp, showMcpPage } from './mcp.js';
import { initPlans, showPlanPage } from './plans.js';
import { initPanel, openPanel, closePanel, openPath, panelOpen, panelTab, askBtw } from './panel.js';
import { initTermDock, showTerm, toggleTerm } from './termdock.js';
import { initStatusBar } from './statusbar.js';
import { initPush } from './push.js';
import { initDialogs, newProject, projectSettings, importSessions, settings, switcher, pickProject } from './dialogs.js';
import { initNet } from './net.js';
import { notice } from './notices.js';
import { t } from './i18n.js';

const actions = {
  open: (sid) => go('#/s/' + sid),
  home: () => go('#/'),
  newDraft: (pid) => go('#/new/' + pid),
  newProject: () => newProject(),
  importSessions: (pid) => importSessions(pid),
  resume: (pid, cur) => importSessions(pid, { resume: true, cur }),   // /resume
  askBtw: (q) => askBtw(q),   // /btw
  settings: () => settings(),
  envSetup: () => envSetup(),
  projectSettings: (p) => projectSettings(p),
  openPanel: (tab, pid) => { openPanel(tab, pid); if (tab === 'gpu') refreshGpu(true); },
  openTerminal: (pid) => showTerm(pid),   // 가운데 아래 터미널 도크(그 프로젝트의 셸, 없으면 새로)
  showTerm: (pid) => showTerm(pid),
  toggleTerm: () => toggleTerm(),
  openPath: (p) => openPath(p),
  pickProject: (e, cb, prefer) => pickProject(e, cb, prefer),
  toggleSide: () => $('#app').classList.toggle('side-open'),
  insertText: (t) => {
    const ta = $('.composer textarea');
    if (!ta || $('.composer-wrap').hidden) { toast(t('열린 입력창이 없습니다'), { err: true }); return; }
    const s = ta.selectionStart ?? ta.value.length;
    ta.value = ta.value.slice(0, s) + t + ta.value.slice(ta.selectionEnd ?? s);
    ta.dispatchEvent(new Event('input'));
    ta.focus();
    if (narrow()) closePanel();
  },
  handoff: (sid) => handoff(sid),
  copyResume: (sid) => {
    const s = S.sessions.get(sid);
    if (!s) return;
    const cwd = s.cwd || (project(s.project) || {}).path || '~';
    const e = engine(s.backend);
    if (e.kind === 'codex' && !s.codex_thread) { toast(t('아직 Codex 대화가 시작되지 않았습니다 — 첫 메시지를 보낸 뒤에 복사하세요'), { err: true }); return; }
    // 명령의 틀은 서버가 준다(관문 모델은 주소·열쇠 파일·모델을 환경 변수로, Codex는 자기 스레드 id로)
    const cmd = (e.resume || 'claude --resume {sid}').replace(/\{sid\}/g, sid).replace(/\{thread\}/g, s.codex_thread || '')
      .replace(/\{model\}/g, shq((engineModel(s.backend, s.model) || {}).value || s.model || ''));
    copyText(`cd ${shq(cwd)} && ${cmd}`);
  },
  refreshGpu: (force) => refreshGpu(force),
  reload: () => loadState(),
  showPage: (o) => showPage(o),
  openDigest: () => go('#/today'),   // 오늘의 진행 현황
  openPersona: () => go('#/persona'),   // 업무 페르소나
  openMcp: () => go('#/mcp'),   // MCP 서버 관리
  openPlan: (pid, rel) => go(`#/plan/${pid}/${encodeURIComponent(rel)}`),   // 기획서 읽기 · 페르소나 검토
  fillSession: (sid, text) => fillSession(sid, text),   // 그 대화 입력창에 글 넣기
  fillDraft: (pid, text) => fillDraft(pid, text),
  // 업무 지도: view = 들어가 볼 노드(null = 전체), keepSel = 고른 노드 유지, selId = 고를 노드
  openTasks: (view, keepSel, selId) => {
    if (selId) TK.sel = { type: 'node', id: selId };
    else if (!keepSel) TK.sel = null;
    if ((view ?? null) !== TK.view) { TK.view = view ?? null; TK.fitNext = true; }
    go('#/tasks' + (view ? '/' + encodeURIComponent(view) : ''));
  },
};

function go(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

function route() {
  const hsh = location.hash || '#/';
  let m;
  if ((m = hsh.match(/^#\/s\/([0-9a-f-]{36})$/))) {
    if (S.sessions.has(m[1])) openSession(m[1]);
    else { toast(t('없는 세션입니다'), { err: true }); history.replaceState(null, '', '#/'); showHome(); }
  } else if ((m = hsh.match(/^#\/new\/(p[0-9a-f]+)$/))) openDraft(m[1]);
  else if ((m = hsh.match(/^#\/tasks(?:\/(.+))?$/))) showTasksPage(m[1] ? decodeURIComponent(m[1]) : null);
  else if (hsh === '#/today') showDigestPage();
  else if (hsh === '#/persona') showPersonaPage();
  else if (hsh === '#/mcp') showMcpPage();
  else if ((m = hsh.match(/^#\/plan\/(p[0-9a-f]+)\/(.+)$/))) showPlanPage(m[1], decodeURIComponent(m[2]));
  else showHome();
  $('#app').classList.remove('side-open');
  LS.set('last', hsh);
  updateTitle();
}

// ======================================================================== 로그인

async function boot() {
  let me;
  try { me = await api('/api/me', undefined, { noAuthRedirect: true }); }
  catch (e) {
    $('#boot').replaceChildren(h('div', { style: { textAlign: 'center', color: 'var(--mute)' } }, h('p', t('서버에 닿지 않습니다: {0}', e.message)), h('button.btn', { onclick: () => location.reload() }, t('다시 시도'))));
    return;
  }
  if (!me.authed) return showLogin(me);
  start();
}

function showLogin(me) {
  $('#boot').hidden = true;
  $('#app').hidden = true;
  const box = $('#login');
  box.hidden = false;
  const hint = $('#login-hint');
  hint.textContent = me && me.has_password === false ? t('아직 비밀번호가 없습니다. Mac 터미널에서 bridge passwd 로 정하거나 bridge login-link 로 1회용 주소를 받으세요.') : '';
  const pw = $('#login-pw');
  setTimeout(() => pw.focus(), 30);
  $('#login-form').onsubmit = async (e) => {
    e.preventDefault();
    const btn = $('#login-btn');
    btn.disabled = true;
    $('#login-err').textContent = '';
    try {
      await api('/api/login', { password: pw.value }, { noAuthRedirect: true });
      pw.value = '';
      box.hidden = true;
      start();
    } catch (er) { $('#login-err').textContent = er.message; pw.select(); }
    finally { btn.disabled = false; }
  };
}

let started = false;
addEventListener('bridge:unauth', () => { if (started) location.reload(); else showLogin({}); });

// ======================================================================== 시작

async function start() {
  try { await loadState(); }
  catch (e) { toastErr(e); return; }
  $('#boot').hidden = true;
  $('#login').hidden = true;
  $('#app').hidden = false;
  if (started) { route(); return; }
  started = true;
  initDialogs(actions);
  initSidebar(actions);
  initChat(actions);
  initPanel(actions);
  initTermDock(actions);
  initStatusBar(actions);
  initPush();
  initTasks(actions);
  initDigest(actions);
  initPersona(actions);
  initMcp(actions);
  initPlans(actions);
  $('#side-scrim').addEventListener('click', () => $('#app').classList.remove('side-open'));
  connect();
  initNet();   // 통신 지연 재기(아래 상태 표시줄)
  addEventListener('hashchange', route);
  if (!location.hash && LS.get('last') && LS.get('last') !== '#/') history.replaceState(null, '', LS.get('last'));
  route();
  const lastPanel = LS.get('panel', null);
  if (lastPanel && lastPanel !== 'term' && !narrow()) actions.openPanel(lastPanel);
  refreshGpu();
  gpuLoop();
  on('sess', onSessEvent);
  on('state', updateTitle);
  document.addEventListener('bridge-title', updateTitle);
  on('setup', () => refreshGpu(true));      // 환경 설정이 바뀌면 GPU 칸도 새 설정으로 다시 읽는다
  on('conn', (ok) => { document.body.classList.toggle('offline', !ok); });
  keys();
  if (!S.hasPassword) toast(t('아직 비밀번호가 없습니다 — 설정에서 정해 두세요'), { action: { label: t('설정'), fn: settings }, bar: true });
}

// ======================================================================== gpu2 상태(주기적으로)

let gpuBusy = false;
async function refreshGpu(force) {
  if (gpuBusy && !force) return;
  gpuBusy = true;
  try { S.gpu = await api('/api/gpu2' + (force ? '?force=1' : '')); }
  catch (e) { if (!S.gpu) S.gpu = { ok: false, verdict: { level: 'down', text: t('확인 실패') }, ts: Date.now() / 1000 }; }
  finally { gpuBusy = false; }
  emit('gpu');
}
function gpuLoop() {
  const fast = panelOpen() && panelTab() === 'gpu' && !document.hidden;
  setTimeout(() => { if (!document.hidden) refreshGpu(); gpuLoop(); }, fast ? 4000 : 20000);
}

// ======================================================================== 알림·제목

const notified = new Map();
function onSessEvent({ sid, sess, why, quiet, prev }) {
  updateTitle();
  if (quiet || !why || !sess) return;
  const here = sid === S.cur && !document.hidden;
  if (here) return;
  const key = sid + why;
  if (Date.now() - (notified.get(key) || 0) < 4000) return;
  notified.set(key, Date.now());
  const title = sess.title || t('세션');
  const text = why === 'done' ? t('끝났습니다') : why === 'ask' ? t('응답을 기다립니다') : why === 'error' ? t('오류로 멈췄습니다') : null;
  if (!text) return;
  if (sid !== S.cur) notice({ text: t('「{0}」 {1}', title, text), kind: why, sid, title });   // 머리줄 아래 막대 + 종 단추 기록(notices.js)
  if (document.hidden && LS.get('notify', true) && 'Notification' in window && Notification.permission === 'granted') {
    try {
      const n = new Notification(`${title} — ${text}`, { body: sess.summary || (project(sess.project) || {}).name || '', tag: sid, icon: U('/favicon.svg') });
      n.onclick = () => { focus(); actions.open(sid); n.close(); };
    } catch { }
  }
}

function updateTitle() {
  let n = 0;
  for (const s of S.sessions.values()) { const st = runState(s); if (st === 'ask' || (st === 'unread' && s.id !== S.cur)) n++; }
  const cur = S.cur && S.sessions.get(S.cur);
  const inst = ((S.settings && S.settings.instance_name) || '').trim();   // 여러 원격을 띄울 때 탭에서 구분되게
  document.title = (n ? `(${n}) ` : '') + (cur ? (cur.title || t('세션')) + ' · ' : '') + 'Bridge' + (inst ? ' · ' + inst : '');
}

// ======================================================================== 데스크톱으로 넘기기

async function handoff(sid) {
  const s = S.sessions.get(sid);
  if (!s) return;
  if (engineKind(s.backend) !== 'claude') {
    toast(t('Claude 세션만 데스크톱 앱으로 넘길 수 있습니다 — 「터미널에서 이어 하는 명령 복사」를 쓰세요'), { err: true, ms: 7000 });
    return;
  }
  if (!await confirmDlg(t('Mac 데스크톱 앱에서 열기'), t('여기서 돌던 Claude Code 프로세스를 멈추고, Mac의 Claude 데스크톱 앱(Code 탭)에서 이 대화를 이어 엽니다.\n나중에 여기서 다시 보내면 웹에서 이어집니다 — 그때는 데스크톱 쪽을 먼저 멈춰 주세요.'), { ok: t('넘기기') })) return;
  try {
    const r = await api(`/api/sessions/${sid}/handoff`, {});
    if (r.ok) toast(t('데스크톱 앱으로 넘겼습니다'));
    else modal({ title: t('넘기기 결과'), body: h('pre.out-pre', r.output || t('(출력 없음)')) });
  } catch (e) { toastErr(e); }
}

// ======================================================================== 단축키

function keys() {
  addEventListener('keydown', (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); switcher(); return; }
    if (mod && e.shiftKey && e.key.toLowerCase() === 'o') {
      e.preventDefault();
      const s = S.cur && S.sessions.get(S.cur);
      const pid = (s && s.project) || (S.draft && S.draft.project) || (S.projects[0] && S.projects[0].id);
      if (pid) actions.newDraft(pid);
      return;
    }
    if (mod && e.key === '/') { e.preventDefault(); focusComposer(); return; }
    if (mod && e.key === '.') { e.preventDefault(); panelOpen() ? closePanel() : actions.openPanel(LS.get('lastTab', 'files')); }
  });
  on('panel', (t) => { if (t) LS.set('lastTab', t); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { updateTitle(); refreshGpu(); }
  });
}

boot();
