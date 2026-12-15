// 아래 상태 표시줄: 통신 지연 · GPU 서버 · Claude 한도(5시간·7일) · Qwen 하루 사용량 · 세션 상태 수 · 터미널·보관함·설정 단추.
// 예전에는 사이드바 위(GPU 한 줄)·아래(사용 한도)에 있어 세션 목록 자리를 먹었다(12-15 사용자 요청으로 한 줄로 모음).
import { h, icon, menu, api, $, LS } from './util.js';
import { S, on, runState, project } from './state.js';
import { netBadge } from './net.js';
import { openArchive } from './archive.js';

let A, bar, gpuEl, rateEl, qwenEl, sessEl, termEl, pop = null;

const WD = ['일', '월', '화', '수', '목', '금', '토'];
const p2 = (n) => String(n).padStart(2, '0');
function whenLabel(d) {           // 초기화 시각: 오늘/내일 HH:MM, 그 뒤는 M/D(요일) HH:MM
  const now = new Date(), hm = `${p2(d.getHours())}:${p2(d.getMinutes())}`;
  const day0 = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dd = Math.round((day0(d) - day0(now)) / 86400000);
  if (dd === 0) return `오늘 ${hm}`;
  if (dd === 1) return `내일 ${hm}`;
  return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]}) ${hm}`;
}
function leftLabel(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m < 60) return `${m}분`;
  if (m < 1440) return `${Math.floor(m / 60)}시간 ${m % 60}분`;
  return `${Math.floor(m / 1440)}일 ${Math.floor((m % 1440) / 60)}시간`;
}
export function fmtTok(n) {       // 3,531만 · 1.2억 처럼
  n = n || 0;
  if (n >= 1e8) return (n / 1e8).toFixed(n >= 1e9 ? 0 : 1) + '억';
  if (n >= 1e5) return Math.round(n / 1e4).toLocaleString('ko-KR') + '만';
  if (n >= 1e4) return (n / 1e4).toFixed(1) + '만';
  return n.toLocaleString('ko-KR');
}
function qwenCost(d, P) {           // 「API로 썼다면」 산정 비용(USD)
  if (!P || !d) return 0;
  const hit = Math.min(d.cached || 0, d.prompt || 0);
  return (((d.prompt || 0) - hit) * P.in + hit * P.cached + (d.gen || 0) * P.out) / 1e6;
}
const usd = (v) => '$' + (v >= 100 ? Math.round(v).toLocaleString('en-US') : v.toFixed(2));
const krw = (v, P) => '₩' + Math.round(v * ((P && P.krw) || 1450)).toLocaleString('ko-KR');
const md = (day) => { const d = new Date(day + 'T00:00:00'); return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]})`; };
const tm = (ts) => { const d = new Date(ts * 1000); return `${p2(d.getHours())}:${p2(d.getMinutes())}`; };

export function initStatusBar(actions) {
  A = actions;
  bar = $('#statusbar');
  gpuEl = h('button.sb-item.sb-gpu', { title: 'GPU 서버 상태 — 눌러서 작업 줄 보기', onclick: () => A.openPanel('gpu') });
  rateEl = h('button.sb-item.sb-rate', { onclick: (e) => togglePop(e.currentTarget, 'rate') });
  qwenEl = h('button.sb-item.sb-qwen', { onclick: (e) => togglePop(e.currentTarget, 'qwen') });
  sessEl = h('div.sb-sess');
  termEl = h('button.sb-item.sb-btn', { title: '터미널 열기/닫기 (Ctrl+`)', onclick: () => A.toggleTerm() });
  bar.replaceChildren(
    h('div.sb-l', netBadge('sb'), gpuEl, rateEl, qwenEl),
    h('div.sb-m', sessEl),
    h('div.sb-r',
      termEl,
      h('button.sb-item.sb-btn', { title: '데스크톱·터미널에서 만든 Claude 세션 가져오기', onclick: () => A.importSessions() }, icon('inbox'), h('span.hide-md', '가져오기')),
      h('button.sb-item.sb-btn', { title: 'SSD 보관함 — 대화 기록을 SSD로 옮겨 둔 세션', onclick: () => openArchive(A.open) }, icon('archive')),
      h('button.sb-item.sb-btn', { title: '설정', onclick: () => A.settings() }, icon('gear'))));
  on('gpu', drawGpu);
  on('rate', () => { drawRate(); drawQwen(); if (pop) pop.redraw(); });
  on('state', drawAll);
  on('sess', drawSess);
  on('term', drawTerm);
  setInterval(drawRate, 60000);   // 초기화 시각이 지나면 표시를 바꾼다
  drawAll();
}

