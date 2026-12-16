// MCP 서버 관리(server/mcpman.py): Bridge 세션(Claude Code)에 붙는 MCP 서버를 보고·더하고·고치고·시험한다.
// 설정 원본은 Claude Code의 것(~/.claude.json · .mcp.json) — 여기서 고치면 새로 뜨는 세션부터 쓴다.
// 가운데 화면(#/mcp) · 사이드바 한 줄 · 첫 화면 바로가기.
import { h, icon, api, ago, toast, toastErr, menu, modal, confirmDlg, copyText } from './util.js';
import { on } from './state.js';
import { t, tn, L } from './i18n.js';

let A = {};
const M = { data: null, page: null, active: false, busy: {}, open: {}, autoChecked: false };
const KEEP = '__bridge_keep__';
const SCOPE_KO = { user: t('모든 프로젝트'), local: t('이 프로젝트만'), project: t('프로젝트 공유') };
const SCOPE_HINT = {
  user: t('사용자 범위 — 어느 폴더의 세션이든 붙습니다(~/.claude.json)'),
  local: t('로컬 범위 — 이 프로젝트 폴더의 세션에만, 나만(~/.claude.json)'),
  project: t('프로젝트 범위 — 폴더의 .mcp.json에 저장되어 git으로 함께 쓰입니다. 열쇠를 직접 넣지 말고 ${환경변수}로'),
};
const SEEN_KO = { connected: L('연결됨', 'Connected'), failed: t('실패'), 'needs-auth': t('인증 필요'), pending: t('연결 중'), disabled: L('꺼짐', 'Disabled') };
const keyOf = (it) => `${it.scope}|${it.pid || ''}|${it.name}`;

// ======================================================================== 불러오기

export function initMcp(actions) {
  A = actions;
  on('mcp', () => load());
  on('resync', () => load());
  load();
  setInterval(() => { if (M.active && !document.hidden) load(); }, 15000);
}

let loading = null;
async function load() {
  if (loading) return loading;
  loading = (async () => {
    try { M.data = await api('/api/mcp'); } catch (e) { /* 로그인 전 */ }
    finally { loading = null; }
    drawPill();
    if (M.active) render();
  })();
  return loading;
}

// ======================================================================== 사이드바 한 줄

let pillEl = null;
export function mcpPill() {
  pillEl = h('button.tk-side-pill.mcp-pill', { onclick: () => A.openMcp(), title: t('MCP 서버 — 세션에 붙는 바깥 도구 관리') });
  drawPill();
  return pillEl;
}
function drawPill() {
  if (!pillEl) return;
  const d = M.data;
  if (!d) { pillEl.replaceChildren(icon('plug'), h('span.lbl', 'MCP')); return; }
  const sv = d.servers || [];
  const bad = sv.filter((s) => s.check && !s.check.ok).length;
  const tools = sv.reduce((n, s) => n + ((s.check && s.check.ok && s.check.tools) ? s.check.tools.length : 0), 0);
  const stale = (d.live || []).filter((x) => x.stale).length;
  pillEl.replaceChildren(icon('plug'), h('span.lbl', 'MCP'),
    h('span.txt', t('서버 {0}', sv.length), tools ? ' · ' + t('도구 {0}', tools) : '', bad ? h('span.bad', ' · ' + t('오류 {0}', bad)) : null,
      stale ? h('span.fresh', ' · ' + t('다시 시작 {0}', stale)) : null));
}

// ======================================================================== 가운데 화면

export function showMcpPage() {
  if (!M.page) buildPage();
  A.showPage({ title: t('MCP 서버'), crumbs: M.page.crumbs, tools: M.page.tools, body: M.page.root, onLeave: () => { M.active = false; } });
  M.active = true;
  render();
  load().then(() => {
    // 처음 열 때 한 번: HTTP 서버만 조용히 확인(stdio는 프로세스를 띄우므로 누를 때만)
    if (!M.autoChecked && M.data && M.data.servers.some((s) => s.type === 'http' && (!s.check || Date.now() / 1000 - s.check.t > 600))) {
      M.autoChecked = true;
      checkAll(true, true);
    }
  });
}

