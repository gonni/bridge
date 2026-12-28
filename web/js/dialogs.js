// 대화상자: 프로젝트 추가·설정, 세션 가져오기, 설정, 빠른 전환(⌘K), 프로젝트 고르기
import { h, icon, api, ago, size, toast, toastErr, modal, menu, confirmDlg, debounce, LS } from './util.js';
import { S, emit, project, runState, engineChip, engineMark, engineName, LLM_FEATS, llmChoiceLabel } from './state.js';
import { reviveOpen } from './archive.js';
import { pushSection } from './push.js';
import { MODE_OPTS, optionEls, BACKENDS, engineModelOptions, effortOptions } from './composer.js';
import { t, tn } from './i18n.js';

let A;
export function initDialogs(actions) { A = actions; }

const sel = (opts, val, attrs = {}) => h('select.input', attrs, optionEls(opts, val));
const field = (label, ctrl, hint) => h('label.field', h('span', label), ctrl, hint ? h('small.muted', hint) : null);
const BACKEND_OPTS = () => BACKENDS().map(([v, l]) => [v, l]);
const fill = (el, opts, val) => { el.replaceChildren(...sel(opts, val).childNodes); el.value = val || ''; };
/** 기본값 칸 셋(엔진 · 모델 · effort) — 엔진을 바꾸면 그 엔진의 모델 목록으로, 모델을 바꾸면 그 모델이 받는 effort 단계로 다시 채운다.
 *  inherit: 프로젝트 설정 — 엔진 칸에 「전체 설정 따름」을 둔다(그때 모델·effort 목록은 전체 설정의 엔진 것) */
function engineSelects(cur, inherit) {
  const backend = sel(inherit ? [['', t('전체 설정 따름')], ...BACKEND_OPTS()] : BACKEND_OPTS(), cur.backend || (inherit ? '' : 'claude'));
  const model = h('select.input'), effort = h('select.input');
  const be = () => backend.value || (S.settings || {}).default_backend || 'claude';
  const fillEffort = (val) => {
    const eo = effortOptions(model.value, be()) || [['', t('기본'), t('이 모델은 effort를 받지 않습니다')]];
    fill(effort, !val || eo.some((x) => x[0] === val) ? eo : [...eo, [val, val, t('이 모델에 없는 단계 — 가장 가까운 단계로 보냅니다')]], val);
  };
  fill(model, engineModelOptions(be(), cur.model || ''), cur.model || '');
  fillEffort(cur.effort || '');
  backend.onchange = () => { fill(model, engineModelOptions(be(), ''), ''); fillEffort(effort.value); };
  model.onchange = () => fillEffort(effort.value);
  return { backend, model, effort };
}
const MODE_SEL = MODE_OPTS.map(([v, l]) => [v, l]);

// ======================================================================== 프로젝트 고르기

export function pickProject(e, cb, preferPid) {
  const fn = cb || ((pid) => A.newDraft(pid));
  if (S.projects.length === 1) { fn(S.projects[0].id); return; }
  const list = [...S.projects].sort((a, b) => (b.id === preferPid) - (a.id === preferPid));
  menu(e, [{ head: t('프로젝트') }, ...list.map((p) => ({ icon: 'folder', label: p.name, fn: () => fn(p.id) })), '-', { icon: 'plus', label: t('새 프로젝트…'), fn: () => newProject() }]);
}

// ======================================================================== 프로젝트 추가