function drawAll() { drawGpu(); drawRate(); drawQwen(); drawSess(); drawTerm(); }

// ---------------------------------------------------------------- GPU
function drawGpu() {
  if (!gpuEl) return;
  gpuEl.hidden = !S.gpuOn;
  const g = S.gpu;
  if (!g) { gpuEl.replaceChildren(h('span.dot.down'), h('b', S.gpuName), h('span.sb-t', '확인 중…')); return; }
  const v = g.verdict || { level: 'down', text: '?' };
  const tips = [`${S.gpuName} — ${v.text}`];
  const cells = (g.hw || []).map((x) => {
    const G = (g.gpus || {})[String(x.index)] || {};
    const u = x.util || 0, vr = G.total ? (G.used || 0) / G.total : 0;
    tips.push(`GPU${x.index} 코어 ${u}% · VRAM ${(G.used || 0).toFixed(1)}/${(G.total || 0).toFixed(0)}GB${x.temp != null ? ` · ${x.temp}℃` : ''}${x.power != null ? ` · ${Math.round(x.power)}W` : ''}`);
    return h('span.sb-gcell',
      h('span.sb-gl', 'G' + x.index),
      h('span.sb-vb', { title: '코어 사용률' }, h('i' + (u >= 90 ? '.hi' : ''), { style: { height: Math.max(8, u) + '%' } })),
      h('span.sb-vb', { title: 'VRAM' }, h('i.v' + (vr >= 0.92 ? '.hi' : ''), { style: { height: Math.max(8, vr * 100) + '%' } })),
      h('span.sb-num', `${u}%`));
  });
  const ram = g.ram || {};
  if (ram.total) tips.push(`RAM ${(ram.total - (ram.avail || 0)).toFixed(0)}/${ram.total.toFixed(0)}GB`);
  const q = (g.queued || []).length, r = (g.running || []).length;
  if (q || r) tips.push(`작업 줄: 실행 ${r} · 대기 ${q}`);
  tips.push('막대: 왼쪽 = 코어, 오른쪽 = VRAM · 눌러서 자세히');
  gpuEl.title = tips.join('\n');
  gpuEl.replaceChildren(h('span.dot.' + v.level), h('b', S.gpuName), h('span.sb-t.hide-md', v.text), cells,
    q ? h('span.sb-chip.warn', `대기 ${q}`) : null);
}

// ---------------------------------------------------------------- Claude 한도
function win(w) {
  if (!w) return null;
  const reset = w.resetsAt ? new Date(w.resetsAt * 1000) : null;
  const past = !!reset && reset.getTime() <= Date.now();
  return { reset, past, u: past ? 0 : Math.round((w.utilization || 0) * 100) };
}
const lvl = (u) => (u >= 90 ? '.max' : u >= 70 ? '.hi' : '');

function drawRate() {
  if (!rateEl) return;
  const r = S.rate || {};
  const a = win(r.five_hour), b = win(r.seven_day);
  rateEl.hidden = !a && !b;
  const cell = (lbl, w) => !w ? null : h('span.sb-meter',
    h('span.sb-k', lbl), h('span.sb-bar', h('i' + lvl(w.u), { style: { width: Math.min(100, w.u) + '%' } })), h('span.sb-num', w.past ? '—' : w.u + '%'));
  const tip = (lbl, w) => !w ? null : !w.reset ? `${lbl} ${w.u}%` : w.past ? `${lbl} — 초기화됨(다음 Claude 응답 때 새 값)` : `${lbl} ${w.u}% · ${whenLabel(w.reset)} 초기화(${leftLabel(w.reset - Date.now())} 남음)`;
  rateEl.title = ['Claude 구독 사용 한도', tip('5시간', a), tip('7일', b), '눌러서 자세히'].filter(Boolean).join('\n');
  rateEl.replaceChildren(h('b', 'Claude'), cell('5h', a), cell('7d', b));
}

