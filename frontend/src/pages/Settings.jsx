import { useEffect, useState } from 'react';
import { api } from '../lib/api.js';
import { Icon } from '../components/Icons.jsx';
import { useUI } from '../components/UI.jsx';

const TYPES = [
  { key: 'country', label: 'Country', icon: Icon.globe },
  { key: 'category', label: 'Category', icon: Icon.folder },
  { key: 'subcategory', label: 'Sub Category', icon: Icon.list },
  { key: 'test', label: 'Test Type', icon: Icon.flask },
];

export default function Settings({ ctx }) {
  useEffect(() => { ctx.reloadTaxonomy().catch(() => {}); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <div className="settings-grid">
        {TYPES.map((t) => <TaxonomyCard key={t.key} type={t} items={ctx.taxonomy[t.key] || []} reload={ctx.reloadTaxonomy} />)}
      </div>
    </>
  );
}

function TaxonomyCard({ type, items, reload }) {
  const { toast, confirm } = useUI();
  const [name, setName] = useState('');

  const add = async () => {
    const value = name.trim();
    if (!value) { toast('Enter a name first', 'error'); return; }
    try {
      await api('/api/taxonomy', { method: 'POST', body: { type: type.key, name: value } });
      toast(`${type.label} "${value}" added`);
      setName('');
      reload();
    } catch (err) { toast(err.message, 'error'); }
  };
  const remove = async (item) => {
    if (!(await confirm('Remove item', `Remove "${item.name}" from ${type.label}?`, { confirmLabel: 'Remove' }))) return;
    try {
      await api('/api/taxonomy/' + item.id, { method: 'DELETE' });
      toast(`${type.label} "${item.name}" removed`);
      reload();
    } catch (err) { toast(err.message, 'error'); }
  };

  return (
    <div className="settings-card">
      <h4>{type.icon()}<span>{type.label}</span><span className="tax-count">{items.length}</span></h4>
      <div className="tax-block">
        <span className="tax-block-label">Add item</span>
        <div className="tax-add">
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} aria-label={`New ${type.label.toLowerCase()} name`} placeholder={`New ${type.label.toLowerCase()} name…`}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } }} />
          <button className="tax-add-btn" title="Add to list" aria-label={`Add ${type.label.toLowerCase()}`} onClick={add}>+</button>
        </div>
      </div>
      <div className="tax-block">
        <span className="tax-block-label">Current items</span>
        <div className="tax-chips">
          {items.length ? items.map((it) => (
            <span className="tax-chip" key={it.id}>
              {it.name}
              <button type="button" className="tax-chip-x" title={`Remove ${it.name}`} aria-label={`Remove ${it.name}`} onClick={() => remove(it)}>×</button>
            </span>
          )) : <span className="tax-empty">No items yet</span>}
        </div>
      </div>
    </div>
  );
}
