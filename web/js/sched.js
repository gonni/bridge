// 예약 지시(server/sched.py): Claude 요금제 한도가 초기화되면, 또는 정한 시각에 Bridge 가 세션에 메시지를 대신 보낸다.
//  · schedDialog(sid)  세션의 예약 보기·만들기·고치기(세션 메뉴 · 머리줄 칩)
//  · schedChip(sid)    머리줄 칩(기다리는 예약이 있을 때)
//  · schedMark(sid)    사이드바 줄의 시계 표시
//  · schedSection()    아래 상태 줄 한도 창 안의 「예약」 칸(기다리는 것)
//  · schedListDialog() 모든 예약 창 — 기다리는 것 + 끝난 기록(보냄·못 보냄·취소, 최근 60개)
import { h, icon, api, modal, toast, toastErr } from './util.js';
import { S, on, engineKind, runState } from './state.js';
import { t, tn, LOCALE } from './i18n.js';

const p2 = (n) => String(n).padStart(2, '0');
export const pendingOf = (sid) => (S.sched || []).filter((x) => x.sid === sid && x.state === 'wait');

function fmtAt(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000), now = new Date();
  const day0 = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dd = Math.round((day0(d) - day0(now)) / 86400000), hm = `${p2(d.getHours())}:${p2(d.getMinutes())}`;
  if (dd === 0) return t('오늘 {0}', hm);
  if (dd === 1) return t('내일 {0}', hm);
  return d.toLocaleDateString(LOCALE, { month: 'numeric', day: 'numeric' }) + ' ' + hm;
}
function left(ts) {
  const m = Math.round((ts * 1000 - Date.now()) / 60000);
  if (m <= 0) return t('곧');
  if (m < 60) return t('{0}분 뒤', m);
  if (m < 1440) return t('{0}시간 {1}분 뒤', Math.floor(m / 60), m % 60);
  return t('{0}일 뒤', Math.round(m / 1440));
}
/** 언제 보내는지 한 줄 */
function whenText(x) {
  if (x.state !== 'wait') return '';
  if (x.when === 'at') return t('{0}에 보냄', fmtAt(x.at)) + ' · ' + left(x.at);
  return x.eta ? t('한도 초기화 뒤 · 예상 {0}', fmtAt(x.eta)) + (x.eta * 1000 > Date.now() ? ' · ' + left(x.eta) : '') : t('한도 초기화 뒤 · 시각을 확인하는 중');
}
const STATE = { wait: ['clock', ''], sent: ['check', 'ok'], failed: ['alert', 'bad'], cancelled: ['x', 'mute'] };
const STATE_LABEL = () => ({ wait: t('기다림'), sent: t('보냄'), failed: t('못 보냄'), cancelled: t('취소됨') });

export function schedChip(sid) {
  const list = pendingOf(sid);
  if (!list.length) return null;
  const x = list.slice().sort((a, b) => (a.eta || 9e12) - (b.eta || 9e12))[0];
  const label = list.length > 1 ? tn(list.length, '예약 {0}', '{0} scheduled', '{0} scheduled')
    : x.auto ? t('한도 뒤 이어 하기') : x.when === 'at' ? t('예약 {0}', fmtAt(x.at)) : t('한도 뒤 예약');
  const tip = list.map((y) => whenText(y) + (y.note ? '\n  ' + y.note : '') + '\n  ' + (y.text || '').split('\n')[0].slice(0, 80)).join('\n') + '\n' + t('눌러서 예약 보기·고치기');
  return h('span.chip.accent.sched-chip', { title: tip, onclick: (e) => { e.stopPropagation(); schedDialog(sid); } }, icon('clock'), label);
}