export function newProject(initialPath) {
  const pathInp = h('input.input.mono', { value: initialPath || (S.home ? S.home + '/' : '~/'), placeholder: '/path/to/project', autocomplete: 'off', spellcheck: false });
  const nameInp = h('input.input', { placeholder: t('비우면 폴더 이름') });
  const backend = sel(BACKEND_OPTS(), S.settings.default_backend || 'claude');
  const ac = h('div.dir-ac', { hidden: true });
  const info = h('div.dir-info');
  let items = [], idx = -1;
  const suggest = debounce(async () => {
    try {
      const r = await api(`/api/fs/dirs?path=${encodeURIComponent(pathInp.value)}`);
      items = r.items || [];
      idx = -1;
      ac.hidden = !items.length;
      ac.replaceChildren(...items.map((p, i) => h('div', { onmousedown: (e) => { e.preventDefault(); choose(i); } }, p)));
      info.replaceChildren();
      if (r.info) {
        info.append(...[h('span.chip.ok', icon('check'), t('폴더 있음')),
          r.info.git ? h('span.chip', icon('git'), 'git') : null,
          r.info.claude_md ? h('span.chip', 'CLAUDE.md') : null,
          r.info.sessions ? h('span.chip.accent', tn(r.info.sessions, 'Claude 대화 {0}개', '{0} Claude conversation', '{0} Claude conversations')) : null].filter(Boolean));
        if (!nameInp.value) nameInp.placeholder = r.info.path.split('/').pop();
      }
    } catch { }
  }, 140);
  const choose = (i) => { pathInp.value = items[i] + '/'; ac.hidden = true; suggest(); pathInp.focus(); };
  pathInp.addEventListener('input', suggest);
  pathInp.addEventListener('focus', suggest);
  pathInp.addEventListener('blur', () => setTimeout(() => { ac.hidden = true; }, 150));
  pathInp.addEventListener('keydown', (e) => {
    if (ac.hidden || !items.length) { if (e.key === 'Enter') { e.preventDefault(); go(); } return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      idx = (idx + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      [...ac.children].forEach((c, i) => c.classList.toggle('on', i === idx));
      ac.children[idx].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Tab' || (e.key === 'Enter' && idx >= 0)) { e.preventDefault(); choose(Math.max(0, idx)); }
    else if (e.key === 'Enter') { e.preventDefault(); go(); }
  });
  const go = async () => {
    const path = pathInp.value.trim().replace(/\/+$/, '') || '/';
    try {
      const p = await api('/api/projects', { path, name: nameInp.value.trim(), defaults: { backend: backend.value } });
      m.close();
      const st = await A.reload();
      toast(t('「{0}」 프로젝트를 추가했습니다', p.name));
      const r = await api(`/api/projects/${p.id}/importable`).catch(() => ({ items: [] }));
      if ((r.items || []).length) importSessions(p.id);
      else A.newDraft(p.id);
    } catch (e) { toastErr(e); }
  };
  const m = modal({
    title: t('프로젝트(작업 폴더) 추가'),
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      h('p.muted', { style: { margin: '0', fontSize: '13px' } }, t('Mac의 폴더 하나를 프로젝트로 묶습니다. 세션은 이 폴더에서 Claude Code를 띄웁니다.')),
      field(t('폴더 경로'), h('div', pathInp, ac, info)),
      field(t('이름'), nameInp),
      field(t('기본 엔진'), backend)),
    foot: [h('button.btn', { onclick: () => m.close() }, t('취소')), h('button.btn.primary', { onclick: go }, t('추가'))],
  });
  setTimeout(() => { pathInp.focus(); pathInp.setSelectionRange(pathInp.value.length, pathInp.value.length); suggest(); }, 50);
}

// ======================================================================== 프로젝트 설정

export function projectSettings(p) {
  const d = p.defaults || {};
  const name = h('input.input', { value: p.name });
  const path = h('input.input.mono', { value: p.path });
  const { backend, model, effort } = engineSelects(d, true);
  const mode = sel([['', t('전체 설정 따름')], ...MODE_SEL], d.mode || '');
  const note = h('textarea.input', { rows: 2, placeholder: t('메모(나만 봄)') }, p.note || '');
  const save = async () => {
    try {
      await api(`/api/projects/${p.id}`, { name: name.value.trim() || p.name, path: path.value.trim(), note: note.value, defaults: { backend: backend.value, model: model.value, mode: mode.value, effort: effort.value } });
      m.close();
      toast(t('저장했습니다'));
    } catch (e) { toastErr(e); }
  };
  const m = modal({
    title: t('프로젝트 설정'),
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      field(t('이름'), name), field(t('폴더'), path, t('옮겼을 때만 바꾸세요. 기존 세션은 원래 폴더 기록을 씁니다.')),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('새 세션 기본값')),
      h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' } },
        field(t('엔진'), backend), field(t('모델'), model), field(t('권한'), mode), field(t('effort(생각 세기)'), effort, t('그 모델이 받는 단계만 보입니다'))),
      field(t('메모'), note)),
    foot: [h('button.btn', { onclick: () => m.close() }, t('취소')), h('button.btn.primary', { onclick: save }, t('저장'))],
  });
}