function buildPage() {
  const add = h('button.btn.small.primary', { onclick: () => editServer(null) }, icon('plus'), h('span.lbl', t('서버 추가')));
  const chk = h('button.btn.small', { onclick: () => checkAll(false), title: t('등록된 모든 서버에 직접 붙어 도구 목록을 받아 봅니다(stdio 서버는 잠깐 띄웠다 끕니다)') }, icon('refresh'), h('span.lbl', t('모두 확인')));
  const more = h('button.icon-btn', { title: t('더 보기'), onclick: (e) => menu(e, [
    { label: t('실행 중인 세션에 지금 적용'), icon: 'power', fn: () => applySessions() },
    { label: t('HTTP 서버만 확인'), icon: 'web', fn: () => checkAll(true) },
    '-',
    { label: t('설정 파일 경로 복사'), icon: 'copy', fn: () => copyText((M.data && M.data.claude_json) || '~/.claude.json') },
  ]) }, icon('more'));
  const tools = h('div.tools.dg-tools', add, chk, more);
  const crumbs = h('span.ell');
  const body = h('div.mcp-body');
  const root = h('div.dg-page', body);
  M.page = { root, tools, crumbs, body, chk };
}

function render() {
  const P = M.page;
  if (!P) return;
  const d = M.data;
  if (!d) { P.body.replaceChildren(h('div.dg-empty', h('span.spin'), ' ' + t('설정을 읽는 중…'))); return; }
  const sv = d.servers || [];
  P.crumbs.textContent = t('등록 {0}개', sv.length) + (d.seen.length ? ' · ' + t('세션에서 본 연결 {0}개', d.seen.length) : '');
  P.chk.disabled = !!M.busy.__all;
  const out = [];
  const stale = (d.live || []).filter((x) => x.stale);
  if (stale.length) {
    out.push(h('div.dg-banner.mcp-warn', icon('alert'),
      h('span.grow', t('설정을 바꾸기 전에 뜬 Claude Code {0}개는 예전 MCP 설정으로 돌고 있습니다 — ', stale.length),
        h('span.faint', stale.slice(0, 4).map((x) => x.title).join(' · ') + (stale.length > 4 ? ' …' : ''))),
      h('button.btn.small', { onclick: () => applySessions() }, icon('power'), t('지금 적용'))));
  }
  out.push(h('div.mcp-intro', icon('info'),
    h('span', t('여기 등록한 MCP 서버는 '), h('b', t('새로 뜨는 Bridge 세션')), t('(Claude · 로컬 모델 모두)에 도구로 붙습니다. '),
      t('설정은 Claude Code의 것을 그대로 고치므로 터미널의 '), h('code', 'claude'), t('에도 똑같이 적용됩니다.'))));

  const pre = (d.presets || []).filter((p) => !p.installed);
  if (pre.length) out.push(h('section.mcp-sec', h('h3', icon('sparkle'), t('바로 붙일 수 있는 서버')), h('div.mcp-cards', pre.map(presetCard))));

  const groups = [{ title: t('모든 프로젝트'), hint: SCOPE_HINT.user, list: sv.filter((s) => s.scope === 'user') }];
  for (const p of d.projects || []) {
    const list = sv.filter((s) => s.pid === p.id);
    if (list.length) groups.push({ title: t('프로젝트 · {0}', p.name), hint: p.path, list });
  }
  for (const g of groups) {
    out.push(h('section.mcp-sec',
      h('h3', icon('plug'), g.title, h('span.n', g.list.length), h('span.hint', g.hint)),
      g.list.length ? h('div.mcp-cards', g.list.map(serverCard)) : h('div.dg-empty', t('등록된 서버가 없습니다.'))));
  }
  out.push(seenSec(d));
  P.body.replaceChildren(...out.filter(Boolean));
}

function statusOf(it) {
  if (M.busy[keyOf(it)] || (M.busy.__all && (!M.busy.__httpOnly || it.type === 'http'))) return { cls: 'busy', txt: t('확인 중') };
  const c = it.check;
  if (!c) return { cls: 'unk', txt: t('확인 전') };
  return c.ok ? { cls: 'ok', txt: t('정상') } : { cls: 'bad', txt: t('오류') };
}

