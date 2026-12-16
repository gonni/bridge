// 통신 상태: 브라우저 ↔ Bridge 서버(Mac) 왕복 시간을 5초마다 잰다(화면이 숨어 있으면 60초).
// Cloudflare를 거쳐 들어왔으면 가장자리(/cdn-cgi/trace — Cloudflare가 집까지 가지 않고 바로 답함)도 함께 재서
// 「내 쪽 회선(브라우저→Cloudflare)」과 「집 쪽(Cloudflare→nginx→Mac)」 중 어디가 느린지 나눠 보여 준다.
import { h, U, modal } from './util.js';
import { S, on } from './state.js';
import { t } from './i18n.js';

const KEEP = 120;                 // 최근 표본 120개(5초 간격이면 10분)
const EVERY = 5000, EVERY_HIDDEN = 60000, TIMEOUT = 8000;
const samples = [];               // {t, rtt, edge} — ms, null = 실패, undefined = 안 잼
const badges = [];
let edgeMode = null;              // null 아직 모름 · true Cloudflare 경유 · false 아님(내부망 등)
let timer = null, busy = false, dlg = null;
let everConn = false;             // 실시간 연결이 한 번이라도 됐는지(처음 뜰 때 잠깐 「끊김」으로 보이지 않게)

const isLocal = () => /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])/.test(location.hostname);

async function timed(url, check) {
  const ctl = new AbortController();
  const to = setTimeout(() => ctl.abort(), TIMEOUT);
  const t0 = performance.now();
  try {
    const r = await fetch(url, { cache: 'no-store', signal: ctl.signal });
    const body = await r.text();
    const ms = performance.now() - t0;
    return { ms: r.ok ? ms : null, ok: r.ok && (!check || check(body)), status: r.status };
  } catch {
    return { ms: null, ok: false, status: 0 };
  } finally {
    clearTimeout(to);
  }
}

async function tick() {
  clearTimeout(timer);
  if (busy) return;
  busy = true;
  try {
    const wantEdge = edgeMode !== false && !isLocal();
    const [a, b] = await Promise.all([
      timed(U('/api/ping' + (document.hidden ? '' : '?v=1'))),   // v=1 = 화면을 보고 있음(그동안 앱 푸시를 보내지 않음)
      wantEdge ? timed('/cdn-cgi/trace', (t) => t.includes('colo=')) : Promise.resolve(null),
    ]);
    if (wantEdge && edgeMode === null && b.status) edgeMode = b.ok;   // 답은 왔는데 Cloudflare가 아니면 그만 잰다
    samples.push({ t: Date.now(), rtt: a.ms, edge: edgeMode ? (b && b.ok ? b.ms : null) : undefined });
    if (samples.length > KEEP) samples.shift();
    render();
  } finally {
    busy = false;
    timer = setTimeout(tick, document.hidden ? EVERY_HIDDEN : EVERY);
  }
}

function stats(key, last = KEEP) {   // key = 표본 칸 이름 또는 표본 → 값 함수
  const get = typeof key === 'function' ? key : (s) => s[key];
  const xs = samples.slice(-last).map(get).filter((v) => v !== undefined);
  const ok = xs.filter((v) => v != null);
  const sorted = [...ok].sort((x, y) => x - y);
  const q = (p) => (sorted.length ? sorted[Math.round(p * (sorted.length - 1))] : null);
  let jit = 0;
  for (let i = 1; i < ok.length; i++) jit += Math.abs(ok[i] - ok[i - 1]);
  return {
    n: xs.length, p50: q(0.5), p95: q(0.95), max: sorted.length ? sorted[sorted.length - 1] : null,
    loss: xs.length ? (xs.length - ok.length) / xs.length : 0, jitter: ok.length > 1 ? jit / (ok.length - 1) : null,
  };
}

function home(s) {   // 집 쪽 = 전체 왕복 − 내 쪽(Cloudflare까지). 내 쪽을 못 쟀으면 셈에서 뺀다(undefined)
  if (s.edge === undefined) return undefined;
  return s.rtt != null && s.edge != null ? Math.max(0, s.rtt - s.edge) : s.rtt == null ? null : undefined;
}