// ======================================================================== 세션 가져오기

/** resume = Claude Code의 /resume처럼: 이 폴더의 모든 대화(Bridge 목록에 있는 것 포함)를 최근 순으로 → 고르면 열어서 이어 하기 */
export async function importSessions(pid, { resume = false, cur = null } = {}) {
  const list = h('div.imp-list', h('div.empty-s', h('span.spin'), ' ' + t('Claude 대화 기록을 찾는 중…')));
  const q = h('input.input', { placeholder: t('찾기 (제목·첫 질문·마지막 질문·폴더)') });
  const p = pid ? project(pid) : null;
  const m = modal({
    title: resume ? t('이전 대화 이어 하기') + (p ? ` — ${p.name}` : '') : p ? t('「{0}」의 기존 세션 가져오기', p.name) : t('기존 Claude 세션 가져오기'), cls: 'lg',
    body: h('div', h('p.muted', { style: { margin: '0 0 8px', fontSize: '13px' } }, resume
      ? t('Claude Code의 /resume과 같습니다 — 이 폴더에서 Bridge·데스크톱 앱·터미널로 나눈 대화를 최근 순으로 보여 줍니다. 고르면 그 대화를 열고, 다음 메시지부터 이어서 진행합니다(--resume).')
      : t('Mac 데스크톱 앱·터미널에서 쓰던 Claude Code 대화를 이어 할 수 있게 목록에 넣습니다. 대화 기록은 그대로 둡니다.')), q, list),
    foot: [h('button.btn', { onclick: () => m.close() }, t('닫기'))],
  });
  let items = [];
  try {
    const r = await api(pid ? `/api/projects/${pid}/importable${resume ? '?all=1' : ''}` : '/api/claude-sessions?limit=200');
    items = r.items || [];
  } catch (e) { list.replaceChildren(h('div.empty-s', e.message)); return; }
  const draw = () => {
    const f = q.value.trim().toLowerCase();
    const shown = items.filter((it) => !f || [it.title, it.first_prompt, it.last_prompt, it.cwd].some((x) => (x || '').toLowerCase().includes(f)));
    if (!shown.length) { list.replaceChildren(h('div.empty-s', items.length ? t('맞는 대화가 없습니다') : t('가져올 대화가 없습니다'))); return; }
    list.replaceChildren(...shown.slice(0, 150).map((it) => {
      const btn = it.id === cur ? h('span.chip', t('지금 이 대화'))
        : it.known
        ? h('button.btn.small' + (resume ? '.primary' : ''), { onclick: () => { m.close(); A.open(it.id); } }, resume ? t('이어 하기') : t('열기'))
        : h('button.btn.small.primary', {
          onclick: async (e) => {
            e.currentTarget.disabled = true;
            try {
              const s = await api('/api/sessions/import', { sid: it.id, project: pid || undefined });
              it.known = true;
              await A.reload();
              m.close();
              A.open(s.id);
            } catch (er) { toastErr(er); e.currentTarget.disabled = false; }
          },
        }, resume ? t('가져와 이어 하기') : t('가져오기'));
      return h('div.imp',
        h('div.b',
          h('div.t', it.bridge_title || it.title || it.first_prompt || it.last_prompt || it.id),
          h('div.s', [ago(it.mtime), size(it.size), resume ? (it.known ? 'Bridge' + (engineMark(it) ? ' · ' + engineName(it) : '') + (it.archived ? ' · ' + t('보관함') : '') : t('데스크톱·터미널')) : null,
            pid ? null : (it.cwd || '').replace(S.home, '~'), (it.bridge_title || it.title) && it.first_prompt ? it.first_prompt : null].filter(Boolean).join(' · ')),
          resume && it.last_prompt && it.last_prompt !== it.first_prompt ? h('div.s', t('마지막 질문: {0}', it.last_prompt.slice(0, 140))) : null),
        btn);
    }));
  };
  q.addEventListener('input', draw);
  draw();
}