function serverCard(it) {
  const c = it.check || null;
  const st = statusOf(it);
  const k = keyOf(it);
  const open = !!M.open[k];
  const where = it.type === 'stdio' ? [it.command, ...(it.args || [])].join(' ') : it.url;
  const secrets = Object.entries(it.headers || it.env || {});
  const tools = (c && c.ok && c.tools) || [];
  return h('div.mcp-card.st-' + st.cls,
    h('div.mcp-card-h',
      h('i.mcp-dot.st-' + st.cls, { title: st.txt }),
      h('b.nm', it.name),
      h('span.chip', it.type.toUpperCase()),
      it.scope !== 'user' ? h('span.chip', { title: SCOPE_HINT[it.scope] }, SCOPE_KO[it.scope]) : null,
      it.oauth ? h('span.chip', 'OAuth') : null,
      h('span.grow'),
      st.cls === 'busy' ? h('span.spin') : h('button.btn.small.ghost', { onclick: () => checkOne(it), title: t('직접 붙어 도구 목록을 받아 봅니다') }, icon('refresh'), L('확인', 'Check')),
      h('button.icon-btn.sm', { title: t('더 보기'), onclick: (e) => menu(e, [
        { label: t('고치기'), icon: 'edit', fn: () => editServer(it) },
        { label: t('이름 복사'), icon: 'copy', fn: () => copyText(it.name) },
        '-',
        { label: L('지우기', 'Remove'), icon: 'trash', danger: true, fn: () => removeServer(it) },
      ]) }, icon('more'))),
    h('div.mcp-where.mono', { title: where }, where),
    secrets.length ? h('div.mcp-secrets', secrets.map(([a, b]) => h('span.chip', { title: it.headers ? t('머리글') : t('환경 변수') }, h('span.mono', `${a}: ${b}`)))) : null,
    c ? (c.ok
      ? h('div.mcp-check.ok',
        h('button.mcp-toggle', { onclick: () => { M.open[k] = !open; render(); } }, icon(open ? 'down' : 'chev'), tn(tools.length, '도구 {0}개', '{0} tool', '{0} tools')),
        h('span', [c.server, c.version].filter(Boolean).join(' '), c.proto ? h('span.faint', ` · MCP ${c.proto}`) : null),
        h('span.faint', ` · ${c.ms}ms · ${ago(c.t)}`))
      : h('div.mcp-check.bad', icon('alert'), h('span.err', c.error || t('실패')), h('span.faint', ` · ${ago(c.t)}`)))
      : null,
    open && c && c.ok ? toolList(c) : null);
}

function toolList(c) {
  return h('div.mcp-tools',
    c.instructions ? h('details.mcp-inst', h('summary', t('서버가 알려 준 사용 안내')), h('pre', c.instructions)) : null,
    (c.tools || []).length ? h('ul', c.tools.map((x) => h('li',
      h('div.th', h('span.mono.tn', x.name), x.title ? h('span.tt', x.title) : null,
        x.ro ? h('span.chip.ok', L('읽기', 'Read-only')) : null, x.destructive ? h('span.chip.bad', t('지움·바꿈')) : null),
      x.desc ? h('div.td', x.desc) : null,
      (x.params || []).length ? h('div.tp.mono', '(' + x.params.join(', ') + ')') : null))) : h('div.dg-empty', t('도구가 없습니다(자원·프롬프트만 내는 서버일 수 있습니다).')));
}

function seenSec(d) {
  const reg = new Set((d.servers || []).map((s) => s.name));
  const list = d.seen || [];
  return h('section.mcp-sec',
    h('h3', icon('bot'), t('세션에서 본 연결'), h('span.n', list.length),
      h('span.hint', t('Claude Code가 세션을 시작할 때 알려 준 상태 — 계정 커넥터(claude.ai)·플러그인 서버도 여기서 보입니다'))),
    list.length ? h('div.mcp-seen', list.map((s) => h('div.row',
      h('b.mono', s.name),
      reg.has(s.name) ? null : h('span.chip', { title: t('~/.claude.json · .mcp.json 밖에서 온 서버(claude.ai 계정 커넥터·플러그인 등) — 여기서 고칠 수 없습니다') }, t('계정·플러그인')),
      h('span.grow'),
      Object.entries(s.status).map(([k, n]) => h('span.chip.' + (k === 'connected' ? 'ok' : k === 'pending' ? 'accent' : k === 'disabled' ? '' : 'bad'), `${SEEN_KO[k] || k} ${n}`)),
      h('span.faint', ' ' + t('세션 {0}', s.sessions) + (s.live ? ' · ' + t('실행 중 {0}', s.live) : '')))))
      : h('div.dg-empty', t('이 서버가 뜬 뒤 시작한 세션이 아직 없습니다.')));
}

