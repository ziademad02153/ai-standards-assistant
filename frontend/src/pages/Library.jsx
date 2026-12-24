import { useCallback, useEffect, useRef, useState } from 'react';
import { api, friendlyError, uploadWithProgress } from '../lib/api.js';
import { fmtDuration, fmtSize } from '../lib/format.js';
import { Icon } from '../components/Icons.jsx';
import { CheckList, EmptyState, Select, useUI } from '../components/UI.jsx';

const SECTIONS = [
  { id: 'nr-params', label: 'Parameters' },
  { id: 'nr-upload', label: 'Upload PDFs' },
  { id: 'nr-docs', label: 'Documents' },
];
const EMPTY_SEL = { countries: [], category: '', subcategory: '', tests: [] };
const complete = (s) => !!(s.countries.length && s.category && s.subcategory && s.tests.length);

// A file is listed when it fits every choice made so far: with a complete selection it must be for
// this product, valid in at least one ticked country and cover at least one ticked test.
function matches(f, s) {
  const countries = f.countries || [], tests = f.tests || [];
  return (!s.countries.length || s.countries.some((c) => countries.includes(c)))
    && (!s.category || f.category === s.category)
    && (!s.subcategory || f.subcategory === s.subcategory)
    && (!s.tests.length || s.tests.some((t) => tests.includes(t)));
}

// One line about an indexing job: what it is reading, how far, how long it has run and how long is left.
function jobText(snap) {
  const parts = [snap.label];
  if (snap.total && snap.stage !== 'queued') parts.push(`${snap.done}/${snap.total}${snap.stage === 'extract' ? ' pages' : snap.stage === 'embed' ? ' clauses' : ''}`);
  parts.push(`${fmtDuration(snap.elapsed)} elapsed`);
  if (snap.eta) parts.push(`~${fmtDuration(snap.eta)} left`);
  return parts.join(' · ');
}

function Progress({ bar }) {
  if (!bar) return null;
  const pct = Math.max(0, Math.min(100, bar.pct || 0));
  return (
    <div className={`progress-card ${bar.mode}`}>
      <div className="progress-head"><strong>{bar.title}</strong><span>{Math.round(pct)}%</span></div>
      <div className="progress-track"><div className="progress-fill" style={{ width: `${pct}%` }}></div></div>
      <div className="progress-sub">{bar.sub}</div>
    </div>
  );
}

