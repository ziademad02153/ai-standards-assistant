import { token } from './api.js';

// Pictures of the standards need the session, so they cannot be plain image links. Each is fetched once and kept while
// the page is open: the PDF report uses the same ones.
const kept = new Map();

export function picture(docId, name) {
  const path = `/api/documents/${docId}/figures/${name}`;
  if (!kept.has(path)) {
    const load = fetch(path, { headers: { Authorization: `Bearer ${token()}` } }).then(async (res) => {
      if (!res.ok) throw new Error(`Picture not loaded (${res.status})`);
      return URL.createObjectURL(await res.blob());
    });
    load.catch(() => kept.delete(path));  // the next look tries again
    kept.set(path, load);
  }
  return kept.get(path);
}

export function figuresTitle(figures) {
  const kinds = new Set(figures.map((f) => f.label.split(' ')[0]));
  return `${kinds.size > 1 ? 'Figures and tables' : kinds.has('Table') ? 'Tables' : 'Figures'} from the standard`;
}

// "IEC 60335-2-24:2020 · Figure 101 · page 51"
export function figureCaption(figure, parts = figure.parts) {
  const first = parts[0].page, last = parts[parts.length - 1].page;
  return [figure.standard, figure.label, first === last ? `page ${first}` : `pages ${first} to ${last}`].filter(Boolean).join(' · ');
}