function rateDetail() {
  const r = S.rate || {};
  const row = (lbl, w0) => {
    const w = win(w0);
    if (!w) return null;
    return h('div.sbp-row',
      h('div.sbp-h', h('span', lbl), h('b', w.past ? '—' : w.u + '%')),
      h('div.sbp-bar', h('i' + lvl(w.u), { style: { width: Math.min(100, w.u) + '%' } })),
      w.reset ? h('div.sbp-s', w.past ? `${w.reset.toLocaleString('ko-KR')}에 초기화됨 — 다음 Claude 응답 때 새 값`
        : `${whenLabel(w.reset)} 초기화 · ${leftLabel(w.reset - Date.now())} 남음`) : null);
  };
  return h('div.sbp', h('div.sbp-t', 'Claude 구독 사용 한도'), row('5시간 창', r.five_hour), row('7일 창', r.seven_day),
    h('div.sbp-s', 'Claude Code가 응답 때 알려 주는 값입니다(이 Mac의 모든 Claude 사용 합계).'),
    windowUse());
}

// 지금 5시간 창에서 많이 쓴 곳(server/window.py) — 대화 기록의 토큰을 요금 비중으로 어림한 순위
const WIN = { v: null, t: 0, busy: false };
function windowUse() {
  const box = h('div.sbw');
  const draw = () => {
    const v = WIN.v;
    if (!v) { box.replaceChildren(h('div.sbp-s', h('span.spin'), ' 이번 5시간 창의 사용처를 세는 중…')); return; }
    if (!v.total_w) { box.replaceChildren(h('div.sbp-h', h('span', '이번 5시간 창 사용처')), h('div.sbp-s', '이 창에서는 아직 Claude 사용이 없습니다')); return; }
    const pt = (d) => d.limit_pt != null ? ` · 한도 약 ${d.limit_pt}%p` : '';
    const bar = (pct) => h('div.sbw-bar', h('i', { style: { width: Math.max(2, pct) + '%' } }));
    const projs = v.projects.slice(0, 5).map((p) => h('div.sbw-row', { title: `${p.path || ''}\n대화 ${p.n}개 · 비중 ${p.pct}%${pt(p)}` },
      h('div.sbw-h', h('span.sbw-n', p.name), h('b', p.pct + '%')), bar(p.pct)));
    const sess = v.sessions.slice(0, 6).map((s) => {
      const name = s.known ? (s.title || '새 세션') : `Bridge 밖 대화 · ${s.sid.slice(0, 8)}`;
      const tip = `${s.project}\n응답 ${s.calls}번 · 출력 ${fmtTok(s.out)} 토큰 · ${(s.model || '').replace(/^claude-/, '')}` +
        (s.sub_w ? ` · 서브에이전트 ${Math.round(s.sub_w / s.w * 100)}%` : '') + `\n비중 ${s.pct}%${pt(s)}` + (s.known ? '\n눌러서 열기' : '');
      return h((s.known ? 'button' : 'div') + '.sbw-row.sess', {
        title: tip, onclick: s.known ? () => { if (pop) pop.close(); A.open(s.sid); } : null,
      }, h('div.sbw-h', h('span.sbw-n', name, h('small', ' · ' + s.project + (s.archived ? ' · 보관' : ''))), h('b', s.pct + '%')), bar(s.pct));
    });
    const from = new Date(v.start * 1000);
    box.replaceChildren(
      h('div.sbp-h', h('span', `이번 5시간 창 사용처 (${p2(from.getHours())}:${p2(from.getMinutes())}부터)`)),
      h('div.sbw-k', '프로젝트'), ...projs,
      h('div.sbw-k', `대화 (${v.n_sessions}개 중 상위)`), ...sess,
      h('div.sbp-s', '대화 기록의 토큰에 요금 비중(캐시 읽기 0.1 · 쓰기 1.25 · 출력 5배, Sonnet·Haiku는 낮춤)을 곱한 어림값입니다. 서브에이전트는 부른 대화에 더했습니다.'));
  };
  draw();
  if (!WIN.busy && Date.now() - WIN.t > 60000) {
    WIN.busy = true;
    api('/api/usage/window').then((v) => { WIN.v = v; WIN.t = Date.now(); })
      .catch(() => { WIN.v = WIN.v || { total_w: 0, projects: [], sessions: [] }; })
      .finally(() => { WIN.busy = false; if (box.isConnected) draw(); });
  }
  return box;
}

