import { escapeHtml, figuresToShow, plainQuestion, renderMarkdown, splitSources, withoutClauseLine } from './format.js';
import { figureCaption, figuresTitle, picture } from './pictures.js';

// Question / answer pairs of a chat, with the clauses each answer relies on and the figures it shows.
export function chatExchanges(messages, allFigures = {}) {
  const out = [];
  let question = '';
  messages.forEach((m, i) => {
    if (m.role === 'user') { question = m.content; return; }
    if (m.pending || m.error || !m.content) return;
    const { used } = splitSources(m.sources || [], m.content);
    const clauses = new Map();  // of each standard: two standards may both have a clause 15.2
    used.forEach(({ s }) => clauses.set(s.standard || '', [...(clauses.get(s.standard || '') || []), s.clause]));
    out.push({ question, answer: used.length ? withoutClauseLine(m.content) : m.content, clauses: [...clauses],
      ...figuresToShow(m.sources, m.content, allFigures[i]) });
    question = '';
  });
  return out;
}

function fileName(chat, ext) {
  const base = (chat.title || 'standards-assistant').replace(/[^\p{L}\p{N}_-]+/gu, '_').replace(/^_+|_+$/g, '').slice(0, 60);
  return `${base || 'standards-assistant'}_${new Date().toISOString().slice(0, 10)}.${ext}`;
}

const scopeText = (c) => [c.country, c.category, c.subcategory, c.test].filter(Boolean).join(' › ');

// The clauses with their standard, when it is known: "IEC 60335-2-24:2020: 15.101.1 · 15.103".
const clauseLine = (clauses) => (clauses.length ? `<div class="cl"><b>Clauses used</b>${clauses.map(([standard, numbers]) =>
  `<div>${standard ? `${escapeHtml(standard)}: ` : ''}${numbers.map(escapeHtml).join(' &nbsp;·&nbsp; ')}</div>`).join('')}</div>` : '');

// The figures and tables of an answer, every page of them, a little smaller than in the standard (200 dots per inch
// there): small print stays readable and most drawings share a page.
async function figureBlocks({ shown, more }, printed) {
  const again = shown.filter((f) => printed.has(f.id));
  const cards = await Promise.all(shown.filter((f) => !printed.has(f.id)).map(async (f) => {
    const images = await Promise.all(f.parts.map((p) => picture(f.doc_id, p.name)
      .then((url) => `<img src="${url}" alt="" style="width:${(p.w / 235).toFixed(2)}in;aspect-ratio:${p.w}/${p.h}">`)
      .catch(() => `<p>See page ${p.page} of the standard: the picture could not be loaded.</p>`)));
    const caption = `<figcaption>${escapeHtml(figureCaption(f))}</figcaption>`;
    return `<figure>${images.map((img, i) => (i === images.length - 1 ? `<div class="part">${img}${caption}</div>` : `<div class="part">${img}</div>`)).join('')}</figure>`;
  }));
  const seen = again.map((f) => `<p class="more">${escapeHtml(figureCaption(f))}: see Q${printed.get(f.id)}.</p>`).join('');
  const rest = more.length ? `<p class="more">The clauses also refer to ${more.map((f) => escapeHtml(f.label)).join(', ')}.</p>` : '';
  return shown.length ? `<div class="figs"><h2>${figuresTitle([...shown, ...more])}</h2>${cards.join('')}${seen}${rest}</div>` : '';
}

// A styled report opened in a print window; the browser's "Save as PDF" makes the file.
export async function exportPdf(chat, items, username) {
  const w = window.open('', '_blank');  // at once: a window that opens later than the click is blocked
  if (!w) return false;
  w.document.write('<title>RAGURA</title><p style="font:14px Segoe UI,Arial,sans-serif;margin:32px">Preparing the report…</p>');
  const first = new Map();  // figure -> the question it is printed under; the same table is printed once
  items.forEach((it, i) => it.shown.forEach((f) => { if (!first.has(f.id)) first.set(f.id, i + 1); }));
  const figures = await Promise.all(items.map((it, i) => figureBlocks(it, new Map([...first].filter(([, q]) => q <= i)))));
  if (w.closed) return true;
  const title = escapeHtml(chat.title || 'Standards Assistant');
  const when = new Date().toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
  const blocks = items.map((it, i) => `
    <section class="qa">
      <div class="q" dir="auto"><span class="n">Q${i + 1}</span>&ensp;${plainQuestion(it.question)}</div>
      <div class="a" dir="auto">${renderMarkdown(it.answer).replace(/<(li|p class="md-p")>(?=<strong>[^<]*<\/strong><\/(?:li|p)>)/g, '<$1 data-lead>')}</div>
      ${clauseLine(it.clauses)}
      ${figures[i]}
    </section>`).join('');
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${title}</title>
    <style>
      @page { margin: 18mm 16mm; }
      body { font-family: "Segoe UI", Arial, sans-serif; color: #111827; font-size: 12.5px; line-height: 1.55; }
      header { border-bottom: 2px solid #0EA5E9; padding-bottom: 10px; margin-bottom: 18px; }
      header h1 { font-size: 19px; margin: 0 0 4px; }
      header .meta { color: #4B5563; font-size: 12px; }
      .qa { border: 1px solid #E5E7EB; border-radius: 8px; padding: 12px 14px; margin: 0 0 14px; break-inside: avoid; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
      .qa:has(.figs) { break-inside: auto; }
      .q { font-weight: 600; margin-bottom: 8px; break-after: avoid; }
      .q .n { display: inline-block; background: #0EA5E9; color: #fff; border-radius: 4px; padding: 0 6px; font-size: 11px; }
      .a p, .a li { margin: 4px 0; } .a ul, .a ol { margin: 4px 0; margin-inline-start: 20px; padding: 0; }
      .a table { border-collapse: collapse; margin: 6px 0; } .a th, .a td { border: 1px solid #D1D5DB; padding: 3px 6px; }
      [data-lead] { break-after: avoid; }
      .figs { margin-top: 14px; }
      .figs h2 { margin: 0 0 10px; font-size: 12.5px; break-after: avoid; }
      .figs figure { margin: 0 0 16px; text-align: center; }
      .figs .part { break-inside: avoid; margin-bottom: 8px; }
      .figs img { display: block; margin: 0 auto; max-width: 100%; max-height: 222mm; object-fit: contain; }
      .figs figcaption { margin-top: 5px; color: #4B5563; font-size: 11px; }
      .figs .more { margin: 0; color: #4B5563; font-size: 11.5px; }
      .cl { margin-top: 8px; break-inside: avoid; padding-top: 6px; border-top: 1px dashed #E5E7EB; color: #374151; font-size: 11.5px; }
      footer { margin-top: 18px; color: #6B7280; font-size: 10.5px; }
      [dir=auto], .a p, .a li, .a th, .a td { unicode-bidi: plaintext; }
    </style></head><body>
    <header><h1>RAGURA — Standards Assistant report</h1>
      <div class="meta">${escapeHtml(scopeText(chat))}<br>${title} · ${escapeHtml(username || '')} · ${escapeHtml(when)}</div></header>
    ${blocks}
    <footer>Answers are generated from the indexed standards. Verify each requirement against the cited clause before use.</footer>
    </body></html>`;
  w.document.open();
  w.document.write(html);
  w.document.close();
  const drawn = [...w.document.images].map((img) => img.decode().catch(() => {}));
  Promise.all([...drawn, new Promise((done) => setTimeout(done, 300))]).then(() => { if (!w.closed) { w.focus(); w.print(); } });
  return true;
}