// ======================================================================== 설정

/** 기능마다 뒷일 모델 고르기(server/llmroute.py) — { el, value() } | null(예전 서버) */
function llmRoutesSection() {
  const R = S.llmRoutes;
  if (!R || !R.choices) return null;
  const baseLabel = (v) => { const c = R.choices.find((x) => x.value === v); return c ? llmChoiceLabel(c) : v; };
  const opts = (claudeOk, first) => [['', first], ...R.choices.filter((c) => claudeOk || c.value !== 'claude').map((c) => [c.value, llmChoiceLabel(c)])];
  const def = sel(opts(true, t('환경 설정 따름 — {0}', baseLabel(R.base))), R.default || '');
  const rows = [];
  const sels = {};
  const now = (f) => f.ok ? h('span.faint', t('지금: {0}', f.use)) : h('span' + (f.paused ? '.lr-paused' : '.faint'), f.paused ? t('쉼 — {0}', f.why) : f.why);
  for (const [key, name] of LLM_FEATS) {
    const f = R.features.find((x) => x.key === key);
    if (!f) continue;
    sels[key] = sel(opts(f.claude, t('기본 따름')), f.value || '');
    rows.push(h('span', name()), sels[key], now(f));
  }
  const el = h('div',
    h('div.lr-grid', h('b', t('기본')), def, h('span.faint', t('기능 칸이 「기본 따름」이면 이 값')), ...rows),
    h('small.faint', t('활성 로컬 모델 = 지금 떠 있는 로컬 모델(앞에 등록한 것부터). 「…일 때만」은 그 모델이 떠 있을 때만 돌고, 다른 모델이 떠 있으면 쉬었다가 돌아오면 저절로 이어집니다. Claude 는 요금제 한도를 씁니다. 한국어 정제, 결정 도우미의 페르소나 답, 기획서의 내 페르소나 검토는 로컬 모델에서만 돕니다.')));
  const value = () => {
    const out = {};
    if (def.value) out['*'] = def.value;
    for (const k in sels) if (sels[k].value) out[k] = sels[k].value;
    return out;
  };
  return { el, value };
}

