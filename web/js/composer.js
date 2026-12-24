// 입력창: 글·첨부(끌어 놓기·붙여 넣기·고르기)·/명령과 @파일·@대화 자동 완성·모델/권한 고르기
import { h, icon, api, size, agoShort, toast, toastErr, debounce, isTouch, LS, U } from './util.js';
import { S, project, engine, engineModel } from './state.js';
import { t, L } from './i18n.js';

// 모델·effort 목록은 CLI가 initialize 응답으로 알려 주는 것 그대로(서버가 받아 /api/state의 models로 준다).
// 이름·판 번호(Opus 5.5 등)·설명·모델마다 되는 effort 단계가 들어 있다. 아직 못 받았을 때만 아래 예비 목록.
export const EFFORT_LEVELS = ['low', 'medium', 'high', 'xhigh', 'max'];
export const BRIDGE_CMDS = [
  { name: 'decide', description: t('결정 도우미 — 마지막 답에서 내가 정할 것을 객관식으로 뽑아 별도 창에, 고른 것만 대화에 보냄 (Bridge)') },
  { name: 'btw', description: t('곁 질문 — 본 작업을 멈추지 않고 지금까지의 대화를 보고 답함, 기록에 안 남음 (Bridge)'), hint: t('<질문>') },
  { name: 'resume', description: t('이 폴더의 이전 대화를 골라 이어 하기 (Bridge)'), hint: '' },
  { name: 'continue', description: t('끊기거나 멈춘 앞 턴을 이어서 진행 (Bridge)'), hint: '' },
];
export const CONTINUE_TEXT = '앞 턴이 중간에 끊겼습니다. 끊기기 전 하던 작업을 확인하고 이어서 계속 진행해 주세요.';   // i18n-ok 모델에 보내는 문장
const FALLBACK_MODELS = [
  { value: 'default', displayName: 'Default', description: '' },
  { value: 'opus', displayName: 'Opus' }, { value: 'fable', displayName: 'Fable' },
  { value: 'sonnet', displayName: 'Sonnet' }, { value: 'haiku', displayName: 'Haiku' },
].map((m) => ({ supportsEffort: true, supportedEffortLevels: EFFORT_LEVELS, ...m }));
const ONE_M = ['opus', 'sonnet'];   // [1m] = 맥락 100만 토큰판(CLI 2.1.337에서 opus[1m] 확인)
const EFFORT_HINT = {
  low: t('가장 가볍게·빠르게'), medium: t('보통'), high: t('깊게'), xhigh: t('아주 깊게'), max: t('가장 깊게(가장 느리고 사용량이 많음)'),
};