export default function Library({ ctx }) {
  const { toast, confirm } = useUI();
  const { taxonomy } = ctx;
  // Switches set by the super admin; the server enforces them, the page only shows what is possible.
  const may = (key) => ctx.user.permissions?.[key] !== false;
  const noRight = 'Your account does not have this permission. Ask the super admin.';
  const [sel, setSel] = useState(EMPTY_SEL);
  const [files, setFiles] = useState(null);
  const [error, setError] = useState('');
  const [upBar, setUpBar] = useState(null);
  const [ingestBar, setIngestBar] = useState(null);
  const [indexing, setIndexing] = useState('');
  const [busyRow, setBusyRow] = useState(null);
  const [scopeFile, setScopeFile] = useState(null);
  const [active, setActive] = useState('nr-params');
  const [drag, setDrag] = useState(false);
  const contentRef = useRef(null);
  const fileRef = useRef(null);

  const loadFiles = useCallback(async () => {
    try { setFiles((await api('/api/files')).files); setError(''); } catch (err) { setError(err.message); }
  }, []);
  useEffect(() => { loadFiles(); }, [loadFiles]);

  // Indexing runs on the server, so it goes on when this page is closed. Every document that is being
  // indexed shows its own progress in the list, also after a reload or when the page is opened again.
  const [jobs, setJobs] = useState({});
  const wasRunning = useRef(false);
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const { jobs: list } = await api('/api/jobs');
        if (!alive) return;
        const map = {};
        list.forEach((j) => { if (j.state === 'queued' || j.state === 'running') map[j.file_id] = j; });
        const running = Object.keys(map).length > 0;
        if (wasRunning.current && !running) loadFiles();  // something just finished
        wasRunning.current = running;
        setJobs(map);
      } catch { /* the next tick tries again */ }
    };
    tick();
    const t = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(t); };
  }, [loadFiles]);

  const set = (patch) => setSel((s) => ({ ...s, ...patch }));
  const jumpTo = (id) => {
    const el = document.getElementById(id), box = contentRef.current;
    if (el && box) box.scrollTo({ top: el.offsetTop - 8, behavior: 'smooth' });
  };
  const onScroll = () => {
    const box = contentRef.current;
    if (!box) return;
    const mid = box.scrollTop + box.clientHeight * 0.3;
    let current = SECTIONS[0].id;
    SECTIONS.forEach(({ id }) => { const el = document.getElementById(id); if (el && el.offsetTop <= mid) current = id; });
    setActive(current);
  };
  const needSelection = (msg) => { toast(msg, 'error'); jumpTo('nr-params'); };

  // ---- upload ----
  const upload = async (list) => {
    if (!may('add_rag')) { toast(noRight, 'error'); return; }
    const pdfs = Array.from(list).filter((f) => f.name.toLowerCase().endsWith('.pdf'));
    if (!pdfs.length) { toast('Only PDF files are supported', 'error'); return; }
    if (!complete(sel)) { needSelection('Select at least one country, the category, sub category and at least one test type first — section 1'); return; }
    const form = new FormData();
    pdfs.forEach((f) => form.append('files', f));
    form.append('country', JSON.stringify(sel.countries));
    form.append('category', sel.category);
    form.append('subcategory', sel.subcategory);
    form.append('test', JSON.stringify(sel.tests));
    const total = pdfs.reduce((n, f) => n + f.size, 0);
    const label = pdfs.length === 1 ? pdfs[0].name : `${pdfs.length} PDFs`;
    const left = Array.from(list).filter((f) => !pdfs.includes(f)).map((f) => f.name);
    setUpBar({ title: `Uploading ${label}`, pct: 0, sub: `0 / ${fmtSize(total)}`, mode: 'running' });
    try {
      const res = await uploadWithProgress('/api/files/upload', form, (loaded, all) =>
        setUpBar({ title: `Uploading ${label}`, pct: all ? (loaded / all) * 100 : 0, sub: `${fmtSize(loaded)} / ${fmtSize(all)}`, mode: 'running' }));
      setUpBar({ title: `Uploaded ${label}`, pct: 100, sub: 'Saved on the server. Click “Index documents” to make it searchable.', mode: 'done' });
      toast(`Uploaded ${res.count} PDF${res.count > 1 ? 's' : ''} — click Index documents`);
      if (res.duplicates?.length) toast(`Skipped (already uploaded for this selection): ${res.duplicates.map((d) => d.filename).join(', ')}`, 'info');
      const skipped = [...left.map((n) => `${n} (not a PDF)`), ...(res.skipped || []).map((d) => `${d.filename} (${d.reason})`)];
      if (skipped.length) toast(`Not uploaded: ${skipped.join(', ')}`, 'error');
      loadFiles();
    } catch (err) {
      setUpBar({ title: 'Upload failed', pct: 100, sub: err.message, mode: 'error' });
      toast(err.message, 'error');
    }
    if (fileRef.current) fileRef.current.value = '';
  };

  // ---- indexing: start (or attach to) a job and follow it until it finishes ----
  const runIndexJob = async (file, { reindex = false, position = '' } = {}) => {
    let snap = await api(`/api/files/${file.id}/${reindex ? 'reindex' : 'ingest'}`, { method: 'POST' });
    while (snap.state === 'queued' || snap.state === 'running') {
      const parts = [snap.label];
      if (snap.total && snap.stage !== 'queued') parts.push(`${snap.done}/${snap.total}${snap.stage === 'extract' ? ' pages' : snap.stage === 'embed' ? ' clauses' : ''}`);
      parts.push(`${fmtDuration(snap.elapsed)} elapsed`);
      if (snap.eta) parts.push(`~${fmtDuration(snap.eta)} left`);
      setIngestBar({ title: `${reindex ? 'Reindexing' : 'Indexing'} ${position}${file.filename}`, pct: snap.percent || 0, sub: parts.join(' · '), mode: 'running' });
      await new Promise((r) => setTimeout(r, 1000));
      snap = await api(`/api/files/${file.id}/progress`);
      if (snap.state === 'idle') throw new Error('Indexing job was lost (server restarted?)');
    }
    if (snap.state === 'error') {
      setIngestBar({ title: `Failed: ${file.filename}`, pct: snap.percent || 0, sub: friendlyError(snap.error || 'Unknown error'), mode: 'error' });
      throw new Error(friendlyError(snap.error || 'Indexing failed'));
    }
    const t = snap.timings || {};
    const detail = Object.keys(t).length ? ` (read ${fmtDuration(t.extract)}, index ${fmtDuration(t.embed)})` : '';
    setIngestBar({ title: `Indexed ${file.filename}`, pct: 100, sub: `${snap.clauses || 0} clauses in ${fmtDuration(snap.elapsed)}${detail}${(snap.pages_empty || []).length ? ` · ${snap.pages_empty.length} page(s) not read — press Reindex` : ''}`, mode: 'done' });
    return snap;
  };

  const indexPending = async () => {
    if (!complete(sel)) { needSelection('Select country, category, sub category and at least one test type first — section 1'); return; }
    setIndexing('Indexing…');
    try {
      const all = (await api('/api/files')).files;
      const pending = all.filter((f) => matches(f, sel) && !f.ingested);
      if (!pending.length) { toast('No pending PDFs for this selection', 'info'); return; }
      let clauses = 0, ok = 0, failed = 0;
      for (const f of pending) {
        const n = ok + failed + 1;
        setIndexing(`Indexing ${n}/${pending.length}…`);
        try {
          clauses += (await runIndexJob(f, { position: pending.length > 1 ? `(${n}/${pending.length}) ` : '' })).clauses || 0;
          ok++;
        } catch (err) {
          failed++;
          toast(`Failed to index "${f.filename}": ${err.message}`, 'error');
        }
      }
      if (ok) toast(`Indexed ${ok} document${ok > 1 ? 's' : ''} · ${clauses} clauses total`);
      else if (failed) toast('Indexing failed', 'error');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setIndexing('');
      loadFiles();
    }
  };

  const reindex = async (f) => {
    if (!(await confirm('Reindex document', `Read "${f.filename}" again and rebuild its index?`, { confirmLabel: 'Reindex', danger: false }))) return;
    setBusyRow(f.id);
    try { toast(`Reindexed — ${(await runIndexJob(f, { reindex: true })).clauses} clauses`); } catch (err) { toast(err.message, 'error'); }
    setBusyRow(null);
    loadFiles();
  };

  const remove = async (f) => {
    if (!(await confirm('Delete document', `Remove "${f.filename}" and all its indexed clauses? Engineers will no longer get answers from it. This cannot be undone.`, { confirmLabel: 'Delete' }))) return;
    setBusyRow(f.id);
    try { await api(`/api/files/${f.id}`, { method: 'DELETE' }); toast('Document deleted'); } catch (err) { toast(err.message, 'error'); }
    setBusyRow(null);
    loadFiles();
  };

  const isComplete = complete(sel);
  const anyChosen = sel.countries.length || sel.category || sel.subcategory || sel.tests.length;
  const shown = (files || []).filter((f) => matches(f, sel));
  const taxSelect = (key, value, onChange) => (
    <Select value={value} onChange={onChange}>
      <option value="">Select {key}</option>
      {(taxonomy[key] || []).map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
    </Select>
  );

  return (
    <div className="nr-layout">
      <aside className="nr-side glass">
        <div className="nr-side-title">Standards Library</div>
        <nav className="nr-nav">
          {SECTIONS.map((s, i) => (
            <button key={s.id} className={`nr-nav-item${active === s.id ? ' active' : ''}`} onClick={() => jumpTo(s.id)}>
              <span className="nr-step">{i + 1}</span><span>{s.label}</span>
            </button>
          ))}
        </nav>
        <div className="nr-scroll-btns">
          <button className="nr-scroll-btn" title="Scroll up" aria-label="Scroll up" onClick={() => contentRef.current?.scrollBy({ top: -contentRef.current.clientHeight * 0.85, behavior: 'smooth' })}>{Icon.chevronUp()}</button>
          <button className="nr-scroll-btn" title="Scroll down" aria-label="Scroll down" onClick={() => contentRef.current?.scrollBy({ top: contentRef.current.clientHeight * 0.85, behavior: 'smooth' })}>{Icon.chevronDown()}</button>
        </div>
      </aside>

      <div className="nr-content" ref={contentRef} onScroll={onScroll}>
        <section className="nr-section" id="nr-params">
          <h3 className="nr-section-title">1 · Selection Parameters</h3>
          <div className="param-panel glass">
            <div className="param-grid">
              <div className="field field-tests">
                <span className="field-label">Countries <small>(tick every country this edition is valid in)</small></span>
                <CheckList items={taxonomy.country || []} selected={sel.countries} onChange={(v) => set({ countries: v })} emptyText="No countries yet — add them in Settings." />
              </div>
              <label className="field"><span className="field-label">Category</span>{taxSelect('category', sel.category, (v) => set({ category: v }))}</label>
              <label className="field"><span className="field-label">Sub Category</span>{taxSelect('subcategory', sel.subcategory, (v) => set({ subcategory: v }))}</label>
              <div className="field field-tests">
                <span className="field-label">Test Types <small>(tick every test this standard covers)</small></span>
                <CheckList items={taxonomy.test || []} selected={sel.tests} onChange={(v) => set({ tests: v })} emptyText="No test types yet — add them in Settings." />
              </div>
            </div>
          </div>
        </section>

        <section className="nr-section" id="nr-upload">
          <h3 className="nr-section-title">2 · Upload</h3>
          <div className={`upload-zone glass${drag ? ' dragover' : ''}`}
            onClick={() => fileRef.current?.click()}
            onDragEnter={(e) => { e.preventDefault(); setDrag(true); }}
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
            onDragLeave={(e) => { e.preventDefault(); setDrag(false); }}
            onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); }}>
            <input ref={fileRef} type="file" accept="application/pdf" multiple hidden onChange={(e) => e.target.files.length && upload(e.target.files)} />
            <div className="upload-inner">
              <div className="upload-icon">{Icon.upload()}</div>
              <h4>Drop standards PDF(s) here</h4>
              <p>Add one or many PDFs — clauses are detected and indexed automatically</p>
              <button className="btn btn-ghost" type="button" onClick={(e) => { e.stopPropagation(); fileRef.current?.click(); }}>Browse files</button>
            </div>
          </div>
          <Progress bar={upBar} />
          <Progress bar={ingestBar} />
          <div className="nr-actions">
            <button className="btn btn-primary btn-glow" onClick={indexPending} disabled={!!indexing || !may('add_rag')} title={may('add_rag') ? undefined : noRight}>
              {Icon.index()}<span>{indexing || 'Index documents'}</span>
            </button>
          </div>
        </section>

        <section className="nr-section" id="nr-docs">
          <h3 className="nr-section-title">3 · Documents</h3>
          <div className="files-table glass">
            {error ? <EmptyState>{error}</EmptyState>
              : !files ? <EmptyState>Loading documents…</EmptyState>
                : !shown.length ? <EmptyState>No documents match this selection yet. Upload PDFs above, then click Index documents.</EmptyState>
                  : (
                    <>
                      <div className="files-head">
                        <h4>{isComplete ? 'Documents in this selection' : anyChosen ? 'Documents matching the choices above' : 'All documents in the library'}</h4>
                        <span className="files-count">{shown.length} document{shown.length > 1 ? 's' : ''}</span>
                      </div>
                      {shown.map((f) => {
                        const scoped = (f.countries || []).length && f.category && f.subcategory && (f.tests || []).length;
                        const chips = [...(f.countries || []), f.category, f.subcategory, ...(f.tests || [])].filter(Boolean);
                        return (
                          <div className={`file-row${scoped ? '' : ' unscoped-row'}`} key={f.id}>
                            <div className="file-ico">{Icon.docPlain()}</div>
                            <div className="file-info">
                              <strong>{f.filename}</strong>
                              <div className="file-sel">
                                {chips.length ? chips.map((t, i) => <span className="chip" key={i}>{t}</span>) : <span className="chip warn">Unscoped — invisible to users</span>}
                              </div>
                              <span className="file-meta">{fmtSize(f.size)} · {f.clauses || 0} clauses{f.pages_total ? ` · ${f.pages_total - (f.pages_empty || []).length}/${f.pages_total} pages read` : ''}</span>
                              {f.ingested && (f.pages_empty || []).length > 0 && (
                                <span className="chip warn" title="These pages gave no readable text (failed OCR or blank). Press Reindex to retry them.">
                                  {f.pages_empty.length} page{f.pages_empty.length > 1 ? 's' : ''} not read: {f.pages_empty.slice(0, 12).join(', ')}{f.pages_empty.length > 12 ? '…' : ''} — press Reindex
                                </span>
                              )}
                              {jobs[f.id] && (
                                <div className="file-progress">
                                  <div className="progress-track"><div className="progress-fill" style={{ width: `${Math.max(2, Math.min(100, jobs[f.id].percent || 0))}%` }}></div></div>
                                  <span>{Math.round(jobs[f.id].percent || 0)}% · {jobText(jobs[f.id])}</span>
                                </div>
                              )}
                            </div>
                            <span className={`badge ${jobs[f.id] ? 'run' : f.ingested ? 'ok' : 'pending'}`}>{jobs[f.id] ? 'Indexing…' : f.ingested ? 'Indexed' : 'Pending'}</span>
                            <div className="file-actions">
                              <button className={`btn ${scoped ? 'btn-ghost' : 'btn-primary'} btn-sm`} title={may('update_rag') ? "Assign or change this document's selection" : noRight} disabled={!may('update_rag')} onClick={() => setScopeFile(f)}>{scoped ? 'Scope' : 'Set Scope'}</button>
                              <button className="btn btn-ghost btn-sm" title={may('update_rag') ? 'Read the PDF again and rebuild its index' : noRight} disabled={busyRow === f.id || !!jobs[f.id] || !may('update_rag')} onClick={() => reindex(f)}>Reindex</button>
                              <button className="btn btn-danger btn-sm" title={may('remove_rag') ? 'Delete this document' : noRight} disabled={busyRow === f.id || !!jobs[f.id] || !may('remove_rag')} onClick={() => remove(f)}>Delete</button>
                            </div>
                          </div>
                        );
                      })}
                    </>
                  )}
          </div>
        </section>
      </div>

      {scopeFile && <ScopeModal file={scopeFile} taxonomy={taxonomy} onClose={() => setScopeFile(null)} onSaved={() => { setScopeFile(null); loadFiles(); }} />}
    </div>
  );
}