export function settings() {
  const st = S.settings;
  const { backend, model, effort } = engineSelects({ backend: st.default_backend, model: st.default_model, effort: st.default_effort }, false);
  const mode = sel(MODE_SEL, st.default_mode || 'bypassPermissions');
  const idle = h('input.input', { type: 'number', min: 0, max: 1440, value: st.idle_minutes ?? 30, style: { width: '100px' } });
  const enter = h('input', { type: 'checkbox', checked: st.enter_sends !== false });
  const allowAll = h('input', { type: 'checkbox', checked: st.auto_allow_bypass !== false });
  const saferm = h('input', { type: 'checkbox', checked: st.auto_safe_rm !== false });
  const autoResume = h('input', { type: 'checkbox', checked: st.auto_resume !== false });
  const autoPick = h('input', { type: 'checkbox', checked: !!st.auto_pick });
  const pickRisky = h('input', { type: 'checkbox', checked: !!st.auto_pick_risky });
  const saferRow = h('label.check', saferm, t('「모두 허용」 세션에서 안전한 rm은 묻지 않고 허용'), h('span.faint', ' ' + t('(위를 껐을 때만 씁니다. 대상이 /tmp·프로젝트 폴더 안의 고정 경로일 때만, 변수·~·.. 가 섞이면 묻습니다)')));
  const syncSafer = () => saferRow.classList.toggle('dim', allowAll.checked);
  allowAll.addEventListener('change', syncSafer);
  syncSafer();
  const autoTitle = h('input', { type: 'checkbox', checked: st.auto_title !== false });
  const routes = llmRoutesSection();
  const autoAll = h('input', { type: 'checkbox', checked: st.auto_refresh !== false });
  const autoSub = h('div.auto-sub');
  const syncAuto = () => autoSub.classList.toggle('dim', !autoAll.checked);
  autoAll.addEventListener('change', syncAuto);
  const arcDays = h('input.input', { type: 'number', min: 0, max: 365, step: 1, value: st.auto_archive_days ?? 3, style: { width: '100px' } });
  const notif = h('input', { type: 'checkbox', checked: LS.get('notify', true) });
  const langSel = sel([['ko', '한국어'], ['en', 'English']], st.lang || 'ko');   // i18n-ok (언어 이름은 그 언어로)
  const inst = h('input.input', { value: st.instance_name || '', maxlength: 40, placeholder: t('예: 집 Mac, 회사, gpu2 — 비우면 숨김') });
  const cur = h('input.input', { type: 'password', placeholder: t('지금 비밀번호'), autocomplete: 'current-password' });
  const nw = h('input.input', { type: 'password', placeholder: t('새 비밀번호(10자 이상)'), autocomplete: 'new-password' });
  const save = async () => {
    try {
      const r = await api('/api/settings', { default_backend: backend.value, default_model: model.value, default_mode: mode.value, default_effort: effort.value, idle_minutes: Math.max(0, parseInt(idle.value || '0', 10)), enter_sends: enter.checked, auto_allow_bypass: allowAll.checked, auto_safe_rm: saferm.checked, auto_resume: autoResume.checked, auto_pick: autoPick.checked, auto_pick_risky: pickRisky.checked, auto_title: autoTitle.checked, auto_refresh: autoAll.checked, auto_archive_days: Math.max(0, parseFloat(arcDays.value || '0') || 0), lang: langSel.value, instance_name: inst.value, ...(routes ? { llm_routes: routes.value() } : {}) });
      S.settings = r.settings;
      emit('state');   // 로고 옆 별칭·탭 제목을 바로
      if (r.llm_routes) S.llmRoutes = r.llm_routes;
      LS.set('notify', notif.checked);
      if (notif.checked && 'Notification' in window && Notification.permission === 'default') await Notification.requestPermission();
      m.close();
      if ((r.settings.lang || 'ko') !== (document.documentElement.dataset.lang || 'ko')) { location.reload(); return; }   // 화면 언어가 바뀌면 다시 그림
      toast(t('저장했습니다'));
    } catch (e) { toastErr(e); }
  };
  const changePw = async () => {
    try {
      await api('/api/auth/password', { current: cur.value, new: nw.value });
      cur.value = ''; nw.value = '';
      S.hasPassword = true;
      toast(t('비밀번호를 바꿨습니다'));
    } catch (e) { toastErr(e); }
  };
  const perm = 'Notification' in window ? Notification.permission : 'unsupported';
  const m = modal({
    title: t('설정'), cls: 'lg',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      h('button.btn.setup-open', { onclick: () => { m.close(); A.envSetup(); } }, icon('gear'),
        h('span', h('b', t('환경 설정')), h('small.muted', t('대화 모델(Claude · 로컬 모델 · Codex) · 자동 정리 모델 · GPU 등록'))), icon('chev')),
      h('div.sect-h', { style: { padding: '0' } }, t('새 세션 기본값')),
      h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' } },
        field(t('엔진'), backend), field(t('모델'), model), field(t('권한 방식'), mode, t('모두 허용 = 묻지 않고 실행(지금 CLI 사용 방식과 같음)')), field(t('effort(생각 세기)'), effort, t('그 모델이 받는 단계만 보입니다'))),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('동작')),
      field(t('이 Bridge의 별칭'), inst, t('왼쪽 위 Bridge 로고 옆과 브라우저 탭 제목에 보입니다 — 여러 원격 기기에 Bridge를 띄울 때 어느 곳인지 구분하려고')),
      field(t('화면 언어 · Language'), langSel, t('화면과 로컬 모델이 짓는 제목·요약의 언어. 모든 기기에 함께 적용됩니다')),
      h('label.check', enter, t('Enter로 보내기 (Shift+Enter 줄바꿈 · 휴대폰에서는 늘 줄바꿈)')),
      h('label.check', allowAll, t('「모두 허용」 세션에서는 CLI의 안전 확인도 묻지 않고 허용'), h('span.faint', ' ' + t('(bash -c 속 rm, $( ) 대상 rm, .git 쓰기 등. 질문·계획 승인은 그대로 묻고, / · ~ · /Users 같은 뿌리 경로를 지우는 rm만 묻습니다)'))),
      saferRow,
      h('label.check', autoResume, t('Claude 한도에 걸려 멈추면 초기화 뒤 자동으로 이어 하기'), h('span.faint', ' ' + t('(Bridge 서버가 한도 초기화를 확인하면 그 세션에 「이어서 진행」을 보냅니다. 보낼 글·시각은 세션 메뉴 「예약 지시」에서 고칠 수 있음)'))),
      h('label.check', autoPick, t('이어 하다가 골라야 할 것이 나오면 페르소나가 대신 고르고 계속'), h('span.faint', ' ' + t('(새 예약의 기본값. 고르기 전마다 코드를 커밋하고 되돌릴 지점을 만듭니다. 페르소나 분석과 로컬 모델이 있어야 하고, 예약마다 따로 켜고 끌 수 있음)'))),
      h('label.check', { style: { marginLeft: '22px' } }, pickRisky, t('되돌릴 수 없는 선택도 대신 고르기'), h('span.faint', ' ' + t('(끄면 배포·푸시·외부 전송·폴더 밖 삭제가 걸린 선택은 남겨 두고 알림을 보냅니다)'))),
      h('label.check', notif, t('다른 세션이 끝나거나 응답을 기다리면 브라우저 알림'), h('span.faint', ' ' + t('(지금 권한: {0})', { granted: t('허용'), denied: t('막힘'), default: t('아직 묻지 않음'), unsupported: t('지원 안 함') }[perm]))),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('앱 푸시(브라우저를 닫아도 알림)')),
      pushSection(),
      routes ? h('div.sect-h', { style: { padding: '6px 0 0' } }, t('뒷일 모델 — 기능마다')) : null,
      routes ? routes.el : null,
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('자동 갱신')),
      h('label.check', autoAll, h('b', t('자동 갱신 켜기')), h('span.faint', ' ' + t('(끄면 아래 기능이 모두 쉬고, 각 화면의 단추로 필요할 때만 갱신합니다)'))),
      (autoSub.replaceChildren(
        h('label.check', autoTitle, t('대화 제목을 내용에 맞춰 자동으로 짓기'), h('span.faint', ' ' + t('(정한 모델이 대화가 몇 턴 나아갈 때마다 다시 지음. 직접 정한 제목은 건드리지 않음 — 세션 메뉴에서 자동으로 되돌릴 수 있음)'))),
        h('ul.auto-list',
          h('li', t('업무 지도 — 새 대화 자리 정하기 · 턴 끝 진행 동기화'), h('span.faint', ' · ' + t('손으로: 업무 지도에서 「진행 동기화」'))),
          h('li', t('한눈에 — 오늘의 진행 현황 분석'), h('span.faint', ' · ' + t('손으로: 한눈에 화면의 「새로 고침」'))),
          h('li', t('긴 질의 요약(대화 위쪽 띠)'), h('span.faint', ' · ' + t('손으로: 띠의 「요약」을 누르면 그 질의만'))),
          h('li', t('대화 제목'), h('span.faint', ' · ' + t('손으로: 세션 메뉴 「제목 다시 짓기」')))),
        h('small.faint', t('기능에 정한 로컬 모델이 꺼져 있는 동안에는 켜 둬도 쉬었다가, 다시 켜지면 저절로 이어집니다(상태 표시줄에 마우스를 올리면 쉬는 기능이 보입니다).'))), syncAuto(), autoSub),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('대화 목록 정리')),
      field(t('오래 안 본 대화 자동 보관(일)'), arcDays, t('이만큼 열지도 쓰지도 않은 대화를 보관 영역으로 옮깁니다(목록에서만 — 대화 기록 파일은 그대로). 고정한 대화·작업 중·확인 안 한 결과는 빼고. 찾기(⌘K)로 열거나 메시지를 보내면 활성으로 돌아옵니다. 0 = 끄기')),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('프로세스')),
      field(t('쉬는 프로세스 끄기(분)'), idle, t('마지막 활동 뒤 이만큼 조용하면 Claude Code 프로세스를 내립니다. 대화는 남고, 다음 메시지에서 이어 띄웁니다. 0 = 끄지 않음')),
      h('div.sect-h', { style: { padding: '6px 0 0' } }, t('보안')),
      h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap' } }, cur, nw, h('button.btn', { onclick: changePw }, t('비밀번호 바꾸기'))),
      h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } },
        h('span.muted', { style: { fontSize: '13px' } }, t('로그인된 기기 {0}개', S.logins ?? '?')),
        h('button.btn.small', { onclick: logout }, icon('logout'), t('이 기기 로그아웃')),
        h('button.btn.small.danger', { onclick: logoutAll }, t('모든 기기 로그아웃'))),
      h('p.faint', { style: { fontSize: '12px', margin: '6px 0 0' } }, t('공개 주소 {0} · 화면 {1} · 홈 {2}', S.publicUrl || '', S.build || '', S.home || ''))),
    foot: [h('button.btn', { onclick: () => m.close() }, t('닫기')), h('button.btn.primary', { onclick: save }, t('저장'))],
  });
}

