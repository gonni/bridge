// 화면 상태 + 실시간 사건(SSE) 연결
import { api, uuid, LS, U, h } from './util.js';
import { t, L, setHelperName } from './i18n.js';

export const S = {
  projects: [],
  sessions: new Map(),
  settings: {},
  rate: {},
  terms: [],
  home: '',
  build: '',
  cur: null,            // 지금 보는 세션 id
  draft: null,          // 새 세션 초안 {id, project, backend, model, mode, effort, worktree}
  cid: sessionStorage.getItem('bridge.cid') || uuid(),
  lastSeq: 0,
  commands: LS.get('commands', []),
  gpu: null,
  panel: LS.get('panel', null),     // 열린 오른쪽 판 탭
  listMode: 'active',   // 왼쪽 목록: 'active'(활성) | 'archive'(보관 영역)
  filter: '',
  connected: false,
};
sessionStorage.setItem('bridge.cid', S.cid);

const listeners = new Map();
export function on(type, fn) {
  if (!listeners.has(type)) listeners.set(type, new Set());
  listeners.get(type).add(fn);
  return () => listeners.get(type).delete(fn);
}
export function emit(type, data) {
  for (const fn of listeners.get(type) || []) {
    try { fn(data); } catch (e) { console.error(type, e); }
  }
}

// ---------- 엔진(어느 CLI · 어느 모델) — 목록은 서버가 준다(server/engines.py). claude · qwen(관문 모델) · codex
const ENGINE_FALLBACK = { claude: { id: 'claude', kind: 'claude', label: 'Claude', ok: true }, qwen: { id: 'qwen', kind: 'gateway', label: 'Qwen', ok: true, models: [] },
  codex: { id: 'codex', kind: 'codex', label: 'Codex', ok: false, models: [] } };
export function engine(id) {
  id = id || 'claude';
  return (S.engines || []).find((e) => e.id === id) || ENGINE_FALLBACK[id] || ENGINE_FALLBACK.claude;
}
export const engineKind = (backend) => engine(backend).kind;
/** 그 엔진에서 이 값이 가리키는 모델(비어 있으면 엔진 기본). Claude는 null — 목록이 따로 있다(S.models) */
export function engineModel(backend, model) {
  const e = engine(backend), ms = e.models || [];
  if (e.kind === 'claude') return null;
  return ms.find((m) => m.value === model) || ms.find((m) => m.value === e.default) || (e.kind === 'gateway' ? ms[0] : null) || null;
}
/** 세션이 어느 것으로 도는지 한마디 — 「Claude」「Qwen4 35B」「Codex」 */
export function engineName(s) {
  const e = engine(s && s.backend);
  if (e.kind === 'gateway') { const m = engineModel(e.id, s && s.model); return (m && m.displayName) || e.label; }
  return e.label;
}
/** 목록에 붙이는 짧은 표시 — Claude는 없음, 관문 모델 「Q4」「Q3.8」, Codex 「CX」 */
export function engineMark(s) {
  const e = engine(s && s.backend);
  if (e.kind === 'claude') return '';
  if (e.kind === 'codex') return 'CX';
  const name = engineName(s);
  const m = name.match(/^([A-Za-z])[A-Za-z]*\s*-?\s*(\d+(?:\.\d+)?)/);
  return m ? m[1].toUpperCase() + m[2] : name.slice(0, 2).toUpperCase();
}

/** 그 엔진의 목록에 없는 모델 값(다른 엔진 기본값에서 물려받은 것 등)은 비운다 = 엔진 기본 */
export function cleanModel(backend, model) {
  if (!model) return '';
  const e = engine(backend);
  if (e.kind === 'claude') return (S.engines || []).some((x) => x.kind !== 'claude' && (x.models || []).some((m) => m.value === model)) ? '' : model;
  return (e.models || []).some((m) => m.value === model) ? model : '';
}
/** 목록 줄에 붙이는 엔진 표시 칩(Claude는 없음) */
export function engineChip(s) {
  const mk = engineMark(s);
  return mk ? h('span.chip.' + (engineKind(s && s.backend) === 'codex' ? 'cx' : 'q4'), { title: engineName(s) }, mk) : null;
}

export async function loadState() {
  const st = await api('/api/state');
  S.projects = st.projects;
  S.sessions = new Map(st.sessions.map((s) => [s.id, s]));
  S.settings = st.settings;
  S.rate = st.rate || {};
  S.qwen = st.qwen || null;
  S.codex = st.codex || null;
  S.terms = st.terms || [];
  S.home = st.home;
  S.build = st.build;
  S.hasPassword = st.has_password;
  S.logins = st.logins;
  S.publicUrl = st.public_url;
  S.linkDomain = st.link_domain || '';
  S.pathStrip = st.path_strip || '';
  S.archiveRoot = st.archive_root || '';
  S.gpuOn = !st.gpu || st.gpu.on !== false;   // 예전 서버(칸 없음)는 켠 것으로
  S.gpuName = (st.gpu && st.gpu.name) || 'GPU';
  S.helper = st.helper || { mode: 'llm', on: true, name: 'Qwen4' };   // 보조 모델(예전 서버는 늘 로컬 모델)
  setHelperName(S.helper.on ? S.helper.name : L('자동 정리 모델', 'the background model'));
  S.engines = st.engines || [];
  // 관문 모델이 도는 곳 이름(「Qwen (gpu-box)」) — 설정(BRIDGE_QWEN_WHERE) → GPU 서버 이름 → 「로컬」
  S.where = (engine('qwen').where) || (st.gpu && st.gpu.on ? S.gpuName : t('로컬'));
  S.models = st.models || [];
  S.ctxWin = st.ctx_windows || {};
  if (!S.lastSeq) S.lastSeq = st.seq;
  emit('state');
  return st;
}

