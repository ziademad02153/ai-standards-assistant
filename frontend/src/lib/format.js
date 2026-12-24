export function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function fmtDate(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' · ' +
    d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

export function fmtSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1048576).toFixed(1) + ' MB';
}

export function fmtDuration(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  return sec >= 60 ? `${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, '0')}s` : `${sec}s`;
}

// In an Arabic line the browser would turn "(93 ± 3) %" into "% (3 ± 93)" and mix up the parts of a formula. Every value,
// formula or English term between Arabic words is therefore kept together, exactly as it is printed.
const ARABIC = /[\u0600-\u06FF]/;
const PIECE = /<code[^>]*>.*?<\/code>|\[[^\]]*\]|(?:<(su[bp])>[^<\u0600-\u06FF]*<\/\1>|[^<[\]|\u0600-\u06FF])+/g;
const count = (text, what) => text.split(what).length - 1;
function keepPiece(piece) {
  if (piece[0] === '[' || piece.startsWith('<code')) return piece;  // a clause reference has its own look
  let from = 0, to = piece.length;
  for (let before = ''; before !== `${from}:${to}`;) {  // marks that belong to the Arabic sentence stay outside
    before = `${from}:${to}`;
    const core = piece.slice(from, to);
    const bold = count(core, '**'), quote = count(core, '&quot;'), open = count(core, '('), shut = count(core, ')');
    const left = core.match(/^(?:[\s.,:;!?…/•]|[-–—=+×](?=\s))+/)?.[0] ?? (bold % 2 && core.startsWith('**') ? '**' : quote % 2 && core.startsWith('&quot;') ? '&quot;'
      : open > shut && core[0] === '(' ? '(' : shut > open && core[0] === ')' ? ')' : '');
    if (left) { from += left.length; continue; }
    if (bold === 2 && core.length > 4 && core.startsWith('**') && core.endsWith('**')) { from += 2; to -= 2; continue; }
    const right = core.match(/(?:[\s.,:!?…]|(?<!&\w+);|(?<=\s)[-–—=+×/])+$/)?.[0] ?? (bold % 2 && core.endsWith('**') ? '**' : quote % 2 && core.endsWith('&quot;') ? '&quot;'
      : shut > open && core.endsWith(')') ? ')' : open > shut && core.endsWith('(') ? '(' : '');
    to -= right.length;
  }
  const core = piece.slice(from, to);
  const whole = count(core, '**') % 2 === 0 && /[A-Za-z\u0370-\u03FF°%±×≤≥≈√^=]|\d\s?[–−/+-]\s?\d/.test(core.replace(/&\w+;/g, '='));
  return whole ? `${piece.slice(0, from)}<bdi dir="ltr">${core}</bdi>${piece.slice(to)}` : piece;
}
function inArabic(text) {
  if (!ARABIC.test(text)) return text;
  const letters = text.replace(/<[^>]*>|&\w+;/g, '').match(/[A-Za-z\u0621-\u064A]/g) || [];
  const arabic = letters.filter((c) => c > 'z').length;
  if (letters.length && letters[0] <= 'z' && 3 * arabic < letters.length) return text;  // an English sentence that names an Arabic word
  return text.replace(PIECE, keepPiece);
}

// A question as the user typed it, as HTML: no markdown, only the values inside Arabic text kept in order.
export const plainQuestion = (question) => escapeHtml(question).split('\n').map(inArabic).join('\n');

