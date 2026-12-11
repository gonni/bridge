// 대화 흐름 요약(로컬 Qwen4, server/sumup.py) · 맥락 이어 새 세션(요약·결정·규칙·남은 일을 첫 메시지로 넘김).
// 세션 메뉴·머리줄 「요약」 단추에서 연다.
import { h, icon, api, toast, toastErr, modal, LS } from './util.js';
import { S, on, project } from './state.js';
import { startSession } from './chat.js';

const live = new Map();   // sid → 진행 사건
on('sumup', (ev) => { live.set(ev.sid, ev); for (const f of watchers) f(ev); });
const watchers = new Set();

const one = (t, n = 60) => { const x = String(t || '').replace(/\s+/g, ' ').trim(); return x.length > n ? x.slice(0, n) + '…' : x; };
const fmtWhen = (t) => (t || '').replace('T', ' ').slice(0, 16);
const SECTIONS = [
  ['overview', '요약'], ['flow', '질의·응답 흐름'], ['decisions', '확정된 결정'], ['rules', '지켜야 할 규칙·선호'], ['open', '남은 일'], ['files', '관련 파일'],
];

async function fetchSum(sid) { return api(`/api/sessions/${sid}/summary`); }
async function startSum(sid) { return api(`/api/sessions/${sid}/summary`, {}); }

/** 요약이 없거나 대화가 그 뒤로 길어졌으면 새로 만들고, 끝나면 결과를 돌려준다(진행은 onTick으로) */
function waitSum(sid, onTick) {
  return new Promise((resolve, reject) => {
    const f = (ev) => {
      if (ev.sid !== sid) return;
      onTick && onTick(ev);
      if (ev.state === 'done') { watchers.delete(f); fetchSum(sid).then((d) => resolve(d.result), reject); }
      if (ev.state === 'error') { watchers.delete(f); reject(new Error(ev.error || '요약 실패')); }
    };
    watchers.add(f);
    // 알림을 놓쳐도 끝나면 알 수 있게
    const poll = setInterval(async () => {
      if (!watchers.has(f)) { clearInterval(poll); return; }
      try { const d = await fetchSum(sid); if (!d.running && d.result && d.result.ts >= started) { watchers.delete(f); clearInterval(poll); resolve(d.result); } } catch { }
    }, 5000);
    const started = Date.now() / 1000 - 2;
  });
}

function progressEl() {
  const txt = h('span', 'Qwen4가 대화를 읽는 중…');
  const bar = h('div.su-bar', h('i'));
  const el = h('div.su-prog', h('span.spin'), txt, bar);
  const t0 = Date.now();
  const tick = (ev) => {
    const sec = Math.round((Date.now() - t0) / 1000);
    if (ev && ev.total) {
      bar.firstChild.style.width = Math.round(100 * (ev.done || 0) / ev.total) + '%';
      txt.textContent = `${ev.note ? ev.note + ' · ' : ''}${ev.done >= ev.total - 1 ? '전체 정리 중' : `묶음 ${ev.done + 1}/${ev.total - 1} 읽는 중`} · ${sec}초`;
    } else txt.textContent = `Qwen4가 대화를 읽는 중… ${sec}초`;
  };
  const iv = setInterval(() => tick(el._last), 1000);
  return { el, tick: (ev) => { el._last = ev; tick(ev); }, stop: () => clearInterval(iv) };
}

/** 요약 받기: 있으면 바로, 없거나 force면 새로 만들기 */
async function getSummary(sid, box, force) {
  let d = await fetchSum(sid);
  const s = S.sessions.get(sid) || {};
  const stale = !!(d.result && s.updated && d.result.ts && s.updated > d.result.ts + 5);
  if (d.result && !force && !d.running) return { result: d.result, stale };
  const pg = progressEl();
  box.replaceChildren(pg.el);
  if (!d.running) await startSum(sid);
  try { return { result: await waitSum(sid, pg.tick), stale: false }; } finally { pg.stop(); }
}

function list(items, ordered) { return h(ordered ? 'ol.su-list' : 'ul.su-list', items.map((x) => h('li', x))); }

