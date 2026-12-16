// 화면 번역 점검: node tools/i18n_check.mjs [모듈 이름…]
//  1) t()/tn()/L() 밖에 남은 한국어 문자열(주석 제외)
//  2) t('…')·tn(n, '…') 열쇠 중 영어 사전(web/js/lang/en/<모듈>.js 모음)에 없는 것
//  (그 줄에 「// i18n-ok」 주석이 있으면 일부러 남긴 한국어로 본다)
//  3) 사전의 영어에 한글이 남았거나, 자리 표시({0}…)가 원문과 다른 것
// 끝 코드 0 = 문제 없음.
import fs from 'node:fs';
import path from 'node:path';
import url from 'node:url';

const ROOT = path.resolve(path.dirname(url.fileURLToPath(import.meta.url)), '..');
const JS = path.join(ROOT, 'web/js');
const HAN = /[가-힣]/;
const only = process.argv.slice(2);
const mods = fs.readdirSync(JS).filter((f) => f.endsWith('.js') && f !== 'i18n.js').map((f) => f.slice(0, -3))
  .filter((m) => !only.length || only.includes(m));

const EN = (await import(url.pathToFileURL(path.join(JS, 'lang/en/index.js')).href)).default;

// 아주 단순한 어휘 분석: 주석·문자열·템플릿(중첩 ${} 포함)을 가려 낸다
function lex(src) {
  const out = [];   // {kind:'str'|'tpl', text, start, end, hasExpr}
  let i = 0;
  const n = src.length;
  let lastSig = '';
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === '/' && d === '/') { while (i < n && src[i] !== '\n') i++; continue; }
    if (c === '/' && d === '*') { i = src.indexOf('*/', i + 2); i = i < 0 ? n : i + 2; continue; }
    if (c === '/' && /[(,=:[!&|?{};]$|^$|return$/.test(lastSig)) {   // 정규식 글자
      let j = i + 1, cls = false;
      while (j < n && (src[j] !== '/' || cls)) { if (src[j] === '\\') j++; else if (src[j] === '[') cls = true; else if (src[j] === ']') cls = false; else if (src[j] === '\n') break; j++; }
      i = j + 1; while (/[a-z]/.test(src[i] || '')) i++; lastSig = 'x'; continue;
    }
    if (c === '"' || c === "'") {
      let j = i + 1, s = '';
      while (j < n && src[j] !== c) { if (src[j] === '\\') { s += src[j] + src[j + 1]; j += 2; continue; } s += src[j++]; }
      out.push({ kind: 'str', text: s, start: i, end: j + 1 }); i = j + 1; lastSig = 'x'; continue;
    }
    if (c === '`') {
      let j = i + 1, s = '', depth = 0, hasExpr = false;
      while (j < n) {
        if (src[j] === '\\') { s += src[j] + src[j + 1]; j += 2; continue; }
        if (depth === 0 && src[j] === '`') break;
        if (src[j] === '$' && src[j + 1] === '{' && depth === 0) { hasExpr = true; depth = 1; s += '${'; j += 2; continue; }
        if (depth > 0) { if (src[j] === '{') depth++; else if (src[j] === '}') depth--; if (src[j] === '`') { const k = src.indexOf('`', j + 1); s += src.slice(j, k + 1); j = k + 1; continue; } }
        s += src[j++];
      }
      out.push({ kind: 'tpl', text: s, start: i, end: j + 1, hasExpr }); i = j + 1; lastSig = 'x'; continue;
    }
    if (!/\s/.test(c)) lastSig = /[A-Za-z0-9_$]/.test(c) ? (lastSig.match(/[A-Za-z0-9_$]+$/) ? lastSig + c : c) : c;
    i++;
  }
  return out;
}

const unesc = (s) => s.replace(/\\(u\{[0-9a-f]+\}|u[0-9a-f]{4}|x[0-9a-f]{2}|.)/gi, (m, e) => {
  if (e[0] === 'u') return String.fromCodePoint(parseInt(e.replace(/[u{}]/g, ''), 16));
  if (e[0] === 'x') return String.fromCharCode(parseInt(e.slice(1), 16));
  return { n: '\n', t: '\t', r: '\r', '0': '\0' }[e] ?? e;
});

let bad = 0;
for (const m of mods) {
  const src = fs.readFileSync(path.join(JS, m + '.js'), 'utf8');
  const toks = lex(src);
  const lineOf = (pos) => src.slice(0, pos).split('\n').length;
  const probs = [];
  const lines = src.split('\n');
  for (const tk of toks) {
    if (!HAN.test(tk.text)) continue;
    if (/i18n-ok/.test(lines[lineOf(tk.start) - 1] || '')) continue;   // 번역하면 안 되는 글(모델에 보내는 문장·한국어 기록을 읽는 패턴 등) — 그 줄에 「// i18n-ok」
    const before = src.slice(Math.max(0, tk.start - 40), tk.start);
    const wrapped = /(?:^|[^A-Za-z0-9_$.])(t|L)\(\s*$/.test(before)            // t('…') · L('…', …)
      || /(?:^|[^A-Za-z0-9_$.])tn\([^()]*,\s*$/.test(before)                     // tn(n, '…', …)
      || /(?:^|[^A-Za-z0-9_$.])L\((?:'[^']*'|"[^"]*"|`[^`]*`)\s*,\s*$/.test(before);   // L('ko', '…') 의 두 번째
    if (tk.kind === 'tpl' && tk.hasExpr) { probs.push(`${lineOf(tk.start)}: 템플릿 안 한국어(t('…{0}…', x)로): \`${tk.text.slice(0, 70)}\``); continue; }
    if (!wrapped) { probs.push(`${lineOf(tk.start)}: 감싸지 않음: ${JSON.stringify(unesc(tk.text)).slice(0, 80)}`); continue; }
    const isKey = /(?:^|[^A-Za-z0-9_$.])t\(\s*$/.test(before) || /(?:^|[^A-Za-z0-9_$.])tn\([^()]*,\s*$/.test(before);
    if (isKey) {
      const key = unesc(tk.text);
      if (!(key in EN)) probs.push(`${lineOf(tk.start)}: 사전에 없음: ${JSON.stringify(key).slice(0, 80)}`);
      else {
        const ph = (s) => (s.match(/\{\d+\}/g) || []).sort().join();
        if (/(?:^|[^A-Za-z0-9_$.])t\(\s*$/.test(before) && ph(key) !== ph(EN[key])) probs.push(`${lineOf(tk.start)}: 자리 표시 다름: ${JSON.stringify(key).slice(0, 60)}`);
      }
    }
  }
  const dictFile = path.join(JS, 'lang/en', m + '.js');
  if (fs.existsSync(dictFile)) {
    const D = (await import(url.pathToFileURL(dictFile).href)).default;
    for (const [k, v] of Object.entries(D)) if (HAN.test(v)) probs.push(`사전: 영어에 한글이 남음: ${JSON.stringify(k).slice(0, 50)} → ${JSON.stringify(v).slice(0, 50)}`);
  }
  if (probs.length) { bad += probs.length; console.log(`\n== ${m}.js (${probs.length})`); probs.slice(0, 400).forEach((p) => console.log('  ' + p)); }
}
console.log(bad ? `\n문제 ${bad}개` : '문제 없음');
process.exit(bad ? 1 : 0);
