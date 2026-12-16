// 결정 도우미 — 마지막 답에서 「내가 정해야 할 것」을 보조 모델이 객관식으로 뽑아 별도 창에 보인다(server/decide.py).
// 이 창의 요약·질문은 대화에 들어가지 않는다. 고른 것(아래 「보낼 글」)만 그 세션에 메시지로 보낸다.
import { h, icon, api, modal } from './util.js';
import { S } from './state.js';
import { t, L, LOCALE } from './i18n.js';

/** send(text): 그 세션에 메시지로 보낸다 · fill(text): 입력창에 넣어 둔다(고쳐서 보내려고) · setup(): 환경 설정 열기 */
export function openDecide(sid, { send, fill, setup }) {
  const body = h('div.dc');
  const sendBtn = h('button.btn.primary', { disabled: true }, icon('send'), t('세션에 보내기'));
  const fillBtn = h('button.btn', { disabled: true, title: t('보내지 않고 입력창에 넣어 둡니다 — 고쳐서 보낼 때') }, t('입력창에 넣기'));
  const redoBtn = h('button.btn.ghost', { hidden: true, style: { marginRight: 'auto' }, title: t('보조 모델에게 마지막 답을 다시 읽힙니다') }, icon('refresh'), t('다시 읽기'));
  let alive = true;          // 창을 닫은 뒤에 온 답은 그리지 않는다
  const m = modal({ title: t('결정 도우미'), cls: 'lg', body, onClose: () => { alive = false; },
    foot: [redoBtn, h('button.btn', { onclick: () => m.close() }, t('닫기')), fillBtn, sendBtn] });

  if (!S.helper.on) {       // 보조 모델이 없다 — 무엇을 하면 되는지만 알린다
    body.replaceChildren(h('div.dc-empty', icon('alert'),
      h('p', t('결정 도우미는 보조 모델이 마지막 답을 읽어 만듭니다. 보조 모델이 아직 정해지지 않았습니다.')),
      h('button.btn.primary', { onclick: () => { m.close(); setup(); } }, t('환경 설정에서 정하기'))));
    return;
  }

  const load = async (fresh) => {
    const t0 = Date.now();
    const txt = h('span', t('Qwen4가 마지막 답을 읽는 중…'));
    const iv = setInterval(() => { txt.textContent = t('Qwen4가 마지막 답을 읽는 중…') + ' ' + t('{0}초', Math.round((Date.now() - t0) / 1000)); }, 1000);
    body.replaceChildren(h('div.dc-load', h('span.spin'), txt));
    sendBtn.disabled = fillBtn.disabled = true;
    redoBtn.hidden = true;
    try {
      const d = await api(`/api/sessions/${sid}/decide`, { fresh: !!fresh });
      if (alive) draw(d);
    } catch (e) {
      if (!alive) return;
      body.replaceChildren(h('div.dc-empty', icon('alert'), h('p', e.message || String(e)),
        e.status === 503 ? h('button.btn', { onclick: () => { m.close(); setup(); } }, t('환경 설정')) : null));
      redoBtn.hidden = e.status === 404 || e.status === 409;
    } finally { clearInterval(iv); }
  };
  redoBtn.onclick = () => load(true);

  function draw(d) {
    redoBtn.hidden = false;
    const qs = d.questions || [];
    const picks = qs.map((q) => ({ sel: new Set(), text: '' }));       // 질문마다 고른 선택지 번호 · 직접 쓴 글
    const extra = h('textarea.input.dc-extra', { rows: 2, placeholder: t('덧붙일 말(선택) — 고른 것과 함께 보냅니다') });
    const preview = h('pre.dc-preview');
    const compose = () => {
      const lines = [];
      qs.forEach((q, i) => {
        const p = picks[i];
        const ans = [...p.sel].sort((a, b) => a - b).map((k) => q.options[k].label);
        if (p.text.trim()) ans.push(p.text.trim());
        if (ans.length) lines.push({ q: q.q, a: ans.join(', ') });
      });
      let out = '';
      if (lines.length === 1) out = `${lines[0].q}\n→ ${lines[0].a}`;
      else if (lines.length) out = L('결정했습니다.', 'My decisions:') + '\n' + lines.map((x, i) => `${i + 1}. ${x.q}\n   → ${x.a}`).join('\n');
      const ex = extra.value.trim();
      if (ex) out += (out ? '\n\n' : '') + ex;
      return out;
    };
    const sync = () => {
      const text = compose();
      preview.textContent = text || t('아직 고른 것이 없습니다');
      preview.classList.toggle('none', !text);
      sendBtn.disabled = fillBtn.disabled = !text;
    };
    extra.oninput = sync;

    const qEls = qs.map((q, i) => {
      const p = picks[i];
      const own = h('input.input', { type: 'text', placeholder: t('직접 쓰기(선택)'), oninput: (e) => { p.text = e.target.value; sync(); } });
      const opts = q.options.map((o, k) => {
        const el = h('button.dc-opt', {
          type: 'button',
          onclick: () => {
            if (p.sel.has(k)) p.sel.delete(k);
            else { if (!q.multi) p.sel.clear(); p.sel.add(k); }
            opts.forEach((x, j) => x.classList.toggle('on', p.sel.has(j)));
            sync();
          },
        }, h('span.dc-mark' + (q.multi ? '.multi' : '')), h('span.grow', h('b', o.label), q.recommend === k ? h('span.chip.ok', t('답이 권한 것')) : null,
          o.detail ? h('small', o.detail) : null));
        return el;
      });
      return h('section.dc-q', h('div.dc-qh', h('span.dc-n', String(i + 1)), h('div.grow', h('b', q.q), q.why ? h('small', q.why) : null),
        q.multi ? h('span.chip', t('여러 개 고르기')) : null), h('div.dc-opts', opts), own);
    });

    const when = d.answer_ts ? new Date(d.answer_ts).toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' }) : '';
    body.replaceChildren(
      h('p.dc-note', icon('info'), t('이 창의 요약과 질문은 대화에 들어가지 않습니다. 아래 「보낼 글」만 세션에 보냅니다.')),
      d.summary ? h('div.dc-sum', h('div.sect-h', { style: { padding: '0' } }, t('마지막 답의 요지'), when ? h('span.faint', ' · ' + when) : null), h('p', d.summary)) : null,
      (d.points || []).length ? h('div.dc-sum', h('div.sect-h', { style: { padding: '0' } }, t('고려할 점')), h('ul', d.points.map((x) => h('li', x)))) : null,
      (d.todo || []).length ? h('div.dc-sum', h('div.sect-h', { style: { padding: '0' } }, t('내가 직접 할 일')), h('ul', d.todo.map((x) => h('li', x)))) : null,
      qs.length ? h('div.sect-h', { style: { padding: '4px 0 0' } }, t('정할 것'), h('span.chip', qs.length)) : h('p.dc-none', icon('check'), t('이 답에는 따로 정할 것이 없습니다. 하고 싶은 말이 있으면 아래에 적어 보내세요.')),
      ...qEls,
      extra,
      h('div.sect-h', { style: { padding: '4px 0 0' } }, t('보낼 글')),
      preview,
      h('p.faint.dc-foot', t('{0} · 답 {1}자 읽음', d.model || '', (d.answer_len || 0).toLocaleString(LOCALE)) + (d.cached ? ' · ' + t('저장해 둔 결과') : '')));
    sendBtn.onclick = async () => {
      const text = compose();
      if (!text) return;
      sendBtn.disabled = true;
      try { await send(text); m.close(); } catch { sendBtn.disabled = false; }      // 실패 알림은 보내는 쪽이 띄운다
    };
    fillBtn.onclick = () => { const text = compose(); if (text) { fill(text); m.close(); } };
    sync();
  }

  load(false);
}
