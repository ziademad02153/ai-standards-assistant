import { useCallback, useEffect, useRef, useState } from 'react';
import { api, friendlyError, token } from '../lib/api.js';
import { figuresToShow, plainQuestion, renderMarkdown, splitSources, withoutClauseLine } from '../lib/format.js';
import { chatExchanges, exportPdf } from '../lib/exports.js';
import { Figures } from '../components/Figures.jsx';
import { Icon } from '../components/Icons.jsx';
import { PageViewer, Sources } from '../components/Sources.jsx';
import { useUI } from '../components/UI.jsx';

// Real questions an engineer asks, per test type, so a new user sees at once what the assistant can do.
const EXAMPLE_QUESTIONS = {
  'Abnormal Operation': ['How is the locked-rotor test carried out and how long does it last?',
    'What temperature limits apply during the abnormal operation tests?',
    'List all the abnormal operation tests that apply to this product.'],
  Thermal: ['What are the temperature rise limits for the motor windings?',
    'Under what conditions is the heating test carried out?',
    'When is the heating test considered finished?'],
  'Ingress Protection': ['How is the spillage test carried out?',
    'How is the moisture resistance of the enclosure tested?',
    'Which tests must the product pass after the moisture tests?'],
  Marking: ['What information must be marked on the rating plate?',
    'What instructions must be supplied with the product?',
    'How is the durability of the marking tested?'],
  EMC: ['What are the conducted disturbance limits?',
    'Which immunity tests apply and at which test levels?',
    'How is the product operated during the EMC tests?'],
  'Energy Performance': ['What ambient conditions are used for the measurements?',
    'How is the energy consumption measured?',
    'Which measuring instruments and accuracies are required?'],
};
const DEFAULT_EXAMPLES = ['What are the requirements of this test?', 'How is this test carried out?', 'What are the pass/fail criteria?'];

const fmtSec = (n) => (n >= 60 ? `${Math.floor(n / 60)} min ${Math.round(n % 60)} s` : `${Math.round(n)} s`);

// The steps an answer went through, each with its seconds. Open while the answer is prepared.
function Steps({ steps, total }) {
  return (
    <ol className="steps">
      {steps.map((st, i) => (
        <li key={i} className={st.done ? 'done' : 'run'}>
          <span className="step-mark">{st.done ? Icon.check(13) : <i className="step-spin" />}</span>
          <span className="step-name">Step {i + 1} · {st.name}</span>
          <span className="step-sec">{fmtSec(st.seconds || 0)}</span>
        </li>
      ))}
      {total != null && <li className="steps-total"><span className="step-name">Total</span><span className="step-sec">{fmtSec(total)}</span></li>}
    </ol>
  );
}

// The clauses are listed under the answer with links to their pages, so the text does not list them again.
const answerText = (m) => (splitSources(m.sources || [], m.content).used.length ? withoutClauseLine(m.content) : m.content);

