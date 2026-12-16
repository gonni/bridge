// 화면 상태 + 실시간 사건(SSE) 연결
import { api, uuid, LS, U } from './util.js';
import { t } from './i18n.js';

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

export async function loadState() {
  const st = await api('/api/state');
  S.projects = st.projects;
  S.sessions = new Map(st.sessions.map((s) => [s.id, s]));
  S.settings = st.settings;
  S.rate = st.rate || {};
  S.qwen = st.qwen || null;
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
  S.where = st.gpu && st.gpu.on ? S.gpuName : t('로컬');   // 로컬 모델이 도는 곳 이름(「Qwen4 (gpu-box)」)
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