/** 사이드바 대화 줄 오른쪽의 예약 표시: 시계 + 가장 먼저 보낼 시각(모르면 시계만). 누르면 그 세션의 예약 창 */
export function schedMark(sid) {
  const list = pendingOf(sid);
  if (!list.length) return null;
  const first = list.map((x) => (x.when === 'at' ? x.at : x.eta)).filter(Boolean).sort((a, b) => a - b)[0];
  const hm = first ? (() => { const d = new Date(first * 1000); return `${p2(d.getHours())}:${p2(d.getMinutes())}`; })() : '';
  return h('span.sched-mark', { title: t('예약 지시 {0}개', list.length) + '\n' + list.map(whenText).join('\n') + '\n' + t('눌러서 예약 보기·고치기'),
    onclick: (e) => { e.stopPropagation(); schedDialog(sid); } }, icon('clock'), hm ? h('span', hm) : null);
}

// ---------------------------------------------------------------- 대화 화면: 「한도 풀리면 바로 이어 하기」

const nearLimit = () => {
  const r = S.rate || {}, now = Date.now() / 1000;
  return [r.five_hour, r.seven_day].some((w) => w && (w.resetsAt || 0) > now && (w.status === 'rejected' || (w.utilization || 0) >= 0.8));
};

const canPick = (s) => engineKind(s.backend) !== 'codex';
const PICK_TIP = () => t('이어 하다가 골라야 할 것이 나오면 업무 페르소나가 대신 고르고 계속합니다. 고르기 전마다 코드를 커밋하고 되돌릴 지점을 만듭니다. 배포·푸시·외부 전송처럼 되돌릴 수 없는 선택은 남겨 둡니다.');
/** 예약 하나의 「선택은 페르소나가」 켜고 끄기 */
function pickToggle(x) {
  const inp = h('input', { type: 'checkbox', checked: !!x.pick, onchange: () => api(`/api/sched/${x.id}/update`, { pick: inp.checked }).then((r) => {
    if (r.items) S.sched = r.items;
    toast(inp.checked ? t('골라야 할 것이 나오면 페르소나가 대신 고릅니다') : t('골라야 할 것이 나오면 기다립니다'));
  }).catch((e) => { inp.checked = !inp.checked; toastErr(e); }) });
  return h('label.check.sb-pick', { title: PICK_TIP() }, inp, t('선택은 페르소나가'));
}

/** 한 번 눌러 「한도가 초기화되면 기본 이어 하기 글 보내기」 예약 */
export async function quickResume(sid) {
  try {
    const r = await api('/api/sched', { sid, when: 'reset' });
    if (r.item) S.sched = [...(S.sched || []).filter((x) => x.id !== r.item.id), r.item];
    toast(r.item && r.item.eta ? t('한도가 초기화되면({0}) 바로 이어 갑니다', fmtAt(r.item.eta)) : t('한도가 초기화되면 바로 이어 갑니다'),
      { action: { label: t('글 고치기'), fn: () => schedDialog(sid) } });
  } catch (e) { toastErr(e); }
}

/** 입력창 도구줄 단추 — Claude 세션이 한도에 걸렸거나(80% 이상 포함) 가까울 때, 아직 예약이 없으면 보인다 */
export function resumeBtn(s) {
  // 늘 보인다(12-24 사용자 「대화섹션 어디에도 보이지 않습니다」 — 한도 80% 이상일 때만 보이던 것을 바꿈)
  if (!s || !s.id) return null;
  const list = pendingOf(s.id);
  if (list.length) {   // 예약이 걸려 있음 — 보낼 시각을 보이고, 누르면 예약 창
    const first = list.map((x) => (x.when === 'at' ? x.at : x.eta)).filter(Boolean).sort((a, b) => a - b)[0];
    return h('button.btn.small.ghost.resume-btn.on', { type: 'button', title: list.map(whenText).join('\n') + '\n' + t('눌러서 예약 보기·고치기'), onclick: () => schedDialog(s.id) },
      icon('clock'), h('span.lbl', first ? t('예약됨 {0}', fmtAt(first)) : t('예약됨')));
  }
  if (engineKind(s.backend) !== 'claude') {   // 로컬 모델·Codex 는 한도가 없다 — 시각 예약 창만
    return h('button.btn.small.ghost.resume-btn', { type: 'button', title: t('정한 시각에 이 세션에 메시지를 보내도록 예약합니다'), onclick: () => schedDialog(s.id) },
      icon('clock'), h('span.lbl', t('예약')));
  }
  const hot = (s.limit_hit && runState(s) !== 'busy') || nearLimit();
  return h('button.btn.small.ghost.resume-btn' + (hot ? '.hot' : ''), { type: 'button',
    title: t('한도가 초기화되면 Bridge 가 이 세션에 「이어서 진행」을 보내도록 예약합니다(한 번 누르면 끝)') + '\n' + t('글·시각을 정하려면 세션 메뉴 「예약 지시」'),
    onclick: () => quickResume(s.id) },
    icon('clock'), h('span.lbl', t('한도 풀리면 이어 하기')));
}

