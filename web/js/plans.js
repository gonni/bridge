// 기획서(12-26): 프로젝트에서 만든 HTML 기획서를 읽고, 페르소나의 눈으로 검토한다(server/plandocs.py · server/planreview.py).
//   planGallery  프로젝트 창 첫 칸의 목록
//   showPlanPage 가운데 화면(#/plan/<프로젝트>/<경로>) — 왼쪽 기획서, 오른쪽 검토. 좁으면 둘을 번갈아 본다
// 기획서는 이름 없는 출처의 iframe 이라 안을 만질 수 없다 — 글자리 찾기·칠하기는 문서에 끼운 코드(server/preview.py LOCATOR)와 말을 주고받는다.
import { h, icon, api, ago, dur, size, modal, menu, confirmDlg, toast, toastErr, copyText, LS } from './util.js';
import { S, on, emit, sessionsOf, project, llmRouteOpts, saveLlmRoute, llmFeat, llmFeatModel } from './state.js';
import { previewBase, encPath } from './panel.js';
import { t, tn, L } from './i18n.js';

let A = {};
const D = { pid: null, rel: null, v: null, sig: '', sel: new Set(), picks: new Set(), open: {}, origin: null, page: null, active: false, frame: null, y: 0, mtime: 0, on: null, marks: '', ready: false };
const FACE = { me: 'brain', user: 'user', dev: 'code', biz: 'brief', design: 'edit', doubt: 'shield' };
const face = (key) => icon(FACE[key] || 'user');
const VERDICT = { go: ['ok', t('이대로 진행')], fix: ['warn', t('고친 뒤 진행')], rethink: ['bad', t('방향부터 다시')] };
const SEV = { high: ['bad', t('중요')], mid: ['warn', t('보통')], low: ['', t('다듬기')] };
const KIND = { issue: t('문제'), missing: t('빠짐'), question: t('정할 것'), idea: t('제안') };
const NOTE = { wait: t('차례를 기다리는 중'), read: t('기획서를 읽는 중'), check: t('의견을 기획서와 대조하는 중') };
const qs = (rel) => `project=${D.pid}&path=${encodeURIComponent(rel || D.rel)}`;
const itemId = (key, i) => key + '#' + i;

export function initPlans(actions) {
  A = actions;
  on('planrev', onEvent);
  on('llm', () => { if (D.active) load(true); });
  on('resync', () => { if (D.active) load(true); });
  addEventListener('message', onDoc);
  setInterval(watch, 5000);
  setInterval(() => { if (D.active) document.querySelectorAll('.pl-run [data-t0]').forEach((el) => { el.textContent = dur(Date.now() / 1000 - el.dataset.t0); }); }, 1000);
}

function onEvent(ev) {
  if (D.active && D.v && ev.path === D.v.path) load(true);
  emit('planlist', ev);
  if (ev.state === 'error' && !(D.active && D.v && ev.path === D.v.path)) toast(t('「{0}」 검토 실패: {1}', ev.title || '', ev.error || ''), { err: true, bar: true });
  else if (ev.state === 'done' && !ev.left && !(D.active && D.v && ev.path === D.v.path)) toast(t('「{0}」 페르소나 검토 끝', ev.title || ''), { bar: true });
}

// ======================================================================== 프로젝트 창의 목록

const FILTERS = [['plan', () => t('기획서')], ['doc', () => t('보고 · 검토')], ['page', () => t('그 밖의 HTML')]];