const models = () => (S.models && S.models.length ? S.models : FALLBACK_MODELS);
function findModel(v) {
  const ms = models();
  if (!v) return ms.find((m) => m.value === 'default') || null;
  const base = String(v).replace(/\[1m\]$/i, '');
  return ms.find((m) => m.value === base) || ms.find((m) => m.resolvedModel === base) || null;
}
/** 고른 값(opus·opus[1m]·claude-opus-4-8·'') → 보이는 이름(Opus 5.5 · 1M 등) */
export function modelLabel(v) {
  if (!v) {
    const d = findModel('');
    const desc = (d && d.description) || '';
    const cur = desc.match(/currently ([^)·]+)/i);      // CLI 판에 따라 「Use the default model (currently Opus 5.5)」처럼 온다
    const name = cur ? cur[1].trim() : desc.split(' · ')[0];
    return name ? t('기본 ({0})', name) : t('기본 모델');
  }
  const m = findModel(v);
  return (m ? m.displayName : v) + (/\[1m\]$/i.test(v) ? ' · 1M' : '');
}
/** 고르기 목록: [[값, 이름, 설명]] 또는 {label, items} 묶음 */
export function modelOptions(cur) {
  const ms = models();
  const has = (v) => ms.some((m) => m.value === v);
  const groups = [
    { items: [['', modelLabel(''), ((findModel('') || {}).description || '').split(' · ').slice(1).join(' · ') || t('CLI 기본 모델')]] },
    { label: t('모델'), items: ms.filter((m) => m.value !== 'default' && !m.overflow).map((m) => [m.value, m.displayName, m.description || '']) },
    { label: t('1M 맥락'), items: ONE_M.filter(has).map((v) => [v + '[1m]', modelLabel(v + '[1m]'), t('맥락 100만 토큰판')]) },
    { label: t('이전 모델'), items: ms.filter((m) => m.overflow).map((m) => [m.value, m.displayName, m.description || '']) },
  ];
  const all = groups.flatMap((g) => g.items.map((x) => x[0]));
  if (cur && !all.includes(cur)) groups.push({ label: t('지금 값'), items: [[cur, modelLabel(cur), '']] });
  return groups;
}
// ---------- 엔진별 모델·effort — 목록은 서버가 준다(S.engines, server/engines.py)
// Claude: Claude Code CLI가 알려 준 목록(위) · 관문 모델(Qwen 등): 설정에 적은 모델과 그 모델이 받는 단계 · Codex: Codex가 받아 둔 목록
/** 고르기 목록(엔진마다) */
export function engineModelOptions(backend, cur) {
  const e = engine(backend);
  if (e.kind === 'claude') return modelOptions(cur);
  const ms = e.models || [];
  const d = engineModel(backend, '');
  const opts = [{ items: [['', d ? t('기본 ({0})', d.displayName) : t('기본 모델'), e.kind === 'codex' ? t('Codex 설정의 기본 모델') : t('목록의 첫 모델')]] },
    { label: t('모델'), items: ms.map((m) => [m.value, m.displayName, m.description || '']) }];
  if (cur && !ms.some((m) => m.value === cur)) opts.push({ label: t('지금 값'), items: [[cur, cur, '']] });
  return opts;
}
/** 보이는 모델 이름(엔진마다) — 기본이어도 어느 모델인지 보인다 */
export function engineModelLabel(backend, v) {
  const e = engine(backend);
  if (e.kind === 'claude') return modelLabel(v);
  const m = engineModel(backend, v);
  if (!v) return m ? m.displayName : t('기본 모델');
  return m && m.value === v ? m.displayName : v;
}
const CODEX_LEVELS = ['low', 'medium', 'high', 'xhigh'];   // Codex 모델 목록을 아직 못 읽었을 때만
// 심층·울트라는 Bridge가 관문 모델에 얹은 단계(server/deep.py): 모델에는 가장 높은 단계로 보내고 호출 횟수를 늘린다.
const BRIDGE_LEVEL = {
  deep: () => ['deep', t('심층'), t('가장 높은 단계 + 끝나면 자동 검토 1번')],
  ultra: () => ['ultra', t('울트라'), t('가장 높은 단계 + 갈래 3개가 먼저 따로 분석 + 자동 검토')],
};
/** effort 고르기 목록 — 그 모델이 받는 단계만. 모델이 effort를 받지 않으면 null */
export function effortOptions(model, backend) {
  const e = engine(backend);
  if (e.kind !== 'claude') {
    const m = engineModel(backend, model);
    const levels = m ? (m.supportedEffortLevels || []) : (e.kind === 'codex' ? CODEX_LEVELS : []);
    if (!levels.length) return null;
    const hints = (m && m.effortHints) || {};
    const def = e.kind === 'codex' ? (e.defaultEffort || (m && m.defaultEffort) || '') : '';
    const opts = [['', t('기본'), def ? t('기본값 = {0}', def) : t('모델 기본값')], ...levels.map((l) => [l, l, EFFORT_HINT[l] || hints[l] || ''])];
    for (const b of (m && m.bridgeLevels) || []) if (BRIDGE_LEVEL[b]) opts.push(BRIDGE_LEVEL[b]());
    return opts;
  }
  const m = findModel(model);
  if (m && m.supportsEffort === false) return null;
  if (m && !m.supportsEffort && !m.supportedEffortLevels) return null;
  const levels = (m && m.supportedEffortLevels) || EFFORT_LEVELS;
  return [['', t('기본'), t('모델 기본값')], ...levels.map((l) => [l, l, EFFORT_HINT[l] || ''])];
}
/** <option>·<optgroup> 만들기(평평한 [[값, 이름, 설명]] 또는 묶음 둘 다) */
export function optionEls(opts, val) {
  const one = ([v, l, t]) => h('option', { value: v, selected: v === (val || ''), title: t || null }, t ? `${l} — ${t}` : l);
  return opts.map((o) => (Array.isArray(o) ? one(o)
    : !o.items.length ? null
      : o.label ? h('optgroup', { label: o.label }, o.items.map(one)) : o.items.map(one)));
}
export const MODE_OPTS = [
  ['bypassPermissions', t('모두 허용'), 'zap'],
  ['acceptEdits', t('편집 자동 허용'), 'edit'],
  ['default', t('매번 묻기'), 'shield'],
  ['plan', t('계획 먼저'), 'plan'],
  ['readonly', t('검토만'), 'read'],
  ['auto', t('자동 판단'), 'sparkle'],
];
/** 엔진 고르기 목록 — 준비되지 않은 엔진(열쇠 없음·로그인 전)은 까닭을 붙여 보인다 */
export const BACKENDS = () => (S.engines && S.engines.length ? S.engines : [engine('claude'), engine('qwen')])
  .map((e) => [e.id, (e.kind === 'gateway' ? `${e.label} (${S.where})` : e.label) + (e.ok === false ? ' — ' + t('준비 안 됨') : ''), '']);