let es = null, retryT = null, aliveT = null;
export function connect() {
  if (es) es.close();
  clearTimeout(retryT);
  es = new EventSource(U(`/api/events?cid=${S.cid}&since=${S.lastSeq || ''}`));
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    if (ev.seq) S.lastSeq = Math.max(S.lastSeq, ev.seq);
    kick();
    handle(ev);
  };
  es.onopen = () => { S.connected = true; emit('conn', true); kick(); };
  es.onerror = () => {
    S.connected = false;
    emit('conn', false);
    es.close();
    es = null;
    retryT = setTimeout(async () => {
      try { await api('/api/me'); } catch { }
      connect();
      if (S.cur) watch(S.cur);
    }, 2500);
  };
}
// 15초마다 ping 이 오므로 40초 넘게 조용하면 다시 잇는다(절전·망 바뀜)
function kick() {
  clearTimeout(aliveT);
  aliveT = setTimeout(() => { if (es) { es.close(); es = null; } connect(); if (S.cur) watch(S.cur); }, 40000);
}

function handle(ev) {
  switch (ev.t) {
    case 'hello': return;
    case 'resync':
      loadState().then(() => emit('resync'));
      return;
    case 'state':
      loadState();
      return;
    case 'sess': {
      if (ev.sess) {
        const prev = S.sessions.get(ev.sid);
        S.sessions.set(ev.sid, ev.sess);
        emit('sess', { sid: ev.sid, sess: ev.sess, prev, why: ev.why, quiet: ev.quiet });
      }
      return;
    }
    case 'rate':
      S.rate = ev.rate;
      emit('rate');
      return;
    case 'codex':    // Codex 한도(Codex 기록에서 읽음 — 바뀌었을 때만)
      S.codex = ev.codex;
      emit('rate');
      return;
    case 'qwen':     // Qwen4 하루 사용량(1분마다, 바뀌었을 때만)
      S.qwen = ev.qwen;
      emit('rate');
      return;
    case 'tasks':      // 업무 지도가 바뀜(전역 사건 — 예전엔 여기서 버려져 화면이 늦게 따라왔다)
      emit('tasks', ev);
      return;
    case 'tasks_job':  // 업무 지도 Qwen 작업 진행
      emit('tasksJob', ev.job);
      return;
    case 'sumup':      // 대화 흐름 요약(Qwen) 진행
      emit('sumup', ev);
      return;
    case 'persona':    // 업무 페르소나 분석 진행
      emit('persona', ev);
      return;
    case 'mcp':        // MCP 서버 설정이 바뀜(다른 창에서 고침 포함)
      emit('mcp', ev);
      return;
    case 'digest':     // 오늘의 진행 현황 분석 진행
      emit('digest', ev);
      return;
    case 'setup':    // 환경 설정이 바뀜(다른 기기 · bridge config) — 엔진 · 보조 모델 · GPU 를 다시 읽는다
      loadState().then(() => emit('setup')).catch(() => { });
      return;
    case 'models':   // CLI가 알려 준 모델 목록이 바뀜(CLI 갱신 등)
      S.models = ev.models || [];
      emit('models');
      return;
    default:
      if (ev.sid) emit('sev', ev);   // 보고 있는 세션의 사건
  }
}

export async function watch(sid) {
  const r = await api('/api/watch', { cid: S.cid, sid });
  return r.seq;
}

/** 프로젝트의 세션 — archived: false = 활성만, true = 보관된 것만, 'all' = 둘 다(찾기) */
export function sessionsOf(pid, archived = false) {
  const list = [...S.sessions.values()].filter((s) => s.project === pid && (archived === 'all' || !!s.archived === archived));
  list.sort((a, b) => (b.pinned - a.pinned) || ((b.updated || 0) - (a.updated || 0)));
  return list;
}

export function project(pid) { return S.projects.find((p) => p.id === pid); }

export function runState(s) {
  const r = (s && s.run) || {};
  if (r.pending > 0) return 'ask';
  if (r.state === 'busy' || r.state === 'starting') return 'busy';
  if (r.state === 'error') return 'error';
  if (s && s.unread) return 'unread';
  if (r.state === 'idle') return 'idle';
  return 'stopped';
}
