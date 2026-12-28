// 페르소나 자동 선택(server/autopick.py) · 되돌릴 지점(server/checkpoint.py)
//  · pickBar(s)       대화와 입력창 사이 막대 — 자동 선택이 켜져 있음 / 앞 지점으로 되돌린 상태
//  · cpMark(sid, cp)  대화 속 표시 — 무엇을 대신 골랐나, 「이 앞으로 되돌리기」
//  · rewindDialog(sid, focus)  지점 목록 창 — 바뀔 파일을 보고 되돌리기, 지금 지점 저장
//  · autopickEl(texts)  페르소나가 대신 보낸 메시지
import { h, icon, api, modal, toast, toastErr, clock } from './util.js';
import { S, runState } from './state.js';
import { t, tn, LOCALE } from './i18n.js';

const SURE = () => ({ high: t('확신 높음'), mid: t('확신 보통'), low: t('확신 낮음') });
const said = (p) => [...(p.labels || []), ...(p.answer ? [p.answer] : [])].join(', ');
const when = (ts) => new Date(ts * 1000).toLocaleString(LOCALE, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });

const pickLines = (cp) => (cp.picks || []).map((p) => h('div.cp-pick',
  h('div.q', p.q), h('div.a', icon('brain'), h('b', said(p)), h('span.chip.' + p.sure, SURE()[p.sure] || p.sure)), p.why ? h('small.faint', p.why) : null));

function codeLine(cp) {
  const c = cp.code || {};
  const where = c.shadow ? t('Bridge 보관 저장소') : c.aside ? t('보관용 커밋') : c.branch || 'HEAD';
  const sk = (c.skipped || []).filter((x) => x.why);
  return h('div.cp-code', icon('git'), h('span.mono', { title: c.commit }, (c.commit || '').slice(0, 9)), h('span', where),
    h('span.faint', c.made ? tn(c.files, '파일 {0}개 커밋', '{0} file committed', '{0} files committed') : t('새로 커밋할 것 없음')),
    sk.length ? h('span.chip.warn', { title: t('커밋에서 뺀 파일 — 되돌려도 건드리지 않습니다') + '\n' + sk.map((x) => x.p + ' · ' + x.why).join('\n') }, t('뺀 파일 {0}', sk.length)) : null);
}

/** 대화 속 지점 표시(그 답 바로 뒤) */
export function cpMark(sid, cp) {
  if (cp.kind === 'undo') return null;
  const auto = cp.kind === 'auto';
  return h('details.cp-mark', { dataset: { cp: cp.id }, open: auto },
    h('summary', icon(auto ? 'brain' : 'pin'), h('b', auto ? t('페르소나가 대신 골랐습니다') : t('되돌릴 지점')), h('span.faint', clock(cp.ts)), h('span.grow'),
      h('button.btn.small', { type: 'button', title: t('이 지점의 코드와 대화로 돌아갑니다 — 바뀔 파일을 먼저 보여 줍니다'), onclick: (e) => { e.preventDefault(); rewindDialog(sid, cp.id); } }, icon('refresh'), auto ? t('고르기 전으로 되돌리기') : t('여기로 되돌리기'))),
    pickLines(cp), codeLine(cp));
}

/** 페르소나가 대신 보낸 답 메시지 — 사용자가 쓴 글이 아님을 보인다 */
export function autopickEl(texts, ts) {
  const m = /^\s*<bridge-autopick[^>]*>([\s\S]*?)<\/bridge-autopick>\s*/.exec(texts);
  if (!m) return null;
  return h('div.msg-user', h('div.bubble.auto-pick', texts.slice(m[0].length).trim()),
    h('div.ro-chip', { title: m[1] }, icon('brain'), t('페르소나가 대신 보냄')), h('div.meta', ts ? clock(ts) : ''));
}

