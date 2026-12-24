import { useEffect, useState } from 'react';
import { figureCaption, figuresTitle, picture } from '../lib/pictures.js';
import { Icon } from './Icons.jsx';

// One page of a figure or table, at the size it is printed. Its place is kept free while it loads, so nothing jumps.
function Picture({ figure, part, onOpen }) {
  const [url, setUrl] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    picture(figure.doc_id, part.name).then((u) => alive && setUrl(u)).catch(() => alive && setFailed(true));
    return () => { alive = false; };
  }, [figure.doc_id, part.name]);
  return (
    <button type="button" className="fig-open" title="Open this page of the standard" onClick={() => onOpen({ doc_id: figure.doc_id, page: part.page, label: figure.label })}>
      {failed
        ? <span className="fig-failed">This picture could not be loaded. Open page {part.page} of the standard instead.</span>
        : <span className="fig-frame" style={{ width: part.w / 2, aspectRatio: `${part.w} / ${part.h}` }}>
            {url && <img src={url} alt={`${figure.label}${figure.title ? `: ${figure.title}` : ''}`} />}
          </span>}
    </button>
  );
}

function Figure({ figure, onOpen }) {
  const [whole, setWhole] = useState(false);
  const { parts } = figure;
  const rest = parts.length - 1;
  return (
    <figure className="fig-card">
      {(whole ? parts : parts.slice(0, 1)).map((p) => <Picture key={p.name} figure={figure} part={p} onOpen={onOpen} />)}
      <figcaption>
        <span>{figureCaption(figure, whole ? parts : parts.slice(0, 1))}</span>
        {rest > 0 && (
          <button type="button" className="steps-toggle" aria-expanded={whole} onClick={() => setWhole(!whole)}>
            <span className={`chev${whole ? ' open' : ''}`}>{Icon.chevronDown(13)}</span>
            {whole ? 'Show the first page only' : `Show the other ${rest === 1 ? 'page' : `${rest} pages`}`}
          </button>
        )}
      </figcaption>
    </figure>
  );
}

// The drawings and tables behind an answer, cut out of the standard itself: under the text, before the clauses.
export function Figures({ shown, more, all, onAll, onOpen }) {
  if (!shown.length) return null;
  const title = figuresTitle([...shown, ...more]);
  return (
    <section className="msg-figures" aria-label={title}>
      <div className="msg-sources-title">{title}</div>
      {shown.map((f) => <Figure key={f.id} figure={f} onOpen={onOpen} />)}
      {(more.length > 0 || all) && (
        <button type="button" className="steps-toggle" aria-expanded={all} onClick={onAll}>
          <span className={`chev${all ? ' open' : ''}`}>{Icon.chevronDown(13)}</span>
          {all ? 'Show fewer' : `Show ${more.length} more: ${more.map((f) => f.label).join(', ')}`}
        </button>
      )}
    </section>
  );
}