function renderSum(r) {
  return h('div.su',
    h('div.su-meta', `${fmtWhen(r.t)} 기준 · 질의 ${r.n_turns}개 · ${r.model} · ${r.elapsed}초${r.reused ? ` · 앞 묶음 ${r.reused}개 다시 씀` : ''}${r.kofix ? ` · 한자 ${r.kofix}낱말 정제` : ''}`),
    r.title ? h('h3.su-title', r.title) : null,
    h('p.su-over', r.overview),
    r.decisions.length ? [h('h4', '확정된 결정'), list(r.decisions)] : null,
    r.rules.length ? [h('h4', '지켜야 할 규칙·선호'), list(r.rules)] : null,
    r.open.length ? [h('h4', '남은 일'), list(r.open)] : null,
    r.files.length ? [h('h4', '관련 파일'), h('div.su-files', r.files.map((f) => h('code', f)))] : null,
    h('h4', `질의·응답 흐름 (${r.flow.length})`),
    h('div.su-flow', r.flow.map((f) => h('div.su-turn',
      h('div.su-n', f.n), h('div', h('div.su-q', f.q), h('div.su-a', f.a), h('div.su-t', f.t))))));
}

export function toMarkdown(r, title) {
  const L = [`# ${r.title || title || '대화 요약'}`, '', r.overview, ''];
  for (const [k, label] of [['decisions', '확정된 결정'], ['rules', '지켜야 할 규칙·선호'], ['open', '남은 일'], ['files', '관련 파일']]) {
    if (r[k].length) L.push(`## ${label}`, ...r[k].map((x) => `- ${x}`), '');
  }
  L.push('## 질의·응답 흐름', ...r.flow.map((f) => `${f.n}. ${f.q}\n   → ${f.a}`));
  return L.join('\n');
}

// ======================================================================== 요약 창

export async function openSummary(sid) {
  const s = S.sessions.get(sid);
  if (!s) return;
  const box = h('div', h('div.su-prog', h('span.spin'), '불러오는 중…'));
  const foot = h('div.su-foot');
  const m = modal({ title: `대화 흐름 요약 — ${one(s.title) || '세션'}`, cls: 'lg', body: box, foot });
  let cur = null;
  const draw = (r, stale) => {
    cur = r;
    box.replaceChildren(stale ? h('div.su-stale', '요약한 뒤에 대화가 더 이어졌습니다 — 「다시 요약」으로 새로 만드세요.') : null, renderSum(r));
    foot.replaceChildren(
      h('button.btn', { onclick: () => run(true) }, icon('refresh'), '다시 요약'),
      h('button.btn', { onclick: () => navigator.clipboard?.writeText(toMarkdown(cur, s.title)).then(() => toast('Markdown으로 복사했습니다')) }, icon('copy'), '복사'),
      h('span', { style: { flex: '1' } }),
      h('button.btn.primary', { onclick: () => { m.close(); openHandoff(sid, cur); } }, icon('ext'), '이 맥락으로 새 세션'));
  };
  const run = async (force) => {
    foot.replaceChildren();
    try { const { result, stale } = await getSummary(sid, box, force); draw(result, stale); }
    catch (e) { box.replaceChildren(h('div.msg-note.error', '요약하지 못했습니다: ' + e.message)); foot.replaceChildren(h('button.btn', { onclick: () => run(true) }, '다시 시도')); }
  };
  run(false);
}

// ======================================================================== 맥락 이어 새 세션