/** 자동 선택 상태 · 되돌린 뒤 안내 막대 */
export function pickBar(s) {
  if (!s || !s.id) return null;
  const w = s.rewound;
  if (w) {
    const what = { both: t('대화와 코드를 {0} 지점으로 되돌렸습니다', when(w.ts)), chat: t('대화를 {0} 지점으로 되돌렸습니다', when(w.ts)), code: t('코드를 {0} 지점으로 되돌렸습니다', when(w.ts)) }[w.what];
    return h('div.sched-bar', icon('refresh'), h('span.sb-what', what), h('span.sb-note.faint', w.what === 'code' ? '' : t('메시지를 보내면 여기서부터 이어집니다')), h('span.grow'),
      w.undo ? h('button.btn.small', { title: t('되돌리기 직전의 코드와 대화로 돌아갑니다'), onclick: () => rewindDialog(w.from || s.id, w.undo) }, t('되돌리기 취소')) : null);
  }
  const ap = s.autopick;
  if (!ap || !ap.on) return null;
  const st = runState(s);
  const held = st === 'ask' && ap.note;
  return h('div.sched-bar' + (held ? '.warn' : ''), icon('brain'), h('span.sb-what', t('페르소나 자동 선택 켜짐')),
    ap.n ? h('span.sb-when', tn(ap.n, '{0}번 대신 고름', '{0} choice made', '{0} choices made')) : null,
    h('span.sb-note.faint', ap.note || (st === 'ask' ? t('페르소나가 고르는 중…') : '')),
    h('span.grow'),
    h('button.btn.small', { onclick: () => rewindDialog(s.id) }, t('되돌릴 지점')),
    h('button.btn.small', { title: t('이제부터는 직접 고릅니다 — 도는 작업은 멈추지 않습니다'), onclick: () => api(`/api/sessions/${s.id}/autopick-off`, {}).then(() => toast(t('페르소나 자동 선택을 껐습니다'))).catch(toastErr) }, t('끄기')));
}

const DO = () => ({ edit: ['edit', t('내용이 돌아감')], back: ['plus', t('지운 파일이 살아남')], gone: ['trash', t('그 뒤 생긴 파일 — 지워짐')] });
const KIND = () => ({ auto: [t('페르소나가 고르기 전'), 'brain'], manual: [t('직접 저장'), 'pin'], undo: [t('되돌리기 직전'), 'refresh'] });