// Codex CLI는 도구마다 묻지 않는다 — 권한 방식을 샌드박스 범위로 옮긴다(server/codexshim.py)
const CODEX_MODE = { bypassPermissions: 'bypassPermissions', acceptEdits: 'acceptEdits', default: 'acceptEdits', auto: 'auto', plan: 'readonly', readonly: 'readonly' };
const CODEX_MODES = () => [['bypassPermissions', t('모두 허용')], ['acceptEdits', t('작업 폴더만 쓰기')], ['auto', t('자동 판단')], ['readonly', t('검토만')]];

export const modeLabel = (m) => (MODE_OPTS.find((x) => x[0] === m) || [m, m])[1];

/** 파일 하나 올리기(XHR — 진행률) */
function upload(sid, file, onProg) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open('POST', U(`/api/upload?sid=${sid}`));
    x.setRequestHeader('X-Bridge', '1');
    x.setRequestHeader('X-Filename', encodeURIComponent(file.name || 'file'));
    if (file.type) x.setRequestHeader('X-Mime', file.type);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProg(e.loaded / e.total); };
    x.onload = () => {
      let d = {};
      try { d = JSON.parse(x.responseText); } catch { }
      if (x.status >= 200 && x.status < 300) res(d);
      else {
        if (x.status === 401) window.dispatchEvent(new Event('bridge:unauth'));
        rej(new Error(d.error || (x.status === 413 ? t('파일이 너무 큽니다') : t('올리기 실패 (HTTP {0})', x.status))));
      }
    };
    x.onerror = () => rej(new Error(t('올리기 실패(연결 끊김)')));
    x.send(file);
  });
}

export class Composer {
  constructor({ onSend, onStop, onOpt, onDecide }) {
    this.onSend = onSend; this.onStop = onStop; this.onOpt = onOpt; this.onDecide = onDecide;
    this.atts = [];
    this.key = null;
    this.ctx = {};
    this.store = new Map();     // 세션별 쓰던 글·첨부
    this.ta = h('textarea', {
      rows: 1, placeholder: t('메시지를 입력하세요 — 파일은 끌어 놓거나 붙여 넣기  ( / 명령 · @ 파일·대화 )'),
      oninput: () => { this.autosize(); this.saveText(); this.acCheck(); this.updateSend(); },
      onkeydown: (e) => this.onKey(e),
      onpaste: (e) => this.onPaste(e),
      onblur: () => setTimeout(() => this.acClose(), 150),
    });
    this.attsEl = h('div.atts');
    this.fileInp = h('input', { type: 'file', multiple: true, hidden: true, onchange: (e) => { this.addFiles([...e.target.files]); e.target.value = ''; } });
    this.pillsEl = h('div', { style: { display: 'contents' } });
    this.ctxEl = h('span.faint', { style: { fontSize: '11.5px', marginRight: '4px' } });
    this.sendBtn = h('button.send-btn', { title: t('보내기 (Enter)'), onclick: () => this.send() }, icon('send'));
    this.stopBtn = h('button.stop-btn', { title: t('중단 (Esc)'), hidden: true, onclick: () => this.onStop() }, icon('stop'));
    // 결정 도우미 — 마지막 답에서 정할 것을 객관식으로(decide.js). 답이 있는 세션에서만 보인다
    this.decideBtn = h('button.btn.small.ghost.decide-btn', { hidden: true, title: t('결정 도우미 — 마지막 답에서 내가 정할 것을 객관식으로 (/decide)'), onclick: () => this.onDecide && this.onDecide() },
      icon('checks'), h('span.lbl', t('결정 도우미')));
    this.extraEl = h('span', { style: { display: 'contents' } });   // 세션에 따라 붙는 단추(「한도 풀리면 이어 하기」 — sched.js)
    this.acEl = h('div.ac', { hidden: true });
    this.box = h('div.composer', this.acEl, this.attsEl, this.ta,
      h('div.bar',
        h('button.icon-btn', { title: t('파일 첨부'), onclick: () => this.fileInp.click() }, icon('clip')),
        this.pillsEl, h('span.sp'), this.ctxEl, this.extraEl, this.decideBtn, this.stopBtn, this.sendBtn),
      this.fileInp);
    this.noteEl = h('div.composer-note', { hidden: true });
    this.el = h('div.composer-wrap', this.noteEl, this.box);
    this.updateSend();
  }

