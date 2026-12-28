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
/** 뒷일 기능 이름(server/llmroute.py FEATURES 와 같은 순서) */
export const LLM_FEATS = [
  ['titles', () => t('대화 제목 짓기')],
  ['tasks', () => t('업무 지도(자리 정하기 · 진행 동기화)')],
  ['digest', () => t('한눈에 — 진행 현황 분석')],
  ['sumup', () => t('세션 요약')],
  ['qsum', () => t('긴 질의 요약')],
  ['persona', () => t('페르소나')],
  ['decide', () => t('결정 도우미')],
  ['planrev', () => t('기획서 페르소나 검토')],
  ['kofix', () => t('한국어 정제')],
];
export const llmFeatName = (key) => { const f = LLM_FEATS.find((x) => x[0] === key); return f ? f[1]() : key; };
/** 정한 로컬 모델이 꺼져 있어 쉬는 기능 이름들 */
export function llmPausedNames() {
  const R = S.llmRoutes;
  return R && R.features ? R.features.filter((f) => f.paused).map((f) => llmFeatName(f.key)) : [];
}

/** 선택지 하나의 화면 이름(server/llmroute.py view().choices 의 항목) */
export function llmChoiceLabel(c) {
  if (c.value === 'active') return t('활성 로컬 모델');
  if (c.value === 'off') return t('쓰지 않음');
  if (c.value === 'claude') return c.label + t(' (요금제 한도)');
  const id = c.value.slice(6), m = ((S.llm && S.llm.models) || []).find((x) => x.id === id);
  return t('{0}일 때만', m ? m.label : id + t(' (등록 안 됨)'));
}
/** 기능 하나의 모델 고르기 선택지 [[값, 이름]] — 첫 칸 '' = 기본 따름 */
export function llmRouteOpts(key) {
  const R = S.llmRoutes;
  if (!R || !R.choices) return [];
  const f = llmFeat(key);
  const claudeOk = !f || f.claude;
  const base = R.choices.find((x) => x.value === (R.default || R.base));
  return [['', t('기본 따름 — {0}', base ? llmChoiceLabel(base) : R.default || R.base)],
    ...R.choices.filter((c) => claudeOk || c.value !== 'claude').map((c) => [c.value, llmChoiceLabel(c)])];
}
/** 기능 하나의 모델만 바꿔 저장(다른 기능 값은 그대로) */
export async function saveLlmRoute(key, value) {
  const R = S.llmRoutes;
  const cur = {};
  if (R && R.default) cur['*'] = R.default;
  for (const f of (R && R.features) || []) if (f.value) cur[f.key] = f.value;
  if (value) cur[key] = value; else delete cur[key];
  const r = await api('/api/settings', { llm_routes: cur });
  S.settings = r.settings;
  if (r.llm_routes) S.llmRoutes = r.llm_routes;
  emit('llm');
}
/** 그 기능이 지금 쓰는(또는 쓰려는) 모델 이름 — 화면 문구용 */
export function llmFeatModel(key) {
  const f = llmFeat(key);
  if (!f) return (S.helper && S.helper.name) || 'Qwen4';
  if (f.ok && f.use) return f.use;
  const c = f.choice || '';
  if (c === 'off') return t('모델 없음');
  if (c === 'claude') return 'Claude';
  if (c.startsWith('model:')) { const m = ((S.llm && S.llm.models) || []).find((x) => x.id === c.slice(6)); return m ? m.label : c.slice(6); }
  return t('로컬 모델');
}

/** 기능(titles·tasks·digest·sumup·qsum·persona·decide·planrev·kofix)의 뒷일 모델 상태 {ok, why, paused, use, choice} | null(예전 서버) */
export function llmFeat(key) {
  const R = S.llmRoutes;
  return (R && R.features && R.features.find((f) => f.key === key)) || null;
}
/** 그 기능에 정한 로컬 모델이 지금 꺼져 있어 쉬는 중인가(예전 서버: 로컬 모델 전체 꺼짐) */
export function llmPaused(key) {
  const f = llmFeat(key);
  if (f) return !!f.paused;
  return !!(S.llm && S.llm.on && !S.llm.up);
}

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
  S.llm = st.llm || null;      // 로컬 모델들이 지금 살아 있나 {on, up, models:[{id,label,up,since,why,host}], active, since, why, target}(server/llmstate.py)
  S.llmRoutes = st.llm_routes || null;   // 기능마다 뒷일 모델 {default, base, features:[{key, value, choice, ok, why, paused, use}]}(server/llmroute.py)
  S.codex = st.codex || null;
  S.sched = st.sched || [];    // 예약 지시(server/sched.py) — 한도 초기화 뒤·정한 시각에 세션에 보낼 메시지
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
    case 'sched':    // 예약 지시가 바뀜(만듦·보냄·상태 글)
      S.sched = ev.items || [];
      emit('sched');
      return;
    case 'cp': case 'rewound':    // 되돌릴 지점(rewind.js) — 보고 있는 세션의 사건
      emit('sev', ev);
      return;
    case 'codex':    // Codex 한도(Codex 기록에서 읽음 — 바뀌었을 때만)
      S.codex = ev.codex;
      emit('rate');
      return;
    case 'qwen':     // Qwen4 하루 사용량(1분마다, 바뀌었을 때만)
      S.qwen = ev.qwen;
      emit('rate');
      return;
    case 'llm':      // 로컬 모델 꺼짐·켜짐 · 기능별 모델 설정이 바뀜
      S.llm = ev.llm;
      if (ev.routes) S.llmRoutes = ev.routes;
      emit('rate');
      emit('llm');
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
    case 'planrev':    // 기획서 페르소나 검토 진행
      emit('planrev', ev);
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
