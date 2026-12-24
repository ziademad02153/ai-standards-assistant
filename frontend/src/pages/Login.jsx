import { useState } from 'react';
import { api } from '../lib/api.js';
import { Icon } from '../components/Icons.jsx';

export default function Login({ message, onSignedIn }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(message || '');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const data = await api('/api/auth/login', { method: 'POST', body: { username: username.trim(), password } });
      setPassword('');
      onSignedIn(data.token, data.user);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <section id="authScreen" className="screen active">
      <div className="auth-layout">
        <aside className="auth-aside">
          <div className="lp-logo inverse"><img src="/logo.svg" alt="" width="32" height="32" /><span>RAGURA</span></div>
          <div className="auth-aside-body">
            <h2>Compliance answers you can trace back to the clause.</h2>
            <p>Ask about any limit, test or requirement in the standards your company works to.</p>
            <ul className="auth-points">
              <li><b>11.8</b>Every answer names the clauses it used.</li>
              <li><b>p. 38</b>Open the original page of the standard in one click.</li>
              <li><b>QA</b>Answers are checked against the clauses before you see them.</li>
            </ul>
          </div>
          <p className="auth-aside-foot">© 2027 PhotonX</p>
        </aside>

        <div className="auth-main">
          <div className="auth-wrap">
            <div className="auth-brand">
              <h1 className="brand-title">Sign in</h1>
              <p className="brand-sub">Sign in to your organization workspace.</p>
            </div>
            <form className="auth-form" autoComplete="off" onSubmit={submit}>
              <label className="field">
                <span className="field-label">Username</span>
                <input type="text" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Enter your username" autoComplete="username" required autoFocus />
              </label>
              <label className="field">
                <span className="field-label">Password</span>
                <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Enter your password" autoComplete="current-password" required />
              </label>
              <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
                <span>{busy ? 'Signing in…' : 'Sign in'}</span>{Icon.arrowRight()}
              </button>
              <p className="auth-error" role="alert">{error}</p>
            </form>
            <p className="auth-note">Need workspace access? Contact your organization administrator.</p>
          </div>
        </div>
      </div>
    </section>
  );
}