/** 대화와 입력창 사이 막대 — 예약이 걸려 있으면 그 상태와 단추, 없는데 한도에 걸려 멈췄으면 「풀리면 바로 이어 하기」 */
export function resumeBar(s) {
  if (!s || !s.id) return null;
  const list = pendingOf(s.id).sort((a, b) => ((a.when === 'at' ? a.at : a.eta) || 9e12) - ((b.when === 'at' ? b.at : b.eta) || 9e12));
  const act = (x, path, okMsg) => api(`/api/sched/${x.id}/${path}`, {}).then((r) => { if (r && r.items) S.sched = r.items; okMsg && toast(okMsg); }).catch(toastErr);
  if (list.length) {
    const x = list[0];
    const what = x.auto || x.when === 'reset' ? t('한도가 풀리면 이어 하기') : t('예약한 메시지');
    return h('div.sched-bar',
      icon('clock'),
      h('span.sb-what', what),
      h('span.sb-when', { title: (x.text || '').slice(0, 300) }, whenText(x)),
      x.note ? h('span.sb-note.faint', x.note) : null,
      list.length > 1 ? h('span.chip', t('외 {0}개', list.length - 1)) : null,
      h('span.grow'),
      canPick(s) ? pickToggle(x) : null,
      h('button.btn.small.primary', { title: t('기다리지 않고 지금 보냅니다 — 아직 한도가 막혀 있으면 다시 한도 오류가 날 수 있습니다'), onclick: () => act(x, 'fire', t('곧 보냅니다')) }, t('지금 이어 하기')),
      h('button.btn.small', { onclick: () => schedDialog(s.id) }, t('고치기')),
      h('button.btn.small', { onclick: () => act(x, 'cancel', t('예약을 취소했습니다')) }, t('취소')));
  }
  // 세션이 지금 일하는 중이면(한도가 풀려 새 턴이 도는 중) 띠를 숨긴다 — 한도에 걸린 턴은 끝나므로 「일하는 중 + 한도 멈춤」은 지난 표시
  if (s.limit_hit && engineKind(s.backend) === 'claude' && runState(s) !== 'busy') {
    const rs = s.limit_reset && s.limit_reset * 1000 > Date.now() ? t('{0} 초기화 예상', fmtAt(s.limit_reset)) : '';
    return h('div.sched-bar.warn',
      icon('alert'),
      h('span.sb-what', t('한도에 걸려 멈췄습니다')),
      rs ? h('span.sb-when', rs) : null,
      h('span.grow'),
      h('button.btn.small.primary', { title: t('한도가 초기화되면 Bridge 가 이 세션에 「이어서 진행」을 보냅니다'), onclick: () => quickResume(s.id) }, icon('clock'), t('풀리면 바로 이어 하기')),
      h('button.btn.small', { onclick: () => schedDialog(s.id) }, t('예약 지시…')));
  }
  return null;
}