/** 기획서 목록. onCount(n) = 칸 이름 옆 숫자 · close() = 창 닫기 · alive() = 창이 아직 열려 있나 · pin(문서, 켬) = 기획 문서로 지정 */
export function planGallery(pid, { close, alive, onCount, pin }) {
  const root = h('div.ph-sec.pl-list');
  let items = null, origins = {}, kind = null;
  const load = async () => {
    try { items = (await api(`/api/plans?project=${pid}`)).items; } catch (e) { root.replaceChildren(h('p.faint', t('못 읽었습니다: ') + e.message)); return; }
    onCount(items.filter((d) => d.kind === 'plan').length);
    draw();
  };
  const off = on('planlist', () => { if (alive()) load(); else off(); });
  const go = (d) => { close(); A.openPlan(pid, d.rel); };
  function draw() {
    const n = (k) => items.filter((d) => d.kind === k).length;
    const cur = kind || (FILTERS.find(([k]) => n(k)) || FILTERS[0])[0];
    const list = items.filter((d) => d.kind === cur);
    root.replaceChildren(
      h('div.ph-sub', icon('plan'), t('이 프로젝트의 기획서'), h('span.faint', ' ' + t('— 눌러서 읽고 검토하기')), h('span.grow'),
        items.length ? h('div.seg', FILTERS.filter(([k]) => n(k)).map(([k, l]) => h('button' + (k === cur ? '.on' : ''), { onclick: () => { kind = k; draw(); } }, l(), h('i', ' ' + n(k))))) : null),
      list.length ? h('div.pl-rows', list.map(row)) : h('div.faint.ph-empty', t('아직 HTML 기획서가 없습니다 — 대화에서 「기획서를 HTML로 docs/에 만들어 줘」처럼 시키면 여기에 모입니다')));
  }
  function row(d) {
    const o = origins[d.rel], r = d.review;
    return h('div.pl-row',
      h('button.pl-main', { type: 'button', title: d.path + (d.copies.length ? '\n' + t('같은 제목의 사본: {0}', d.copies.join(', ')) : ''), onclick: () => go(d) },
        h('b', d.pinned ? icon('pin') : null, d.title),
        h('small.faint', [d.rel, ago(d.mtime), size(d.size)].join(' · '))),
      o ? h('small.faint.ph-from.click', { title: t('만든 대화 열기: {0}', o.title), onclick: () => { close(); A.open(o.sid); } }, icon('chat'), h('span.ell', o.title)) : null,
      r ? h('span.pl-badges', { title: r.who.map((x) => `${x.name} — ${VERDICT[x.verdict][1]} · ${x.n}`).join('\n') },
        r.running ? h('span.spin') : null, r.who.map((x) => h('span.pl-face.v-' + x.verdict, face(x.key))), r.high ? h('span.chip.bad', t('중요 {0}', r.high)) : null) : null,
      h('button.icon-btn.sm.pl-pin' + (d.pinned ? '.on' : ''), { title: d.pinned ? t('기획 문서에서 빼기(파일은 그대로)') : t('기획 문서로 지정 — 맨 위에 둡니다'), onclick: async () => { await pin(d, !d.pinned); load(); } }, icon('pin')),
      h('button.btn.small', { onclick: () => go(d) }, r && r.who.length ? t('검토 보기') : t('검토')));
  }
  root.replaceChildren(h('p.faint', t('기획서를 찾는 중…')));
  load();
  // 만든 대화는 대화 기록을 읽어야 해서 따로(처음에는 몇 초)
  api(`/api/plans/origins?project=${pid}`).then((r) => { origins = r.origins; if (items) draw(); }).catch(() => { });
  return root;
}

// ======================================================================== 가운데 화면

export function showPlanPage(pid, rel) {
  const p = project(pid);
  if (!p) { A.home(); return; }
  if (!D.page) build();
  if (D.pid !== pid || D.rel !== rel) {
    Object.assign(D, { pid, rel, v: null, sig: '', origin: null, y: 0, mtime: 0, on: null, marks: '' });
    D.picks.clear(); D.open = {};
    D.page.doc.replaceChildren(h('div.empty-s', h('span.spin'), ' ' + t('여는 중…')));
    D.page.body.replaceChildren(h('div.empty-s', h('span.spin')));
    D.page.foot.hidden = true;
    api(`/api/plans/origins?${qs(rel)}`).then((r) => { if (D.rel === rel) D.origin = r.origins[rel] || null; }).catch(() => { });
  }
  if (!D.active) D.ready = false;   // 다른 화면에서 돌아오면 iframe 이 다시 불러온다 — 읽던 자리는 지킨다
  show();
  D.active = true;
  load(true);
}
function show() {
  const P = D.page, p = project(D.pid) || {};
  P.crumbs.replaceChildren(icon('folder'), h('span.ell', [p.name, D.rel, D.v ? t('{0} 고침', ago(D.v.mtime)) : ''].filter(Boolean).join(' · ')));
  A.showPage({ title: (D.v && D.v.title) || D.rel.split('/').pop(), crumbs: P.crumbs, tools: P.tools, body: P.root, onLeave: () => { D.active = false; } });
}

