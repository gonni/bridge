// 보관함 창: 보관한 세션 목록(대화 기록은 SSD 보관 폴더 — server/archive.py). 열기(읽기) · 꺼내기 · 경로 복사.
import { h, icon, api, modal, ago, size, toast, toastErr, copyText } from './util.js';
import { S, project } from './state.js';
import { t, tn } from './i18n.js';

export async function openArchive(open) {
  const list = h('div.arc-list', h('p.faint', t('불러오는 중…')));
  const q = h('input.input', { placeholder: t('제목·메모·프로젝트로 찾기'), oninput: () => draw() });
  const head = h('div.arc-head');
  const m = modal({ title: t('SSD 보관함'), body: h('div.u-dlg', head, q, list), cls: 'lg' });
  let data;
  const load = async () => {
    try { data = await api('/api/archive'); } catch (e) { toastErr(e); m.close(); return; }
    draw();
  };
  const draw = () => {
    const items = data.items;
    const total = items.reduce((a, x) => a + (x.bytes || 0), 0);
    head.replaceChildren(
      h('span', tn(items.length, '세션 {0}개', '{0} session', '{0} sessions')), h('span.faint', `· SSD ${size(total)}`),
      h('span.grow'),
      h('button.btn.ghost.small', { title: data.root, onclick: () => copyText(data.root) }, icon('copy'), t('보관 폴더 경로')));
    const f = q.value.trim().toLowerCase();
    const pname = (x) => (project(x.project) || {}).name || t('프로젝트 없음');
    const shown = items.filter((x) => !f || [x.title, x.note, pname(x)].join(' ').toLowerCase().includes(f));
    if (!shown.length) { list.replaceChildren(h('p.faint', items.length ? t('찾는 세션이 없습니다.') : t('보관한 세션이 없습니다. 세션 메뉴의 「보관하기」로 대화 기록을 SSD로 옮길 수 있습니다.'))); return; }
    const groups = new Map();
    for (const x of shown) { const k = pname(x); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(x); }
    list.replaceChildren(...[...groups].map(([name, xs]) => h('div.arc-g',
      h('div.arc-gh', icon('folder'), name, h('span.faint', xs.length)),
      ...xs.map(row))));
  };
  const row = (x) => h('div.arc-row',
    h('div.arc-b', { onclick: () => { m.close(); open(x.id); }, title: t('열어서 읽기(보관 폴더에서) — 메시지를 보내면 저절로 꺼냅니다') },
      h('div.t', x.backend === 'qwen' ? h('span.chip.q4', 'Q4') : null, ' ', x.title || t('(제목 없음)')),
      h('div.s', [x.archived_at ? t('{0} 보관', ago(x.archived_at)) : '', x.moved ? size(x.bytes || 0) : t('목록에서만 숨김'), x.turns ? tn(x.turns, '질의 {0}개', '{0} query', '{0} queries') : ''].filter(Boolean).join(' · ')),
      x.note ? h('div.n', x.note) : null),
    h('div.arc-acts',
      x.path ? h('button.icon-btn.sm', { title: t('보관 폴더 경로 복사') + '\n' + x.path, onclick: () => copyText(x.path) }, icon('copy')) : null,
      h('button.btn.small', {
        title: t('원래 자리(~/.claude/projects)로 되돌리고 목록에 다시 보이게'), onclick: async (e) => {
          e.currentTarget.disabled = true;
          try { await api(`/api/sessions/${x.id}`, { archived: false }); toast(t('꺼냈습니다')); await load(); } catch (err) { toastErr(err); e.currentTarget.disabled = false; }
        },
      }, t('꺼내기'))));
  load();
}

/** 보관하기 — 확인 뒤 대화 기록을 SSD로 옮김 */
export async function archiveSession(sid, confirmDlg) {
  const s = S.sessions.get(sid);
  if (!s) return;
  if (!await confirmDlg(t('세션 보관'),
    t('「{0}」의 대화 기록을 보관 폴더{1}로 옮기고 목록에서 숨깁니다.', s.title || t('새 세션'), S.archiveRoot ? `(${S.archiveRoot})` : '') + '\n' +
    t('· 복사한 뒤 내용이 같은지 확인하고 나서 Mac 내장 디스크의 원본을 지웁니다.') + '\n' +
    t('· 보관함에서 언제든 열어 읽을 수 있고, 메시지를 보내거나 「꺼내기」하면 원래 자리로 돌아옵니다.') + '\n' +
    t('· 읽기 쉬운 문서(conversation.md)도 같은 폴더에 함께 남깁니다.') +
    (s.run && s.run.pid ? '\n' + t('· 켜져 있는 프로세스는 먼저 끕니다.') : ''), { ok: t('보관하기') })) return;
  try {
    const r = await api(`/api/sessions/${sid}`, { archived: true });
    toast(r && r.archive ? t('보관했습니다 — {0} SSD로 옮김', size(r.archive.bytes || 0)) : t('보관했습니다'));
  } catch (e) { toastErr(e); }
}

/** 찾기·빠른 전환에서 고른 대화 열기 — 목록에서만 보관된 것이면 활성 목록으로 되돌린 뒤 연다(SSD로 옮긴 것은 보관 폴더에서 그대로 읽음) */
export async function reviveOpen(sid, open) {
  const s = S.sessions.get(sid);
  if (s && s.archived && !s.archive) {
    try { await api(`/api/sessions/${sid}`, { archived: false }); toast(t('보관 영역에서 꺼냈습니다')); } catch (e) { toastErr(e); }
  }
  open(sid);
}
