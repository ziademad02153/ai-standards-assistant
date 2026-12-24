import { useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api.js';
import { Icon } from '../components/Icons.jsx';
import { Select, useUI } from '../components/UI.jsx';

const LEVELS = [
  { key: 'country', label: 'Country' },
  { key: 'category', label: 'Category' },
  { key: 'subcategory', label: 'Sub Category' },
  { key: 'test', label: 'Test Type' },
];

// Titles saved before word-boundary trimming were cut at 60 characters mid-word.
const shortTitle = (t) => (t && t.length === 60 && !t.endsWith('…') ? t.replace(/\s+\S*$/, '') + '…' : t);

export default function Dashboard({ ctx }) {
  const { toast } = useUI();
  const [sel, setSel] = useState({ country: '', category: '', subcategory: '', test: '' });
  const [stats, setStats] = useState({ files: 0, clauses: 0, chats: 0 });
  const [recent, setRecent] = useState([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([
      api('/api/files').catch(() => ({ files: [] })),
      api('/api/chats').catch(() => ({ chats: [] })),
    ]).then(([files, chats]) => {
      const ingested = files.files.filter((f) => f.ingested);
      const chatList = chats.chats || [];
      setStats({
        files: ingested.length,
        clauses: ingested.reduce((n, f) => n + (f.clauses || 0), 0),
        chats: chatList.length,
      });
      setRecent(chatList.slice(0, 3));
    });
  }, []);

  // The lists are linked: each one offers only values that, with the choices above it, lead to at
  // least one indexed standard. Without the list of scopes, every taxonomy value is offered.
  const options = useMemo(() => {
    const out = {};
    if (!Array.isArray(ctx.scopes)) {
      LEVELS.forEach(({ key }) => { out[key] = (ctx.taxonomy[key] || []).map((t) => t.name); });
      return out;
    }
    let rows = ctx.scopes;
    LEVELS.forEach(({ key }) => {
      out[key] = [...new Set(rows.map((r) => r[key]))].sort((a, b) => a.localeCompare(b));
      rows = sel[key] ? rows.filter((r) => r[key] === sel[key]) : [];
    });
    return out;
  }, [ctx.scopes, ctx.taxonomy, sel]);

  const change = (key, value) => {
    const next = { ...sel, [key]: value };
    const idx = LEVELS.findIndex((l) => l.key === key);
    LEVELS.slice(idx + 1).forEach(({ key: k }) => { next[k] = ''; });
    setSel(next);
  };

  const start = async () => {
    if (LEVELS.some(({ key }) => !sel[key])) { toast('Please select all four parameters first', 'error'); return; }
    setBusy(true);
    try {
      const chat = await api('/api/chats', { method: 'POST', body: sel });
      ctx.go('chat', chat.id);
    } catch (err) {
      toast(err.message, 'error');
      setBusy(false);
    }
  };

  const chips = LEVELS.map(({ key }) => sel[key]).filter(Boolean);
  const nextIdx = LEVELS.findIndex(({ key }) => !sel[key]);

  return (
    <div className="dash">
      <div className="dash-cards">
        <div className="dash-card glass">
          <div className="dash-icon i1">{Icon.doc()}</div>
          <h4>Indexed Standards</h4>
          <p className="dash-num">{stats.files.toLocaleString()}</p>
          <span className="dash-label">Indexed and ready to query</span>
        </div>
        <div className="dash-card glass">
          <div className="dash-icon i2">{Icon.book()}</div>
          <h4>Clause Library</h4>
          <p className="dash-num">{stats.clauses.toLocaleString()}</p>
          <span className="dash-label">Traceable clauses available</span>
        </div>
        <div className="dash-card glass">
          <div className="dash-icon i3">{Icon.chat(20)}</div>
          <h4>Your Sessions</h4>
          <p className="dash-num">{stats.chats.toLocaleString()}</p>
          <span className="dash-label">Saved in your history</span>
        </div>
      </div>

      <div className="param-panel glass">
        <div className="param-panel-head">
          <h3>New verification chat</h3>
          <p>Select the scope in order — only matching standards are searched.</p>
        </div>
        <div className="param-grid">
          {LEVELS.map(({ key, label }, i) => {
            const isDone = Boolean(sel[key]);
            const isCurrent = i === nextIdx;
            return (
              <label className={`field${isDone ? ' done' : ''}${isCurrent ? ' active-step' : ''}`} key={key}>
                <span className="field-label param-step"><b>{String(i + 1).padStart(2, '0')}</b>{label}</span>
                <Select value={sel[key]} onChange={(v) => change(key, v)} disabled={!options[key]?.length}>
                  <option value="">Select {label.toLowerCase()}</option>
                  {(options[key] || []).map((v) => <option key={v} value={v}>{v}</option>)}
                </Select>
              </label>
            );
          })}
        </div>
        <div className="param-actions">
          <div className="selection-chips">
            {chips.length ? chips.map((c) => <span className="chip" key={c}>{c}</span>) : <span>Select a scope to begin</span>}
          </div>
          <button className="btn btn-primary btn-run" onClick={start} disabled={busy || chips.length < LEVELS.length}>
            <span>{busy ? 'Starting…' : 'Start Chat'}</span>{Icon.arrowRight()}
          </button>
        </div>
      </div>

      {recent.length > 0 && (
        <section className="dash-recent glass" aria-label="Recent sessions">
          <div className="dash-recent-head">
            <h3>Recent sessions</h3>
            <button type="button" className="dash-recent-all" onClick={() => ctx.go('history')}>
              View all {Icon.arrowRight()}
            </button>
          </div>
          <div className="dash-recent-list">
            {recent.map((c) => (
              <button type="button" className="dash-recent-row" key={c.id} onClick={() => ctx.go('chat', c.id)}>
                <span className="dash-recent-icon">{Icon.chat(16)}</span>
                <span className="dash-recent-info">
                  <strong>{shortTitle(c.title) || `${c.subcategory || c.category || 'Session'} · ${c.test || ''}`}</strong>
                  <span>{[c.country, c.category, c.subcategory, c.test].filter(Boolean).join(' › ')}</span>
                </span>
                <span className="dash-recent-go">{Icon.arrowRight()}</span>
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