function build() {
  const doc = h('div.pl-doc'), body = h('div.pl-body'), foot = h('div.pl-foot', { hidden: true });
  const side = h('section.pl-side', body, foot);
  const tabs = h('div.seg.pl-tabs', [['doc', t('기획서')], ['rv', t('검토')]].map(([k, l]) => h('button', { dataset: { k }, onclick: () => view(k) }, l)));
  const root = h('div.pl-page', h('div.pl-grid', tabs, doc, side));
  const tools = h('div.tools',
    h('button.btn.small.ghost', { title: t('이 프로젝트의 다른 기획서'), onclick: (e) => others(e) }, icon('list'), h('span.hide-sm', t('다른 기획서'))),
    h('button.icon-btn', { title: t('기획서 다시 불러오기'), onclick: () => frame() }, icon('refresh')),
    h('button.icon-btn', { title: t('더 보기'), onclick: (e) => more(e) }, icon('more')),
    h('button.icon-btn.pl-tgl', { title: t('검토 칸 열기/닫기'), onclick: () => { const o = !LS.get('planSide', true); LS.set('planSide', o); root.classList.toggle('solo', !o); } }, icon('panel')));
  root.classList.toggle('solo', !LS.get('planSide', true));
  D.page = { root, doc, body, foot, tabs, tools, crumbs: h('span.s') };
  view('doc');
}
function view(k) {
  D.page.root.dataset.view = k;
  [...D.page.tabs.children].forEach((b) => b.classList.toggle('on', b.dataset.k === k));
}
async function others(e) {
  const at = e.currentTarget;
  try {
    const items = (await api(`/api/plans?project=${D.pid}`)).items.filter((d) => d.kind !== 'page' || d.rel === D.rel);
    const plans = items.filter((d) => d.kind === 'plan'), docs = items.filter((d) => d.kind !== 'plan');
    const mi = (d) => ({ icon: d.rel === D.rel ? 'check' : d.review && d.review.who.length ? 'eye' : 'file', label: d.title + ' · ' + ago(d.mtime), fn: () => A.openPlan(D.pid, d.rel) });
    menu(at, [{ head: t('기획서') }, ...plans.slice(0, 15).map(mi), ...(docs.length ? [{ head: t('보고 · 검토') }, ...docs.slice(0, 8).map(mi)] : [])]);
  } catch (er) { toastErr(er); }
}
async function more(e) {
  const at = e.currentTarget;
  const url = new URL((await previewBase({ project: D.pid }, null)) + encPath(D.rel), location.href).href;
  menu(at, [
    { icon: 'ext', label: t('새 탭에서 열기'), fn: () => window.open(url, '_blank', 'noopener') },
    { icon: 'link', label: t('페이지 주소 복사(6시간 동안 열림)'), fn: () => copyText(url) },
    { icon: 'folder', label: t('파일 칸에서 보기'), fn: () => A.openPath(D.v.path) },
    D.origin ? { icon: 'chat', label: t('만든 대화 열기: {0}', D.origin.title), fn: () => A.open(D.origin.sid) } : null,
  ]);
}

/** 기획서 파일이 바뀌었는지만 가볍게 본다 — 검토 진행은 사건(planrev)으로 온다 */
async function watch() {
  if (!D.active || !D.v || document.hidden) return;
  const rel = D.rel;
  const r = await api(`/api/files?${qs()}&op=stat`).catch(() => null);
  if (r && D.active && rel === D.rel && r.mtime !== D.mtime) load();
}

let loading = false, again = false;
async function load(force) {
  if (loading) { again = again || force; return; }
  loading = true;
  const rel = D.rel, pid = D.pid;
  try {
    const v = await api(`/api/plans/doc?${qs(rel)}`);
    if (rel !== D.rel || pid !== D.pid) return;
    const first = !D.v;
    const changed = D.mtime && v.mtime !== D.mtime;
    D.v = v; D.mtime = v.mtime;
    if (first) {
      if (!D.sel.size) D.sel = new Set(LS.get('planWho', ['me', 'user', 'dev']));
      if (Object.keys(v.reviews).length || Object.keys(v.running).length) D.open.who = false;
    }
    if (first || changed) { if (D.active) show(); frame(); }
    if (changed) toast(t('기획서가 바뀌어 다시 불러왔습니다'), { bar: true });
    const sig = JSON.stringify([v.reviews, v.running, v.errors, v.personas, v.model, v.me]);
    if (sig !== D.sig || first) { D.sig = sig; render(); }
  } catch (e) {
    if (e.status === 404 && rel === D.rel) { D.page.doc.replaceChildren(h('div.empty-s', e.message)); D.page.body.replaceChildren(); D.active = false; }
    else if (force) toastErr(e);
  } finally {
    loading = false;
    if (again || rel !== D.rel) { again = false; if (D.active) load(true); }
  }
}

