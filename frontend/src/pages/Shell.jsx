import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, isAdminRole, isSuperAdminRole, roleLabel } from '../lib/api.js';
import { Icon } from '../components/Icons.jsx';
import Dashboard from './Dashboard.jsx';
import Chat from './Chat.jsx';
import History from './History.jsx';
import Feedback from './Feedback.jsx';
import Library from './Library.jsx';
import Settings from './Settings.jsx';
import Commands from './Commands.jsx';
import Users from './Users.jsx';

const VIEW_META = {
  dashboard: { title: 'Dashboard', sub: 'Choose the product and test type, then start a chat' },
  chat: { title: 'Standards Assistant', sub: '' },
  history: { title: 'History', sub: 'Reopen any of your past chats' },
  feedback: { title: 'Feedback', sub: 'Send a suggestion or report an issue' },
  newrag: { title: 'Standards Library', sub: 'Upload standards and manage the documents engineers can search' },
  settings: { title: 'Settings', sub: 'Manage the countries, categories, sub categories and test types users choose from' },
  commands: { title: 'Prompt Commands', sub: 'Create reusable prompts users can load into chat' },
  users: { title: 'Users', sub: 'Create and manage user and admin accounts and their permissions' },
};

// Which pages each role may open, in sidebar order, and where each role starts.
function roleViews(role) {
  if (isSuperAdminRole(role)) return { nav: ['users'], allowed: ['users'], home: 'users' };
  if (isAdminRole(role)) return { nav: ['newrag', 'settings', 'commands', 'feedback'], allowed: ['newrag', 'settings', 'commands', 'feedback'], home: 'newrag' };
  return { nav: ['dashboard', 'history', 'feedback'], allowed: ['dashboard', 'history', 'feedback', 'chat'], home: 'dashboard' };
}

const NAV = {
  dashboard: { label: 'Dashboard', icon: Icon.dashboard },
  history: { label: 'History', icon: Icon.history },
  feedback: { label: 'Feedback', icon: Icon.feedback },
  newrag: { label: 'Standards Library', icon: Icon.plus },
  settings: { label: 'Settings', icon: Icon.settings },
  commands: { label: 'Commands', icon: Icon.commands },
  users: { label: 'Users', icon: Icon.users },
};