// Formulas of the standards are stored as LaTeX, and the model sometimes copies it: "$P \\leq 700$" reads "P ≤ 700".
// The Excel export and the clause titles use the same rules in backend/plain_math.py: change both together.
const SYMBOLS = {
  leq: '≤', le: '≤', geq: '≥', ge: '≥', neq: '≠', approx: '≈', pm: '±', times: '×', cdot: '·', circ: '°', sum: 'Σ', infty: '∞',
  mu: 'μ', Omega: 'Ω', theta: 'θ', eta: 'η', phi: 'φ', varphi: 'φ', lambda: 'λ', sigma: 'σ', Delta: 'Δ', rho: 'ρ', nu: 'ν', pi: 'π',
  alpha: 'α', beta: 'β', tau: 'τ', quad: ' ', left: '', right: '', displaystyle: '',
};
const SUB = Object.fromEntries([...'0123456789'].map((c, i) => [c, '₀₁₂₃₄₅₆₇₈₉'[i]]));
const SUP = Object.fromEntries([...'0123456789+-−abcdefghijklmnoprstuvwxyz'].map((c, i) => [c, [...'⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ'][i]]));
const sub = (_, a, b) => { const t = (a ?? b).trim(); return /^\d+$/.test(t) ? [...t].map((c) => SUB[c]).join('') : t; };
const sup = (_, a, b) => {
  const t = (a ?? b).trim();
  if (/^[+−-]?\d+$/.test(t)) return [...t].map((c) => SUP[c]).join('');
  return /^(\w+|\(.*\))$/.test(t) ? `^${t}` : `^(${t})`;  // "A^(1/2)": "A^1/2" would be half of A
};
const part = (x) => (/[\s+−-]/.test(x.trim()) ? `(${x.trim()})` : x.trim());
function plainFormula(formula, prose) {
  let t = formula.replace(/\\\{/g, '\u0001').replace(/\\\}/g, '\u0002');
  for (let before = null; before !== t;) {  // from the inside out: a fraction may stand inside another one
    before = t;
    t = t
      .replace(/\s*\^\s*(?:\{\s*\\circ\s*\}|\\circ(?![A-Za-z]))\s*/g, '°')
      .replace(/\\(?:text|mathrm|mathbf|mathit|operatorname|textsuperscript|textsubscript|bar|overline|hat|vec)\s*\{([^{}]*)\}/g, '$1')
      .replace(/\s*\\tag\s*\{([^{}]*)\}/g, '  ($1)')
      .replace(/\\hspace\*?\s*\{[^{}]*\}/g, ' ')
      .replace(/\\sum\s*_\s*\{([^{}]*)\}\s*\^\s*(?:\{([^{}]*)\}|(\w))/g, (_, a, b, c) => `Σ(${a.trim()}…${(b ?? c).trim()}) `)
      .replace(/\\([A-Za-z]+)/g, (all, name) => SYMBOLS[name] ?? (/^mu(?:[A-Z]|m)$/.test(name) ? 'μ' + name[2] : /^(lg|ln|log|sin|cos|tan|max|min)$/.test(name) ? name : all))
      .replace(/\\[,;:! ]/g, ' ')
      .replace(prose ? /_\{([^{}]*)\}|(?<=(?<![A-Za-z\\])[A-Za-zθηλσφτρ])_([A-Za-z0-9]{1,3})(?![A-Za-z0-9_])/g : /_(?:\{([^{}]*)\}|([A-Za-z0-9]))/g, sub)
      .replace(prose ? /\^\{([^{}]*)\}|(?<=[A-Za-z)])\^(\d)(?!\d)/g : /\^(?:\{([^{}]*)\}|([A-Za-z0-9]))/g, sup)
      .replace(/\\sqrt\s*\{([^{}]*)\}/g, '√($1)')
      .replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, (all, a, b, at, whole) => {
        const goesOn = /^\s*[(A-Za-z\d]/.test(whole.slice(at + all.length));  // "(a / b)(k + T)", not "a / b (k + T)"
        return goesOn ? `(${part(a)} / ${part(b)})` : `${part(a)} / ${part(b)}`;
      });
  }
  return t.replace(/\u0001/g, '{').replace(/\u0002/g, '}').replace(/Δ\s+(?=[A-Za-z])/g, 'Δ').replace(/(?<=\S) {2,}/g, ' ');
}
export function plainMath(answer) {
  return String(answer ?? '')
    .replace(/\$\$([^$]{1,400})\$\$/g, (_, t) => plainFormula(t).trim())
    .replace(/\$([^$\n]{1,200})\$/g, (_, t) => plainFormula(t).trim())
    .replace(/\\[([]([^\n]{1,200}?)\\[)\]]/g, (_, t) => plainFormula(t).trim())
    // Code written without its $ signs: an underscore or ^ of ordinary text ("file_name") stays as it is.
    .replace(/[^\n]*(?:\\[A-Za-z,]|[_^]\{|(?<![A-Za-z\\])[A-Za-zθη]_[A-Za-z0-9]|[A-Za-z)]\^\d)[^\n]*/g, (line) => plainFormula(line, true));
}