// ---------- 기획서(iframe)
async function frame() {
  const rel = D.rel;
  let base;
  try { base = await previewBase({ project: D.pid }, null); } catch (e) { D.page.doc.replaceChildren(h('div.empty-s', e.message)); return; }
  if (rel !== D.rel) return;
  D.frame = h('iframe', { src: `${base}${encPath(rel)}?rv=1&_r=${Math.round(D.mtime)}`, sandbox: 'allow-scripts allow-forms allow-modals allow-popups allow-pointer-lock', referrerpolicy: 'no-referrer', title: t('기획서') });
  D.marks = ''; D.ready = false;
  D.page.doc.replaceChildren(D.frame);
}
const tell = (m) => { if (D.frame && D.frame.contentWindow) D.frame.contentWindow.postMessage({ bridge: 'rv', ...m }, '*'); };
function onDoc(e) {
  const m = e.data;
  if (!D.frame || e.source !== D.frame.contentWindow || !m || m.bridge !== 'doc') return;
  if (m.t === 'ready') { if (D.y) tell({ t: 'scroll', y: D.y }); mark(true); D.ready = !!m.done; }
  else if (m.t === 'at') { if (D.ready) D.y = +m.y || 0; }      // 다 불러오기 전에는 쪽이 짧아 자리가 밀린다 — 그때의 자리는 적지 않는다
  else if (m.t === 'went') { if (!m.ok) toast(t('기획서에서 그 자리를 찾지 못했습니다'), { err: true }); }
  else if (m.t === 'hit') focusItem(String(m.id));
}
/** 의견이 붙은 글을 기획서에 칠한다 */
function mark(force) {
  if (!D.v) return;
  const list = [];
  for (const [k, r] of Object.entries(D.v.reviews)) r.items.forEach((x, i) => { if (x.quote) list.push({ id: itemId(k, i), q: x.quote }); });
  const sig = JSON.stringify(list);
  if (!force && sig === D.marks) return;
  D.marks = sig;
  tell({ t: 'marks', list });
}
function goTo(id, x) {
  D.on = id;
  D.page.body.querySelectorAll('.pl-it.on').forEach((el) => el.classList.remove('on'));
  const el = document.getElementById('pl-' + id);
  if (el) el.classList.add('on');
  view('doc');
  tell({ t: 'go', q: x.loc, head: !x.quote });
}
function focusItem(id) {
  const [key] = id.split('#');
  if (D.open[key] === false) { D.open[key] = true; render(); }
  if (D.page.root.classList.contains('solo')) { LS.set('planSide', true); D.page.root.classList.remove('solo'); }
  view('rv');
  D.on = id;
  D.page.body.querySelectorAll('.pl-it.on').forEach((el) => el.classList.remove('on'));
  const el = document.getElementById('pl-' + id);
  if (el) { el.classList.add('on'); el.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
}

// ---------- 검토 칸
const nameOf = (key) => ((D.v.personas.find((x) => x.key === key) || D.v.reviews[key] || {}).name) || key;

function render() {
  const v = D.v, P = D.page;
  if (!v) return;
  const top = P.body.scrollTop;
  const order = v.personas.map((x) => x.key);
  const keys = [...new Set([...Object.keys(v.running), ...Object.keys(v.errors), ...Object.keys(v.reviews)])].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  for (const id of [...D.picks]) { const [k, i, ts] = id.split('#'); const r = v.reviews[k]; if (!r || !r.items[i] || String(r.ts) !== ts) D.picks.delete(id); }
  P.body.replaceChildren(whoBox(keys.length), ...keys.map(card));
  P.body.scrollTop = top;
  P.tabs.lastChild.textContent = t('검토') + (keys.length ? ' ' + keys.length : '');
  drawFoot();
  mark();
}

/** 누구의 눈으로 볼지 고르기 */
function whoBox(has) {
  const v = D.v, open = D.open.who !== false;
  const sel = [...D.sel].filter((k) => v.personas.some((x) => x.key === k) && !(k === 'me' && !v.me.ready));
  const usable = sel.filter((k) => (k === 'me' ? v.me.ok : v.model.ok) && !v.running[k]);
  const f = llmFeat('planrev');
  const chip = (x) => {
    const off = x.key === 'me' && !v.me.ready, on1 = D.sel.has(x.key) && !off;
    return h('div.pl-p' + (on1 ? '.on' : '') + (off ? '.off' : ''),
      h('button', { type: 'button', 'aria-pressed': on1 ? 'true' : 'false', title: x.desc,
        onclick: () => { if (off) { A.openPersona(); return; } if (D.sel.has(x.key)) D.sel.delete(x.key); else D.sel.add(x.key); LS.set('planWho', [...D.sel]); render(); } },
        face(x.key), h('span.ell', x.name), off ? h('small', t('분석 먼저')) : v.running[x.key] ? h('span.spin') : v.reviews[x.key] ? h('i.pl-dot.v-' + v.reviews[x.key].verdict, { title: VERDICT[v.reviews[x.key].verdict][1] }) : null),
      x.mine ? h('button.icon-btn.sm', { title: t('검토자 고치기'), onclick: () => personaDlg(x) }, icon('rename')) : null);
  };
  const opts = llmRouteOpts('planrev');
  return h('div.pl-who',
    h('button.pl-h', { type: 'button', onclick: () => { D.open.who = !open; render(); } }, icon('down', open ? '' : 'rot'), h('b', t('누구의 눈으로 볼까요')),
      open || !has ? null : h('span.faint', t('더 검토하기'))),
    open ? [
      h('div.pl-ps', v.personas.map(chip), h('div.pl-p.add', h('button', { type: 'button', title: t('이름과 설명을 적어 검토자를 만듭니다'), onclick: () => personaDlg() }, icon('plus'), h('span', t('직접 만들기'))))),
      !v.model.ok || (sel.includes('me') && !v.me.ok) ? h('div.pl-warn', icon('alert'), h('span.grow', v.model.why || v.me.why)) : null,
      h('div.pl-go',
        opts.length ? h('select.input', { title: t('검토할 모델'), onchange: (e) => saveLlmRoute('planrev', e.target.value).then(() => load(true)).catch(toastErr) }, opts.map(([val, l]) => h('option', { value: val, selected: val === ((f && f.value) || '') }, l))) : null,
        h('button.btn.primary', { disabled: !usable.length, onclick: () => start(usable) }, icon('eye'), sel.length ? tn(usable.length || sel.length, '{0}명의 눈으로 검토', 'Review as {0} persona', 'Review as {0} personas') : t('검토할 사람 고르기'))),
      v.model.ok ? h('small.faint', t('{0} 모델이 읽습니다 · 한 사람에 1~3분', llmFeatModel('planrev')) + (sel.includes('me') ? ' · ' + t('내 페르소나는 로컬 모델만 씁니다') : '')) : null,
    ] : null);
}
async function start(keys) {
  try {
    await api('/api/plans/review', { project: D.pid, path: D.rel, personas: keys });
    D.open.who = false;
    for (const k of keys) delete D.open[k];
    await load(true);
  } catch (e) { toastErr(e); }
}

function card(key) {
  const v = D.v, r = v.reviews[key], run = v.running[key], err = v.errors[key], open = D.open[key] !== false;
  const vd = r && VERDICT[r.verdict];
  const redo = () => start([key]);
  return h('article.pl-card',
    h('div.pl-ch',
      h('button.pl-h', { type: 'button', onclick: () => { D.open[key] = !open; render(); } }, icon('down', open ? '' : 'rot'), face(key), h('b.ell', nameOf(key)), vd ? h('span.chip.' + vd[0], vd[1]) : null,
        r && !open ? h('span.faint', tn(r.items.length, '의견 {0}개', '{0} comment', '{0} comments')) : null),
      run ? null : h('button.icon-btn.sm', { title: t('더 보기'), onclick: (e) => menu(e, [
        { icon: 'refresh', label: t('이 사람으로 다시 검토'), fn: redo },
        { icon: 'trash', label: t('이 검토 지우기'), danger: true, fn: async () => { try { await api('/api/plans/review/remove', { project: D.pid, path: D.rel, key }); await load(true); } catch (e2) { toastErr(e2); } } },
      ]) }, icon('more'))),
    run ? h('div.pl-run', h('span.spin'), NOTE[run.note] || '', ' · ', h('span', { dataset: { t0: run.t0 } }, dur(Date.now() / 1000 - run.t0))) : null,
    err ? h('div.pl-warn', icon('alert'), h('span.grow', err), h('button.btn.small', { onclick: redo }, t('다시'))) : null,
    r && open ? [
      r.stale && !run ? h('div.pl-warn.soft', icon('info'), h('span.grow', t('검토한 뒤 기획서의 글이 바뀌었습니다')), h('button.btn.small', { onclick: redo }, t('다시 검토'))) : null,
      r.summary ? h('p.pl-sum', r.summary) : null,
      r.good.length ? h('ul.pl-good', r.good.map((g) => h('li', icon('check'), h('span', g)))) : null,
      r.items.length ? r.items.map((x, i) => item(key, r, x, i)) : h('p.faint', t('고칠 의견이 없습니다')),
      (r.dropped || []).length ? h('details.pl-drop', { open: !!D.open[key + ':drop'], ontoggle: (e) => { D.open[key + ':drop'] = e.target.open; } },
        h('summary', tn(r.dropped.length, '기획서와 대조해 뺀 의견 {0}개', '{0} comment removed after checking against the plan', '{0} comments removed after checking against the plan')),
        r.dropped.map((x) => h('div', h('s', x.say), x.why ? h('small', x.check === 'known' ? t('이미 다룬 문제') : t('기획서와 다름'), ' — ', x.why) : null))) : null,
      h('small.faint.pl-meta', [r.model, ago(r.ts), dur(r.elapsed), r.truncated ? t('기획서가 길어 앞부분만 읽음') : '', r.unchecked ? t('기획서와 대조하지 못함') : ''].filter(Boolean).join(' · ')),
    ] : null);
}

function item(key, r, x, i) {
  const id = itemId(key, i), pid = id + '#' + r.ts, sv = SEV[x.sev];
  const cb = h('input', { type: 'checkbox', checked: D.picks.has(pid), 'aria-label': t('이 의견 고르기'), onchange: (e) => { if (e.target.checked) D.picks.add(pid); else D.picks.delete(pid); drawFoot(); } });
  return h('div.pl-it.s-' + x.sev + (D.on === id ? '.on' : ''), { id: 'pl-' + id },
    cb,
    h('div.grow',
      h('div.pl-t', h('span.chip' + (sv[0] ? '.' + sv[0] : ''), sv[1]), h('span.faint', KIND[x.kind] + (x.where ? ' · ' + x.where : ''))),
      h('p', x.say),
      x.fix ? h('p.pl-fix', h('b', t('고칠 방향') + ' '), x.fix) : null,
      x.basis ? h('small.faint', t('근거: {0}', x.basis)) : null,
      x.loc ? h('button.pl-q', { type: 'button', title: t('기획서에서 이 자리로 가기'), onclick: () => goTo(id, x) }, icon(x.quote ? 'search' : 'hash'), h('span', x.quote ? '「' + x.quote + '」' : x.where)) : null));
}

// ---------- 고른 의견을 대화로
function picked() {
  const out = [];
  for (const p of D.v.personas.map((x) => x.key).concat(Object.keys(D.v.reviews))) {
    const r = D.v.reviews[p];
    if (r) r.items.forEach((x, i) => { if (D.picks.has(itemId(p, i) + '#' + r.ts) && !out.some((o) => o.x === x)) out.push({ who: nameOf(p), x }); });
  }
  return out.sort((a, b) => Object.keys(SEV).indexOf(a.x.sev) - Object.keys(SEV).indexOf(b.x.sev));
}
function drawFoot() {
  const F = D.page.foot, all = Object.entries(D.v.reviews).flatMap(([k, r]) => r.items.map((x, i) => [itemId(k, i) + '#' + r.ts, x]));
  F.hidden = !all.length;
  if (F.hidden) return;
  const n = D.picks.size, high = all.filter(([, x]) => x.sev === 'high');
  F.replaceChildren(
    n ? h('span.grow', tn(n, '고른 의견 {0}개', '{0} comment picked', '{0} comments picked')) : h('span.grow.faint', t('반영할 의견을 고르세요')),
    n ? h('button.btn.small.ghost', { onclick: () => { D.picks.clear(); render(); } }, t('비우기'))
      : high.length ? h('button.btn.small.ghost', { onclick: () => { high.forEach(([id]) => D.picks.add(id)); render(); } }, t('중요한 것 모두')) : null,
    h('button.btn.small.primary', { disabled: !n, title: t('고른 의견을 대화 입력창에 넣습니다 — 보내기 전에 고칠 수 있습니다'), onclick: (e) => sendMenu(e) }, icon('send'), t('대화에 넣기')));
}
function compose() {
  const one = ({ who, x }, i) => [`${i + 1}. [${SEV[x.sev][1]} · ${who}] ${x.say}`,
    x.where || x.quote ? '   ' + t('자리: {0}', [x.where, x.quote ? '「' + x.quote + '」' : ''].filter(Boolean).join(' — ')) : '',
    x.fix ? '   ' + t('고칠 방향: {0}', x.fix) : ''].filter(Boolean).join('\n');
  return t('기획서 「{0}」({1})를 검토하고 고른 의견입니다. 하나씩 기획서에 반영해 주세요. 반영하지 않는 편이 낫다고 보는 것은 고치지 말고 까닭을 알려 주세요.', D.v.title, D.v.rel) + '\n\n' + picked().map(one).join('\n\n');
}
function sendMenu(e) {
  const text = compose(), o = D.origin && S.sessions.has(D.origin.sid) ? D.origin : null;
  const rest = sessionsOf(D.pid).filter((s) => !o || s.id !== o.sid).slice(0, 6);
  menu(e, [
    { head: t('어느 대화에 넣을까요') },
    o ? { icon: 'sparkle', label: t('기획서를 만든 대화 — {0}', o.title || t('세션')), fn: () => A.fillSession(o.sid, text) } : null,
    { icon: 'plus', label: t('새 대화'), fn: () => A.fillDraft(D.pid, text) },
    ...rest.map((s) => ({ icon: 'chat', label: s.title || t('세션'), fn: () => A.fillSession(s.id, text) })),
    '-',
    { icon: 'copy', label: t('글로 복사'), fn: () => copyText(text) },
  ]);
}

// ---------- 검토자 만들기 · 고치기
function personaDlg(x) {
  const name = h('input.input', { value: x ? x.name : '', maxlength: 40, placeholder: t('예: 50대 등산 동호회 총무') });
  const desc = h('textarea.input', { rows: 7, placeholder: t('어떤 사람인지, 무엇을 중요하게 보는지 적습니다.\n예: 스마트폰은 카톡과 지도만 쓴다. 회원 20명에게 공지하는 일이 귀찮다. 돈 내는 앱은 한 번도 써 본 적이 없다.') }, x ? x.desc : '');
  const save = async (list) => {
    try { const r = await api('/api/settings', { plan_personas: list }); S.settings = r.settings; m.close(); await load(true); } catch (e) { toastErr(e); }
  };
  const cur = () => [...((S.settings && S.settings.plan_personas) || [])];
  const ok = () => {
    const n = name.value.trim(), d = desc.value.trim();
    if (!n || !d) { toast(t('이름과 설명을 모두 적으세요'), { err: true }); return; }
    if (x) save(cur().map((y) => ('c:' + y.id === x.key ? { ...y, name: n, desc: d } : y)));
    else { const id = Math.random().toString(36).slice(2, 10); D.sel.add('c:' + id); LS.set('planWho', [...D.sel]); save([...cur(), { id, name: n, desc: d }]); }
  };
  const m = modal({ title: x ? t('검토자 고치기') : t('검토자 만들기'),
    body: h('div.pl-form', h('label.field', t('이름'), name), h('label.field', t('설명'), desc), h('small.faint', t('모든 프로젝트의 기획서 검토에서 고를 수 있습니다.'))),
    foot: [x ? h('button.btn.danger', { style: { marginRight: 'auto' }, onclick: async () => {
      if (await confirmDlg(t('검토자 지우기'), t('「{0}」을 목록에서 지웁니다. 이미 받은 검토는 남습니다.', x.name), { ok: L('지우기', 'Delete'), danger: true })) save(cur().filter((y) => 'c:' + y.id !== x.key));
    } }, L('지우기', 'Delete')) : null,
    h('button.btn', { onclick: () => m.close() }, L('취소', 'Cancel')), h('button.btn.primary', { onclick: ok }, t('저장'))] });
}