// The page is kept in the address (#/history, #/chat/12), so a refresh stays on it.
function readHash() {
  const [view, param] = window.location.hash.replace(/^#\/?/, '').split('/');
  return { view: view || '', param: param || '' };
}

export default function Shell({ user: signedIn, onSignOut }) {
  // The super admin can change what an admin may do at any time: read it again when the app opens.
  const [user, setUser] = useState(signedIn);
  useEffect(() => { api('/api/auth/me').then((me) => setUser((u) => ({ ...u, permissions: me.permissions }))).catch(() => {}); }, []);
  const { nav, allowed, home } = roleViews(user.role);
  const [route, setRoute] = useState(() => {
    const r = readHash();
    return allowed.includes(r.view) ? r : { view: home, param: '' };
  });
  const [taxonomy, setTaxonomy] = useState({ country: [], category: [], subcategory: [], test: [] });
  const [scopes, setScopes] = useState(null);
  const [chatSub, setChatSub] = useState('');
  const [badge, setBadge] = useState(0);
  const [status, setStatus] = useState(null);

  const go = useCallback((view, param = '') => {
    window.location.hash = `/${view}${param ? '/' + param : ''}`;
  }, []);

  useEffect(() => {
    const onHash = () => {
      const r = readHash();
      if (allowed.includes(r.view)) { setRoute(r); return; }
      window.history.replaceState(null, '', `#/${home}`);  // a page this role may not open
      setRoute({ view: home, param: '' });
    };
    window.addEventListener('hashchange', onHash);
    if (!window.location.hash || !allowed.includes(readHash().view)) window.history.replaceState(null, '', `#/${route.view}${route.param ? '/' + route.param : ''}`);
    return () => window.removeEventListener('hashchange', onHash);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const reloadTaxonomy = useCallback(async () => {
    const data = await api('/api/taxonomy');
    setTaxonomy(data);
    try { setScopes((await api('/api/scopes/available')).scopes || []); } catch { setScopes(null); }
    return data;
  }, []);

  const refreshBadge = useCallback(async () => {
    if (!isAdminRole(user.role) || isSuperAdminRole(user.role)) return;
    try { setBadge(Number((await api('/api/feedback/unread-count')).count || 0)); } catch { setBadge(0); }
  }, [user.role]);

  useEffect(() => {
    reloadTaxonomy().catch(() => {});
    refreshBadge();
    if (isSuperAdminRole(user.role)) {
      api('/api/status')
        .then((s) => setStatus(!s.online ? { ok: false, text: 'Ollama offline' }
          : s.missing.length ? { ok: false, text: `Not on the AI server: ${s.missing.join(', ')}` }
            : { ok: true, text: `${s.chat_model} · live` }))
        .catch(() => setStatus({ ok: false, text: 'Server offline' }));
    }
  }, [reloadTaxonomy, refreshBadge, user.role]);

  const ctx = useMemo(() => ({ user, taxonomy, scopes, reloadTaxonomy, refreshBadge, go, setChatSub }),
    [user, taxonomy, scopes, reloadTaxonomy, refreshBadge, go]);

  const baseMeta = VIEW_META[route.view] || VIEW_META.dashboard;
  // Admins receive feedback; users send it.
  const meta = route.view === 'feedback' && isAdminRole(user.role) ? { ...baseMeta, sub: 'Suggestions and issue reports sent by users' } : baseMeta;
  const sub = route.view === 'chat' ? chatSub : meta.sub;

  return (
    <section id="appScreen" className="screen active">
      <aside className="sidebar glass">
        <div className="side-brand">
          <img src="/logo.svg" alt="logo" className="side-logo" />
          <div className="side-brand-text"><strong>RAGURA</strong></div>
        </div>

        <nav className="side-nav">
          {nav.map((v) => (
            <button key={v} className={`nav-item${route.view === v || (v === 'dashboard' && route.view === 'chat') ? ' active' : ''}`} aria-label={NAV[v].label} title={NAV[v].label}
              aria-current={route.view === v ? 'page' : undefined} onClick={() => go(v)}>
              {NAV[v].icon(18)}
              <span>{NAV[v].label}</span>
              {v === 'feedback' && badge > 0 && <span className="nav-badge">{badge > 99 ? '99+' : badge}</span>}
            </button>
          ))}
        </nav>

        {status && (
          <div className={`side-status glass-inset ${status.ok ? 'online' : 'offline'}`}>
            <span className="status-dot"></span>
            <span className="status-text">{status.text}</span>
          </div>
        )}

        <div className="side-footer">
          <div className="user-chip">
            <div className="avatar">{user.username.charAt(0).toUpperCase()}</div>
            <div className="user-meta">
              <strong>{user.username}</strong>
              <span>{roleLabel(user.role)}</span>
            </div>
          </div>
          <button className="btn-icon" title="Sign out" aria-label="Sign out" onClick={onSignOut}>{Icon.logout()}</button>
        </div>
      </aside>

      <main className="main">
        {route.view !== 'chat' && (
          <header className="main-head">
            <div>
              <h2 className="view-title">{meta.title}</h2>
              <p className="view-sub">{sub}</p>
            </div>
          </header>
        )}

        <div className="view active" id={`view-${route.view}`} key={route.view + route.param}>
          {route.view === 'dashboard' && <Dashboard ctx={ctx} />}
          {route.view === 'chat' && <Chat ctx={ctx} chatId={route.param} />}
          {route.view === 'history' && <History ctx={ctx} />}
          {route.view === 'feedback' && <Feedback ctx={ctx} />}
          {route.view === 'newrag' && <Library ctx={ctx} />}
          {route.view === 'settings' && <Settings ctx={ctx} />}
          {route.view === 'commands' && <Commands ctx={ctx} />}
          {route.view === 'users' && <Users ctx={ctx} />}
        </div>
      </main>
    </section>
  );
}
