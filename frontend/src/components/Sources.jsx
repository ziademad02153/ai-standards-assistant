import { useEffect, useRef, useState } from 'react';
import { token } from '../lib/api.js';
import { splitSources } from '../lib/format.js';
import { Icon } from './Icons.jsx';

function Pill({ s, multi, onOpen }) {
  const page = s.doc_id && s.page;
  const tip = page ? `${s.standard ? s.standard + ' — ' : ''}Click to view the PDF page${s.has_figure ? ' (this clause refers to a figure)' : ''}` : undefined;
  const title = shortTitle(s.title);
  const body = <>{s.has_figure ? Icon.pillFigure() : Icon.pillDoc()}{multi && s.standard ? `${s.standard} › ` : ''}{s.clause}{title ? ` · ${title}` : ''}</>;
  return page
    ? <button type="button" className="src-pill has-page" title={tip} onClick={() => onOpen(s)}>{body}</button>
    : <span className="src-pill">{body}</span>;
}

// "Addition:" says nothing about the clause, and a title cut inside a word reads as a mistake.
function shortTitle(title) {
  const t = (title || '').trim().replace(/[:;,.]+$/, '');
  if (/^(addition|modification|replacement|void|general|this subclause is not applicable)$/i.test(t)) return '';
  return t.length <= 38 ? t : t.slice(0, 38).replace(/[\s,;:]+\S*$/, '') + '…';
}

// The clauses the answer relies on are shown first; the rest of what the model read is folded away.
// An answer that cites no clause (a greeting, "not specified in the standard") shows only the folded list.
export function Sources({ sources, answer, onOpen }) {
  if (!sources?.length) return null;
  const multi = new Set(sources.map((s) => s.standard || s.source_file || '')).size > 1;
  const { used, other } = splitSources(sources, answer);
  const pill = ({ s, i }) => <Pill key={i} s={s} multi={multi} onOpen={onOpen} />;
  if (!used.length) {
    return (
      <div className="msg-sources">
        <details className="src-more"><summary>Clauses searched ({sources.length})</summary>{sources.map((s, i) => pill({ s, i }))}</details>
      </div>
    );
  }
  return (
    <div className="msg-sources">
      <div className="msg-sources-title">Clauses used in this answer</div>
      {used.map(pill)}
      {other.length > 0 && <details className="src-more"><summary>Other clauses read ({other.length})</summary>{other.map(pill)}</details>}
    </div>
  );
}

// The original PDF page a clause came from, so drawings and tables can be checked by eye.
export function PageViewer({ source, onClose }) {
  const [page, setPage] = useState(source.page);
  const [url, setUrl] = useState(null);
  const [note, setNote] = useState('Loading...');
  const urlRef = useRef(null);

  useEffect(() => {
    let alive = true;
    setNote('Loading...');
    fetch(`/api/documents/${source.doc_id}/page/${page}`, { headers: { Authorization: `Bearer ${token()}` } })
      .then(async (res) => {
        if (!res.ok) throw new Error(res.status === 404 ? 'No such page' : `Failed (${res.status})`);
        const next = URL.createObjectURL(await res.blob());
        if (!alive) { URL.revokeObjectURL(next); return; }
        if (urlRef.current) URL.revokeObjectURL(urlRef.current);
        urlRef.current = next;
        setUrl(next);
        setNote('Original PDF page. Use the arrows if the drawing is on the next page.');
      })
      .catch((err) => { if (alive) { setNote(err.message); if (page !== source.page) setPage((p) => p - 1); } });
    return () => { alive = false; };
  }, [page, source.doc_id, source.page]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); if (urlRef.current) URL.revokeObjectURL(urlRef.current); };
  }, [onClose]);

  return (
    <div className="modal-backdrop active" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal glass page-modal">
        <h3>{source.label || `Clause ${source.clause}`} — page {page}</h3>
        <p className="scope-sub">{note}</p>
        <div className="page-view">{url && <img src={url} alt="PDF page" />}</div>
        <div className="modal-actions">
          <button className="btn btn-ghost" onClick={() => page > 1 && setPage(page - 1)} disabled={page <= 1}>&larr; Previous page</button>
          <button className="btn btn-ghost" onClick={() => setPage(page + 1)}>Next page &rarr;</button>
          <button className="btn btn-primary" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