const LV = { good: t('좋음'), fair: t('느림'), poor: t('나쁨'), bad: t('끊김'), idle: t('재는 중') };
function level() {
  const last = samples[samples.length - 1];
  if (!last) return 'idle';
  if (everConn && !S.connected) return 'bad';                       // 실시간 연결(SSE)이 끊김
  if (samples.slice(-2).every((s) => s.rtt == null)) return 'bad';
  const st = stats('rtt', 12);                                       // 최근 1분
  const v = last.rtt != null ? last.rtt : st.p50;
  if (v == null) return 'bad';
  if (v >= 400 || st.loss >= 0.1) return 'poor';
  if (v >= 150 || st.loss > 0) return 'fair';
  return 'good';
}

const ms = (v) => (v == null ? '–' : v < 10 ? v.toFixed(1) + 'ms' : Math.round(v) + 'ms');
const pct = (v) => Math.round(v * 100) + '%';

function render() {
  const lv = level();
  const last = samples[samples.length - 1];
  const txt = lv === 'bad' ? t('끊김') : lv === 'idle' ? '…' : ms(last && last.rtt != null ? last.rtt : stats('rtt', 12).p50);
  const st = stats('rtt');
  let tip = t('서버(Mac)까지 왕복 {0} — {1}', txt, LV[lv]) + '\n' + t('최근 {0}분: 중앙값 {1} · 95% {2} · 놓침 {3}', Math.round(st.n * EVERY / 60000) || 1, ms(st.p50), ms(st.p95), pct(st.loss));
  if (edgeMode && last) tip += '\n' + t('내 쪽(→Cloudflare) {0} · 집 쪽(Cloudflare→Mac) {1}', ms(last.edge), ms(home(last)));
  if (everConn && !S.connected) tip += '\n' + t('실시간 연결이 끊겨 다시 잇는 중');
  tip += '\n' + t('눌러서 자세히');
  for (const b of badges) {
    b.className = 'net-badge ' + lv + (b.dataset.extra ? ' ' + b.dataset.extra : '');
    b.title = tip;
    b.lastChild.textContent = txt;
  }
  if (dlg) dlg.refresh();
}

/** 상태 표시 단추(사이드바·머리줄에 하나씩) */
export function netBadge(extra = '') {
  const b = h('button.net-badge', { type: 'button', onclick: openDetail, dataset: { extra } }, h('i'), h('b', '…'));
  badges.push(b);
  render();
  return b;
}

