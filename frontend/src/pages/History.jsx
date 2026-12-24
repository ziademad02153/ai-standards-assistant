import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api.js';
import { fmtDate } from '../lib/format.js';
import { Icon } from '../components/Icons.jsx';
import { EmptyState, useUI } from '../components/UI.jsx';

// Titles saved before word-boundary trimming were cut at 60 characters mid-word.
const shortTitle = (t) => (t && t.length === 60 && !t.endsWith('…') ? t.replace(/\s+\S*$/, '') + '…' : t);

export default function History({ ctx }) {
  const { toast, confirm } = useUI();
  const [chats, setChats] = useState(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');

  const load = useCallback(() => {
    api('/api/chats').then((d) => setChats(d.chats)).catch((err) => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  const remove = async (e, c) => {
    e.stopPropagation();
    if (!(await confirm('Delete chat', `Delete "${c.title}"? This cannot be undone.`, { confirmLabel: 'Delete' }))) return;
    try {
      await api('/api/chats/' + c.id, { method: 'DELETE' });
      toast('Chat deleted');
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  if (error) return <div className="history-list"><EmptyState>{error}</EmptyState></div>;
  if (!chats) return <div className="history-list"><EmptyState>Loading…</EmptyState></div>;
  if (!chats.length) {
    return (
      <div className="history-list">
        <EmptyState icon={<svg width="52" height="52" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.5" /><path d="M12 8v4l3 2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg>}>
          No chats yet. Choose a product on the dashboard and press Start Chat.
        </EmptyState>
      </div>
    );
  }
  // Every word must appear somewhere in the title or the scope, in any order.
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = chats.filter((c) => {
    const text = [c.title, c.country, c.category, c.subcategory, c.test].join(' ').toLowerCase();
    return words.every((w) => text.includes(w));
  });
  return (
    <div className="history-list">
      <div className="history-search">
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search your chats"
          placeholder="Search by question, product, test or country" />
        <span role="status">{words.length ? `${shown.length} of ${chats.length} chats` : `${chats.length} chat${chats.length === 1 ? '' : 's'}`}</span>
      </div>
      {!shown.length && <EmptyState>No chat matches “{query.trim()}”. Try a product or test name.</EmptyState>}
      {shown.map((c) => (
        <div className="history-item glass" key={c.id} onClick={() => ctx.go('chat', c.id)}>
          <div className="history-icon">{Icon.chat()}</div>
          <div className="history-meta">
            <button type="button" className="history-open" onClick={(e) => { e.stopPropagation(); ctx.go('chat', c.id); }}>{shortTitle(c.title)}</button>
            <div className="history-tags">
              {[c.country, c.category, c.subcategory, c.test].filter(Boolean).map((t) => <span className="chip" key={t}>{t}</span>)}
            </div>
          </div>
          <span className="history-date">{fmtDate(c.updated_at)}</span>
          <button type="button" className="history-del" title="Delete this chat" aria-label={`Delete chat: ${shortTitle(c.title)}`} onClick={(e) => remove(e, c)}>{Icon.trash()}</button>
        </div>
      ))}
    </div>
  );
}
