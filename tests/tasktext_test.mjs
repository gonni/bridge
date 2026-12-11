// node tests/tasktext_test.mjs — 업무 지도 텍스트 변환·비교 시험
import * as X from '../web/js/tasktext.js';
let pass = 0, fail = 0;
const ok = (c, m) => { if (c) pass++; else { fail++; console.log('실패:', m); } };
const board = {
  nodes: {
    r: { id: 'r', parent: null, title: '출시', status: 'doing', detail: '스팀 출시', order: 0 },
    a: { id: 'a', parent: 'r', title: '기획', status: 'done', order: 0 },
    b: { id: 'b', parent: 'r', title: '빌드', status: 'doing', order: 1, detail: '윈도 빌드' },
    c: { id: 'c', parent: 'r', title: '스토어', status: 'todo', order: 2 },
    b1: { id: 'b1', parent: 'b', title: '서명', status: 'todo', order: 0 },
  },
  edges: [{ from: 'a', to: 'b' }, { from: 'a', to: 'c' }],
};
const md = X.toMarkdown(board, 'r');
console.log(md);
let d = X.diff(board, 'r', X.parseMarkdown(md));
ok(d.ops.length === 0, '그대로면 ops 없음: ' + JSON.stringify(d.ops));
d = X.diff(board, 'r', X.parseJSON(X.toJSON(board, 'r')));
ok(d.ops.length === 0, 'JSON 그대로면 ops 없음: ' + JSON.stringify(d.ops));
// 상태 바꾸기 + 새 노드 + 지우기 + 연결
const md2 = md.replace('[진행] 빌드', '[완료] 빌드').replace(/- \[대기\] 스토어 \{#c\} ← 기획\n/, '')
  + '- [대기] 출시 공지 ← 빌드\n  - 트레일러\n';
d = X.diff(board, 'r', X.parseMarkdown(md2));
console.log(X.describe(d.counts), JSON.stringify(d.ops));
ok(d.counts.status === 2 && d.counts.add === 2 && d.counts.remove === 1 && d.counts.edge === 1, '상태·추가·지움·연결');
ok(d.ops.find((o) => o.op === 'add' && o.title === '트레일러').parent === 'new1', '새 노드 아래 새 노드');
// 옮기기: 서명을 맨 위 단계로
const md3 = md.replace('  - [대기] 서명 {#b1}', '- [대기] 서명 {#b1} ← 빌드');
d = X.diff(board, 'r', X.parseMarkdown(md3));
console.log(X.describe(d.counts), JSON.stringify(d.ops));
ok(d.counts.move === 1 && d.ops.some((o) => o.op === 'edge' && o.from === 'b' && o.to === 'b1'), '옮기고 연결');
// 오류
for (const [t, m] of [[md + '- x {#zz}\n', '없는 id'], [md + '- y ← 없는것\n', '앞 단계'], [md + 'hello\n', '알 수 없는 줄'], [md.replace('{#c}', '{#a}'), '두 번']]) {
  try { X.diff(board, 'r', X.parseMarkdown(t)); ok(false, '오류 기대: ' + m); } catch (e) { ok(e.message.includes(m), m + ' → ' + e.message); }
}
// 상태 표기 변형
const p = X.parseMarkdown('- [x] 끝난 일\n- [ ] 할 일\n- [진행중] 하는 일\n- [v2] 제목 대괄호\n');
ok(p.items.map((i) => i.status).join() === 'done,todo,doing,' && p.items[3].title === '[v2] 제목 대괄호', '상태 표기 ' + JSON.stringify(p.items.map((i) => [i.status, i.title])));
// 순서 바꾸기
const md4 = md.replace(/(- \[완료\] 기획 \{#a\}\n)([\s\S]*?)(- \[대기\] 스토어 \{#c\} ← 기획\n)/, '$1$3$2');
d = X.diff(board, 'r', X.parseMarkdown(md4));
ok(d.counts.reorder === 1 && d.counts.move === 0, '순서 ' + JSON.stringify(d.ops));
// 하위가 있는 노드를 완료로 → 손대지 않은 하위도 완료
const b2 = JSON.parse(JSON.stringify(board));
b2.agg = { r: { status: 'doing' }, a: { status: 'done' }, b: { status: 'doing' }, c: { status: 'todo' }, b1: { status: 'todo' } };
const m2 = X.toMarkdown(b2, 'r');
ok(X.diff(b2, 'r', X.parseMarkdown(m2)).ops.length === 0, '집계 상태 그대로면 ops 없음');
d = X.diff(b2, 'r', X.parseMarkdown(m2.replace('[진행] 빌드', '[완료] 빌드')));
ok(d.ops.some((o) => o.op === 'status' && o.id === 'b' && o.status === 'done') && d.ops.some((o) => o.op === 'status' && o.id === 'b1' && o.status === 'done'), '완료 내려감 ' + JSON.stringify(d.ops));
d = X.diff(b2, 'r', X.parseMarkdown(m2.replace('[진행] 빌드', '[완료] 빌드').replace('[대기] 서명', '[막힘] 서명')));
ok(d.ops.some((o) => o.id === 'b1' && o.status === 'blocked') && !d.ops.some((o) => o.id === 'b1' && o.status === 'done'), '직접 고친 하위는 그대로');
// 줄만 옮기면 흐름에서 자리를 바꾼다(12-09 실제 보드 — 앱 등록을 사업자·은행 정보 입력 다음으로)
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
{
  const real = JSON.parse(readFileSync(homedir() + '/bridge-data/tasks/board.json', 'utf8'));
  const app = Object.values(real.nodes).find((n) => n.parent === 'ff' && n.title.startsWith('앱 등록'));
  const info = Object.values(real.nodes).find((n) => n.parent === 'ff' && n.title.startsWith('사업자'));
  if (app && info) {
    const appr = Object.values(real.nodes).find((n) => n.parent === 'ff' && n.title.includes('승인 대기'));
    app.order = (appr.order ?? 0) + 0.5;   // 사용자가 옮기기 전 자리(승인 대기 다음)
    real.agg = X.rollup(real);
    const before = X.toMarkdown(real, 'ff');
    const lines = before.split('\n');
    const at = lines.findIndex((l) => l.includes('{#' + app.id + '}'));
    let end = at + 1; while (lines[end] && /^\s+>/.test(lines[end])) end++;
    const block = lines.splice(at, end - at);
    const ins = lines.findIndex((l) => l.includes('{#' + info.id + '}'));
    let after = ins + 1; while (lines[after] && /^\s+>/.test(lines[after])) after++;
    lines.splice(after, 0, ...block);
    const dd = X.diff(real, 'ff', X.parseMarkdown(lines.join('\n')));
    console.log('실제 보드:', X.describe(dd.counts));
    const pv = X.applyOps(real, dd.ops);
    const chain = (id) => { const out = []; let c = Object.values(pv.nodes).find((n) => n.parent === 'ff' && !pv.edges.some((e) => e.to === n.id) && n.title.includes('계정')).id;
      while (c) { out.push(pv.nodes[c].title.slice(0, 8)); c = pv.edges.find((e) => e.from === c)?.to; if (out.length > 12) break; } return out.join(' → '); };
    console.log('  흐름:', chain());
    ok(dd.counts.flow === 1 && pv.edges.some((e) => e.from === info.id && e.to === app.id), '앱 등록이 사업자 다음으로 ' + JSON.stringify(dd.ops));
    const again = X.diff({ ...pv, agg: X.rollup(pv) }, 'ff', X.parseMarkdown(X.toMarkdown({ ...pv, agg: X.rollup(pv) }, 'ff')));
    ok(again.ops.length === 0, '적용 뒤 텍스트 = 그래프 ' + JSON.stringify(again.ops));
  }
}
// 줄을 옮기면서 화살표도 직접 고치면 화살표를 따른다
{
  const m = X.toMarkdown(board, 'r').replace('- [대기] 스토어 {#c} ← 기획\n', '');
  const m2 = m.replace('- [완료] 기획 {#a}\n', '- [완료] 기획 {#a}\n- [대기] 스토어 {#c}\n');
  d = X.diff(board, 'r', X.parseMarkdown(m2));
  ok(d.counts.flow === 0 && d.ops.some((o) => o.op === 'unedge' && o.from === 'a' && o.to === 'c'), '화살표를 고친 줄은 그대로 ' + JSON.stringify(d.ops));
}
// 미리보기 순환 검출
try { X.applyOps(board, [{ op: 'edge', from: 'b', to: 'a' }]); ok(false, '순환 기대'); } catch (e) { ok(e.message.includes('순환'), e.message); }
console.log(`통과 ${pass} / ${pass + fail}`);
process.exit(fail ? 1 : 0);