// The model's answer (markdown) as HTML. Everything is escaped first, so the answer can never inject markup.
export function renderMarkdown(raw) {
  if (!raw) return '';
  let text = escapeHtml(plainMath(String(raw).replace(/\r\n/g, '\n')))
    // Tables of the standards keep two values of one cell apart with <br> and note marks in <sup>: only these three tags.
    .replace(/&lt;br\s*\/?&gt;/g, '<br>').replace(/&lt;(su[bp])&gt;(.{0,60}?)&lt;\/\1&gt;/g, '<$1>$2</$1>');

  const codeBlocks = [];
  text = text.replace(/```[\w-]*\n([\s\S]*?)```/g, (_, code) => {
    codeBlocks.push(`<pre class="md-pre"><code>${code.trimEnd()}</code></pre>`);
    return `@@CODEBLOCK_${codeBlocks.length - 1}@@`;
  });
  text = text.replace(/`([^`\n]+)`/g, '<code class="md-code">$1</code>');

  const out = [];
  let inUl = false, inOl = false, inTable = false;
  const closeLists = () => {
    if (inUl) { out.push('</ul>'); inUl = false; }
    if (inOl) { out.push('</ol>'); inOl = false; }
  };
  const closeTable = () => { if (inTable) { out.push('</tbody></table>'); inTable = false; } };

  for (const line of text.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed) { closeLists(); closeTable(); continue; }
    if (trimmed.startsWith('@@CODEBLOCK_')) { closeLists(); closeTable(); out.push(trimmed); continue; }
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      closeLists();
      const cells = trimmed.slice(1, -1).split('|').map((c) => inArabic(c.trim()));
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
      if (!inTable) {
        inTable = true;
        out.push('<table class="md-table"><thead><tr>' + cells.map((c) => `<th>${c}</th>`).join('') + '</tr></thead><tbody>');
      } else {
        out.push('<tr>' + cells.map((c) => `<td>${c}</td>`).join('') + '</tr>');
      }
      continue;
    }
    closeTable();
    const h = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (h) { closeLists(); const lvl = Math.min(h[1].length + 1, 5); out.push(`<h${lvl} class="md-h">${inArabic(h[2])}</h${lvl}>`); continue; }
    const ul = trimmed.match(/^[-*•]\s+(.+)$/);
    if (ul) {
      if (inOl) { out.push('</ol>'); inOl = false; }
      if (!inUl) { out.push('<ul class="md-ul">'); inUl = true; }
      out.push(`<li>${inArabic(ul[1])}</li>`);
      continue;
    }
    const ol = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (ol) {
      if (inUl) { out.push('</ul>'); inUl = false; }
      if (!inOl) { out.push('<ol class="md-ol">'); inOl = true; }
      out.push(`<li>${inArabic(ol[1])}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p class="md-p">${inArabic(trimmed)}</p>`);
  }
  closeLists();
  closeTable();

  let html = out.join('\n');
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/(?<![\w)*])\*(?!\s)([^*\n]+)(?<!\s)\*(?![\w(*])/g, '<em>$1</em>');  // not the signs of "2 * R * 4"
  // Clause citations such as [11.8], [B.19.7], [Annex AA] or [19.1, Table 5] read as clause references.
  html = html.replace(/\[([^[\]<>]{1,80})\]/g, (all, inner) => (inner.split(/[,;]/).every((t) => clauseOf(t) || /^\s*((table|figure)\s+\w+(\.\d+)*|note\s+\w+)\s*$/i.test(t))
    ? `<span class="cite"><span class="cb">[</span>${inner}<span class="cb">]</span></span>` : all));
  codeBlocks.forEach((block, i) => { html = html.replace(`@@CODEBLOCK_${i}@@`, block); });
  return html;
}

// The clause number inside one citation: "19.7 Addition", "11.8 (part 2)" and "19.1 (IEC 60335-2-24)"
// are the clauses 19.7, 11.8 and 19.1. Null when the text is not a clause number.
function clauseOf(token) {
  const c = token.replace(/(\s*\(.*|\s+(addition|modification|replacement|note)\b.*|(?<=\d)\s+[a-z]\)?)$/i, '').trim().toLowerCase();
  return /^(annex\s+[a-z]{1,3}(\.\d+)*|[a-z]{1,2}(\.\d+)+|\d+(\.(\d+|z[a-z]?\d+))*[a-z]?)$/.test(c) ? c : null;
}

// Clause numbers the answer cites in [brackets], e.g. "[19.1], [Annex AA, 11.8]".
export function citedClauses(answer) {
  const out = new Set();
  for (const m of String(answer || '').matchAll(/\[([^\]]{1,80})\]/g)) {
    m[1].split(/[,;]/).forEach((t) => { const c = clauseOf(t); if (c) out.add(c); });
  }
  return out;
}

// The answer ends with its own "Clauses used: ..." line. The page and the report list these clauses
// themselves, with links, so the line is left out where that list is shown.
export const withoutClauseLine = (answer) => String(answer || '').replace(/\n+[*_\s]*Clauses used\b[^\n]*\s*$/i, '');

// Split the sources of one answer into the clauses it cites and the other clauses that were read.
export function splitSources(sources, answer) {
  const cited = citedClauses(answer);
  const used = [], other = [], seen = new Set();
  sources.forEach((s, i) => {
    const base = String(s.clause || '').replace(/\s*\(part\s+\d+\)\s*$/i, '').trim().toLowerCase();
    const key = (s.standard || s.source_file || '') + '|' + base;
    if (cited.has(base)) { if (!seen.has(key)) { seen.add(key); used.push({ s, i }); } }
    else other.push({ s, i });
  });
  return { used, other };
}

// Does the answer name this figure? "Figure 101", "Fig. 101", "Tables 3 and 5", "الشكل 101".
function named(label, answer) {
  const [word, number] = label.split(' ');
  const start = word === 'Figure' ? '(?:fig(?:ures?|\\.)|شكل|أشكال)' : '(?:tables?|جدول|جداول)';
  return new RegExp(`${start}\\s*(?:[A-Z]{0,2}\\.?[\\d.]+[a-z]?\\s*(?:,|and|or|to|–|و|أو)\\s*)*${number.replace(/\./g, '\\.')}(?!\\w|\\.\\d)`, 'i').test(answer);
}

// The figures and tables that belong to an answer: first those that it names, then the others that its clauses refer
// to. A standard that is in the library twice gives each of them once.
export function answerFigures(sources, answer) {
  const { used, other } = splitSources(sources || [], answer);
  const found = new Map();
  const add = (list, all) => list.forEach(({ s }) => (s.figures || []).forEach((f) => {
    const key = `${f.standard}|${f.label}|${f.parts[0].page}`;
    const first = named(f.label, answer);
    if (!found.has(key) && (all || first)) found.set(key, { ...f, first });
  }));
  add(used, true);
  add(other, false);
  return [...found.values()].sort((a, b) => b.first - a.first);
}

// What is shown at once: every figure that the answer names, and at least three when its clauses refer to more.
export function figuresToShow(sources, answer, all) {
  const list = answerFigures(sources, answer);
  const count = all || list.length <= 4 ? list.length : Math.max(3, Math.min(6, list.filter((f) => f.first).length));
  return { shown: list.slice(0, count), more: list.slice(count) };
}
