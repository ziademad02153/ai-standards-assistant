import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api.js';
import { EmptyState, useUI } from '../components/UI.jsx';

export default function Commands() {
  const { toast, confirm } = useUI();
  const [commands, setCommands] = useState(null);
  const [error, setError] = useState('');
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');

  const load = useCallback(() => {
    api('/api/commands').then((d) => setCommands(d.commands || [])).catch((err) => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  const add = async () => {
    if (!title.trim() || !prompt.trim()) { toast('Enter a command name and prompt', 'error'); return; }
    try {
      await api('/api/commands', { method: 'POST', body: { title: title.trim(), prompt: prompt.trim() } });
      toast('Prompt command added');
      setTitle(''); setPrompt('');
      load();
    } catch (err) { toast(err.message, 'error'); }
  };
  const remove = async (c) => {
    if (!(await confirm('Delete command', `Remove "${c.title}" from all users' chat command lists?`, { confirmLabel: 'Delete' }))) return;
    try {
      await api(`/api/commands/${c.id}`, { method: 'DELETE' });
      toast('Prompt command deleted');
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  return (
    <>
      <div className="commands-section">
        {error ? <EmptyState>{error}</EmptyState> : (
          <div className="command-manager glass">
            <h3>Saved prompts <span className="files-count">{commands ? commands.length : ''}</span></h3>
            <div className="command-create">
              <label className="field">
                <span className="field-label">Command name</span>
                <input type="text" maxLength={80} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Compare requirements" />
              </label>
              <label className="field">
                <span className="field-label">Prompt text</span>
                <textarea rows={4} maxLength={8000} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Write the prompt users should load into the chat…" />
              </label>
              <button className="btn btn-primary" type="button" onClick={add}>Add command</button>
            </div>
            <div className="managed-command-list">
              {!commands ? <div className="tax-empty">Loading…</div>
                : !commands.length ? <div className="tax-empty">No prompt commands yet. Add one for users to select in chat.</div>
                  : commands.map((c) => (
                    <div className="managed-command" key={c.id}>
                      <div className="managed-command-body"><strong>{c.title}</strong><p>{c.prompt}</p></div>
                      <button className="btn btn-danger btn-sm" type="button" onClick={() => remove(c)}>Delete</button>
                    </div>
                  ))}
            </div>
          </div>
        )}
      </div>
    </>
  );
}