function itemRow(x, { onEdit, showSess, close } = {}) {
  const [ic, cls] = STATE[x.state] || STATE.wait;
  const s = S.sessions.get(x.sid);
  const wait = x.state === 'wait';
  const act = (path, okMsg) => api(`/api/sched/${x.id}/${path}`, {}).then((r) => { if (r && r.items) S.sched = r.items; okMsg && toast(okMsg); }).catch(toastErr);
  return h('div.sched-item' + (wait ? '' : '.done'),
    h('div.sched-top',
      h('span.sched-st' + (cls ? '.' + cls : ''), { title: STATE_LABEL()[x.state] || x.state }, icon(ic)),
      showSess ? h('a.sched-sess', { href: '#/s/' + x.sid, onclick: () => close && close() }, (s && s.title) || t('세션')) : null,
      x.auto ? h('span.chip', { title: t('한도에 걸려 멈춘 턴을 보고 Bridge 가 저절로 만든 예약') }, t('자동')) : null,
      x.pick ? h('span.chip', { title: PICK_TIP() }, icon('brain'), t('페르소나 선택')) : null,
      h('span.sched-when', wait ? whenText(x) : (STATE_LABEL()[x.state] || '') + (x.done_at ? ' · ' + fmtAt(x.done_at) : '')),
      h('span.grow'),
      wait ? h('button.btn.small', { title: t('기다리지 않고 지금 보냅니다(세션이 작업 중이면 끝난 뒤 바로)'), onclick: () => act('fire', t('곧 보냅니다')) }, t('지금 보내기')) : null,
      wait && onEdit ? h('button.btn.small', { onclick: () => onEdit(x) }, t('고치기')) : null,
      wait ? h('button.btn.small.danger', { onclick: () => act('cancel', t('예약을 취소했습니다')) }, t('취소')) : null),
    x.note && wait ? h('div.sched-note', x.note) : null,
    h('div.sched-text', (x.text || '').length > 300 ? x.text.slice(0, 300) + '…' : x.text));
}