// ======================================================================== 바로 붙이기(미리 정한 서버)

function presetCard(p) {
  const key = h('input.input', { type: 'password', placeholder: p.key_hint ? t('열쇠 ({0})', p.key_hint) : t('열쇠'), autocomplete: 'off' });
  const res = h('div.mcp-res');
  const cfg = () => {
    const c = { type: p.type || 'http' };
    if (c.type === 'stdio') { c.command = p.command; c.args = p.args || []; }
    else c.url = p.url;
    if (p.header) {
      if (!key.value.trim()) throw new Error(t('열쇠를 넣어 주세요'));
      c.headers = { [p.header]: (p.header_prefix || '') + key.value.trim() };
    }
    return c;
  };
  const test = async () => {
    try { res.replaceChildren(h('span.spin'), ' ' + t('붙어 보는 중…')); showRes(res, await api('/api/mcp/probe', { scope: 'user', config: cfg() })); }
    catch (e) { res.replaceChildren(h('span.bad', e.message)); }
  };
  const add = async () => {
    try {
      const c = cfg();
      res.replaceChildren(h('span.spin'), ' ' + t('붙어 보는 중…'));
      const r = await api('/api/mcp/probe', { scope: 'user', config: c });
      showRes(res, r);
      if (!r.ok && !(await confirmDlg(t('연결 시험 실패'), r.error + '\n\n' + t('그래도 등록할까요?'), { ok: t('등록') }))) return;
      await api('/api/mcp/save', { name: p.name, scope: 'user', config: c });
      toast(t('「{0}」을 등록했습니다 — 새로 뜨는 세션부터 씁니다', p.label || p.name), { ms: 5000 });
      await load();
      const it = M.data.servers.find((s) => s.name === p.name && s.scope === 'user');
      if (it) checkOne(it);
    } catch (e) { toastErr(e); res.replaceChildren(); }
  };
  return h('div.mcp-card.preset',
    h('div.mcp-card-h', h('i.mcp-dot.st-unk'), h('b.nm', p.label || p.name), h('span.chip', (p.type || 'http').toUpperCase()), h('span.grow'),
      p.doc_url ? h('a.btn.small.ghost', { href: p.doc_url, target: '_blank', rel: 'noopener' }, icon('read'), L('설명', 'Docs')) : null),
    p.desc ? h('div.mcp-desc', p.desc) : null,
    h('div.mcp-where.mono', p.url || [p.command, ...(p.args || [])].join(' ')),
    p.header ? h('div.mcp-keyrow', key,
      p.key_url ? h('a.btn.small', { href: p.key_url, target: '_blank', rel: 'noopener', title: t('열쇠를 만드는 화면(로그인 필요)') }, icon('ext'), t('열쇠 받기')) : null) : null,
    h('div.mcp-acts', h('button.btn.small', { onclick: test }, icon('zap'), t('연결 시험')),
      h('button.btn.small.primary', { onclick: add }, icon('plus'), t('모든 프로젝트에 추가')),
      h('button.btn.small.ghost', { onclick: () => editServer(null, p, key.value.trim()) }, t('자세히 설정…'))),
    res);
}

function showRes(el, r) {
  if (r.ok) el.replaceChildren(h('span.ok', icon('check'), ' ' + t('연결됨 — {0} · 도구 {1}개 · {2}ms', [r.server, r.version].filter(Boolean).join(' '), (r.tools || []).length, r.ms)),
    (r.tools || []).length ? h('div.faint.mono.mcp-tnames', r.tools.map((t) => t.name).join(' · ')) : null);
  else el.replaceChildren(h('span.bad', icon('alert'), ' ', r.error || t('실패')));
}

// ======================================================================== 확인·적용·지우기

async function checkOne(it) {
  const k = keyOf(it);
  M.busy[k] = true; render();
  try {
    const r = await api('/api/mcp/probe', { name: it.name, scope: it.scope, pid: it.pid });
    if (!r.ok) toast(`${it.name}: ${r.error}`, { err: true });
  } catch (e) { toastErr(e); }
  delete M.busy[k];
  await load();
}

