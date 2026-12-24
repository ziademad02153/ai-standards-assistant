import { Component } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/google-sans-flex';
import '@fontsource-variable/geist';
import '@fontsource-variable/geist-mono';
import './style.css';
import App from './App.jsx';
import { UIProvider } from './components/UI.jsx';

// If a page ever fails, show a clear message with a way back instead of a blank screen.
class ErrorBoundary extends Component {
  constructor(props) { super(props); this.state = { failed: false }; }
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error) { console.error(error); }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="empty-state" style={{ minHeight: '100vh', justifyContent: 'center' }}>
        <h3>Something went wrong on this page.</h3>
        <p>Your data is safe. Reload the page to continue.</p>
        <button className="btn btn-primary" onClick={() => { window.location.hash = ''; window.location.reload(); }}>Reload</button>
      </div>
    );
  }
}

createRoot(document.getElementById('root')).render(
  <ErrorBoundary>
    <UIProvider>
      <App />
    </UIProvider>
  </ErrorBoundary>,
);