export default function Chat({ ctx, chatId }) {
  const { toast, ask } = useUI();
  const [chat, setChat] = useState(null);
  const [standards, setStandards] = useState([]);
  const [messages, setMessages] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [commands, setCommands] = useState([]);
  const [input, setInput] = useState('');
  const [job, setJob] = useState(null);
  const [offline, setOffline] = useState(false);
  const [openSteps, setOpenSteps] = useState({});
  const [allFigures, setAllFigures] = useState({});  // answers that show every figure; the report prints what is shown
  const [viewer, setViewer] = useState(null);
  const boxRef = useRef(null);
  const inputRef = useRef(null);

  const scopePath = (c) => (c ? `${c.country} › ${c.category} › ${c.subcategory} › ${c.test}` : '');

  useEffect(() => {
    let alive = true;
    api('/api/chats/' + chatId)
      .then((data) => {
        if (!alive) return;
        setChat(data.chat);
        setStandards(data.standards || []);
        setMessages(data.messages.map((m) => ({ role: m.role, content: m.content, sources: m.sources || null, steps: m.steps || [] })));
        setJob(data.job || null);  // an answer still being prepared (or failed): the page picks it up again
        setLoaded(true);
        ctx.setChatSub(scopePath(data.chat));
      })
      .catch((err) => { toast(err.message, 'error'); ctx.go('history'); });
    // Commands are optional: the side panel appears only when the admin has added some.
    api('/api/commands').then((d) => alive && setCommands(d.commands || [])).catch(() => {});
    return () => { alive = false; };
  }, [chatId]); // eslint-disable-line react-hooks/exhaustive-deps

  // To the end, but never past the last question: a long answer with drawings is read from its start.
  const scrollDown = () => requestAnimationFrame(() => {
    const box = boxRef.current;
    const last = box && [...box.querySelectorAll('.msg.user')].pop();
    if (box) box.scrollTop = last ? box.scrollTop + last.getBoundingClientRect().top - box.getBoundingClientRect().top - 28 : box.scrollHeight;
  });
  useEffect(() => { scrollDown(); }, [messages.length, loaded]);

  const busy = !!job && (job.status === 'running' || job.status === 'waiting');

  // Follow the job: it runs on the server, so a lost connection or a refreshed page only pauses the view.
  useEffect(() => {
    if (!busy) return undefined;
    let alive = true;
    const jobId = job.id;
    const poll = async () => {
      try {
        const { job: j } = await api('/api/jobs/' + jobId);
        if (!alive) return;
        setOffline(false);
        if (j.status === 'done') {
          const data = await api('/api/chats/' + chatId);
          if (!alive) return;
          setMessages(data.messages.map((m) => ({ role: m.role, content: m.content, sources: m.sources || null, steps: m.steps || [] })));
          setChat(data.chat);
          setJob(null);
        } else setJob(j);
      } catch (err) {
        if (alive && err.message !== 'Session expired') setOffline(true);
      }
    };
    const t = setInterval(poll, 1000);
    return () => { alive = false; clearInterval(t); };
  }, [busy, job?.id, chatId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { scrollDown(); }, [job?.steps?.length, job?.status]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 140) + 'px';
  }, [input]);

  // The AI server unloads its models after a few idle minutes. Loading them again takes about a minute, so it
  // starts with the first letter of a question, not when the question is sent.
  const warmedAt = useRef(0);
  const type = (text) => {
    setInput(text);
    if (text && Date.now() - warmedAt.current > 120000) {
      warmedAt.current = Date.now();
      api('/api/warm-up', { method: 'POST' }).catch(() => {});
    }
  };

  const send = useCallback(async (text) => {
    const question = (text ?? input).trim();
    if (!question || busy || !chat) return;
    setInput('');
    try {
      const { job: j } = await api(`/api/chats/${chat.id}/ask`, { method: 'POST', body: { question } });
      setMessages((list) => [...list, { role: 'user', content: question }]);
      setJob(j);
    } catch (err) {
      setInput(question);
      toast(friendlyError(err.message), 'error');
    }
  }, [input, busy, chat, toast]);

  const retry = async () => {
    try {
      const { job: j } = await api(`/api/jobs/${job.id}/retry`, { method: 'POST' });
      setJob(j);
    } catch (err) { toast(friendlyError(err.message), 'error'); }
  };

  const newChat = async () => {
    try {
      const c = await api('/api/chats', { method: 'POST', body: { country: chat.country, category: chat.category, subcategory: chat.subcategory, test: chat.test } });
      ctx.go('chat', c.id);
    } catch (err) { toast(err.message, 'error'); }
  };

  const rename = async () => {
    const next = await ask('Rename chat', { label: 'Chat name', value: chat.title || '' });
    if (next === null) return;
    const title = next.trim();
    if (!title) { toast('Chat title cannot be empty', 'error'); return; }
    try {
      const data = await api(`/api/chats/${chat.id}`, { method: 'PATCH', body: { title } });
      setChat({ ...chat, title: data.title });
      toast('Chat renamed');
    } catch (err) { toast(err.message, 'error'); }
  };

  const downloadExcel = async () => {
    try {
      const res = await fetch(`/api/chats/${chat.id}/export.xlsx`, { headers: { Authorization: `Bearer ${token()}` } });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Export failed');
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a');
      const base = (chat.title || 'chat').replace(/[^\p{L}\p{N}_-]+/gu, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'chat';
      a.href = url; a.download = `${base}_${new Date().toISOString().slice(0, 10)}.xlsx`;
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      toast('Excel file downloaded');
    } catch (err) { toast(err.message, 'error'); }
  };

  const doExport = (kind) => {
    const items = chatExchanges(messages, allFigures);
    if (!items.length) { toast('Nothing to export yet — ask a question first', 'error'); return; }
    if (kind === 'csv') { downloadExcel(); return; }
    exportPdf(chat, items, ctx.user.username).then((opened) => {
      if (opened) toast('Choose "Save as PDF" in the print window');
      else toast('Popup blocked — allow popups to export PDF', 'error');
    });
  };

  const onKeyDown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
  const avatar = ctx.user.username.charAt(0).toUpperCase();
  const examples = (chat && EXAMPLE_QUESTIONS[chat.test]) || DEFAULT_EXAMPLES;

  return (
    <div className="chat-shell glass">
      <div className="chat-topbar">
        <button className="btn-ghost chat-back" onClick={() => ctx.go('dashboard')} title="Back to Dashboard">{Icon.arrowLeft()}<span>Back</span></button>
        <div className="chat-scope" aria-label="Active scope" title={chat ? [chat.country, chat.category, chat.subcategory, chat.test].filter(Boolean).join(' › ') : undefined}>
          {chat && ['country', 'category', 'subcategory', 'test'].filter((k) => chat[k]).map((k) => <span className={`scope-pill scope-${k}`} key={k}>{chat[k]}</span>)}
        </div>
        <div className="chat-actions">
          <div className="chat-action-group">
            <button className="chat-tool-btn" title="Rename this chat" aria-label="Rename this chat" onClick={rename} disabled={!chat}>{Icon.pencil()}<span>Rename</span></button>
            <button className="chat-tool-btn" title="Export this chat as PDF" aria-label="Export this chat as PDF" onClick={() => doExport('pdf')} disabled={!chat}>{Icon.pdf()}<span>PDF</span></button>
            <button className="chat-tool-btn" title="Export this chat as Excel" aria-label="Export this chat as Excel" onClick={() => doExport('csv')} disabled={!chat}>{Icon.sheet()}<span>Excel</span></button>
          </div>
          <button className="btn btn-primary btn-sm chat-new-btn" onClick={newChat} disabled={!chat}>{Icon.plus(15)}<span>New</span></button>
        </div>
      </div>

      <div className={`chat-workspace${commands.length ? '' : ' no-commands'}`}>
        <div className="chat-conversation">
          <div className="chat-messages" ref={boxRef}>
            {loaded && messages.length === 0 && chat && (
              <div className="chat-empty">
                <img src="/logo.svg" alt="" className="chat-empty-logo" />
                <h3>Ask about {chat.subcategory} · {chat.test}</h3>
                {standards.length > 0 && <p>Answers come only from: <strong>{standards.join(', ')}</strong></p>}
                <p className="chat-empty-note">Each requirement is cited with its clause number. An answer usually takes about a minute.</p>
                <div className="suggestions">
                  {examples.map((q) => <button type="button" className="suggestion" key={q} onClick={() => send(q)}>{q}</button>)}
                </div>
              </div>
            )}
            {messages.map((m, i) => (
              <div className={`msg ${m.role}`} key={i}>
                <div className="msg-avatar">{m.role === 'assistant' ? <img src="/logo.svg" alt="RAGURA" /> : avatar}</div>
                <div className="msg-body">
                  {m.role === 'user' && <div className="msg-text" dangerouslySetInnerHTML={{ __html: plainQuestion(m.content) }} />}
                  {m.role === 'user' && messages[i + 1]?.steps?.length > 0 && (() => {
                    const st = messages[i + 1].steps;
                    const total = st.reduce((n, x) => n + (x.seconds || 0), 0);
                    return (
                      <div className="msg-steps">
                        <button type="button" className="steps-toggle" aria-expanded={!!openSteps[i]}
                          onClick={() => setOpenSteps((o) => ({ ...o, [i]: !o[i] }))}>
                          <span className={`chev${openSteps[i] ? ' open' : ''}`}>{Icon.chevronDown(13)}</span>
                          {openSteps[i] ? 'Hide steps' : 'Show steps'} · {st.length} steps · {fmtSec(total)}
                        </button>
                        {openSteps[i] && <Steps steps={st.map((x) => ({ ...x, done: true }))} total={total} />}
                      </div>
                    );
                  })()}
                  {m.role === 'assistant' && m.content && (
                    <div className="msg-text" dangerouslySetInnerHTML={{ __html: renderMarkdown(answerText(m)) }} />
                  )}
                  {m.role === 'assistant' && m.content && (
                    <Figures {...figuresToShow(m.sources, m.content, allFigures[i])} all={!!allFigures[i]} onOpen={setViewer}
                      onAll={() => setAllFigures((o) => ({ ...o, [i]: !o[i] }))} />
                  )}
                  {m.role === 'assistant' && m.content && <Sources sources={m.sources} answer={m.content} onOpen={setViewer} />}
                </div>
              </div>
            ))}
            {job && (
              <div className="msg assistant">
                <div className="msg-avatar"><img src="/logo.svg" alt="RAGURA" /></div>
                <div className="msg-body">
                  {job.status === 'error' ? (
                    <div className="msg-text">
                      <p>{friendlyError(job.error || 'The answer could not be prepared.')}</p>
                      <button type="button" className="btn btn-primary btn-sm" onClick={retry}>Try again</button>
                    </div>
                  ) : (
                    <div className="msg-text job-card">
                      <div className="job-head">
                        <span>{job.status === 'waiting' ? 'Waiting for the AI server' : 'Preparing the answer'}</span>
                        <span className="msg-status-time">{fmtSec(job.elapsed)}</span>
                        <span className="cursor"></span>
                      </div>
                      {job.status === 'waiting' && <p className="job-note">The AI server is busy or not reachable right now. The answer continues by itself as soon as it is back.</p>}
                      {offline && <p className="job-note">Connection to RAGURA lost. Reconnecting; your answer keeps running on the server.</p>}
                      <Steps steps={job.steps} />
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="chat-composer-wrap">
            <form className="chat-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
              <textarea ref={inputRef} rows={1} value={input} onChange={(e) => type(e.target.value)} onKeyDown={onKeyDown}
                placeholder="Ask a verification question…" aria-label="Your question" maxLength={4000} disabled={!chat} />
              <button type="submit" className="btn-send" title="Send" aria-label="Send" disabled={busy || !input.trim()}>{Icon.send()}</button>
            </form>
            <div className="chat-composer-hint">Press <kbd>Enter</kbd> to send · <kbd>Shift + Enter</kbd> for a new line</div>
          </div>
        </div>

        <aside className="chat-commands glass" aria-label="Prompt commands">
          <h3>Prompt Commands</h3>
          <p>Choose a prompt to place it in the message box.</p>
          <div className="chat-command-list">
            {commands.map((c) => (
              <button className="chat-command" type="button" key={c.id} onClick={() => { type(c.prompt); inputRef.current?.focus(); }}>{c.title}</button>
            ))}
          </div>
        </aside>
      </div>

      {viewer && <PageViewer source={viewer} onClose={() => setViewer(null)} />}
    </div>
  );
}