/** 세션 하나의 예약 창 */
export async function schedDialog(sid) {
  const s = S.sessions.get(sid);
  if (!s) return;
  const claude = engineKind(s.backend) === 'claude';
  let info = { resume_text: '', reset: null };
  try { info = await api('/api/sched'); if (info.items) S.sched = info.items; } catch { }
  let editing = null;
  const ta = h('textarea.input.sched-ta', { rows: 5, placeholder: t('보낼 메시지') });
  ta.value = info.resume_text || '';
  ta.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
  const whenReset = h('input', { type: 'radio', name: 'sched-when', value: 'reset', checked: claude, disabled: !claude });
  const whenAt = h('input', { type: 'radio', name: 'sched-when', value: 'at', checked: !claude });
  const atIn = h('input.input', { type: 'datetime-local', style: { width: 'auto' } });
  const setAt = (ms) => { const d = new Date(ms); atIn.value = `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}`; whenAt.checked = true; };
  setAt(Date.now() + 3600000);
  whenAt.checked = !claude;
  atIn.addEventListener('focus', () => { whenAt.checked = true; });
  const quick = [[30, t('+30분')], [60, t('+1시간')], [180, t('+3시간')], [300, t('+5시간')]].map(([m, lb]) => h('button.btn.small', { type: 'button', onclick: () => setAt(Date.now() + m * 60000) }, lb));
  const resetLine = info.reset && info.reset * 1000 > Date.now() ? t('다음 초기화 예상 {0}({1})', fmtAt(info.reset), left(info.reset)) : t('다음 초기화 시각을 모릅니다 — 가까운 때 확인해 정합니다');
  const pickIn = h('input', { type: 'checkbox' });
  const listEl = h('div.sched-list');
  const formTitle = h('b');
  const okBtn = h('button.btn.primary', { onclick: () => save() });
  const resetForm = () => {
    editing = null;
    formTitle.textContent = t('새 예약');
    okBtn.textContent = t('예약하기');
    pickIn.checked = !!(S.settings && S.settings.auto_pick);
    ta.value = info.resume_text || '';
  };
  const edit = (x) => {
    editing = x;
    formTitle.textContent = t('예약 고치기');
    okBtn.textContent = t('저장');
    ta.value = x.text || '';
    pickIn.checked = !!x.pick;
    if (x.when === 'at') setAt(x.at * 1000); else whenReset.checked = true;
    ta.focus();
  };
  const draw = () => {
    const mine = (S.sched || []).filter((x) => x.sid === sid).sort((a, b) => (a.state !== 'wait') - (b.state !== 'wait') || (b.created || 0) - (a.created || 0));
    listEl.replaceChildren(...(mine.length ? mine.map((x) => itemRow(x, { onEdit: edit })) : [h('div.faint', t('이 세션에 예약이 없습니다.'))]));
  };
  const save = async () => {
    const when = whenAt.checked ? 'at' : 'reset';
    const at = when === 'at' ? new Date(atIn.value).getTime() / 1000 : null;
    if (when === 'at' && !(at > 0)) { toast(t('보낼 시각을 고르세요'), { err: true }); return; }
    try {
      if (editing) {
        const r = await api(`/api/sched/${editing.id}/update`, { text: ta.value, when, at, pick: pickIn.checked });
        if (r.items) S.sched = r.items;
        toast(t('예약을 고쳤습니다'));
      } else {
        const r = await api('/api/sched', { sid, text: ta.value, when, at, pick: pickIn.checked });
        if (r.item) S.sched = [...(S.sched || []).filter((x) => x.id !== r.item.id), r.item];
        toast(when === 'reset' ? t('한도가 초기화되면 보냅니다') : t('{0}에 보냅니다', fmtAt(at)));
      }
      resetForm();
      draw();
    } catch (e) { toastErr(e); }
  };
  resetForm();
  draw();
  const m = modal({
    title: t('예약 지시 — {0}', s.title || t('새 세션')),
    cls: 'sched-modal',
    body: h('div.sched-body',
      h('p.faint', { style: { margin: '0 0 8px' } }, t('Claude 요금제 한도가 초기화되면, 또는 정한 시각에 Bridge 서버가 이 세션에 메시지를 대신 보냅니다. 세션이 작업 중이면 끝난 뒤 보내고, 브라우저를 닫아도 됩니다.'), ' ',
        h('a', { href: '#', onclick: (e) => { e.preventDefault(); m.close(); schedListDialog(); } }, t('모든 예약 보기'))),
      listEl,
      h('div.sched-form',
        formTitle,
        ta,
        h('label.check', whenReset, t('한도가 초기화되면'), h('span.faint', ' ' + (claude ? resetLine : t('(Claude 세션에서만)')))),
        h('div.sched-at', h('label.check', whenAt, t('정한 시각에')), atIn, ...quick),
        canPick(s) ? h('label.check', pickIn, t('골라야 할 것이 나오면 페르소나가 대신 고르고 계속')) : null,
        canPick(s) ? h('small.faint', PICK_TIP()) : null,
        h('small.faint', t('설정에서 「한도에 걸리면 자동으로 이어 하기 예약」을 켜 두면, 한도 때문에 멈춘 턴은 이 창에 「자동」 예약이 저절로 생깁니다.')))),
    foot: [h('button.btn', { onclick: () => m.close() }, t('닫기')), okBtn],
  });
  // 다른 창·서버 쪽 변화(보냄·상태 글)를 따라 그린다
  const timer = setInterval(() => { if (!document.body.contains(m.box)) { clearInterval(timer); return; } draw(); }, 2000);
}