function spark() {
  const aria = t('최근 왕복 시간');
  const W = 520, H = 96, P = 4;
  const n = Math.max(24, samples.length);   // 처음 2분은 24칸, 그 뒤 최대 10분
  const vals = samples.flatMap((s) => [s.rtt, s.edge]).filter((v) => v != null);
  const top = Math.max(200, Math.min(3000, (vals.length ? Math.max(...vals) : 0) * 1.15));
  const x = (i) => P + (W - 2 * P) * (i + n - samples.length) / (n - 1);
  const y = (v) => H - P - (H - 2 * P) * Math.min(v, top) / top;
  const line = (key) => {
    let d = '', pen = false;
    samples.forEach((s, i) => {
      const v = s[key];
      if (v == null) { pen = false; return; }
      d += (pen ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1);
      pen = true;
    });
    return d;
  };
  const fails = samples.map((s, i) => (s.rtt == null ? `<rect x="${(x(i) - 1.5).toFixed(1)}" y="${H - P - 10}" width="3" height="10" rx="1" fill="var(--bad)"/>` : '')).join('');
  const grid = [150, 400].filter((g) => g < top * 0.85).map((g) =>
    `<line x1="${P}" x2="${W - P}" y1="${y(g).toFixed(1)}" y2="${y(g).toFixed(1)}" stroke="var(--line)" stroke-dasharray="3 3"/>` +
    `<text x="${P + 2}" y="${(y(g) - 3).toFixed(1)}" font-size="10" fill="var(--faint)">${g}ms</text>`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${aria}">` +
    `<text x="${P}" y="12" font-size="10" fill="var(--faint)">${Math.round(top)}ms</text>${grid}` +
    (edgeMode ? `<path d="${line('edge')}" fill="none" stroke="var(--faint)" stroke-width="1.5"/>` : '') +
    `<path d="${line('rtt')}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round"/>${fails}</svg>`;
}

function detailBody() {
  const lv = level();
  const last = samples[samples.length - 1] || {};
  const a = stats('rtt'), e = edgeMode ? stats('edge') : null;
  const hs = edgeMode ? stats(home) : null;
  const row = (name, hint, now, s, extra) => h('tr', h('th', name, hint ? h('small', hint) : null),
    h('td', ms(now)), h('td', s ? ms(s.p50) : '–'), h('td', s ? ms(s.p95) : '–'), h('td', extra || (s ? pct(s.loss) : '–')));
  let verdict = '';
  if (lv === 'bad') verdict = S.connected ? t('서버에서 답이 오지 않습니다. 집 인터넷·Mac·Cloudflare 중 한 곳이 끊겼을 수 있습니다.') : t('실시간 연결이 끊겨 다시 잇는 중입니다.');
  else if (stats('rtt', 12).loss > 0) {   // 최근 1분에 답이 안 온 요청 — 어느 쪽에서 끊겼는지
    const l = stats('rtt', 12).loss, le = edgeMode ? stats('edge', 12).loss : 0;
    verdict = t('최근 1분 요청의 {0}가 답을 못 받았습니다 — ', pct(l)) +
      (!edgeMode ? t('회선이 잠깐씩 끊깁니다.') : le > 0 ? t('내 쪽 회선(와이파이·휴대폰망)이 잠깐씩 끊깁니다.') : t('집 쪽(집 인터넷 또는 Mac)이 잠깐씩 끊깁니다.'));
  } else if (edgeMode && last.edge != null && home(last) != null) {
    const mine = last.edge, hm = home(last);
    if (lv === 'good') verdict = t('양쪽 모두 괜찮습니다.');
    else verdict = mine > hm * 1.5 ? t('내 쪽 회선(지금 쓰는 와이파이·휴대폰망)이 느립니다.') : hm > mine * 1.5 ? t('집 쪽(집 인터넷 또는 Mac)이 느립니다.') : t('양쪽 모두 조금씩 느립니다.');
  } else verdict = lv === 'good' ? t('괜찮습니다.') : t('느립니다.');
  return h('div.net-dlg',
    h('div.net-now', h('span.net-badge.' + lv, h('i'), h('b', lv === 'bad' ? t('끊김') : ms(last.rtt))), h('span', LV[lv] + ' — ' + verdict)),
    h('div.net-spark', { html: spark() }),
    h('div.net-legend', h('span.k.acc', t('서버까지 왕복')), edgeMode ? h('span.k', t('Cloudflare까지')) : null, h('span.k.bad', t('놓침')),
      h('span.faint', t('최근 {0}분 · {1}초마다', Math.round(Math.max(1, a.n) * EVERY / 60000) || 1, EVERY / 1000))),
    h('table.net-tbl',
      h('tr', h('th'), h('td', t('지금')), h('td', t('중앙값')), h('td', '95%'), h('td', t('놓침'))),
      row(t('서버까지 왕복'), t('브라우저 → Cloudflare → 집 → Mac'), last.rtt, a),
      edgeMode ? row(t('내 쪽'), t('브라우저 → Cloudflare'), last.edge, e) : null,
      edgeMode ? row(t('집 쪽'), t('Cloudflare → 집 → Mac (왕복 − 내 쪽)'), home(last), hs) : null),
    h('p.faint', (edgeMode === false ? t('내부망(또는 Cloudflare를 거치지 않는 주소)이라 구간을 나누지 않습니다. ') : '') +
      t('흔들림(연속 표본 차이 평균) {0} · 기준: 150ms 아래 좋음 · 400ms 아래 느림 · 그 위 나쁨', ms(a.jitter))),
    h('p.faint', t('실시간 연결(SSE): {0}', S.connected ? t('연결됨') : t('끊김 — 다시 잇는 중'))));
}

function openDetail() {
  if (dlg) return;
  const body = h('div');
  const m = modal({ title: t('통신 상태'), body, onClose: () => { dlg = null; } });
  dlg = { refresh: () => body.replaceChildren(detailBody()) };
  dlg.refresh();
  tick();
  return m;
}

export function initNet() {
  everConn = !!S.connected;
  on('conn', (ok) => { if (ok) everConn = true; render(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
  timer = setTimeout(tick, 2500);   // 첫 표본은 화면 파일을 다 받은 뒤(받는 중에 재면 부풀려짐)
}