// Which country / category / sub category / tests a document answers for.
function ScopeModal({ file, taxonomy, onClose, onSaved }) {
  const { toast } = useUI();
  const [s, setS] = useState({ countries: file.countries || [], category: file.category || '', subcategory: file.subcategory || '', tests: file.tests || [] });
  const [saving, setSaving] = useState(false);
  const save = async () => {
    if (!complete(s)) { toast('Select at least one country, the category, sub category and at least one test type', 'error'); return; }
    setSaving(true);
    try {
      const res = await api(`/api/files/${file.id}/scope`, { method: 'POST', body: s });
      toast(`Scope saved — ${res.updated} clauses now visible to this selection`);
      onSaved();
    } catch (err) { toast(err.message, 'error'); setSaving(false); }
  };
  const sel = (key, value, onChange) => (
    <Select value={value} onChange={onChange}>
      <option value="">Select</option>
      {(taxonomy[key] || []).map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
    </Select>
  );
  return (
    <div className="modal-backdrop active" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal glass scope-modal">
        <h3>Assign selection</h3>
        <p className="scope-sub">{file.filename}</p>
        <div className="scope-grid">
          <div className="field field-tests">
            <span className="field-label">Countries <small>(tick every country this edition is valid in)</small></span>
            <CheckList items={taxonomy.country || []} selected={s.countries} onChange={(v) => setS({ ...s, countries: v })} emptyText="No countries yet — add them in Settings." />
          </div>
          <label className="field"><span className="field-label">Category</span>{sel('category', s.category, (v) => setS({ ...s, category: v }))}</label>
          <label className="field"><span className="field-label">Sub Category</span>{sel('subcategory', s.subcategory, (v) => setS({ ...s, subcategory: v }))}</label>
          <div className="field field-tests">
            <span className="field-label">Test Types <small>(tick every test this standard covers)</small></span>
            <CheckList items={taxonomy.test || []} selected={s.tests} onChange={(v) => setS({ ...s, tests: v })} emptyText="No test types yet — add them in Settings." />
          </div>
        </div>
        <div className="modal-actions">
          <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" onClick={save} disabled={saving}>Save scope</button>
        </div>
      </div>
    </div>
  );
}