export function handoffText(sid, r, picks, topic) {
  const s = S.sessions.get(sid) || {};
  const p = project(s.project) || {};
  const esc = (x) => String(x || '').replace(/"/g, "'");
  const L = [`# 이전 대화에서 넘겨받은 맥락`,
    `원래 세션: 「${one(s.title, 80) || '세션'}」 (프로젝트 ${p.name || ''}, ${fmtWhen(r.t)} 기준 요약, 질의 ${r.n_turns}개)`,
    r.path ? `원래 대화 기록 파일: ${r.path} — 자세한 내용이 필요하면 읽어도 된다.` : '', ''];
  if (picks.overview) L.push('## 요약', r.overview, '');
  if (picks.flow && r.flow.length) L.push('## 지금까지의 흐름', ...r.flow.map((f) => `${f.n}. ${f.q} → ${f.a}`), '');
  if (picks.decisions && r.decisions.length) L.push('## 확정된 결정', ...r.decisions.map((x) => `- ${x}`), '');
  if (picks.rules && r.rules.length) L.push('## 지켜야 할 규칙·선호(이 세션에서도 그대로 따른다)', ...r.rules.map((x) => `- ${x}`), '');
  if (picks.open && r.open.length) L.push('## 남은 일', ...r.open.map((x) => `- ${x}`), '');
  if (picks.files && r.files.length) L.push('## 관련 파일', ...r.files.map((x) => `- ${x}`), '');
  L.push('위 맥락은 참고용이다. 아래 새 요청을 이어서 처리한다.');
  const body = L.filter((x, i) => x !== '' || L[i - 1] !== '').join('\n').trim();
  const ask = (topic || '').trim() || '위 맥락을 확인하고, 이어서 무엇을 할지 짧게 정리한 뒤 제게 물어봐 주세요.';
  return `<bridge-handoff from="${sid}" title="${esc(one(s.title) || '세션')}">\n${body}\n</bridge-handoff>\n\n${ask}`;
}

export async function openHandoff(sid, r0) {
  const s = S.sessions.get(sid);
  if (!s) return;
  const box = h('div', h('div.su-prog', h('span.spin'), '불러오는 중…'));
  const foot = h('div.su-foot');
  const m = modal({ title: '맥락 이어 새 세션', cls: 'lg', body: box, foot });
  let r = r0;
  if (!r) {
    try { r = (await getSummary(sid, box, false)).result; }
    catch (e) { box.replaceChildren(h('div.msg-note.error', '요약하지 못했습니다: ' + e.message)); return; }
  }
  const picks = { overview: true, flow: false, decisions: true, rules: true, open: true, files: true, ...LS.get('handoff.picks', {}) };
  const topic = h('textarea.input', { rows: 3, placeholder: '새 세션에서 이어서 할 일 — 예: 업무 지도 화면에 검색 기능 추가 (비우면 맥락 확인 뒤 물어봄)', oninput: () => regen() });
  const prev = h('textarea.input.su-prev', { rows: 12, spellcheck: false, oninput: () => { edited = true; } });
  let edited = false;
  const regen = () => { if (!edited) prev.value = handoffText(sid, r, picks, topic.value); };
  const chk = (k, label, n) => h('label.check', h('input', { type: 'checkbox', checked: picks[k] ? true : null, onchange: (e) => {
    picks[k] = e.target.checked; LS.set('handoff.picks', picks);
    if (edited && !confirm('미리보기를 손으로 고쳤습니다. 고른 항목대로 다시 만들까요?')) return;
    edited = false; regen();
  } }), label, n != null ? h('span.faint', ` ${n}`) : null);
  const projSel = h('select.input', S.projects.map((p) => h('option', { value: p.id, selected: p.id === s.project ? true : null }, p.name)));
  const backSel = h('select.input', [['claude', 'Claude'], ['qwen', `Qwen4 (${S.where})`]].map(([v, t]) => h('option', { value: v, selected: v === (s.backend || 'claude') ? true : null }, t)));
  box.replaceChildren(h('div.su-form',
    h('div.su-meta', `「${one(s.title) || '세션'}」 요약(${fmtWhen(r.t)} 기준, 질의 ${r.n_turns}개)을 새 세션의 첫 메시지에 넣어 보냅니다. 전역 규칙(CLAUDE.md)은 새 세션에도 원래 적용됩니다.`),
    h('label', '새 세션에서 할 일'), topic,
    h('label', '넘길 것'),
    h('div.su-picks', chk('overview', '요약'), chk('decisions', '결정', r.decisions.length), chk('rules', '규칙·선호', r.rules.length),
      chk('open', '남은 일', r.open.length), chk('files', '파일', r.files.length), chk('flow', '질의 흐름 전체', r.flow.length)),
    h('div.su-row', h('div', h('label', '프로젝트'), projSel), h('div', h('label', '엔진'), backSel)),
    h('label', '첫 메시지 미리보기(고쳐도 됩니다)'), prev));
  regen();
  setTimeout(() => topic.focus(), 30);
  foot.replaceChildren(h('span.faint', { style: { marginRight: 'auto' } }, '원래 세션은 그대로 남습니다'),
    h('button.btn', { onclick: () => m.close() }, '취소'),
    h('button.btn.primary', { onclick: async () => {
      const pid = projSel.value, backend = backSel.value;
      const same = backend === (s.backend || 'claude');
      const t = topic.value.trim();
      m.close();
      try {
        await startSession({ pid, backend, model: same ? s.model : undefined, mode: s.mode, effort: same ? s.effort : undefined,
          title: (t ? t.split('\n')[0] : one(s.title, 50) + ' (이어서)').slice(0, 60), text: prev.value });
        toast('새 세션을 시작했습니다 — 맥락을 첫 메시지로 넘겼습니다');
      } catch (e) { if (e.message !== 'draft') toastErr(e); }
    } }, icon('send'), '새 세션 시작'));
}
