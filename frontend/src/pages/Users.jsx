import { useCallback, useEffect, useState } from 'react';
import { api, roleLabel, saveSession } from '../lib/api.js';
import { fmtDate } from '../lib/format.js';
import { EmptyState, useUI } from '../components/UI.jsx';

const PERMISSIONS = [
  { key: 'update_rag', label: 'UPDATE' },
  { key: 'add_rag', label: 'ADD' },
  { key: 'remove_rag', label: 'REMOVE' },
];
const defaultPermissions = (role) => {
  const on = role === 'admin' || role === 'super_admin';
  return { update_rag: on, add_rag: on, remove_rag: on };
};
function normalize(raw) {
  let p = raw;
  if (typeof raw === 'string') { try { p = JSON.parse(raw); } catch { p = null; } }
  if (!p || typeof p !== 'object') return defaultPermissions('user');
  return { update_rag: !!p.update_rag, add_rag: !!p.add_rag, remove_rag: !!p.remove_rag };
}

const MIN_PASSWORD = 8;

export default function Users({ ctx }) {
  const { toast, confirm, ask } = useUI();
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const [defaultPassword, setDefaultPassword] = useState(false);
  const [form, setForm] = useState({ username: '', password: '', role: 'user' });

  const load = useCallback(() => {
    api('/api/admin/users').then((d) => { setItems(d.items || []); setDefaultPassword(!!d.default_password); }).catch((err) => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  const create = async () => {
    const username = form.username.trim();
    if (!username || !form.password) { toast('Enter username and password first', 'error'); return; }
    if (form.password.length < MIN_PASSWORD) { toast(`Password must be at least ${MIN_PASSWORD} characters`, 'error'); return; }
    try {
      await api('/api/admin/users', { method: 'POST', body: { username, password: form.password, role: form.role, permissions: defaultPermissions(form.role) } });
      toast(`${form.role === 'admin' ? 'Admin' : 'User'} created`);
      setForm({ username: '', password: '', role: 'user' });
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  const changeRole = async (u) => {
    const options = [{ value: 'user', label: 'User' }, { value: 'admin', label: 'Admin' }];
    if (u.role === 'super_admin') options.push({ value: 'super_admin', label: 'Super Admin' });
    const role = await ask(`Change role for "${u.username}"`, { label: 'Role', value: u.role, options });
    if (!role || role === u.role) return;
    try {
      await api(`/api/admin/users/${u.id}/role`, { method: 'PATCH', body: { role } });
      toast('Role updated');
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  const resetPassword = async (u) => {
    const password = await ask(`Reset password for "${u.username}"`, { label: `New password (at least ${MIN_PASSWORD} characters)`, value: '' });
    if (password === null) return;
    if (password.length < MIN_PASSWORD) { toast(`Password must be at least ${MIN_PASSWORD} characters`, 'error'); return; }
    try {
      const res = await api(`/api/admin/users/${u.id}/password`, { method: 'PATCH', body: { password } });
      if (res.token) saveSession(res.token, ctx.user);  // your own password: this session continues, the others end
      toast(`Password updated for ${u.username}`);
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  const remove = async (u) => {
    if (!(await confirm('Delete user', `Delete the account "${u.username}" and all its chats? This cannot be undone.`, { confirmLabel: 'Delete' }))) return;
    try {
      await api(`/api/admin/users/${u.id}`, { method: 'DELETE' });
      toast('User deleted');
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  const togglePermission = async (u, key, value) => {
    try {
      await api(`/api/admin/users/${u.id}/permissions`, { method: 'PATCH', body: { permissions: { ...normalize(u.permissions), [key]: value } } });
      toast(`Permissions updated for ${u.username}`);
      load();
    } catch (err) { toast(err.message, 'error'); }
  };

  return (
    <>
      <div className="settings-header">
        <h2>Users &amp; Admin Control</h2>
        <p>Create, update, and remove users and admins. The super admin can also set each admin's permissions.</p>
      </div>
      {defaultPassword && (
        <p className="notice" role="note">The main super admin account still has the password set at installation. Change it with its Password button below.</p>
      )}
      <div className="settings-grid">
        <div className="settings-card">
          <h4>Add new account</h4>
          <div className="tax-block">
            <div className="user-create-form">
              <input type="text" placeholder="Username" aria-label="Username" maxLength={60} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
              <input type="password" placeholder={`Password (at least ${MIN_PASSWORD} characters)`} aria-label="Password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
              <select aria-label="Role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="user">User</option>
                <option value="admin">Admin</option>
              </select>
              <button className="btn btn-primary btn-sm" type="button" onClick={create}>Add account</button>
            </div>
          </div>
        </div>

        {error && <EmptyState>{error}</EmptyState>}
        {items && items.map((u) => {
          const isAdmin = ['admin', 'super_admin'].includes(u.role);
          const isSelf = u.id === ctx.user.id;
          const perms = normalize(u.permissions);
          return (
            <div className="settings-card" key={u.id}>
              <h4>
                <span className="user-avatar">{u.username.charAt(0).toUpperCase()}</span>
                <span className="user-name">{u.username}</span>
                <span className={`user-role-badge ${isAdmin ? 'role-admin' : 'role-user'}`}>{roleLabel(u.role)}</span>
              </h4>
              <div className="tax-block" style={{ borderTop: '1px solid var(--border-color)', paddingTop: 14, marginTop: 8 }}>
                <div className="tax-add" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
                  <span className="field-label" style={{ fontSize: 11, color: 'var(--text-faint)' }}>ID {u.id} · {fmtDate(u.created_at)}</span>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button className="btn btn-ghost btn-sm" type="button" onClick={() => resetPassword(u)}>Password</button>
                    <button className="btn btn-ghost btn-sm" type="button" onClick={() => changeRole(u)}>Edit</button>
                    {!isSelf && <button className="btn btn-danger btn-sm" type="button" onClick={() => remove(u)}>Delete</button>}
                  </div>
                </div>
              </div>
              {isAdmin && u.role !== 'super_admin' && (
                <div className="tax-block">
                  <span className="field-label">Permissions</span>
                  <div className="perm-grid">
                    {PERMISSIONS.map((p) => (
                      <label className="perm-item" key={p.key}>
                        <input type="checkbox" checked={perms[p.key]} onChange={(e) => togglePermission(u, p.key, e.target.checked)} />
                        <span>{p.label}</span>
                      </label>
                    ))}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
      {items && !items.length && <div className="empty-state" style={{ marginTop: 14 }}>No users found.</div>}
    </>
  );
}