export async function rewindDialog(sid, focus) {
  const listEl = h('div.cp-list');
  let items = [], alive = true;
  const m = modal({ title: t('되돌릴 지점'), cls: 'lg', onClose: () => { alive = false; },
    body: h('div.cp-body', h('p.faint', { style: { margin: 0 } }, t('지점마다 그때의 코드(커밋)와 대화 위치가 있습니다. 되돌리기 직전 상태도 저장하므로 다시 취소할 수 있습니다. 배포나 외부 전송처럼 작업 폴더 밖에서 일어난 일은 돌아오지 않습니다.')), listEl),
    foot: [h('button.btn', { title: t('지금 코드를 커밋하고 대화 위치를 기록합니다'), onclick: (e) => saveNow(e.currentTarget) }, icon('pin'), t('지금 지점 저장')), h('span.grow'), h('button.btn', { onclick: () => m.close() }, t('닫기'))] });

  async function saveNow(btn) {
    btn.disabled = true;
    try { await api(`/api/sessions/${sid}/checkpoint`, {}); toast(t('지금 지점을 저장했습니다')); await load(); }
    catch (e) { toastErr(e); }
    btn.disabled = false;
  }
  async function go(cp, what, btns, busy) {
    btns.forEach((b) => { b.disabled = true; });
    try {
      const r = await api(`/api/sessions/${sid}/rewind`, { cp: cp.id, what, force: busy });
      m.close();
      const c = r.code;
      toast((c ? tn(c.back + c.gone, '파일 {0}개를 되돌렸습니다', '{0} file restored', '{0} files restored') : t('대화를 되돌렸습니다'))
        + (c && c.kept.length ? ' · ' + t('{0}개는 저장본이 없어 그대로 두었습니다', c.kept.length) : ''));
      if (r.sid !== sid) location.hash = '#/s/' + r.sid;
    } catch (e) { toastErr(e); btns.forEach((b) => { b.disabled = false; }); }
  }
  async function detail(cp, box) {
    box.replaceChildren(h('span.spin'), t('바뀔 것을 비교하는 중…'));
    let d;
    try { d = await api(`/api/sessions/${sid}/checkpoints/${cp.id}`); }
    catch (e) { box.replaceChildren(h('div.msg-note.error', e.message)); return; }
    if (!alive) return;
    const others = d.others || [], busy = others.some((o) => o.busy);
    const btns = [];
    const mk = (what, label, primary, off) => { const b = h('button.btn.small' + (primary ? '.primary' : ''), { type: 'button', disabled: off, onclick: () => go(cp, what, btns.filter((x) => !x.dataset.off), busy) }, label); if (off) b.dataset.off = '1'; btns.push(b); return b; };
    const noChat = d.chat === 'none';
    box.replaceChildren(
      d.n ? h('div.cp-files', d.files.map((f) => { const [ic, lb] = DO()[f.do]; return h('div', { title: lb }, icon(ic), h('span.mono', f.p), h('small.faint', lb)); }), d.n > d.files.length ? h('div.faint', t('외 {0}개', d.n - d.files.length)) : null)
        : h('div.faint', t('코드는 지금과 같습니다.')),
      d.commits.length ? h('div.faint', { title: d.commits.join('\n') }, t('그 뒤 커밋 {0}개는 기록에 남고, 파일 내용만 돌아갑니다(커밋 안 된 변경으로 보입니다).', d.commits.length)) : null,
      d.kept.length ? h('div.faint', { title: d.kept.join('\n') }, t('저장본이 없는 파일 {0}개는 건드리지 않습니다.', d.kept.length)) : null,
      others.length ? h('div.msg-note.warn', icon('alert'), t('같은 폴더에서 그 뒤에 일한 다른 세션이 있습니다: {0}. 코드를 되돌리면 그 수정도 함께 돌아갑니다.', others.slice(0, 4).map((o) => '「' + (o.title || t('세션')) + '」' + (o.busy ? ' ' + t('(지금 작업 중)') : '')).join(', '))) : null,
      d.chat === 'new' ? h('div.faint', t('그 뒤 대화가 압축되어, 대화는 그 지점까지 복사한 새 세션으로 열립니다.')) : null,
      noChat ? h('div.faint', t('이 지점의 대화는 되돌릴 수 없어 코드만 되돌립니다.')) : null,
      h('div.cp-acts', mk('both', t('대화와 코드 되돌리기'), true, noChat), mk('chat', t('대화만'), false, noChat), mk('code', t('코드만'), noChat, !d.n)));
  }
  function row(cp) {
    const [lb, ic] = KIND()[cp.kind] || KIND().manual;
    const box = h('div.cp-detail');
    const el = h('details.cp-item', { dataset: { cp: cp.id }, ontoggle: () => { if (el.open && !box.firstChild) detail(cp, box); } },
      h('summary', icon(ic), h('b', lb), h('span.faint', when(cp.ts)), h('span.cp-sum', (cp.picks || []).map((p) => said(p)).join(' · '))),
      pickLines(cp), codeLine(cp), box);
    return el;
  }
  async function load() {
    try { items = (await api(`/api/sessions/${sid}/checkpoints`)).items || []; } catch (e) { toastErr(e); }
    if (!alive) return;
    listEl.replaceChildren(...(items.length ? items.slice().reverse().map(row)
      : [h('div.faint', t('아직 지점이 없습니다. 페르소나가 대신 고르기 전에 저절로 생기고, 아래 단추로 직접 만들 수도 있습니다.'))]));
    const f = focus && listEl.querySelector(`[data-cp="${focus}"]`);
    if (f) { f.open = true; f.scrollIntoView({ block: 'nearest' }); }
  }
  listEl.replaceChildren(h('span.spin'));
  await load();
}
