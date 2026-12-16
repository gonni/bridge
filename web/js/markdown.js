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