  // ---------- 대상(세션/초안) ----------
  setTarget(key, ctx) {
    if (this.key && this.key !== key) this.stash();
    const changed = this.key !== key;
    this.key = key;
    this.ctx = ctx;
    if (changed) {
      const st = this.store.get(key);
      this.atts = st ? st.atts : [];
      this.ta.value = st ? st.text : LS.get('draft.' + key, '');
      this.renderAtts();
      this.autosize();
      this.acClose();
    }
    this.renderPills();
    this.updateSend();
    this.decideBtn.hidden = !(ctx && ctx.sid && this.onDecide);   // 새 세션 초안에서는 숨김(답이 아직 없으면 창이 그렇게 알린다)
  }
  stash() { if (this.key) this.store.set(this.key, { text: this.ta.value, atts: this.atts }); }
  saveText() { if (this.key) { if (this.ta.value) LS.set('draft.' + this.key, this.ta.value); else LS.del('draft.' + this.key); } }
  moveKey(from, to) {
    // 초안 → 실제 세션이 되면 쓰던 상태를 옮긴다
    if (this.key === from) this.key = to;
    LS.del('draft.' + from);
  }

  setBusy(b) {
    this.stopBtn.hidden = !b;
    this.sendBtn.title = b ? t('보내기 — 지금 작업이 끝나면 이어서 처리합니다') : t('보내기 (Enter)');
  }
  setNote(kind, content, action) {
    if (!content) { this.noteEl.hidden = true; return; }
    this.noteEl.hidden = false;
    this.noteEl.className = 'composer-note ' + kind;
    this.noteEl.replaceChildren(icon(kind === 'warn' ? 'alert' : 'info'), h('span.grow', content),
      action ? h('button.btn.small', { onclick: action.fn }, action.label) : null);
  }
  setExtra(el) { this.extraEl.replaceChildren(...(el ? [el] : [])); }
  setCtxInfo(text) { this.ctxEl.textContent = text || ''; }
  focus() { if (!isTouch()) this.ta.focus(); }
  /** 입력창에 글을 넣는다(쓰던 글이 있으면 그 아래에) — 결정 도우미의 「입력창에 넣기」 */
  setText(text) {
    this.ta.value = this.ta.value.trim() ? this.ta.value.replace(/\s+$/, '') + '\n\n' + text : text;
    this.saveText(); this.autosize(); this.updateSend(); this.ta.focus();
  }
  autosize() { this.ta.style.height = 'auto'; this.ta.style.height = Math.min(this.ta.scrollHeight, innerHeight * 0.4) + 'px'; }
  updateSend() {
    const uploading = this.atts.some((a) => a.status === 'up');
    this.sendBtn.disabled = uploading || (!this.ta.value.trim() && !this.atts.some((a) => a.status === 'ok')) || !this.key;
  }

