// Calls to the Python server. The session (token + user) lives in localStorage under the same keys
// as the previous frontend, so a signed-in user stays signed in after the switch.
const TOKEN_KEY = 'px_token';
const USER_KEY = 'px_user';

let onExpired = () => {};
export function setSessionExpiredHandler(fn) { onExpired = fn; }

export function loadSession() {
  const token = localStorage.getItem(TOKEN_KEY);
  let user = null;
  try { user = JSON.parse(localStorage.getItem(USER_KEY) || 'null'); } catch { user = null; }
  return token && user ? { token, user } : null;
}
export function saveSession(token, user) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}
export const token = () => localStorage.getItem(TOKEN_KEY);

export async function api(path, { method = 'GET', body, form } = {}) {
  const headers = {};
  const t = token();
  if (t) headers.Authorization = `Bearer ${t}`;
  const opts = { method, headers };
  if (form) opts.body = form;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const res = await fetch(path, opts);
  if (res.status === 401) {
    if (path === '/api/auth/login') throw new Error('Invalid username or password');
    onExpired('Session expired. Please sign in again.');
    throw new Error('Session expired');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Request failed (${res.status})`);
  return data;
}

// Upload with a progress callback (fetch has no upload progress).
export function uploadWithProgress(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', path);
    const t = token();
    if (t) xhr.setRequestHeader('Authorization', `Bearer ${t}`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded, e.total); };
    xhr.onerror = () => reject(new Error('Network error while uploading'));
    xhr.ontimeout = () => reject(new Error('Upload timed out'));
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* non-JSON error body */ }
      if (xhr.status === 401) { onExpired('Session expired. Please sign in again.'); reject(new Error('Session expired')); return; }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(typeof data.detail === 'string' ? data.detail : `Upload failed (${xhr.status})`));
    };
    xhr.send(form);
  });
}

// Connection failures to the model server read as a stack of technical text: say it plainly.
export function friendlyError(msg) {
  if (/11434|ollama|embedding failed|winerror|timed out|connection/i.test(String(msg)))
    return 'The AI server is not reachable right now. Please try again in a few minutes.';
  return msg;
}

export const isAdminRole = (role) => ['admin', 'super_admin'].includes(role || '');
export const isSuperAdminRole = (role) => role === 'super_admin';
export const roleLabel = (role) => (role === 'super_admin' ? 'Super Admin' : role === 'admin' ? 'Admin' : 'User');