async function checkAll(onlyHttp, quiet) {
  M.busy.__all = true; M.busy.__httpOnly = !!onlyHttp; render();
  try {
    const r = await api('/api/mcp/probe-all', { only_http: !!onlyHttp });
    if (!quiet) toast(tn(r.checked, '{0}개 확인했습니다', 'Checked {0} server', 'Checked {0} servers'));
  } catch (e) { if (!quiet) toastErr(e); }
  delete M.busy.__all; delete M.busy.__httpOnly;
  await load();
}

async function applySessions() {
  const st = ((M.data && M.data.live) || []).filter((x) => x.stale);
  if (!st.length) { toast(t('다시 시작할 세션이 없습니다')); return; }
  if (!(await confirmDlg(t('실행 중인 세션에 적용'), t('Claude Code {0}개를 내립니다. 쉬는 세션은 지금, 일하는 세션은 이번 턴이 끝난 뒤 내리고, 다음 메시지를 보낼 때 새 MCP 설정으로 다시 뜹니다. 대화는 그대로 이어집니다.', st.length), { ok: t('적용') }))) return;
  try {
    const r = await api('/api/mcp/apply', {});
    toast(t('지금 {0}개 내림', r.now) + (r.later ? ' · ' + t('턴이 끝나면 {0}개', r.later) : ''), { ms: 5000 });
  } catch (e) { toastErr(e); }
  load();
}

async function removeServer(it) {
  if (!(await confirmDlg(t('MCP 서버 지우기'), t('「{0}」({1})을 설정에서 지웁니다. 이미 떠 있는 세션은 다시 시작할 때까지 계속 씁니다.', it.name, SCOPE_KO[it.scope] + (it.project ? ' · ' + it.project : '')), { ok: L('지우기', 'Remove'), danger: true }))) return;
  try { await api('/api/mcp/remove', { name: it.name, scope: it.scope, pid: it.pid }); toast(t('지웠습니다')); }
  catch (e) { toastErr(e); }
  load();
}

// ======================================================================== 추가·고치기 대화상자

function kvRows(init, valueLabel) {
  // 기존 값은 화면에 오지 않는다(가린 꼴만) — 비워 두면 그대로 유지(KEEP)
  const box = h('div.mcp-kv');
  const addRow = (k = '', masked = '') => {
    const kk = h('input.input.mono', { value: k, placeholder: t('이름'), autocomplete: 'off' });
    const vv = h('input.input.mono', { type: 'password', placeholder: masked ? t('{0} (비우면 그대로)', masked) : valueLabel, autocomplete: 'new-password' });
    if (masked) vv.dataset.keep = '1';
    const eye = h('button.icon-btn.sm', { title: t('보이기'), onclick: () => { vv.type = vv.type === 'password' ? 'text' : 'password'; } }, icon('search'));
    const row = h('div.kv-row', kk, vv, eye, h('button.icon-btn.sm', { title: t('빼기'), onclick: () => row.remove() }, icon('x')));
    box.insertBefore(row, plus);
  };
  const plus = h('button.btn.small.ghost', { onclick: () => addRow() }, icon('plus'), t('한 줄 더'));
  box.appendChild(plus);
  const ent = Object.entries(init || {});
  ent.forEach(([k, v]) => addRow(k, v));
  return {
    el: box, addRow,
    get() {
      const o = {};
      for (const r of box.querySelectorAll('.kv-row')) {
        const [kk, vv] = r.querySelectorAll('input');
        const k = kk.value.trim();
        if (!k) continue;
        o[k] = vv.value === '' && vv.dataset.keep ? KEEP : vv.value;
      }
      return o;
    },
  };
}

