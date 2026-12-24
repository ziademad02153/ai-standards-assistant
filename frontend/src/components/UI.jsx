import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Icon } from './Icons.jsx';

// Toasts and dialogs for the whole app: toast(), confirm() and ask() (a text field dialog).
const UIContext = createContext(null);
export const useUI = () => useContext(UIContext);

export function UIProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const [dialog, setDialog] = useState(null);
  const nextId = useRef(1);

  const toast = useCallback((message, type = 'success') => {
    const id = nextId.current++;
    setToasts((t) => [...t, { id, message, type, leaving: false }]);
    setTimeout(() => setToasts((t) => t.map((x) => (x.id === id ? { ...x, leaving: true } : x))), 3400);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 3700);
  }, []);

  const confirm = useCallback((title, text, { confirmLabel = 'Confirm', danger = true } = {}) =>
    new Promise((resolve) => setDialog({ kind: 'confirm', title, text, confirmLabel, danger, resolve })), []);

  const ask = useCallback((title, { label = '', value = '', confirmLabel = 'Save', options = null } = {}) =>
    new Promise((resolve) => setDialog({ kind: 'ask', title, label, value, confirmLabel, options, resolve })), []);

  const close = (result) => { dialog?.resolve(result); setDialog(null); };

  return (
    <UIContext.Provider value={{ toast, confirm, ask }}>
      {children}
      <div className="toast-stack" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.type}`}
            style={t.leaving ? { opacity: 0, transform: 'translateY(-8px)', transition: 'opacity 0.3s, transform 0.3s' } : undefined}>
            <span className="t-icon">{t.type === 'success' ? Icon.success() : t.type === 'error' ? Icon.error() : Icon.info()}</span>
            <span>{t.message}</span>
          </div>
        ))}
      </div>
      {dialog && <Dialog dialog={dialog} onClose={close} />}
    </UIContext.Provider>
  );
}

function Dialog({ dialog, onClose }) {
  const [value, setValue] = useState(dialog.value || '');
  const inputRef = useRef(null);
  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select?.();
    const onKey = (e) => { if (e.key === 'Escape') onClose(dialog.kind === 'ask' ? null : false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = (e) => { e?.preventDefault(); onClose(dialog.kind === 'ask' ? value : true); };
  return (
    <div className="modal-backdrop active" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(dialog.kind === 'ask' ? null : false); }}>
      <form className="modal glass" role="dialog" aria-modal="true" aria-label={dialog.title} onSubmit={submit}>
        <h3>{dialog.title}</h3>
        {dialog.text && <p>{dialog.text}</p>}
        {dialog.kind === 'ask' && (
          <label className="field" style={{ margin: '12px 0 4px' }}>
            {dialog.label && <span className="field-label">{dialog.label}</span>}
            {dialog.options ? (
              <div className="select-wrap">
                <select ref={inputRef} value={value} onChange={(e) => setValue(e.target.value)}>
                  {dialog.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
                <span className="chevron"></span>
              </div>
            ) : (
              <input ref={inputRef} type="text" value={value} maxLength={120} onChange={(e) => setValue(e.target.value)} />
            )}
          </label>
        )}
        <div className="modal-actions">
          <button type="button" className="btn btn-ghost" onClick={() => onClose(dialog.kind === 'ask' ? null : false)}>Cancel</button>
          <button type="submit" className={`btn ${dialog.kind === 'confirm' && dialog.danger ? 'btn-danger' : 'btn-primary'}`}>{dialog.confirmLabel}</button>
        </div>
      </form>
    </div>
  );
}

// Shared bits used by several pages.
export function EmptyState({ children, icon }) {
  return <div className="empty-state">{icon}{typeof children === 'string' ? <p>{children}</p> : children}</div>;
}

export function Select({ value, onChange, children, disabled, ...rest }) {
  return (
    <div className="select-wrap">
      <select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} {...rest}>{children}</select>
      <span className="chevron"></span>
    </div>
  );
}

export function CheckList({ items, selected, onChange, emptyText }) {
  if (!items.length) return <div className="test-checks"><span className="muted">{emptyText}</span></div>;
  const toggle = (name) => onChange(selected.includes(name) ? selected.filter((x) => x !== name) : [...selected, name]);
  return (
    <div className="test-checks">
      {items.map((t) => (
        <label className="test-check" key={t.name}>
          <input type="checkbox" checked={selected.includes(t.name)} onChange={() => toggle(t.name)} />
          <span>{t.name}</span>
        </label>
      ))}
    </div>
  );
}
