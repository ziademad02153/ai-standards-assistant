import { useEffect, useState } from 'react';
import { clearSession, loadSession, saveSession, setSessionExpiredHandler } from './lib/api.js';
import Landing from './pages/Landing.jsx';
import Login from './pages/Login.jsx';
import Shell from './pages/Shell.jsx';

// Three screens: the public landing page, sign-in, and the signed-in app.
export default function App() {
  const [session, setSession] = useState(loadSession);
  const [screen, setScreen] = useState(() => (loadSession() ? 'app' : 'landing'));
  const [loginMessage, setLoginMessage] = useState('');

  useEffect(() => {
    setSessionExpiredHandler((message) => {
      clearSession();
      setSession(null);
      setLoginMessage(message);
      setScreen('login');
    });
  }, []);

  useEffect(() => { document.body.classList.toggle('app-active', screen === 'app'); }, [screen]);

  const signedIn = (token, user) => {
    saveSession(token, user);
    setSession({ token, user });
    setLoginMessage('');
    setScreen('app');
  };
  const signOut = () => {
    clearSession();
    setSession(null);
    window.location.hash = '';
    setScreen('landing');
  };

  if (screen === 'app' && session) return <Shell user={session.user} onSignOut={signOut} />;
  if (screen === 'login') return <Login message={loginMessage} onSignedIn={signedIn} />;
  return <Landing onSignIn={() => { setLoginMessage(''); setScreen('login'); }} />;
}
