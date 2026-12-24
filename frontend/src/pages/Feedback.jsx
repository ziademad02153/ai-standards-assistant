import { useCallback, useEffect, useState } from 'react';
import { api, isAdminRole } from '../lib/api.js';
import { fmtDate } from '../lib/format.js';
import { Icon } from '../components/Icons.jsx';
import { EmptyState, Select, useUI } from '../components/UI.jsx';

const TYPE_LABELS = { suggestion: 'Suggestion', feedback: 'Feedback', wrong_answer: 'Wrong answer', bug: 'Site problem' };

export default function Feedback({ ctx }) {
  return <div className="feedback-shell">{isAdminRole(ctx.user.role) ? <AdminInbox ctx={ctx} /> : <UserFeedback />}</div>;
}

function Reply({ item }) {
  if (!item.admin_reply) return null;
  return (
    <div className="feedback-reply">
      <strong>Admin reply</strong>
      <p>{item.admin_reply}</p>
      <span>{fmtDate(item.replied_at)}</span>
    </div>
  );
}

// ---- Admin: every user's feedback, with reply / mark read / delete ----
function AdminInbox({ ctx }) {
  const { toast, confirm } = useUI();
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const [drafts, setDrafts] = useState({});

  const load = useCallback(async () => {
    try { setItems((await api('/api/feedback')).items || []); } catch (err) { setError(err.message); }
    ctx.refreshBadge();
  }, [ctx]);
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (fn, message) => {
    try { await fn(); toast(message); await load(); } catch (err) { toast(err.message, 'error'); }
  };
  const reply = (item) => {
    const message = (drafts[item.id] || '').trim();
    if (!message) { toast('Write a reply before sending', 'error'); return; }
    act(() => api(`/api/feedback/${item.id}/reply`, { method: 'POST', body: { message } }), 'Reply sent to the user');
  };
  const remove = async (item) => {
    if (await confirm('Delete feedback', `Remove this feedback from ${item.username}?`, { confirmLabel: 'Delete' }))
      act(() => api(`/api/feedback/${item.id}`, { method: 'DELETE' }), 'Feedback deleted');
  };

  if (error) return <EmptyState>{error}</EmptyState>;
  if (!items) return <EmptyState>Loading feedback…</EmptyState>;
  if (!items.length) return <EmptyState>No feedback yet. User suggestions will appear here.</EmptyState>;
  const unread = items.filter((i) => !i.read).length;
  return (
    <>
      <div className="feedback-header">
        <div>
          <h3>Feedback &amp; Suggestions</h3>
          <p>Review the latest input from users and mark it as read when actioned.</p>
        </div>
        <span className={`badge ${unread ? 'warn' : 'ok'}`}>{unread} unread</span>
      </div>
      <div className="feedback-list">
        {items.map((item) => (
          <div className={`feedback-item ${item.read ? 'read' : 'unread'}`} key={item.id}>
            <div className="feedback-item-header">
              <div><strong>{item.username}</strong><span>{TYPE_LABELS[item.type] || 'Feedback'}</span></div>
              <span className={`badge ${item.read ? 'ok' : 'warn'}`}>{item.read ? 'Read' : 'Unread'}</span>
            </div>
            {item.title && <h4>{item.title}</h4>}
            <p>{item.message}</p>
            <div className="feedback-meta">
              <span>{fmtDate(item.created_at)}</span>
              {item.read && <span>Marked read {fmtDate(item.read_at)}</span>}
            </div>
            {item.admin_reply ? <Reply item={item} /> : (
              <div className="feedback-compose">
                <textarea rows={3} maxLength={5000} aria-label={`Reply to ${item.username}`} placeholder="Write a reply to the user..." value={drafts[item.id] || ''}
                  onChange={(e) => setDrafts({ ...drafts, [item.id]: e.target.value })} />
                <div className="feedback-actions">
                  <button className="btn btn-primary btn-sm" type="button" onClick={() => reply(item)}>Send reply</button>
                </div>
              </div>
            )}
            <div className="feedback-actions">
              {!item.read && <button className="btn btn-ghost btn-sm" type="button"
                onClick={() => act(() => api(`/api/feedback/${item.id}/read`, { method: 'POST' }), 'Feedback marked as read')}>Mark as read</button>}
              <button className="btn btn-danger btn-sm" type="button" onClick={() => remove(item)}>Delete</button>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

// Example title and message hint for each type, so the form asks for what the admin needs.
const TYPE_HINTS = {
  wrong_answer: ['Example: Wrong limit in clause 11.8', 'Which answer is wrong, and what does the standard say? Add the clause number if you know it.'],
  bug: ['Example: PDF export does not open', 'What did you do, and what happened instead?'],
  suggestion: ['Example: Add IEC 60335-2-9 for toasters', 'What would help you, and when would you use it?'],
  feedback: ['Example: Answers for refrigerators', 'What would you like the admin to know?'],
};

// ---- User: send a message to the admin, and see the earlier ones with any reply ----
function UserFeedback() {
  const { toast } = useUI();
  const [type, setType] = useState('wrong_answer');
  const [title, setTitle] = useState('');
  const [message, setMessage] = useState('');
  const [sending, setSending] = useState(false);
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');

  const load = useCallback(() => {
    api('/api/feedback/my').then((d) => setItems(d.items || [])).catch((err) => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  const submit = async (e) => {
    e.preventDefault();
    if (!message.trim()) { toast('Add your message before sending feedback', 'error'); return; }
    setSending(true);
    try {
      await api('/api/feedback', { method: 'POST', body: { type, title: title.trim(), message: message.trim() } });
      toast('Feedback sent to the admin');
      setTitle(''); setMessage(''); setType('wrong_answer');
      load();
    } catch (err) { toast(err.message, 'error'); }
    setSending(false);
  };

  return (
    <>
      <div className="feedback-header">
        <div>
          <h3>Send feedback</h3>
          <p>Tell the admin about a bug, idea, or suggestion to improve the platform.</p>
        </div>
      </div>
      <form className="feedback-form" onSubmit={submit}>
        <label className="field">
          <span className="field-label">Type</span>
          <Select value={type} onChange={setType}>
            <option value="wrong_answer">Wrong or incomplete answer</option>
            <option value="bug">Problem with the site</option>
            <option value="suggestion">Suggestion</option>
            <option value="feedback">General feedback</option>
          </Select>
        </label>
        <label className="field">
          <span className="field-label">Title (optional)</span>
          <input type="text" maxLength={80} value={title} onChange={(e) => setTitle(e.target.value)} placeholder={TYPE_HINTS[type][0]} />
        </label>
        <label className="field">
          <span className="field-label">Your message</span>
          <textarea rows={6} maxLength={5000} value={message} onChange={(e) => setMessage(e.target.value)} placeholder={TYPE_HINTS[type][1]} />
        </label>
        <button type="submit" className="btn btn-primary btn-glow" disabled={sending}>
          {Icon.send(18)}<span>{sending ? 'Sending…' : 'Send to admin'}</span>
        </button>
      </form>

      <div className="feedback-history">
        <div className="feedback-header">
          <div>
            <h3>Your sent feedback</h3>
            <p>Messages you sent to the admin, with any reply.</p>
          </div>
        </div>
        <div className="feedback-list">
          {error ? <EmptyState>{error}</EmptyState>
            : !items ? <EmptyState>Loading your history…</EmptyState>
              : !items.length ? <EmptyState>No feedback sent yet. Use the form above to send your first message.</EmptyState>
                : items.map((item) => (
                  <div className={`feedback-item ${item.read ? 'read' : 'unread'}`} key={item.id}>
                    <div className="feedback-item-header">
                      <div><strong>{TYPE_LABELS[item.type] || 'Feedback'}</strong><span>{item.title || 'No title'}</span></div>
                      <span className={`badge ${item.read ? 'ok' : 'warn'}`}>{item.read ? 'Read' : 'Unread'}</span>
                    </div>
                    <p>{item.message}</p>
                    <div className="feedback-meta">
                      <span>{fmtDate(item.created_at)}</span>
                      {item.read && <span>Marked read {fmtDate(item.read_at)}</span>}
                    </div>
                    <Reply item={item} />
                  </div>
                ))}
        </div>
      </div>
    </>
  );
}
