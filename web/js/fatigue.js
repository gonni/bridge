// 작업자 피로도(server/fatigue.py) — 아래 상태 표시줄의 에너지 막대(statusbar.js)와 로고 옆 별칭 색(sidebar.js)이 함께 쓴다.
// 50분 일하고 10분 쉬기 기준. 일하는 중인지는 요청(서버가 앎)과 이 화면에서의 조작(여기서 알림)으로 안다.
// 조작은 「언제」만 보낸다 — 무엇을 눌렀는지·썼는지는 보내지 않는다.
import { h, api } from './util.js';
import { S, emit } from './state.js';
import { t } from './i18n.js';

const REPORT = 60000;        // 조작 알림은 1분에 한 번까지
const LEVEL = { fresh: () => t('집중'), soon: () => t('곧 쉴 때'), rest: () => t('쉴 시간'), danger: () => t('과로 — 지금 쉬세요') };
export const hm = (min) => (min >= 60 ? t('{0}시간 {1}분', Math.floor(min / 60), min % 60) : t('{0}분', min));
export const levelName = (f) => (f.resting ? t('쉬는 중') : (LEVEL[f.level] || LEVEL.fresh)());

function set(f) { if (f && typeof f.energy === 'number') { S.fatigue = f; emit('fatigue', f); } }

// ---------- 조작 알리기
let lastAct = 0, lastSent = 0, sendTimer = 0;
async function report() {
  clearTimeout(sendTimer); sendTimer = 0;
  lastSent = Date.now();
  try { set(await api('/api/activity', { ago: Math.round((lastSent - lastAct) / 1000) })); } catch { /* 다음 조작 때 */ }
}
function acted() {
  lastAct = Date.now();
  if (sendTimer) return;
  const wait = lastSent + REPORT - lastAct;
  if (wait <= 0) report();
  else sendTimer = setTimeout(report, wait);     // 1분 안의 마지막 조작도 빠뜨리지 않는다
}
let mx = -1, my = -1;
function moved(e) {       // 화면이 다시 그려질 때 브라우저가 만드는 「제자리 움직임」은 조작이 아니다
  if (e.screenX === mx && e.screenY === my) return;
  const first = mx < 0;
  mx = e.screenX; my = e.screenY;
  if (!first) acted();
}

// ---------- 값 받기(1분마다, 창이 보일 때만)
let pollTimer = 0;
async function poll() {
  clearTimeout(pollTimer);
  if (!document.hidden) { try { set(await api('/api/fatigue')); } catch { /* 다음 차례에 */ } }
  pollTimer = setTimeout(poll, 60000);
}

let started = false;
export function initFatigue() {
  if (started) return;
  started = true;
  const o = { capture: true, passive: true };
  for (const ev of ['pointerdown', 'keydown', 'wheel', 'touchmove']) document.addEventListener(ev, (e) => { if (e.isTrusted) acted(); }, o);
  document.addEventListener('pointermove', moved, o);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); else if (sendTimer) report(); });
  poll();
}

// ---------- 보이기
/** 지금 상태 한 줄 */
export function fatigueLine(f) {
  if (f.resting) {
    if (f.idle_min == null) return t('최근 활동 없음');
    return f.rest_left_min ? t('{0}째 쉬는 중 · {1} 더 쉬면 90% 회복', hm(f.rest_min), hm(f.rest_left_min)) : t('{0}째 쉬는 중 · 충분히 쉬었습니다', hm(f.rest_min));
  }
  return f.work_left_min ? t('쉬지 않고 {0}째 · 다음 휴식까지 {1}', hm(f.streak_min), hm(f.work_left_min))
    : t('쉬지 않고 {0}째 · {1} 쉬어 가세요', hm(f.streak_min), hm(f.rest));
}
const rule = (f) => t('{0}분 일하고 {1}분 쉬기를 권합니다. {1}분 쉬면 약 90% 회복됩니다. Bridge 에서 {2}분 넘게 요청도 조작도 없으면 그때부터 쉰 것으로 봅니다.', f.cycle, f.rest, f.idle);
export function fatigueTip(f) {
  return [t('에너지 {0}% · {1}', f.energy, levelName(f)), fatigueLine(f), rule(f)].join('\n');
}
/** 에너지 막대 — 남은 만큼 차 있고, 색은 피로도(초록 → 보라 → 빨강) */
export const energyBar = (f, cls = '') => h('span.energy' + cls, { style: `--fh:${f.hue}` }, h('i', { style: { width: f.energy + '%' } }));

/** 상태 표시줄에서 누르면 뜨는 칸 */
export function fatigueDetail() {
  const f = S.fatigue;
  if (!f) return h('div.sbp', t('확인 중…'));
  const row = (k, v) => h('div.sbp-h', h('span', k), h('b', v));
  return h('div.sbp',
    h('div.sbp-h', h('span.sbp-t', t('작업자 에너지')), h('b', levelName(f))),
    h('div.sbp-big', h('b', f.energy + '%'), h('span', fatigueLine(f))),
    energyBar(f, '.big'),
    row(t('오늘 일한 시간'), hm(f.today_min)),
    row(t('최근 30분 동안 오간 세션'), t('{0}개', f.sessions_30m)),
    row(t('지금 도는 세션'), t('{0}개', f.running)),
    h('div.sbp-s', rule(f)),
    h('div.sbp-s', t('여러 세션을 오가거나 0~6시에 일하면 더 빨리 줄어듭니다. 조작은 시각만 기록하고 내용은 기록하지 않습니다.')));
}