function editServer(it, preset, presetKey) {
  const d = M.data || { projects: [] };
  const field = (label, ctrl, hint) => h('label.field', h('span', label), ctrl, hint ? h('small.muted', hint) : null);
  const name = h('input.input.mono', { value: it ? it.name : (preset ? preset.name : ''), placeholder: t('예: ase'), autocomplete: 'off', autofocus: true });
  const scope = h('select.input');
  scope.appendChild(h('option', { value: 'user|' }, t('모든 프로젝트 (사용자 범위)')));
  for (const p of d.projects) {
    scope.appendChild(h('option', { value: 'local|' + p.id }, t('{0} — 이 프로젝트만 (나만)', p.name)));
    scope.appendChild(h('option', { value: 'project|' + p.id }, t('{0} — 프로젝트 공유 (.mcp.json)', p.name)));
  }
  scope.value = it ? `${it.scope}|${it.pid || ''}` : 'user|';
  const scopeHint = h('small.muted');
  const syncHint = () => { scopeHint.textContent = SCOPE_HINT[scope.value.split('|')[0]]; };
  scope.addEventListener('change', syncHint); syncHint();

  let type = it ? it.type : (preset ? preset.type || 'http' : 'http');
  const seg = h('div.tk-seg', ['http', 'sse', 'stdio'].map((ty) => h('button', { dataset: { k: ty }, onclick: () => { type = ty; sync(); } },
    { http: 'HTTP', sse: t('SSE(예전)'), stdio: t('명령(stdio)') }[ty])));
  const url = h('input.input.mono', { value: it && it.url ? it.url : (preset && preset.url) || '', placeholder: 'https://…/mcp', autocomplete: 'off' });
  const headersInit = it ? (it.headers || {}) : {};
  const headers = kvRows(headersInit, t('값 (예: Bearer …)'));
  if (!it && preset && preset.header) {
    headers.addRow(preset.header, '');
    const inputs = headers.el.querySelectorAll('.kv-row input');
    inputs[inputs.length - 1].value = presetKey ? (preset.header_prefix || '') + presetKey : (preset.header_prefix || '');
  }
  const cmd = h('input.input.mono', { value: it && it.command ? it.command : (preset && preset.command) || '', placeholder: t('예: npx · /usr/bin/python3'), autocomplete: 'off' });
  const args = h('textarea.input.mono', { rows: 3, placeholder: t('한 줄에 하나씩') });
  args.value = ((it && it.args) || (preset && preset.args) || []).join('\n');
  const env = kvRows(it ? (it.env || {}) : {}, t('값'));
  const httpBox = h('div', field(t('주소'), url), field(t('머리글'), headers.el, t('열쇠는 화면에 다시 보이지 않습니다(끝 4자만). ${환경변수} 꼴도 됩니다.')));
  const stdioBox = h('div', field(t('명령'), cmd), field(t('인자'), args), field(t('환경 변수'), env.el));
  const res = h('div.mcp-res');
  const sync = () => {
    for (const b of seg.children) b.classList.toggle('on', b.dataset.k === type);
    httpBox.hidden = type === 'stdio'; stdioBox.hidden = type !== 'stdio';
  };
  sync();
  const gather = () => {
    const [sc, pid] = scope.value.split('|');
    const config = { type };
    if (type === 'stdio') { config.command = cmd.value.trim(); config.args = args.value.split('\n').map((x) => x.trim()).filter(Boolean); config.env = env.get(); }
    else { config.url = url.value.trim(); config.headers = headers.get(); }
    const b = { name: name.value.trim(), scope: sc, pid: pid || null, config };
    if (it) b.orig = { name: it.name, scope: it.scope, pid: it.pid };
    return b;
  };
  const test = async () => {
    try { res.replaceChildren(h('span.spin'), ' ' + t('붙어 보는 중…')); showRes(res, await api('/api/mcp/probe', gather())); }
    catch (e) { res.replaceChildren(h('span.bad', e.message)); }
  };
  const save = async () => {
    try {
      const b = gather();
      await api('/api/mcp/save', b);
      m.close();
      toast(it ? t('고쳤습니다 — 새로 뜨는 세션부터 씁니다') : t('등록했습니다 — 새로 뜨는 세션부터 씁니다'), { ms: 5000 });
      await load();
      const n = M.data.servers.find((s) => s.name === b.name && s.scope === b.scope && (s.pid || null) === (b.scope === 'user' ? null : b.pid));
      if (n && (n.type === 'http' || n.type === 'stdio')) checkOne(n);
    } catch (e) { toastErr(e); }
  };
  const m = modal({
    title: it ? t('MCP 서버 고치기 · {0}', it.name) : t('MCP 서버 추가'), cls: 'lg',
    body: h('div.mcp-form',
      field(t('이름'), name, t('세션 안에서 도구 이름이 mcp__이름__도구 가 됩니다')),
      field(t('범위'), scope), scopeHint,
      field(L('종류', 'Type'), seg),
      httpBox, stdioBox, res),
    foot: [h('button.btn', { onclick: test }, icon('zap'), t('연결 시험')), h('span.grow'),
      h('button.btn', { onclick: () => m.close() }, t('취소')), h('button.btn.primary', { onclick: save }, it ? t('저장') : t('추가'))],
  });
}
