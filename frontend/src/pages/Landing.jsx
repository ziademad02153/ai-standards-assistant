import { Icon } from '../components/Icons.jsx';
import PhotonField from '../components/PhotonField.jsx';

const STEPS = [
  { no: '01', title: 'Choose the scope', text: 'Pick the country, the product category, the product and the test. Only the standards that apply to that scope are searched.' },
  { no: '02', title: 'Ask in plain language', text: 'Write the question the way you would ask a colleague. Tables, limits and conditions come back in a clear answer.' },
  { no: '03', title: 'Check the clause', text: 'Every answer lists the clauses it used. Open the original page of the standard in one click and confirm it yourself.' },
];

export default function Landing({ onSignIn }) {
  // Subtle, architectural pointer tilt on hover only (max ±2.5deg)
  const tilt = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
    e.currentTarget.style.setProperty('--ry', `${x * 5}deg`);
    e.currentTarget.style.setProperty('--rx', `${-y * 4}deg`);
    e.currentTarget.style.setProperty('--lx', `${(x + .5) * 100}%`);
    e.currentTarget.style.setProperty('--ly', `${(y + .5) * 100}%`);
  };
  const untilt = (e) => { ['--ry', '--rx', '--lx', '--ly'].forEach((k) => e.currentTarget.style.removeProperty(k)); };
  const scrollTo = (id) => (e) => { e.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' }); };
  return (
    <section id="landingScreen" className="screen active">
      <header className="lp-nav">
        <div className="lp-container lp-nav-inner">
          <a className="lp-logo" href="#" aria-label="RAGURA home">
            <img src="/logo.svg" alt="" width="30" height="30" />
            <span>RAGURA</span>
          </a>
          <nav className="lp-nav-links" aria-label="Page sections">
            <a href="#lp-steps" onClick={scrollTo('lp-steps')}>How it works</a>
            <button className="btn btn-primary" onClick={onSignIn}>Sign in</button>
          </nav>
        </div>
      </header>

      <main>
        <section className="lp-hero">
          <PhotonField className="lp-field" center={[0.56, 0.48]} />
          <div className="lp-glow lp-glow-a" aria-hidden="true" />
          <div className="lp-glow lp-glow-b" aria-hidden="true" />
          <div className="lp-container lp-hero-inner">
            <div className="lp-hero-copy">
              <h1 className="lp-title">Answers on engineering standards, <em>traced to the clause.</em></h1>
              <p className="lp-lead">RAGURA reads the engineering standards your company works to — international, regional, or national — and answers in plain language. Every answer cites the exact clauses it relies on and opens the source page.</p>
              <div className="lp-cta">
                <button className="btn btn-primary btn-lg" onClick={onSignIn}>Sign in to RAGURA {Icon.arrowRight()}</button>
                <a className="btn-ghost btn btn-lg" href="#lp-steps" onClick={scrollTo('lp-steps')}>See how it works</a>
              </div>
            </div>

            <div className="lp-demo-stage" onPointerMove={tilt} onPointerLeave={untilt}>
              <figure className="lp-orb-card" aria-label="RAGURA Standards Verification Engine">
                <div className="lp-orb-halo" aria-hidden="true" />
                <div className="lp-orb-content">
                  <div className="lp-orb-title">RAGURA</div>
                  <p className="lp-orb-sub">Standards Verification Engine</p>
                  <div className="lp-orb-meta" aria-hidden="true">
                    <span>Scope</span>
                    <i />
                    <span>Clause</span>
                    <i />
                    <span>Source</span>
                  </div>
                </div>
              </figure>
            </div>
          </div>
        </section>

        <section className="lp-steps" id="lp-steps">
          <div className="lp-container">
            <div className="lp-section-head">
              <h2>From a question to the exact clause</h2>
              <p>Built for test engineers and the quality team, who check products against the standards of each export market.</p>
            </div>
            <div className="lp-step-row">
              {STEPS.map((s) => (
                <article className="lp-step" key={s.no}>
                  <span className="lp-step-no">{s.no}</span>
                  <h3>{s.title}</h3>
                  <p>{s.text}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section className="lp-close">
          <div className="lp-container lp-close-inner">
            <div>
              <h2>Verify standards faster, across every market.</h2>
              <p>Sign in to your workspace to query technical standards with clause-level traceability.</p>
            </div>
            <button className="btn btn-primary btn-lg" onClick={onSignIn}>Sign in to RAGURA {Icon.arrowRight()}</button>
          </div>
        </section>
      </main>

      <footer className="lp-footer">
        <div className="lp-container lp-footer-inner">
          <div className="lp-logo small"><img src="/logo.svg" alt="" width="22" height="22" /><span>RAGURA</span></div>
          <p>© 2027 PhotonX</p>
        </div>
      </footer>
    </section>
  );
}