// ---------------------------------------------------------------- Qwen 하루 사용량
function qwenToday() {
  const Q = S.qwen;
  if (!Q || !Q.days) return null;
  const t = Q.days.find((d) => d.day === Q.today) || { req: 0, prompt: 0, gen: 0, cached: 0, hours: [], from: null };
  const total = (t.prompt || 0) + (t.gen || 0);
  const peak = Q.peak;
  return { Q, t, total, cost: qwenCost(t, Q.price), peak, over: !!peak && total > peak.total, pct: peak ? Math.min(100, total / peak.total * 100) : 0 };
}

function drawQwen() {
  if (!qwenEl) return;
  const q = qwenToday();
  qwenEl.hidden = !q;
  if (!q) return;
  qwenEl.title = `${q.Q.model} 오늘 ${q.total.toLocaleString('ko-KR')} 토큰(입력 + 출력) · 호출 ${q.t.req.toLocaleString('ko-KR')}회\n산정 비용 ${usd(q.cost)} ≈ ${krw(q.cost, q.Q.price)} (API로 썼다면)\n` +
    (q.peak ? (q.over ? `지난 최고 ${fmtTok(q.peak.total)}를 넘어 최고 경신 중` : `지난 최고 ${fmtTok(q.peak.total)} 대비 ${Math.round(q.pct)}%`) : '지난 기록 없음') + '\n눌러서 자세히';
  qwenEl.replaceChildren(h('b', 'Qwen'),
    h('span.sb-meter', h('span.sb-bar', h('i' + (q.over ? '.rec' : q.pct >= 90 ? '.hi' : ''), { style: { width: (q.peak ? q.pct : 0) + '%' } })), h('span.sb-num', fmtTok(q.total))),
    h('span.sb-t.hide-md', usd(q.cost)));
}