  // ---------- 고르기(모델·권한·생각) ----------
  renderPills() {
    const c = this.ctx || {};
    const kids = [];
    const pill = (cls, ic, label, opts, val, key, locked, title) => {
      const sel = locked ? null : h('select', { onchange: (e) => this.onOpt(key, e.target.value), title },
        optionEls(opts, val));
      return h('label.sel-pill' + cls + (locked ? '.locked' : ''), { title: title || '' }, icon(ic), h('span', label), locked ? null : icon('down'), sel);
    };
    const canBackend = !c.started;
    const e = engine(c.backend), kind = e.kind;
    kids.push(pill(kind === 'gateway' ? '.q4' : kind === 'codex' ? '.cx' : '', kind === 'gateway' ? 'gpu' : kind === 'codex' ? 'code' : 'sparkle',
      e.label, BACKENDS(), c.backend, 'backend', !canBackend,
      canBackend ? t('어느 엔진으로 돌릴지 — 첫 메시지 전에만 바꿀 수 있습니다') + (e.ok === false && e.why ? `\n${e.why}` : '')
        : (kind === 'gateway' ? `Claude Code + ${S.where} ${e.label}` : kind === 'codex' ? 'Codex CLI + OpenAI' : 'Claude Code + Anthropic')));
    const cur = c.model || '';
    if (kind === 'claude') {
      kids.push(pill('', 'brain', c.modelNow && !cur ? modelShort(c.modelNow) : modelLabel(cur), modelOptions(cur), cur, 'model', false,
        t('모델(다음 요청부터) — 목록은 Claude Code CLI가 알려 주는 그대로')));
    } else if ((e.models || []).length || cur) {
      kids.push(pill('', 'brain', engineModelLabel(c.backend, cur), engineModelOptions(c.backend, cur), cur, 'model', false,
        kind === 'gateway' ? t('모델 — 모델 서버에 등록해 둔 모델 가운데 고릅니다. 바꾸면 쉬고 있는 프로세스를 다시 띄웁니다') : t('모델(다음 요청부터) — 목록은 Codex가 받아 둔 그대로')));
    }
    const m = c.mode || 'bypassPermissions';
    if (kind === 'codex') {
      const cm = CODEX_MODE[m] || 'acceptEdits';
      const mo = MODE_OPTS.find((x) => x[0] === cm) || MODE_OPTS[0];
      const opts = CODEX_MODES();
      if (cm !== m) opts.push([m, (opts.find((x) => x[0] === cm) || [])[1] || m]);
      kids.push(pill(cm === 'bypassPermissions' ? '.bypass' : cm === 'readonly' ? '.readonly' : '', mo[2], (opts.find((x) => x[0] === cm) || [])[1], opts, m, 'mode', false,
        t('Codex 권한 — 도구마다 묻지 않고 샌드박스로 범위를 정합니다. 모두 허용: 제한 없음 · 작업 폴더만 쓰기: 폴더 밖 쓰기와 네트워크가 막힘 · 자동 판단: 막힌 일은 Codex 자동 검토가 승인 · 검토만: 읽기 전용')));
    } else {
      const mo = MODE_OPTS.find((x) => x[0] === m) || MODE_OPTS[0];
      kids.push(pill(m === 'bypassPermissions' ? '.bypass' : m === 'plan' ? '.plan' : m === 'readonly' ? '.readonly' : '', mo[2], mo[1], MODE_OPTS.map(([v, l]) => [v, l]), m, 'mode', false,
        t('권한 방식 — 모두 허용: 묻지 않고 실행 · 편집 자동: 파일 고치기만 바로 · 매번 묻기: 도구마다 확인 · 계획 먼저: 읽기만 하고 계획을 제출(승인하면 실행) · 검토만: 읽기 전용 — 파일을 고치지 않고 검토 의견·수정 제안만 답함(편집 도구 막힘)')));
    }
    const eopts = effortOptions(c.model || '', c.backend);
    if (eopts) {
      const ev = c.effort || '';
      const eo = eopts.some((x) => x[0] === ev) ? eopts : [...eopts, [ev, ev, t('이 모델에 없는 단계 — 가장 가까운 단계로 보냅니다')]];
      const levels = eopts.slice(1).filter((x) => x[0] !== 'deep' && (kind !== 'gateway' || x[0] !== 'ultra')).map((x) => x[0]).join(' · ');
      const evLabel = (eopts.find((x) => x[0] === ev) || [])[1] || ev;
      const em = engineModel(c.backend, c.model || '');
      const tip = kind === 'gateway'
        ? t('effort(생각 세기) — 이 모델이 받는 단계 {0}. 그 위 심층 = 가장 높은 단계 + 자동 검토, 울트라 = 갈래 3개 먼저 분석 + 종합 + 자동 검토(시간이 2~3배)', levels)
          + (em && em.effortSource === 'guess' ? t(' · 단계 목록은 아직 확인 전의 예비 값입니다(터미널에서 bridge models --probe 로 모델 서버에 물어 정합니다)') : '')
        : kind === 'codex' ? t('effort(생각 세기) — 이 Codex 모델이 받는 단계 {0}', levels)
          : t('effort(생각 세기) — Claude Code 공식 단계 {0}(max가 가장 높음)', levels);
      kids.push(pill('', 'zap', 'effort: ' + (ev ? evLabel : t('기본')), eo, ev, 'effort', false, tip + t('. 바꾸면 쉬고 있는 프로세스를 다시 띄웁니다')));
    }
    this.pillsEl.replaceChildren(...kids);
  }