/** 아래 상태 줄의 한도 창에 넣는 전체 예약 칸 */
export function schedSection(close) {
  const all = (S.sched || []).filter((x) => x.state === 'wait').sort((a, b) => (a.eta || 9e12) - (b.eta || 9e12));
  const auto = S.settings && S.settings.auto_resume !== false;
  return h('div.sbp-row.sched-sec',
    h('div.sbp-h', h('span', t('예약 지시')), h('span.grow'), h('b', all.length ? tn(all.length, '{0}개 기다림', '{0} waiting', '{0} waiting') : '—'),
      h('button.btn.small', { type: 'button', onclick: () => { close && close(); schedListDialog(); } }, t('모두 보기'))),
    all.length ? h('div.sched-list.compact', all.map((x) => itemRow(x, { showSess: true, close }))) : null,
    h('div.sbp-s', auto ? t('한도에 걸려 멈춘 Claude 턴은 초기화 뒤 자동으로 이어 갑니다. 세션 메뉴 「예약 지시」로 보낼 글·시각을 정할 수 있습니다.')
      : t('자동 이어 하기가 꺼져 있습니다(설정). 세션 메뉴 「예약 지시」로 직접 예약할 수 있습니다.')));
}

/** 모든 예약 창: 기다리는 것 + 끝난 기록. 칸으로 거르고, 줄마다 세션 열기·지금 보내기·고치기(그 세션의 예약 창)·취소 */
export async function schedListDialog() {
  let items = [], keep = 60, filter = 'wait';
  const listEl = h('div.sched-list');
  const tabsEl = h('div.sched-tabs');
  const load = async () => {
    try { const r = await api('/api/sched?all=1'); items = r.items || []; keep = r.keep || keep; } catch (e) { toastErr(e); }
    draw();
  };
  const TABS = () => [['wait', t('기다림')], ['sent', t('보냄')], ['failed', t('못 보냄')], ['cancelled', t('취소됨')], ['all', t('전체')]];
  const draw = () => {
    const cnt = (k) => (k === 'all' ? items.length : items.filter((x) => x.state === k).length);
    tabsEl.replaceChildren(...TABS().map(([k, lb]) => h('button.btn.small' + (filter === k ? '.primary' : ''), { type: 'button', onclick: () => { filter = k; draw(); } }, `${lb} ${cnt(k)}`)));
    const rows = items.filter((x) => filter === 'all' || x.state === filter)
      .sort((a, b) => (a.state !== 'wait') - (b.state !== 'wait') || (a.state === 'wait' ? (a.eta || 9e12) - (b.eta || 9e12) : (b.done_at || 0) - (a.done_at || 0)));
    listEl.replaceChildren(...(rows.length ? rows.map((x) => itemRow(x, { showSess: true, close: () => m.close(), onEdit: (y) => { m.close(); schedDialog(y.sid); } }))
      : [h('div.faint', filter === 'wait' ? t('기다리는 예약이 없습니다. 세션 메뉴 「예약 지시」에서 만들 수 있습니다.') : t('해당하는 예약이 없습니다.'))]));
  };
  const clearBtn = h('button.btn', { title: t('보냄·못 보냄·취소된 기록을 지웁니다(기다리는 예약은 그대로)'), onclick: async () => {
    try { await api('/api/sched/clear', {}); await load(); toast(t('끝난 기록을 지웠습니다')); } catch (e) { toastErr(e); }
  } }, t('끝난 기록 지우기'));
  const m = modal({
    title: t('모든 예약'),
    cls: 'sched-modal',
    body: h('div.sched-body',
      h('p.faint', { style: { margin: '0' } }, t('모든 세션의 예약 지시입니다. 끝난 기록은 최근 {0}개까지 남습니다.', keep)),
      tabsEl, listEl),
    foot: [clearBtn, h('span.grow'), h('button.btn', { onclick: () => m.close() }, t('닫기'))],
    onClose: () => off(),
  });
  const off = on('sched', load);     // 보냄·상태 글이 바뀌면 다시 받아 그린다
  await load();
}

export const schedCount = () => (S.sched || []).filter((x) => x.state === 'wait').length;