async function logout() {
  await api('/api/logout', {}).catch(() => { });
  location.reload();
}
async function logoutAll() {
  if (!await confirmDlg(t('모든 기기 로그아웃'), t('이 기기를 포함해 로그인된 모든 브라우저의 접속을 끊습니다.'), { ok: t('모두 로그아웃'), danger: true })) return;
  await api('/api/logout-all', {}).catch(() => { });
  location.reload();
}

// ======================================================================== 빠른 전환(⌘K)

export function switcher() {
  const inp = h('input', { placeholder: t('세션·프로젝트 찾기 — Enter 열기 (보관된 대화는 찾아서 열면 활성으로 돌아옵니다)'), autocomplete: 'off', spellcheck: false });
  const list = h('div.list');
  let rows = [], idx = 0;
  const draw = () => {
    const f = inp.value.trim().toLowerCase();
    const sess = [...S.sessions.values()].filter((s) => !s.archived || f)
      .filter((s) => !f || (s.title || '').toLowerCase().includes(f) || ((project(s.project) || {}).name || '').toLowerCase().includes(f) || (s.summary || '').toLowerCase().includes(f))
      .sort((a, b) => (b.updated || 0) - (a.updated || 0)).slice(0, 40);
    rows = sess.map((s) => ({ t: s.title || t('새 세션'), p: ((project(s.project) || {}).name || '') + (s.archived ? ' · ' + t('보관됨') : ''), st: runState(s), fn: () => reviveOpen(s.id, A.open), chip: engineChip(s) }));
    for (const p of S.projects) if (!f || p.name.toLowerCase().includes(f)) rows.push({ t: t('새 세션 — {0}', p.name), p: '', ic: 'plus', fn: () => A.newDraft(p.id) });
    idx = 0;
    list.replaceChildren(...rows.map((r, i) => h('div.it' + (i === 0 ? '.on' : ''), { onmousedown: (e) => { e.preventDefault(); pick(i); } },
      r.ic ? icon(r.ic) : h('span.st-dot.' + r.st), h('span.t', r.t), r.chip || null, h('span.p', r.p))));
    if (!rows.length) list.replaceChildren(h('div.empty-s', t('없음')));
  };
  const pick = (i) => { const r = rows[i]; if (!r) return; m.close(); r.fn(); };
  inp.addEventListener('input', draw);
  inp.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!rows.length) return;
      idx = (idx + (e.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
      [...list.children].forEach((c, i) => c.classList.toggle('on', i === idx));
      list.children[idx].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); pick(idx); }
  });
  const m = modal({ body: h('div', inp, list), cls: 'switcher' });
  m.box.querySelector('.modal-b').style.padding = '0';
  draw();
  setTimeout(() => inp.focus(), 20);
}