  // ---------- 첨부 ----------
  addFiles(files) {
    if (!this.key || !this.ctx.uploadSid) { toast(t('먼저 세션을 고르세요'), { err: true }); return; }
    for (const f of files) {
      if (!f) continue;
      const a = { id: Math.random().toString(36).slice(2), name: f.name || 'file', size: f.size, type: f.type, status: 'up', prog: 0 };
      if (f.type && f.type.startsWith('image/')) a.thumb = URL.createObjectURL(f);
      this.atts.push(a);
      const sid = this.ctx.uploadSid;
      upload(sid, f, (p) => { a.prog = p; this.renderAtt(a); })
        .then((d) => { a.status = 'ok'; a.file = d.file; a.path = d.path; a.url = d.url; a.kind = d.kind; this.renderAtt(a); this.updateSend(); })
        .catch((e) => { a.status = 'err'; a.err = e.message; this.renderAtt(a); this.updateSend(); toastErr(e); });
    }
    this.renderAtts();
    this.updateSend();
    this.focus();
  }
  renderAtts() {
    this.attsEl.replaceChildren(...this.atts.map((a) => { a.el = h('div.att'); this.renderAtt(a); return a.el; }));
  }
  renderAtt(a) {
    if (!a.el) return;
    const th = h('div.th', a.thumb ? { style: { backgroundImage: `url("${a.thumb}")` } } : null, a.thumb ? null : icon(/pdf$/.test(a.type) ? 'read' : 'file'));
    const st = a.status === 'up' ? t('올리는 중 {0}%', Math.round(a.prog * 100)) : a.status === 'err' ? (a.err || t('실패')) : size(a.size);
    a.el.className = 'att' + (a.status === 'err' ? ' err' : '');
    a.el.title = a.path || a.name;
    a.el.replaceChildren(th, h('div.inf', h('span.n', a.name), h('span.s', st)),
      h('button.icon-btn.sm.x', { title: t('빼기'), onclick: () => this.removeAtt(a) }, icon('x')),
      a.status === 'up' ? h('i.prog', { style: { width: Math.round(a.prog * 100) + '%' } }) : null);
  }
  removeAtt(a) {
    this.atts = this.atts.filter((x) => x !== a);
    if (a.thumb) URL.revokeObjectURL(a.thumb);
    this.renderAtts();
    this.updateSend();
  }
  onPaste(e) {
    const items = [...(e.clipboardData && e.clipboardData.items || [])];
    const files = items.filter((i) => i.kind === 'file').map((i) => i.getAsFile()).filter(Boolean);
    if (!files.length) return;
    e.preventDefault();
    const stamp = new Date().toTimeString().slice(0, 8).replace(/:/g, '');
    const pre = L('붙여넣기', 'pasted');
    this.addFiles(files.map((f, i) => (f.name && f.name !== 'image.png') ? f : new File([f], `${pre}-${stamp}${i ? '-' + i : ''}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type })));
  }

  // ---------- 보내기 ----------
  async send() {
    if (this.sendBtn.disabled) return;
    const text = this.ta.value;
    const atts = this.atts.filter((a) => a.status === 'ok');
    if (!text.trim() && !atts.length) return;
    this.acClose();
    const prevText = text, prevAtts = this.atts;
    this.ta.value = '';
    this.atts = [];
    this.renderAtts();
    this.autosize();
    this.saveText();
    this.updateSend();
    try {
      await this.onSend(text, atts);
    } catch (e) {
      // 실패하면 되돌려 놓는다
      this.ta.value = prevText;
      this.atts = prevAtts;
      this.renderAtts();
      this.autosize();
      this.saveText();
      this.updateSend();
      throw e;
    }
  }

  onKey(e) {
    if (!this.acEl.hidden && this.acItems && this.acItems.length) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); this.acMove(e.key === 'ArrowDown' ? 1 : -1); return; }
      if ((e.key === 'Enter' || e.key === 'Tab') && !e.isComposing) { e.preventDefault(); this.acPick(this.acIdx, e.altKey); return; }
      if (e.key === 'Escape') { e.preventDefault(); this.acClose(); return; }
    }
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
      const enterSends = S.settings.enter_sends !== false && !isTouch();
      if ((e.metaKey || e.ctrlKey) || (enterSends && !e.shiftKey)) { e.preventDefault(); this.send().catch(() => { }); }
    } else if (e.key === 'Escape' && !this.stopBtn.hidden) {
      e.preventDefault();
      this.onStop();
    }
  }

  // ---------- 자동 완성 ----------
  acCheck() {
    const v = this.ta.value, pos = this.ta.selectionStart;
    const before = v.slice(0, pos);
    let m;
    if ((m = before.match(/^\/([^\s]*)$/))) return this.acSlash(m[1]);
    if ((m = before.match(/(?:^|\s)@([^\s@]*)$/))) { this.acSess(m[1]); return this.acAt(m[1]); }
    this.acClose();
  }
  acSlash(q) {
    // Bridge가 직접 처리하는 명령(stream-json 모드의 CLI에는 /resume이 없다) + CLI가 알려 준 명령
    const cmds = [...BRIDGE_CMDS, ...((this.ctx.commands && this.ctx.commands.length ? this.ctx.commands : S.commands) || [])
      .filter((c) => !BRIDGE_CMDS.some((b) => b.name === c.name))];
    const ql = q.toLowerCase();
    const list = cmds.filter((c) => c.name && c.name.toLowerCase().includes(ql))
      .sort((a, b) => (a.name.toLowerCase().startsWith(ql) ? 0 : 1) - (b.name.toLowerCase().startsWith(ql) ? 0 : 1))
      .slice(0, 40);
    this.acShow(list.map((c) => ({ label: '/' + c.name, desc: (c.hint ? c.hint + ' — ' : '') + (c.description || ''), insert: () => this.replaceBefore(/^\/[^\s]*$/, '/' + c.name + ' ') })),
      cmds.length ? t('맞는 명령 없음') : t('명령 목록은 세션을 한 번 시작하면 채워집니다'));
  }
  // @ 뒤 글자로 다른 대화 찾기(제목) — 고르면 `@세션(제목 · id앞8자)`가 들어가고, 보낼 때 서버가 그 대화의 요약(또는 전체)을
  // 참고 자료로 붙인다(server/sessref.py). 파일 찾기 결과는 조금 뒤 아래에 이어 붙는다.
  sessItems(q) {
    const ql = q.toLowerCase();
    const cur = this.ctx.sid;
    const hit = [...S.sessions.values()].filter((x) => x.id !== cur && x.started !== false && (x.title || '').trim()
      && (!ql || (x.title || '').toLowerCase().includes(ql) || ((project(x.project) || {}).name || '').toLowerCase().includes(ql) || x.id.startsWith(ql)));
    const here = this.ctx.project || (S.sessions.get(cur) || {}).project;
    hit.sort((a, b) => ((b.project === here) - (a.project === here)) * (ql ? 0 : 1) || (b.updated || 0) - (a.updated || 0));
    return hit.slice(0, ql ? 6 : 4).map((x) => {
      const mark = (full) => `@세션${full ? '전체' : ''}(${(x.title || '').replace(/[()\n]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)} · ${x.id.slice(0, 8)}) `;   // i18n-ok 서버(sessref.py)가 읽는 표식
      const arch = x.archived ? t(' · 보관됨') : '';
      return {
        sess: true, label: x.title, desc: `${(project(x.project) || {}).name || ''} · ${agoShort(x.updated)}${arch}`,
        insert: (full) => { this.replaceBefore(/@[^\s@]*$/, mark(full)); if (!full) this.warmSummary(x.id); },
      };
    });
  }
  acSess(q) {
    this._sess = this.sessItems(q);
    if (this._sess.length) this.acShow(this._sess, '');
  }
  /** 요약 참조: 아직 요약이 없는 대화면 지금 만들기 시작한다(보낼 때까지 안 끝나면 서버가 첫 요청 + 끝부분 발췌를 붙임) */
  async warmSummary(sid) {
    try {
      const r = await api(`/api/sessions/${sid}/summary`);
      if (r.result || r.running) return;
      await api(`/api/sessions/${sid}/summary`, {});
      toast(t('참조할 대화의 요약을 만들기 시작했습니다 — 끝나기 전에 보내면 발췌가 대신 붙습니다'), { ms: 4500 });
    } catch { }
  }
  acAt = debounce(async (q) => {
    const c = this.ctx;
    const qs = c.sid ? `sid=${c.sid}` : c.project ? `project=${c.project}` : null;
    if (!qs) return;
    try {
      const r = await api(`/api/search-files?${qs}&q=${encodeURIComponent(q)}`);
      // 그 사이 글이 바뀌었으면 버린다
      const before = this.ta.value.slice(0, this.ta.selectionStart);
      const m = before.match(/(?:^|\s)@([^\s@]*)$/);
      if (!m || m[1] !== q) return;
      const keep = this.acItems && !this.acEl.hidden ? this.acIdx : 0;
      const sess = this.sessItems(q);
      this.acShow([...sess, ...(r.items || []).map((p) => ({ label: p.split('/').pop(), desc: p, insert: () => this.replaceBefore(/@[^\s@]*$/, '@' + p + ' ') }))], t('맞는 파일·대화 없음'));
      if (keep && keep < sess.length) this.acMove(keep);
    } catch { }
  }, 120);
  replaceBefore(re, text) {
    const v = this.ta.value, pos = this.ta.selectionStart;
    const before = v.slice(0, pos).replace(re, text);
    this.ta.value = before + v.slice(pos);
    this.ta.selectionStart = this.ta.selectionEnd = before.length;
    this.ta.focus();
    this.autosize();
    this.saveText();
    this.updateSend();
  }
  acShow(items, emptyText) {
    this.acItems = items;
    this.acIdx = 0;
    this.acEl.hidden = false;
    if (!items.length) { this.acEl.replaceChildren(h('div.it', h('span', emptyText))); this.acItems = []; return; }
    const firstFile = items.findIndex((it) => !it.sess);
    this.acEl.replaceChildren(...items.map((it, i) => [
      it.sess && i === 0 ? h('div.ac-h', t('다른 대화 참조'), h('span', t('Enter 요약 · ⌥Enter 전체'))) : null,
      !it.sess && i === firstFile && firstFile > 0 ? h('div.ac-h', t('파일')) : null,
      h('div.it' + (it.sess ? '.ac-sess' : '') + (i === 0 ? '.on' : ''), { onmousedown: (e) => { e.preventDefault(); this.acPick(i, e.altKey); } },
        it.sess ? icon('chat') : null, h('b', it.label), h('span', it.desc || ''),
        it.sess ? h('button.ac-full', { title: t('요약이 아니라 대화 글 전체를 붙입니다(길면 끝부분 8만 자 + 기록 파일 경로)'), onmousedown: (e) => { e.preventDefault(); e.stopPropagation(); this.acPick(i, true); } }, L('전체', 'Full')) : null)]));
  }
  acMove(d) {
    const n = this.acItems.length;
    this.acIdx = (this.acIdx + d + n) % n;
    const els = [...this.acEl.querySelectorAll('.it')];
    els.forEach((c, i) => c.classList.toggle('on', i === this.acIdx));
    els[this.acIdx].scrollIntoView({ block: 'nearest' });
  }
  acPick(i, alt) {
    const it = this.acItems && this.acItems[i];
    this.acClose();
    if (it) it.insert(!!alt);
  }
  acClose() { this.acEl.hidden = true; this.acItems = null; }
}

/** CLI가 실제로 쓰는 모델 id(claude-opus-5-5, …[1m]) → 보이는 이름 */
export function modelShort(m) {
  if (!m) return t('기본');
  const hit = findModel(m);
  if (hit && hit.value !== 'default') return hit.displayName + (/\[1m\]$/i.test(m) ? ' · 1M' : '');
  const x = m.replace(/^claude-/, '').replace(/-\d{8}$/, '').replace(/-(\d+)-(\d+)(\[1m\])?$/, ' $1.$2$3').replace(/\[1m\]$/i, ' · 1M');
  return x.replace(/^(\w)/, (c) => c.toUpperCase());
}

/** 끌어 놓기: 대상 영역에 막을 씌우고 놓으면 콜백 */
export function dropZone(el, onFiles) {
  let n = 0;
  const veil = h('div.drop-veil', { hidden: true }, h('div', icon('upload'), t('여기에 놓으면 첨부합니다')));
  el.appendChild(veil);
  const hasFiles = (e) => [...(e.dataTransfer && e.dataTransfer.types || [])].includes('Files');
  el.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); n++; veil.hidden = false; });
  el.addEventListener('dragover', (e) => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
  el.addEventListener('dragleave', () => { n = Math.max(0, n - 1); if (!n) veil.hidden = true; });
  el.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    n = 0;
    veil.hidden = true;
    const items = [...(e.dataTransfer.items || [])];
    const dirs = items.filter((i) => i.webkitGetAsEntry && i.webkitGetAsEntry() && i.webkitGetAsEntry().isDirectory);
    if (dirs.length) toast(t('폴더는 그대로 올릴 수 없습니다 — 압축(zip)해서 올려 주세요'), { err: true });
    const files = [...e.dataTransfer.files].filter((f, i) => !(items[i] && items[i].webkitGetAsEntry && items[i].webkitGetAsEntry() && items[i].webkitGetAsEntry().isDirectory));
    if (files.length) onFiles(files);
  });
  return veil;
}
