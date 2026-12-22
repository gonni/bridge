// 환경 설정 — 쓸 모델(Claude · 관문 모델 · Codex), 보조 모델, GPU 정보를 얻는 길을 화면에서 정한다(server/setup.py).
// 값은 서버 자료 폴더의 setup.json 에 남고 deploy.env 보다 앞선다. 저장하면 곧바로 반영된다(서버를 다시 띄우지 않는다).
// 열쇠는 보내기만 하고 돌려받지 않는다 — 서버가 끝 네 글자만 알려 준다.
import { h, icon, api, toast, toastErr, modal, confirmDlg } from './util.js';
import { loadState } from './state.js';
import { t } from './i18n.js';

const inp = (value, attrs = {}) => h('input.input', { type: 'text', value: value || '', spellcheck: false, autocapitalize: 'off', autocomplete: 'off', ...attrs });
const field = (label, ctrl, hint) => h('label.field', h('span', label), ctrl, hint ? h('small.muted', hint) : null);
const row = (...kids) => h('div.setup-row', kids);
const select = (opts, val) => { const s = h('select.input', opts.map(([v, l]) => h('option', { value: v }, l))); s.value = val; return s; };

export async function envSetup() {
  let D;
  try { D = await api('/api/setup'); } catch (e) { toastErr(e); return; }
  const V = (k) => (D.values[k] || {}).value || '';
  const st = D.status;
  const fromEnv = Object.values(D.values).some((x) => x.source === 'env');
  const fromUi = Object.entries(D.values).filter(([, x]) => x.source === 'ui').map(([k]) => k);

  // ---------------------------------------------------------------- 확인 결과 줄
  const marks = {};
  const mark = (what) => (marks[what] = h('div.setup-check', { hidden: true }));
  const setMark = (what, r) => {
    const el = marks[what];
    if (!el) return;
    el.hidden = false;
    el.className = 'setup-check ' + (r == null ? 'run' : r.ok ? 'ok' : 'bad');
    el.replaceChildren(r == null ? h('span.spin') : icon(r.ok ? 'check' : 'alert'), h('span', r == null ? t('확인 중…') : r.msg));
  };
  const runCheck = async (what) => {
    setMark(what, null);
    try { const r = await api('/api/setup/check', { what }); setMark(what, r); return r; }
    catch (e) { setMark(what, { ok: false, msg: e.message || String(e) }); return null; }
  };
  const checkBtn = (what, label, before) => h('button.btn.small', {
    type: 'button',
    onclick: async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try { if (await save(true)) { const r = await runCheck(what); before && before(r); } } finally { b.disabled = false; }
    },
  }, label || t('저장하고 확인'));

  // ---------------------------------------------------------------- ① Claude
  const cOn = h('input', { type: 'checkbox', checked: !st.claude_off });
  const cBin = inp(st.claude_off ? '' : V('BRIDGE_CLAUDE'), { placeholder: t('자동으로 찾음: {0}', st.claude_found ? st.claude_bin : t('못 찾음')) });
  const cModels = inp(V('BRIDGE_CLAUDE_MODELS'), { placeholder: 'claude-opus-5-5=Opus 5.5, claude-haiku-5-5=Haiku 5.5' });

  // ---------------------------------------------------------------- ② 관문 모델
  const qOn = h('input', { type: 'checkbox', checked: !!st.qwen_on });
  const qUrl = inp(V('BRIDGE_QWEN_BASE_URL'), { placeholder: 'http://localhost:4000' });
  const sk = D.secrets.qwen_key, lk = D.secrets.llm_key;
  const keyPh = (s) => s.set ? t('저장됨{0} — 바꾸려면 새로 붙여 넣기', s.tail ? ' (…' + s.tail + ')' : '') : t('없음 — 여기에 붙여 넣기');
  const qKey = inp('', { type: 'password', placeholder: keyPh(sk), autocomplete: 'new-password' });
  const qModels = inp(V('BRIDGE_QWEN_MODELS') || V('BRIDGE_QWEN_MODEL'), { placeholder: 'qwen4-35b-a3b=Qwen4 35B, qwen3.8-27b=Qwen3.8 27B' });
  const qEff = inp(V('BRIDGE_QWEN_EFFORTS'), { placeholder: t('비우면 모델 서버에 물어 본 결과를 씀') + ' — qwen4-35b-a3b=low/high/xhigh' });
  const qCtx = inp(V('BRIDGE_QWEN_CTX'), { placeholder: 'qwen4-35b-a3b=262144, *=131072' });
  const qLabel = inp(V('BRIDGE_QWEN_LABEL'), { placeholder: 'Qwen' });
  const qWhere = inp(V('BRIDGE_QWEN_WHERE'), { placeholder: t('로컬') });
  const found = h('div.setup-found', { hidden: true });
  const showFound = (r) => {       // 관문이 알려 준 모델 — 누르면 목록에 넣고 뺀다
    if (!r || !r.models || !r.models.length) return;
    const ids = () => qModels.value.split(',').map((x) => x.trim()).filter(Boolean);
    const draw = () => {
      const have = new Set(ids().map((x) => x.split('=')[0].trim()));
      found.hidden = false;
      found.replaceChildren(h('small.muted', t('모델 서버에 있는 모델(눌러서 넣고 빼기):')), ...r.models.slice(0, 60).map((m) => h('button.chip' + (have.has(m) ? '.ok' : ''), {
        type: 'button',
        onclick: () => { qModels.value = (have.has(m) ? ids().filter((x) => x.split('=')[0].trim() !== m) : [...ids(), m]).join(', '); draw(); },
      }, m)));
    };
    draw();
  };

  // ---------------------------------------------------------------- ③ Codex
  const xOn = h('input', { type: 'checkbox', checked: !st.codex_off });
  const xBin = inp(st.codex_off ? '' : V('BRIDGE_CODEX'), { placeholder: t('자동으로 찾음: {0}', st.codex_bin || t('못 찾음')) });

  // ---------------------------------------------------------------- ④ 보조 모델
  const hMode = select([['off', t('쓰지 않음')], ['llm', t('OpenAI 형식 주소(로컬 모델 · 게이트웨이)')], ['claude', t('Claude(요금제 한도를 씀)')]], st.helper.mode);
  const hUrl = inp(V('BRIDGE_LLM_URL'), { placeholder: 'http://127.0.0.1:8001/v1/chat/completions' });
  const hModel = inp(V('BRIDGE_LLM_MODEL'), { placeholder: t('비우면 그 서버의 기본 모델') });
  const hKey = inp('', { type: 'password', placeholder: lk.set ? keyPh(lk) : st.llm_key_shared ? t('로컬 모델 열쇠를 함께 씀') : t('없음(열쇠가 필요 없는 주소면 비워 둠)'), autocomplete: 'new-password' });
  const hPar = inp(V('BRIDGE_LLM_PARALLEL'), { type: 'number', min: 0, max: 64, placeholder: t('제한 없음'), style: { width: '110px' } });
  const hLocal = inp(V('BRIDGE_LOCAL_LLMS'), { placeholder: 'qwen4-35b-a3b=http://gpu-box:8001/v1, muse-glimmer-1.5=http://gpu-box:8002/v1' });
  const hLEff = inp(V('BRIDGE_LOCAL_LLM_EFFORT'), { placeholder: 'muse-glimmer-1.5=low' });
  const hClaude = inp(V('BRIDGE_HELPER_CLAUDE_MODEL'), { placeholder: 'haiku' });
  const hLabel = inp(V('BRIDGE_HELPER_LABEL'), { placeholder: st.helper.name || t('자동') });
  const hLlm = h('div.setup-sub', row(field(t('주소(chat/completions)'), hUrl), field(t('모델 이름'), hModel)),
    row(field(t('열쇠'), hKey, t('위 로컬 모델과 같은 서버면 비워도 그 열쇠를 씁니다')), field(t('동시에 부르는 수'), hPar, t('열쇠마다 동시 호출 한도가 있는 게이트웨이에서 정합니다'))),
    field(t('로컬 모델 여럿(선택)'), hLocal, t('GPU 한 장에 모델을 번갈아 올릴 때 — 「모델 이름=주소」를 쉼표로 잇습니다(앞쪽이 먼저). 각각 살아 있는지 지켜보고, 설정 › 뒷일 모델에서 기능마다 「활성 로컬 모델 · …일 때만 · Claude」를 고릅니다. 비우면 위 주소·모델 하나')),
    field(t('뒷일 호출의 추론 단계(선택)'), hLEff, t('추론이 늘 켜진 모델은 「모델=low」처럼 정하면 제목·요약 같은 짧은 일을 빨리 끝냅니다')));
  const hCl = h('div.setup-sub', field(t('Claude 모델'), hClaude, t('제목 짓기 · 요약 · 업무 지도 · 진행 현황을 Claude Code CLI 로 처리합니다. 대화가 나아갈 때마다 자동으로 부르므로 요금제 한도를 조금씩 씁니다. 가벼운 모델을 권합니다')));
  const hOff = h('p.muted.setup-sub', t('제목 자동 짓기 · 흐름 요약 · 업무 지도 자동화 · 페르소나 분석이 꺼집니다. 대화(코딩 세션)는 그대로 됩니다. 오늘의 진행 현황은 Claude 로 분석합니다.'));

  // ---------------------------------------------------------------- ⑤ GPU
  const gMode = select([['off', t('없음')], ['ssh', t('SSH 로 들어가 nvidia-smi 읽기')], ['local', t('이 장비의 nvidia-smi')], ['api', t('GPU 장비의 JSON API')]], st.gpu_mode);
  const gName = inp(V('BRIDGE_GPU_NAME'), { placeholder: 'GPU' });
  const gSsh = inp(V('BRIDGE_GPU_SSH'), { placeholder: 'user@gpu-box' });
  const gStatus = inp(V('BRIDGE_GPU_STATUS'), { placeholder: 'http://gpu-box:8191' });
  const gQueue = inp(V('BRIDGE_GPUQ'), { placeholder: 'http://gpu-box:8194' });
  const gDash = inp(V('BRIDGE_GPU_DASH_URL'), { placeholder: 'https://…' });
  const gMetrics = inp(V('BRIDGE_QWEN_METRICS'), { placeholder: 'http://gpu-box:8001/metrics' });
  const gSshBox = h('div.setup-sub', field(t('SSH 대상'), gSsh, t('이 Mac 에서 비밀번호 없이(열쇠로) 들어갈 수 있어야 합니다 — 터미널에서 「ssh user@gpu-box nvidia-smi」가 바로 되는지 먼저 확인하세요. 장비에는 아무것도 깔지 않아도 됩니다')));
  const gApiBox = h('div.setup-sub', row(field(t('상태 API 주소'), gStatus, t('사용률 · 전력 · 온도')), field(t('작업 줄 API 주소'), gQueue, t('없으면 비워 둠 — 장비 상태만 보입니다'))),
    h('small.muted', t('API 형식은 docs/gpu-api.md 에 있습니다(tools/mock_gpu.py 가 견본).')));
  const gCommon = h('div.setup-sub', row(field(t('화면에 보일 이름'), gName), field(t('자세한 대시보드 주소(선택)'), gDash)),
    field(t('추론 서버 지표 주소(선택)'), gMetrics, t('vLLM 의 /metrics — 로컬 모델의 하루 사용량 막대에 씁니다')));

  // ---------------------------------------------------------------- ⑥ 그 밖
  const oPublic = inp(V('BRIDGE_PUBLIC_URL'), { placeholder: 'https://bridge.example.com' });
  const oKrw = inp(V('BRIDGE_USD_KRW'), { type: 'number', min: 0, placeholder: '1450', style: { width: '110px' } });

  const qBody = h('div.setup-sub',
    row(field(t('모델 서버 주소'), qUrl, t('Anthropic 형식(/v1/messages)을 받는 서버 — LiteLLM 같은 게이트웨이 등')), field(t('열쇠'), qKey, t('파일 {0} 에 둡니다(권한 600)', sk.file))),
    field(t('모델'), qModels, t('「서버에 등록된 이름=화면 이름」을 쉼표로 잇습니다. 맨 앞이 기본')), found,
    field(t('effort 단계'), qEff, t('모델마다 받는 단계가 다릅니다. 비워 두고 「effort 확인」을 누르면 서버에 단계를 하나씩 보내 보고 되는 것만 남깁니다(모델마다 짧은 호출 6번)')),
    field(t('맥락 한도(토큰)'), qCtx, t('모델이 한 번에 읽을 수 있는 토큰 수 — 모델 서버에 정한 값(예: vLLM --max-model-len). 「모델=숫자」를 쉼표로 잇고 *=로 나머지를 정합니다. Claude 모델은 CLI가 알려 주므로 비워 둡니다')),
    row(field(t('엔진 이름'), qLabel), field(t('어디서 도는지'), qWhere, t('안내 문구에 쓰는 말 — 로컬 · 사내 등'))),
    h('div.setup-btns', checkBtn('gateway', t('저장하고 연결 확인'), showFound), checkBtn('efforts', t('effort 확인'))), mark('gateway'), mark('efforts'));
  const cBody = h('div.setup-sub', field(t('Claude Code CLI 경로'), cBin, t('비우면 자동으로 찾습니다. 로그인은 CLI 것을 그대로 씁니다(터미널에서 claude 를 한 번 실행)')),
    field(t('더 등록할 모델(선택)'), cModels, t('모델 목록은 CLI 가 알려 줍니다. 거기 없는 모델을 쓰려면 「모델 id=화면 이름」을 쉼표로 이어 적습니다')),
    h('div.setup-btns', checkBtn('claude')), mark('claude'));
  const xBody = h('div.setup-sub', field(t('Codex CLI 경로'), xBin, t('비우면 PATH 와 ChatGPT 앱에서 찾습니다. 로그인은 터미널에서 codex login')), h('div.setup-btns', checkBtn('codex')), mark('codex'));
  const gBtns = h('div.setup-btns', checkBtn('gpu'));
  const gBody = h('div', gSshBox, gApiBox, gCommon, gBtns, mark('gpu'));
  const hName = h('div.setup-sub', field(t('화면에 보일 이름(선택)'), hLabel));
  const hBtns = h('div.setup-btns', checkBtn('helper'));
  const hBody = h('div', hLlm, hCl, hOff, hName, hBtns, mark('helper'));

  const sync = () => {
    cBody.hidden = !cOn.checked; qBody.hidden = !qOn.checked; xBody.hidden = !xOn.checked;
    hLlm.hidden = hMode.value !== 'llm'; hCl.hidden = hMode.value !== 'claude'; hOff.hidden = hMode.value !== 'off';
    hName.hidden = hBtns.hidden = hMode.value === 'off';
    gSshBox.hidden = gMode.value !== 'ssh'; gApiBox.hidden = gMode.value !== 'api'; gCommon.hidden = gBtns.hidden = gMode.value === 'off';
  };
  for (const el of [cOn, qOn, xOn, hMode, gMode]) el.addEventListener('change', sync);

  // ---------------------------------------------------------------- 모으기 · 저장
  const collect = () => ({
    BRIDGE_CLAUDE: cOn.checked ? cBin.value.trim() : 'off',
    BRIDGE_CLAUDE_MODELS: cModels.value.trim(),
    BRIDGE_QWEN: qOn.checked ? 'on' : 'off',
    BRIDGE_QWEN_BASE_URL: qUrl.value.trim(),
    BRIDGE_QWEN_MODELS: qModels.value.trim(),
    BRIDGE_QWEN_EFFORTS: qEff.value.trim(),
    BRIDGE_QWEN_CTX: qCtx.value.trim(),
    BRIDGE_QWEN_LABEL: qLabel.value.trim(),
    BRIDGE_QWEN_WHERE: qWhere.value.trim(),
    BRIDGE_CODEX: xOn.checked ? xBin.value.trim() : 'off',
    BRIDGE_HELPER: hMode.value,
    BRIDGE_LLM_URL: hUrl.value.trim(),
    BRIDGE_LLM_MODEL: hModel.value.trim(),
    BRIDGE_LLM_PARALLEL: hPar.value.trim(),
    BRIDGE_LOCAL_LLMS: hLocal.value.trim(),
    BRIDGE_LOCAL_LLM_EFFORT: hLEff.value.trim(),
    BRIDGE_HELPER_CLAUDE_MODEL: hClaude.value.trim(),
    BRIDGE_HELPER_LABEL: hLabel.value.trim(),
    BRIDGE_GPU_MODE: gMode.value,
    BRIDGE_GPU_NAME: gName.value.trim(),
    BRIDGE_GPU_SSH: gSsh.value.trim(),
    BRIDGE_GPU_STATUS: gStatus.value.trim(),
    BRIDGE_GPUQ: gQueue.value.trim(),
    BRIDGE_GPU_DASH_URL: gDash.value.trim(),
    BRIDGE_QWEN_METRICS: gMetrics.value.trim(),
    BRIDGE_PUBLIC_URL: oPublic.value.trim(),
    BRIDGE_USD_KRW: oKrw.value.trim(),
  });
  let base = collect();          // 열었을 때의 값 — 달라진 것만 보낸다(손대지 않은 deploy.env 값은 그대로 둔다)
  async function save(quiet) {
    const now = collect();
    if (qOn.checked && !now.BRIDGE_QWEN_BASE_URL) { toastErr(new Error(t('모델 서버 주소를 적으세요'))); qUrl.focus(); return false; }
    if (now.BRIDGE_HELPER === 'llm' && !now.BRIDGE_LLM_URL) { toastErr(new Error(t('자동 정리 모델 주소를 적으세요'))); hUrl.focus(); return false; }
    if (now.BRIDGE_GPU_MODE === 'ssh' && !now.BRIDGE_GPU_SSH) { toastErr(new Error(t('SSH 대상을 적으세요'))); gSsh.focus(); return false; }
    const values = {};
    for (const k of Object.keys(now)) if (now[k] !== base[k]) values[k] = now[k];
    const secrets = {};
    if (qKey.value.trim()) secrets.qwen_key = qKey.value.trim();
    if (hKey.value.trim()) secrets.llm_key = hKey.value.trim();
    if (!Object.keys(values).length && !Object.keys(secrets).length) { if (!quiet) toast(t('바뀐 것이 없습니다')); return true; }
    try {
      D = await api('/api/setup', { values, secrets });
      base = now;
      if (secrets.qwen_key) { qKey.value = ''; qKey.placeholder = keyPh(D.secrets.qwen_key); }
      if (secrets.llm_key) { hKey.value = ''; hKey.placeholder = keyPh(D.secrets.llm_key); }
      await loadState().catch(() => { });
      if (!quiet) toast(t('저장했습니다 — 바로 반영됩니다'));
      return true;
    } catch (e) { toastErr(e); return false; }
  }
  const revert = async () => {
    if (!await confirmDlg(t('설정 파일 값으로 되돌리기'), t('화면에서 바꾼 값 {0}개를 지우고 deploy.env 값(없으면 기본값)으로 돌아갑니다. 열쇠 파일은 그대로 둡니다.', fromUi.length), { ok: t('되돌리기'), danger: true })) return;
    try {
      await api('/api/setup', { values: Object.fromEntries(fromUi.map((k) => [k, null])) });
      await loadState().catch(() => { });
      m.close();
      toast(t('되돌렸습니다'));
    } catch (e) { toastErr(e); }
  };

  const sect = (title, sub, toggle, body) => h('section.setup-sec', h('div.setup-h', toggle || null, h('b', title), sub ? h('span.muted', sub) : null), body);
  const m = modal({
    title: t('환경 설정'), cls: 'lg',
    body: h('div.setup',
      h('p.muted.setup-lead', t('여기서 정한 것만 화면에 나타납니다. 아무것도 정하지 않으면 Claude 만으로 씁니다 — 로컬 모델이나 GPU 가 없어도 됩니다.'),
        fromEnv ? ' ' + t('일부 값은 서버의 deploy.env 에서 왔습니다. 여기서 바꾸면 그 값보다 앞섭니다.') : ''),
      h('div.sect-h', { style: { padding: '0' } }, t('대화에 쓸 모델')),
      sect('Claude', t('Claude Code CLI'), h('label.check', cOn), cBody),
      sect(t('로컬 모델'), t('Qwen 같은 내 모델 · 사내 게이트웨이'), h('label.check', qOn), qBody),
      sect('Codex', t('OpenAI Codex CLI'), h('label.check', xOn), xBody),
      h('div.sect-h', { style: { padding: '8px 0 0' } }, t('자동 정리 모델 — 대화 제목 · 요약 · 업무 지도를 저절로 만듭니다(대화 답변에는 쓰지 않음)')),
      sect(t('무엇으로 할지'), null, null, h('div', h('div.setup-sub', hMode), hBody)),
      h('div.sect-h', { style: { padding: '8px 0 0' } }, t('GPU 상태')),
      sect(t('어디서 읽을지'), null, null, h('div', h('div.setup-sub', gMode), gBody)),
      h('div.sect-h', { style: { padding: '8px 0 0' } }, t('그 밖')),
      h('div.setup-sub', row(field(t('밖에서 여는 주소(선택)'), oPublic, t('로그인 링크 안내에 씁니다')), field(t('환율(원/달러)'), oKrw, t('비용을 원화로 보일 때'))))),
    foot: [fromUi.length ? h('button.btn.ghost', { onclick: revert, style: { marginRight: 'auto' } }, t('설정 파일 값으로 되돌리기')) : null,
      h('button.btn', { onclick: () => m.close() }, t('닫기')), h('button.btn.primary', { onclick: () => save(false) }, t('저장'))],
  });
  sync();
}
