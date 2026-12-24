// Plain line icons (no emoji anywhere in the UI).
const S = { stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round' };
const svg = (size, children) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">{children}</svg>
);

export const Icon = {
  arrowRight: (n = 18) => svg(n, <path d="M5 12h14M13 6l6 6-6 6" {...S} />),
  arrowLeft: (n = 16) => svg(n, <path d="M19 12H5M11 18l-6-6 6-6" {...S} />),
  check: (n = 16) => svg(n, <path d="M20 6 9 17l-5-5" {...S} strokeWidth={2.5} />),
  dashboard: (n = 18) => svg(n, <>
    <rect x="3" y="3" width="7" height="7" rx="1.5" {...S} /><rect x="14" y="3" width="7" height="7" rx="1.5" {...S} />
    <rect x="3" y="14" width="7" height="7" rx="1.5" {...S} /><rect x="14" y="14" width="7" height="7" rx="1.5" {...S} /></>),
  history: (n = 18) => svg(n, <><path d="M12 8v4l3 2" {...S} /><circle cx="12" cy="12" r="9" {...S} /></>),
  feedback: (n = 18) => svg(n, <><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" {...S} /><path d="M8 8h8M8 12h5" {...S} /></>),
  chat: (n = 20) => svg(n, <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" {...S} />),
  plus: (n = 18) => svg(n, <path d="M12 5v14M5 12h14" {...S} />),
  settings: (n = 18) => svg(n, <><circle cx="12" cy="12" r="3" {...S} /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" {...S} strokeLinecap={undefined} strokeLinejoin={undefined} /></>),
  commands: (n = 18) => svg(n, <><path d="M4 5h16M4 12h16M4 19h10" {...S} /><path d="m18 16 3 3-3 3" {...S} /></>),
  users: (n = 18) => svg(n, <><path d="M16 19v-1a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v1" {...S} /><circle cx="10" cy="7" r="3" {...S} /><path d="M20 19v-1a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" {...S} /></>),
  logout: (n = 18) => svg(n, <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" {...S} />),
  play: (n = 18) => svg(n, <path d="M5 3l14 9-14 9V3z" fill="currentColor" />),
  doc: (n = 22) => svg(n, <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" {...S} /><path d="M14 2v6h6M9 15h6M9 11h6" {...S} /></>),
  docPlain: (n = 20) => svg(n, <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" {...S} /><path d="M14 2v6h6" {...S} /></>),
  book: (n = 22) => svg(n, <><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" {...S} /><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" {...S} /></>),
  pencil: (n = 16) => svg(n, <><path d="M4 20h4l10.5-10.5a2.1 2.1 0 1 0-3-3L5 17v3z" {...S} /><path d="M13.5 6.5l4 4" {...S} /></>),
  pdf: (n = 16) => svg(n, <><path d="M14 2H7a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" {...S} /><path d="M14 2v6h6M9 13h6M9 17h6" {...S} /></>),
  sheet: (n = 16) => svg(n, <><path d="M14 3h5v18h-5M5 3h9v18H5z" {...S} /><path d="M8 8h3M8 12h3M8 16h3" {...S} /></>),
  send: (n = 20) => svg(n, <path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z" {...S} />),
  upload: (n = 30) => svg(n, <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12" {...S} />),
  index: (n = 18) => svg(n, <><path d="M12 2v6m0 0l3-3m-3 3L9 5M5 12H3m2 6H3m14 0h2m-2-6h2" {...S} /><rect x="5" y="10" width="14" height="10" rx="2" {...S} /></>),
  chevronUp: (n = 16) => svg(n, <path d="M18 15l-6-6-6 6" {...S} strokeWidth={2.5} />),
  chevronDown: (n = 16) => svg(n, <path d="M6 9l6 6 6-6" {...S} strokeWidth={2.5} />),
  trash: (n = 14) => svg(n, <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" {...S} />),
  pillDoc: () => <svg className="pill-ico" width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" {...S} /><path d="M14 2v6h6" {...S} /></svg>,
  pillFigure: () => <svg className="pill-ico" width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" {...S} /><path d="M3 16l5-5 4 4 3-3 6 6" {...S} /></svg>,
  success: () => svg(16, <><circle cx="12" cy="12" r="9" {...S} /><path d="M8 12.5l2.5 2.5L16 9.5" {...S} /></>),
  error: () => svg(16, <><circle cx="12" cy="12" r="9" {...S} /><path d="M12 7.5v5.5M12 16.5v.01" {...S} /></>),
  info: () => svg(16, <><circle cx="12" cy="12" r="9" {...S} /><path d="M12 11v5.5M12 7.5v.01" {...S} /></>),
  globe: () => svg(18, <><circle cx="12" cy="12" r="9" {...S} /><path d="M3 12h18M12 3c2.5 2.6 2.5 15.4 0 18M12 3c-2.5 2.6-2.5 15.4 0 18" {...S} /></>),
  folder: () => svg(18, <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" {...S} />),
  list: () => svg(18, <path d="M4 6h16M4 12h10M4 18h7" {...S} />),
  flask: () => svg(18, <path d="M9 2h6M10 2v6l-4 8a4 4 0 0 0 3.6 6h4.8A4 4 0 0 0 18 16l-4-8V2" {...S} />),
  link: () => svg(22, <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" {...S} />),
  shield: () => svg(22, <><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" {...S} /><path d="m9 12 2 2 4-4" {...S} /></>),
  docLines: () => svg(22, <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" {...S} /><path d="M14 2v6h6M9 13h6M9 17h6" {...S} /></>),
};
