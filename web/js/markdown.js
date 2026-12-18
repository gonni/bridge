// 마크다운 → 안전한 HTML(marked + DOMPurify + highlight.js)
import { h, icon, copyText } from './util.js';
import { t } from './i18n.js';

const { marked, DOMPurify, hljs } = window;

marked.setOptions({ gfm: true, breaks: false });

DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A') {
    node.setAttribute('target', '_blank');
    node.setAttribute('rel', 'noopener noreferrer');
  }
});

const PURIFY = { USE_PROFILES: { html: true }, FORBID_TAGS: ['style', 'form', 'input', 'button', 'iframe', 'object', 'embed'], FORBID_ATTR: ['style'] };

/** 첨부 목록 <attachments>…</attachments> 을 떼어 낸다 → {text, files:[{path,mime,size}]} */
export function splitAttachments(text) {
  const files = [];
  const re = /\n*<attachments>([\s\S]*?)<\/attachments>\s*$/;
  const m = text.match(re);
  if (!m) return { text, files };
  for (const line of m[1].split('\n')) {
    const mm = line.match(/^- (.+?) \(([^,()]+), ([^()]+)\)$/);
    if (mm) files.push({ path: mm[1], mime: mm[2], size: mm[3] });
  }
  return { text: text.replace(re, ''), files };
}

export function renderMd(text, ctx = {}) {
  const el = h('div.md');
  setMd(el, text, ctx);
  return el;
}

export function setMd(el, text, ctx = {}) {
  let html;
  try { html = marked.parse(text || ''); } catch { html = ''; el.textContent = text; return el; }
  el.innerHTML = DOMPurify.sanitize(html, PURIFY);
  enhance(el, ctx);
  return el;
}

function enhance(el, ctx) {
  for (const pre of el.querySelectorAll('pre')) {
    const code = pre.querySelector('code');
    if (!code) continue;
    const lang = ((code.className || '').match(/language-([\w+#-]+)/) || [])[1];
    if (code.textContent.length < 60000) {
      try {
        if (lang && hljs.getLanguage(lang)) hljs.highlightElement(code);
        else if (!lang && code.textContent.length < 8000) { const r = hljs.highlightAuto(code.textContent); if (r.relevance > 6) { code.innerHTML = r.value; code.classList.add('hljs'); } }
      } catch { }
    }
    if (lang) pre.appendChild(h('span.code-lang', lang));
    pre.appendChild(h('button.icon-btn.sm.copy', { title: t('복사'), onclick: () => copyText(code.textContent) }, icon('copy')));
  }
  if (ctx.onPath) {
    // 링크로 쓴 파일 경로 — [panel.js](web/js/panel.js#L12) · [보고서](/Volumes/…/index.html) · [a](~/x.md)
    //   그대로 두면 Bridge 주소 기준의 새 탭(없는 페이지)이 열린다 → 파일 열기로 돌린다(HTML·그림은 openPath 가 새 탭으로)
    for (const a of el.querySelectorAll('a[href]')) {
      const p = linkPath(a.getAttribute('href'));
      if (!p) continue;
      a.classList.add('path');
      a.removeAttribute('target');
      a.title = t('파일 판에서 열기');
      a.addEventListener('click', (e) => { e.preventDefault(); ctx.onPath(p); });
    }
    for (const c of el.querySelectorAll('code')) {
      if (c.parentElement && c.parentElement.tagName === 'PRE') continue;
      const p = c.textContent.trim();
      if (/^(\/|~\/|\.\/)[^\s]*[^\s.,:;)]$/.test(p) || (/^[\w.-]+\/[\w./-]+\.\w+(:\d+)?$/.test(p) && p.length < 200)) {
        c.classList.add('path');
        c.title = t('파일 판에서 열기');
        c.addEventListener('click', () => ctx.onPath(p));
      }
    }
  }
}

/** 링크 주소가 파일 경로면 그 경로(줄 번호 #L12 → :12), 웹 주소·쪽 안 이동이면 null */
function linkPath(href) {
  if (!href || /^(#|[a-z][a-z0-9+.-]*:|\/\/)/i.test(href)) return null;   // http: · mailto: · #절 · //호스트
  let p = href;
  try { p = decodeURIComponent(href); } catch { }
  const line = (p.match(/#L(\d+)(?:-L?\d+)?$/) || [])[1];
  p = p.replace(/[?#].*$/, '');
  if (!p || p === '/' || p === '.') return null;
  return line ? p + ':' + line : p;
}
