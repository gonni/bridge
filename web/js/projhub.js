// 프로젝트 창(12-23): 사이드바에서 프로젝트 이름을 누르면 열린다.
//   기획서(HTML 기획서 읽기·페르소나 검토 plans.js + 그 밖의 문서) · 할 일(직접 적는 목록 + 업무 지도의 열린 업무) · 추가 개발 예정·메모 · 대화에서 만든 문서 · 주소 · 토큰 사용량
// 사람이 적는 칸은 프로젝트에 저장(POST /api/projects/<id>), 저절로 찾는 것은 GET /api/projects/<id>/info(server/projinfo.py).
import { h, icon, api, modal, ago, toast, toastErr, copyText, size, LS, menu, promptDlg } from './util.js';
import { S } from './state.js';
import { memoBox, projectUsageInto } from './usage.js';
import { planGallery } from './plans.js';
import { t, tn, L } from './i18n.js';

const TABS = [
  ['plan', () => t('기획서')],
  ['todo', () => t('할 일')],
  ['memo', () => t('추가 개발·메모')],
  ['docs', () => t('만든 문서')],
  ['urls', () => t('주소')],
  ['usage', () => t('사용량')],
];
const ST_LABEL = () => ({ doing: t('진행'), blocked: t('막힘'), todo: t('대기') });
const rid = () => Math.random().toString(36).slice(2, 12);