function qwenDetail() {
  const q = qwenToday();
  if (!q) return h('div.sbp', '기록 없음');
  const { Q, t, total, cost, peak, over, pct } = q;
  const P = Q.price;
  const hrs = t.hours && t.hours.length ? t.hours : new Array(24).fill([0, 0]);
  const curH = new Date().getHours();
  const max = Math.max(1, ...hrs.map((x) => x[1]));
  return h('div.sbp',
    h('div.sbp-t', `${Q.model} — 오늘 ${md(Q.today)}`, t.from ? h('span.sbp-s', ` ${tm(t.from)}부터 기록`) : null),
    h('div.sbp-big', h('b', `${fmtTok(total)} 토큰`), h('span', `${usd(cost)} ≈ ${krw(cost, P)}`)),
    h('div.sbp-s', `입력(맥락) ${fmtTok(t.prompt)} + 출력 ${fmtTok(t.gen)} · 캐시 적중 ${fmtTok(t.cached)}${t.prompt ? ` (${Math.round(Math.min(t.cached, t.prompt) / t.prompt * 100)}%)` : ''} · 호출 ${t.req.toLocaleString('ko-KR')}회`),
    h('div.sbp-row',
      h('div.sbp-h', h('span', '한도(지난 날 최고)'), h('b', !peak ? '없음' : over ? '최고 경신' : Math.round(pct) + '%')),
      h('div.sbp-bar', h('i' + (over ? '.rec' : pct >= 90 ? '.hi' : ''), { style: { width: (peak ? pct : 0) + '%' } })),
      peak ? h('div.sbp-s', `${fmtTok(peak.total)} · ${md(peak.day)}`) : null),
    h('div.sbp-h', h('span', `시간대별 입력 토큰(0~23시)${t.hours_from ? ` · ${tm(t.hours_from)}부터` : ''}`)),
    h('div.sbp-hbars', hrs.map((x, i) => h('i' + (i === curH ? '.now' : ''), { title: `${i}시 ${fmtTok(x[1])}`, style: { height: (x[1] ? Math.max(2, Math.round(x[1] / max * 36)) : 1) + 'px' } }))),
    h('div.sbp-h', h('span', '최근 날짜')),
    h('table.sbp-tbl', Q.days.slice().reverse().slice(0, 8).map((d) => h('tr' + (peak && d.day === peak.day ? '.pk' : ''),
      h('th', md(d.day)), h('td', fmtTok(d.prompt + d.gen)), h('td', usd(qwenCost(d, P))), h('td', d.req.toLocaleString('ko-KR') + '회')))),
    h('div.sbp-s', (P ? `단가 $/100만: 입력 ${P.in} · 캐시 적중 ${P.cached} · 출력 ${P.out} (${P.basis}, 1$=${P.krw.toLocaleString('ko-KR')}원). ` : '') +
      '자체 장비라 실제 청구액이 아니라 같은 양을 API로 썼다면의 값입니다. Bridge 밖에서 부른 호출도 들어 있습니다.'));
}

// ---------------------------------------------------------------- 세션 상태 수
const ST = [['busy', '처리 중'], ['ask', '응답 필요'], ['error', '오류'], ['unread', '완료']];
function drawSess() {
  if (!sessEl) return;
  const by = { busy: [], ask: [], error: [], unread: [] };
  for (const s of S.sessions.values()) { if (s.archived) continue; const st = runState(s); if (by[st]) by[st].push(s); }
  sessEl.replaceChildren(...ST.filter(([k]) => by[k].length).map(([k, l]) => h('button.sb-item.sb-st.' + k, {
    title: `${l} ${by[k].length}개 — 눌러서 고르기`,
    onclick: (e) => menu(e, [{ head: l }, ...by[k].sort((a, b) => (b.updated || 0) - (a.updated || 0)).slice(0, 14).map((s) => ({
      icon: 'chev', label: `${s.title || '새 세션'}  ·  ${(project(s.project) || {}).name || ''}`.slice(0, 60), fn: () => A.open(s.id) }))]),
  }, h('span.st-dot.' + k), h('span.hide-md', l), h('b', by[k].length))));
}

function drawTerm() {
  if (!termEl) return;
  const n = (S.terms || []).filter((t) => !t.exited).length;
  termEl.classList.toggle('on', !!LS.get('termOpen', false));
  termEl.replaceChildren(icon('term'), h('span.hide-md', '터미널'), n ? h('b', n) : null);
}

// ---------------------------------------------------------------- 자세히(위로 뜨는 칸)
function togglePop(anchor, kind) {
  if (pop) { const same = pop.kind === kind; pop.close(); if (same) return; }
  const el = h('div.sb-pop');
  const redraw = () => el.replaceChildren(kind === 'rate' ? rateDetail() : qwenDetail());
  redraw();
  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect();
  el.style.left = Math.max(8, Math.min(r.left, innerWidth - el.offsetWidth - 8)) + 'px';
  el.style.bottom = (innerHeight - r.top + 6) + 'px';
  const out = (e) => { if (!el.contains(e.target) && !anchor.contains(e.target)) close(); };
  const key = (e) => { if (e.key === 'Escape') close(); };
  const close = () => { el.remove(); document.removeEventListener('mousedown', out, true); document.removeEventListener('keydown', key); pop = null; };
  setTimeout(() => { document.addEventListener('mousedown', out, true); document.addEventListener('keydown', key); }, 0);
  pop = { kind, close, redraw };
}
