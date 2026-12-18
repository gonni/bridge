// 화면 언어(한국어 · English). 원문(한국어)이 곧 열쇠다 — 코드에는 t('한국어 문장')으로 쓰고, 영어는 lang/en/*.js 사전에서 찾는다.
//   t('질의 {0}/{1}', i, n)   자리 표시 {0}{1}… 는 인자로 채운다(사전의 영어 문장도 같은 자리 표시를 쓴다)
//   tn(n, '{0}개', '{0} item', '{0} items')  영어만 단수·복수를 가른다(한국어는 첫 형태)
// 언어는 서버 설정(lang)이 정하고, 서버가 <html data-lang>에 적어 준다 — 첫 화면부터 그 언어로 그린다.
// 사전에 없는 문장은 원문(한국어)이 그대로 나온다. 빠진 것은 tools/i18n_check.py 로 찾는다.
import EN from './lang/en/index.js';

export const LANG = (document.documentElement.dataset.lang || 'ko') === 'en' ? 'en' : 'ko';
export const EN_UI = LANG === 'en';
export const LOCALE = EN_UI ? 'en-US' : 'ko-KR';

function fill(s, args) {
  return args.length ? s.replace(/\{(\d+)\}/g, (m, i) => (args[i] !== undefined ? String(args[i]) : m)) : s;
}

// 화면 문구 속 「Qwen4」는 보조 모델(제목 · 요약 · 업무 지도를 맡는 모델)의 이름 자리다 — 설정에서 정한 모델 이름으로 바꿔 보인다.
// 이름이 받침으로 끝나면 바로 뒤 조사도 맞춘다(「Qwen4가」 → 「보조 모델이」).
let HELPER = null;
const JOSA = { 가: '이', 는: '은', 를: '을', 와: '과', 로: '으로' };
export function setHelperName(name) { HELPER = name && name !== 'Qwen4' ? name : null; }
function helperName(s) {
  if (!HELPER || s.indexOf('Qwen4') < 0) return s;
  const c = HELPER.charCodeAt(HELPER.length - 1), jong = c >= 0xac00 && c <= 0xd7a3 ? (c - 0xac00) % 28 : 0;
  return s.replace(/Qwen4(?:([가는를와로])(?![가-힣]))?/g, (m, j) => HELPER + (j ? (!jong ? j : j === '로' && jong === 8 ? '로' : JOSA[j]) : ''));
}

// 보조 모델 이름 바꾸기는 문구 틀에만 한다 — 끼워 넣는 값(모델 이름 「Qwen4 35B」 등)까지 바꾸면 「Qwen4 35B 35B」처럼 두 번 붙는다
export function t(ko, ...args) {
  if (EN_UI) {
    const en = EN[ko];
    if (en !== undefined) return fill(helperName(en), args);
  }
  return fill(helperName(ko), args);
}

/** 수에 따라 영어 단수·복수. 한국어는 ko 그대로 */
export function tn(n, ko, enOne, enMany) {
  if (!EN_UI) return fill(ko, [n]);
  return fill(n === 1 ? enOne : (enMany || enOne), [n]);
}

/** 언어별로 다른 값을 직접 고를 때(문장 조합 순서가 다를 때 등) */
export const L = (ko, en) => (EN_UI ? en : ko);