/** 프로젝트 창 열기. tab = 처음 보일 칸(없으면 지난번 칸) · A = 앱 동작(open·openPath·openTasks) */
export function projectHub(pid, A, tab) {
  const p = S.projects.find((x) => x.id === pid);
  if (!p) return;
  let cur = tab || LS.get('projHubTab2', 'plan');   // 처음에는 기획서 칸(12-26 — 예전 열쇠 projHubTab 은 할 일이 첫 칸이던 때의 것)
  if (!TABS.some(([k]) => k === cur)) cur = 'plan';
  let info = null;               // 서버가 모아 준 것(처음 한 번 + 「새로 읽기」)
  let todos = (p.todos || []).map((x) => ({ ...x }));
  let planDocs = [...(p.plan_docs || [])];
  let pinLinks = (p.links || []).map((x) => ({ ...x }));
  let docsAll = LS.get('projHubDocsAll', false);
  let planN = 0, gallery = null; // HTML 기획서 수 · 목록(칸을 다시 그려도 다시 찾지 않게)
  const tabsEl = h('div.seg.ph-tabs');
  const body = h('div.ph-body');
  const save = (patch) => api(`/api/projects/${pid}`, patch).then((r) => { Object.assign(p, patch); return r; }).catch((e) => { toastErr(e); throw e; });

  // ---------- 머리: 이름 · 경로 · 그룹 고르기
  const groups = (S.settings && S.settings.project_groups) || [];
  const grpBtn = h('button.btn.small.ghost.ph-grp', { title: t('이 프로젝트의 그룹 바꾸기'), onclick: (e) => groupMenu(e) });
  const syncGrp = () => {
    const g = groups.find((x) => x.id === p.group);
    grpBtn.replaceChildren(icon('list'), g ? g.name : t('그룹 없음'));
  };
  const groupMenu = (e) => menu(e, [{ head: t('그룹') },
    ...groups.map((g) => ({ icon: g.id === p.group ? 'check' : 'folder', label: g.name, fn: () => save({ group: g.id }).then(syncGrp) })),
    '-', { icon: p.group ? 'x' : 'check', label: t('그룹 없음'), fn: () => save({ group: '' }).then(syncGrp) }]);
  syncGrp();
  const head = h('div.ph-head', icon('folder'), h('b', p.name), h('span.faint.mono.ell', { title: p.path }, p.path), h('span.grow'), grpBtn,
    h('button.icon-btn.sm', { title: t('다시 읽기 — 대화 기록·폴더를 다시 훑습니다'), onclick: () => load(true) }, icon('refresh')));

  const m = modal({ title: L('프로젝트', 'Project'), body: h('div.ph', head, tabsEl, body), cls: 'lg.ph-modal', focus: false });

  function drawTabs() {
    const openN = todos.filter((x) => !x.done).length;
    tabsEl.replaceChildren(...TABS.map(([k, lbl]) => h('button' + (k === cur ? '.on' : ''), { onclick: () => { cur = k; LS.set('projHubTab2', k); draw(); } },
      lbl(), k === 'todo' && openN ? h('i', ' ' + openN) : null,
      k === 'plan' && planN ? h('i', ' ' + planN) : null)));
  }

  function draw() {
    drawTabs();
    const fn = { todo: drawTodo, plan: drawPlan, memo: drawMemo, docs: drawDocs, urls: drawUrls, usage: drawUsage }[cur];
    fn();
  }

  const loading = () => h('p.faint', t('대화 기록·폴더를 훑는 중… (처음에는 몇 초 걸립니다)'));
  const needInfo = (fn) => { if (info) return fn(); body.replaceChildren(loading()); return null; };

  async function load(again) {
    if (again) body.replaceChildren(loading());
    try { info = await api(`/api/projects/${pid}/info`); } catch (e) { body.replaceChildren(h('p', t('못 읽었습니다: ') + e.message)); return; }
    if (again) {                      // 다른 창에서 고친 것을 따라온다
      gallery = null;
      todos = info.todos.map((x) => ({ ...x }));
      planDocs = info.plan.pinned.map((d) => d.key);
      pinLinks = info.links.pinned.map((x) => ({ ...x }));
      return draw();
    }
    // 처음 읽기: 적는 중인 칸(할 일 입력·메모)을 지우지 않게, 할 일 칸은 업무 지도 부분만 바꾼다
    if (cur === 'todo' && taskSlot && taskSlot.isConnected) { const nb = taskBox(); taskSlot.replaceWith(nb); taskSlot = nb; drawTabs(); }
    else if (['plan', 'docs', 'urls'].includes(cur)) draw();
    else drawTabs();
  }

  const openFile = (path) => { m.close(); A.openPath(path); };
  const openSess = (sid) => { if (!S.sessions.has(sid)) { toast(t('Bridge 목록에 없는 세션입니다'), { err: true }); return; } m.close(); A.open(sid); };

  // ---------- 할 일
  function drawTodo() {
    const inp = h('input.input', { placeholder: t('할 일 추가 — Enter'), onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter' && !e.isComposing) add(); } });
    const add = () => {
      const v = inp.value.trim();
      if (!v) return;
      todos.unshift({ id: rid(), text: v, done: false, created: Date.now() / 1000, done_at: 0 });
      inp.value = '';
      commit();
    };
    const open = todos.filter((x) => !x.done), done = todos.filter((x) => x.done).sort((a, b) => (b.done_at || 0) - (a.done_at || 0));
    const showDone = LS.get('projHubDone', false);
    const list = h('div.ph-todos', open.length ? open.map(todoRow) : h('div.faint.ph-empty', t('남은 할 일이 없습니다')));
    const doneBox = done.length ? h('div.ph-done',
      h('div.ph-sub.click', { onclick: () => { LS.set('projHubDone', !showDone); drawTodo(); } }, icon('down', showDone ? '' : 'rot'), tn(done.length, '완료 {0}개', '{0} done', '{0} done'),
        h('span.grow'), showDone ? h('button.btn.small.ghost', { onclick: (e) => { e.stopPropagation(); todos = todos.filter((x) => !x.done); commit(); } }, t('완료 항목 지우기')) : null),
      showDone ? h('div.ph-todos', done.map(todoRow)) : null) : null;
    taskSlot = taskBox();
    body.replaceChildren(h('div.ph-add', inp, h('button.btn.primary.small', { onclick: add }, icon('plus'), t('추가'))), list, doneBox, taskSlot);
    setTimeout(() => inp.focus(), 30);
  }
  let taskSlot = null;
  function taskBox() {
    const tk = info ? info.tasks : null;
    return tk && tk.items.length ? h('div.ph-sec',
      h('div.ph-sub', icon('map'), t('업무 지도의 열린 업무'), h('span.faint', ' ' + t('{0}개 · 전체 {1}개 중 완료 {2}', tk.open, tk.total, tk.done))),
      h('div.ph-rows', (LS.get('projHubTaskMore', false) ? tk.items : tk.items.slice(0, 12)).map((n) => h('div.ph-row.click', { title: t('업무 지도에서 보기'), onclick: () => { m.close(); A.openTasks(null, false, n.id); } },
        h('span.ph-st.' + n.status, ST_LABEL()[n.status] || n.status), h('span.ell', n.title), n.path ? h('small.faint.ell', n.path) : null,
        n.due ? h('small.faint', n.due) : null))),
      tk.items.length > 12 ? h('div.sess-more' + (LS.get('projHubTaskMore', false) ? '.less' : ''), { onclick: () => { LS.set('projHubTaskMore', !LS.get('projHubTaskMore', false)); const nb = taskBox(); taskSlot.replaceWith(nb); taskSlot = nb; } },
        icon('down'), LS.get('projHubTaskMore', false) ? L('접기', 'Show less') : tn(tk.items.length - 12, '{0}개 더 보기', 'Show {0} more', 'Show {0} more')) : null) : h('div', info ? null : h('p.faint', t('업무 지도를 읽는 중…')));
  }
  let dragId = null;
  function todoRow(x) {
    const txt = h('span.tx', { title: t('눌러서 고치기') }, x.text);
    const row = h('div.ph-todo' + (x.done ? '.done' : ''), {
      draggable: x.done ? 'false' : 'true',
      ondragstart: (e) => { dragId = x.id; e.dataTransfer.effectAllowed = 'move'; },
      ondragover: (e) => { if (dragId && dragId !== x.id && !x.done) { e.preventDefault(); row.classList.add('drop'); } },
      ondragleave: () => row.classList.remove('drop'),
      ondrop: (e) => {
        e.preventDefault(); row.classList.remove('drop');
        const from = todos.findIndex((y) => y.id === dragId);
        if (from < 0) return;
        const [it] = todos.splice(from, 1);
        todos.splice(todos.findIndex((y) => y.id === x.id), 0, it);
        dragId = null; commit();
      },
    },
      h('input', { type: 'checkbox', checked: x.done, onchange: (e) => { x.done = e.target.checked; x.done_at = x.done ? Date.now() / 1000 : 0; commit(); } }),
      txt,
      h('small.faint', ago(x.done ? x.done_at : x.created)),
      h('button.icon-btn.sm', { title: L('지우기', 'Delete'), onclick: () => { todos = todos.filter((y) => y.id !== x.id); commit(); } }, icon('x')));
    txt.addEventListener('click', () => {
      const ed = h('input.input.tx', { value: x.text });
      const fin = (ok) => { if (ok && ed.value.trim() && ed.value.trim() !== x.text) { x.text = ed.value.trim(); commit(); } else drawTodo(); };
      ed.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter' && !e.isComposing) fin(true); else if (e.key === 'Escape') fin(false); });
      ed.addEventListener('blur', () => fin(true));
      txt.replaceWith(ed); ed.focus(); ed.select();
    });
    return row;
  }
  function commit() {
    drawTabs();
    drawTodo();
    save({ todos }).catch(() => { });
  }

  // ---------- 기획서: HTML은 plans.js 의 목록(읽기·검토), 그 밖의 문서(md 등)는 지정 + 후보
  const isHtml = (d) => /\.html?$/i.test(d.rel || d.key || '');
  function drawPlan() {
    const pinned = (info ? info.plan.pinned : planDocs.map((k) => ({ key: k, rel: k, path: k, exists: true }))).filter((d) => !isHtml(d) || d.exists === false);
    const suggest = info ? info.plan.suggest.filter((d) => !isHtml(d)) : [];
    const inp = h('input.input', { placeholder: t('경로 추가 — 프로젝트 기준 상대 경로 또는 절대 경로'), onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter' && !e.isComposing) addPath(); } });
    const addPath = () => { const v = inp.value.trim().replace(/^\.\//, ''); if (v) setPlan([...planDocs, v]); };
    const docRow = (d, pinnedRow) => h('div.ph-row',
      icon('file'), h('span.ell.click' + (d.exists === false ? '.gone' : ''), { title: d.path, onclick: () => d.exists !== false && openFile(d.path) }, d.rel),
      d.exists === false ? h('small.bad', t('없음')) : d.mtime ? h('small.faint', ago(d.mtime)) : null,
      h('span.grow'),
      pinnedRow ? h('button.icon-btn.sm', { title: t('기획 문서에서 빼기(파일은 그대로)'), onclick: () => setPlan(planDocs.filter((k) => k !== d.key)) }, icon('x'))
        : h('button.btn.small.ghost', { title: t('기획 문서로 지정'), onclick: () => setPlan([...planDocs, d.rel]) }, icon('pin'), t('지정')));
    gallery = gallery || planGallery(pid, { close: () => m.close(), alive: () => m.box.isConnected, onCount: (n) => { planN = n; drawTabs(); }, pin: pinPlan });
    body.replaceChildren(
      gallery,
      h('div.ph-sec',
        h('div.ph-sub', icon('file'), t('그 밖의 기획 문서'), h('span.faint', ' ' + t('— 마크다운 같은 글 문서. 눌러서 오른쪽 판에서 읽기'))),
        pinned.length ? h('div.ph-rows', pinned.map((d) => docRow(d, true))) : h('div.faint.ph-empty', t('지정한 문서가 없습니다 — 아래 후보에서 「지정」을 누르거나 경로를 적으세요')),
        h('div.ph-add', inp, h('button.btn.small', { onclick: addPath }, icon('plus'), t('추가')))),
      info ? (suggest.length ? h('div.ph-sec',
        h('div.ph-sub', icon('search'), t('폴더에서 찾은 후보'), h('span.faint', ' ' + t('— 뿌리와 docs/·plan/·spec/ 같은 폴더의 문서'))),
        h('div.ph-rows', suggest.map((d) => docRow(d, false)))) : null) : loading());
  }
  /** 목록에서 기획서를 지정하거나 뺀다 — 지정은 프로젝트의 plan_docs 하나로 같이 쓴다 */
  function pinPlan(d, on) {
    const mine = new Set([d.rel, d.path]);
    planDocs = on ? [...planDocs, d.rel] : planDocs.filter((k) => !mine.has(k));
    return save({ plan_docs: planDocs }).then(() => load(false)).catch(() => { });
  }
  function setPlan(list) {
    planDocs = [...new Set(list)];
    save({ plan_docs: planDocs }).then(() => load(false)).catch(() => { });
    if (info) {   // 다시 읽기 전에 바로 보이게
      const byKey = new Map([...info.plan.pinned, ...info.plan.suggest.map((d) => ({ ...d, key: d.rel }))].map((d) => [d.key, d]));
      info.plan.pinned = planDocs.map((k) => byKey.get(k) || { key: k, rel: k, path: k });
      info.plan.suggest = info.plan.suggest.filter((d) => !planDocs.includes(d.rel));
    }
    drawTabs(); drawPlan();
  }

  // ---------- 추가 개발 예정 · 메모
  function drawMemo() {
    body.replaceChildren(
      memoBox(p.roadmap || '', (v) => save({ roadmap: v }), t('다음에 만들 기능, 고칠 것, 아이디어… (한 줄에 하나씩 적어 두면 보기 좋습니다)'), t('추가 개발 예정')),
      memoBox(p.note || '', (v) => save({ note: v }), t('이 프로젝트에 남길 메모 — 목표, 규칙, 주의할 점…'), t('메모')));
  }

  // ---------- 대화에서 만든 문서
  function drawDocs() {
    needInfo(() => {
      const all = info.written, list = docsAll ? all : all.filter((x) => x.doc);
      const seg = h('div.seg',
        h('button' + (!docsAll ? '.on' : ''), { onclick: () => { docsAll = false; LS.set('projHubDocsAll', false); drawDocs(); } }, t('문서'), h('i', ' ' + all.filter((x) => x.doc).length)),
        h('button' + (docsAll ? '.on' : ''), { onclick: () => { docsAll = true; LS.set('projHubDocsAll', true); drawDocs(); } }, t('모든 파일'), h('i', ' ' + all.length)));
      body.replaceChildren(
        h('div.ph-sub', icon('file'), t('대화에서 만든 파일'), h('span.faint', ' ' + t('— 이 프로젝트 세션에서 Claude가 쓴(Write) 파일 중 지금 있는 것, 최근 순')), h('span.grow'), seg),
        list.length ? h('div.ph-rows', list.slice(0, 200).map((x) => h('div.ph-row',
          icon(x.doc ? 'file' : 'code'),
          h('span.ell.click', { title: x.path + '\n' + t('{0} · {1}번 씀', size(x.size), x.n), onclick: () => openFile(x.path) }, x.inside ? x.rel : x.path),
          h('small.faint', ago(x.last)),
          h('span.grow'),
          x.title ? h('small.faint.ell.click.ph-from', { title: t('만든 대화 열기: {0}', x.title), onclick: () => openSess(x.sid) }, icon('chat'), x.title) : null)))
          : h('div.faint.ph-empty', docsAll ? t('대화 기록에서 만든 파일을 찾지 못했습니다') : t('만든 문서가 없습니다 — 「모든 파일」에서 코드 파일도 볼 수 있습니다')));
    });
  }

  // ---------- 주소: 고정 · Bridge 공유 링크 · 대화에서 나온 공개 주소
  function drawUrls() {
    const url = h('input.input', { placeholder: 'https://…', onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter' && !e.isComposing) addLink(); } });
    const lbl = h('input.input', { placeholder: t('이름(선택) — 예: 서비스 주소, 문서, 스토어'), onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter' && !e.isComposing) addLink(); } });
    const addLink = () => {
      const u = url.value.trim();
      if (!/^https?:\/\/\S+$/i.test(u)) { toast(t('http:// 또는 https:// 로 시작하는 주소를 적으세요'), { err: true }); return; }
      setLinks([...pinLinks.filter((x) => x.url !== u), { url: u, label: lbl.value.trim() }]);
    };
    const linkA = (u, text) => h('a.ell', { href: u, target: '_blank', rel: 'noopener noreferrer', title: u }, text || u);
    const pinnedRows = pinLinks.map((x, i) => h('div.ph-row',
      icon('link'), x.label ? [h('b.ph-lbl', x.label), linkA(x.url, x.url.replace(/^https?:\/\//, ''))] : linkA(x.url),
      h('span.grow'),
      h('button.icon-btn.sm', { title: t('주소 복사'), onclick: () => copyText(x.url) }, icon('copy')),
      h('button.icon-btn.sm', { title: t('이름 바꾸기'), onclick: async () => { const v = await promptDlg(t('주소 이름'), x.label || ''); if (v != null) { pinLinks[i] = { ...x, label: v.trim() }; setLinks(pinLinks); } } }, icon('rename')),
      h('button.icon-btn.sm', { title: t('고정 풀기'), onclick: () => setLinks(pinLinks.filter((y) => y.url !== x.url)) }, icon('x'))));
    const sec = [h('div.ph-sec',
      h('div.ph-sub', icon('pin'), t('고정한 주소'), h('span.faint', ' ' + t('— 서비스·문서·스토어처럼 자주 여는 공개 주소'))),
      pinLinks.length ? h('div.ph-rows', pinnedRows) : h('div.faint.ph-empty', t('아직 고정한 주소가 없습니다 — 직접 적거나 아래 「대화에서 나온 주소」에서 고정하세요')),
      h('div.ph-add', url, lbl, h('button.btn.small', { onclick: addLink }, icon('plus'), t('추가'))))];
    if (!info) sec.push(loading());
    else {
      const sh = info.links.shared;
      if (sh.length) sec.push(h('div.ph-sec',
        h('div.ph-sub', icon('ext'), t('Bridge 공유 링크'), h('span.faint', ' ' + t('— 이 폴더 파일로 만든, 로그인 없이 열리는 링크'))),
        h('div.ph-rows', sh.map((x) => { const u = new URL(x.url, location.origin).href; return h('div.ph-row', icon('file'), linkA(u, x.rel), h('small.faint', t('{0}까지', new Date(x.exp * 1000).toLocaleString())), h('span.grow'), h('button.icon-btn.sm', { title: t('주소 복사'), onclick: () => copyText(u) }, icon('copy'))); }))));
      const pinned = new Set(pinLinks.map((x) => x.url));
      const found = info.links.found.filter((x) => !pinned.has(x.url));
      const more = LS.get('projHubUrlMore', false), N = 30;
      sec.push(h('div.ph-sec',
        h('div.ph-sub', icon('web'), t('대화에서 나온 주소'), h('span.faint', ' ' + t('— 사용자·Claude가 쓴 공개 주소(내부망·localhost 제외), 자주 나온 순'))),
        found.length ? h('div.ph-rows', (more ? found : found.slice(0, N)).map((x) => h('div.ph-row', { title: x.snip },
          icon('link'), linkA(x.url, x.url.replace(/^https?:\/\//, '')),
          x.count > 1 ? h('small.faint', '×' + x.count) : null,
          h('span.grow'),
          x.title ? h('small.faint.ell.click.ph-from', { title: t('나온 대화 열기: {0}', x.title), onclick: () => openSess(x.sid) }, icon('chat'), x.title) : null,
          h('button.btn.small.ghost', { title: t('고정한 주소로 올리기'), onclick: () => setLinks([...pinLinks, { url: x.url, label: '' }]) }, icon('pin'), t('고정')))))
          : h('div.faint.ph-empty', t('대화에서 나온 공개 주소가 없습니다')),
        found.length > N ? h('div.sess-more' + (more ? '.less' : ''), { onclick: () => { LS.set('projHubUrlMore', !more); drawUrls(); } }, icon('down'), more ? L('접기', 'Show less') : tn(found.length - N, '{0}개 더 보기', 'Show {0} more', 'Show {0} more')) : null));
    }
    body.replaceChildren(...sec);
  }
  function setLinks(list) {
    pinLinks = list;
    save({ links: pinLinks }).catch(() => { });
    drawUrls();
  }

  // ---------- 사용량
  function drawUsage() {
    const box = h('div.u-dlg');
    body.replaceChildren(box);
    projectUsageInto(box, pid, A.open, m.close);
  }

  draw();
  load(false);
}
