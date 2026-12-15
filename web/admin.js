const byId = id => document.getElementById(id);
const usersElement = byId('users');
const form = byId('permission-form');
const save = byId('save-permissions');
let selected = null;
let current = null;
let dirty = false;
let saving = false;
let users = [];
let fingerprint = '';
let loadId = 0;
let writeRepositories = [];
const repositoryInput = byId('write-repository');
const catalogUpdate = byId('catalog-update');

async function api(path, options) {
  const response = await fetch(path, options);
  const result = await response.json();
  if (response.status === 401) {
    dirty = false;
    location.replace('/admin/login');
  }
  if (!response.ok) throw new Error(result.error || 'Không đọc được cấu hình quyền.');
  return result;
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function renderUsers() {
  const next = JSON.stringify([users, selected]);
  if (next === fingerprint) return;
  fingerprint = next;
  if (!users.length) {
    usersElement.replaceChildren(node('p', 'Chưa có người dùng. Gửi @bot /ghidanh trong nhóm Lark để ghi danh.', 'empty-state'));
    return;
  }
  const list = node('ol', undefined, 'admin-user-list');
  for (const user of users) {
    const button = node('button');
    button.type = 'button';
    button.dataset.userId = user.id;
    button.setAttribute('aria-pressed', String(user.id === selected));
    button.append(node('strong', user.display_name || user.open_id), node('small', user.open_id), node('small', `Tenant ${user.tenant_key}`),
                  node('small', `${user.request_count} yêu cầu · ${user.repository_count} repo được phép ghi`));
    const item = node('li');
    item.append(button);
    list.append(item);
  }
  usersElement.replaceChildren(list);
}

async function refreshUsers() {
  try {
    const result = await api('/api/admin/users');
    users = result.users;
    renderUsers();
    const note = byId('legacy-note');
    note.hidden = !result.unidentified_requests;
    note.textContent = `${result.unidentified_requests} yêu cầu cũ chưa lưu danh tính người gửi. Chỉ các yêu cầu có Open ID và tenant mới được đưa vào danh sách quyền.`;
    byId('admin-error').hidden = true;
  } catch (error) {
    byId('admin-error').textContent = error.message;
    byId('admin-error').hidden = false;
  }
}

function status(message, error = false) {
  const output = byId('save-status');
  output.textContent = message;
  output.className = error ? 'error' : '';
}

function markDirty() {
  dirty = true;
  save.disabled = saving || !current;
  status('Có thay đổi chưa lưu.');
}

function renderRepositories() {
  const rows = byId('permission-rows');
  rows.replaceChildren();
  for (const repository of writeRepositories) {
    const row = node('tr');
    const label = node('td', repository);
    const remove = node('button', 'Bỏ khỏi danh sách', 'text-button');
    remove.type = 'button';
    remove.dataset.removeRepository = repository;
    remove.setAttribute('aria-label', `Bỏ ${repository}`);
    const action = node('td');
    action.append(remove);
    row.append(label, action);
    rows.append(row);
  }
  if (!writeRepositories.length) {
    const row = node('tr');
    const cell = node('td', 'Chưa có repo được phép ghi.');
    cell.colSpan = 2;
    row.append(cell);
    rows.append(row);
  }
}

function addRepository() {
  if (!current || saving) return;
  const repository = repositoryInput.value.trim();
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repository) || repository.length > 250) {
    status('Nhập repository theo dạng owner/repo.', true);
    repositoryInput.focus();
    return;
  }
  if (writeRepositories.some(value => value.toLowerCase() === repository.toLowerCase())) {
    status('Repo này đã có trong allow list.', true);
    return;
  }
  if (writeRepositories.length >= 500) {
    status('Allow list tối đa 500 repo.', true);
    return;
  }
  writeRepositories.push(repository);
  repositoryInput.value = '';
  renderRepositories();
  markDirty();
  repositoryInput.focus();
}

async function selectUser(userId) {
  if (saving) return;
  if (dirty && !window.confirm('Bạn có thay đổi chưa lưu. Chuyển sang người khác?')) return;
  selected = userId;
  current = null;
  writeRepositories = [];
  repositoryInput.value = '';
  dirty = false;
  renderUsers();
  const request = ++loadId;
  form.hidden = true;
  byId('permission-empty').hidden = false;
  byId('permission-empty').textContent = 'Đang tải quyền…';
  try {
    const [detail, catalog] = await Promise.all([
      api(`/api/admin/users/${userId}/permissions`),
      api('/api/admin/repositories').catch(error => ({configured: false, repositories: [], error: error.message})),
    ]);
    if (request !== loadId) return;
    current = detail;
    byId('requester-name').textContent = detail.user.display_name || detail.user.open_id;
    byId('requester-open-id').textContent = detail.user.open_id;
    byId('requester-tenant').textContent = detail.user.tenant_key;
    writeRepositories = [...detail.write_repositories];
    catalogUpdate.checked = detail.catalog_update === true;
    renderRepositories();
    const options = byId('repository-options');
    options.replaceChildren();
    for (const repository of catalog.repositories) {
      const option = node('option');
      option.value = repository.name;
      option.label = repository.description || repository.name;
      options.append(option);
    }
    const note = byId('repository-note');
    note.hidden = catalog.configured && catalog.repositories.length > 0;
    note.textContent = 'Chưa tải được danh sách project. Bạn vẫn có thể tự nhập owner/repo và lưu allow list.';
    save.disabled = true;
    status('');
    byId('permission-empty').hidden = true;
    form.hidden = false;
  } catch (error) {
    if (request === loadId) byId('permission-empty').textContent = error.message;
  }
}

usersElement.addEventListener('click', event => {
  const button = event.target.closest('button[data-user-id]');
  if (button) selectUser(button.dataset.userId);
});
byId('refresh-users').addEventListener('click', refreshUsers);
byId('admin-logout').addEventListener('click', async () => {
  if (dirty && !window.confirm('Bạn có thay đổi chưa lưu. Đăng xuất?')) return;
  try {
    await api('/api/admin/logout', {method: 'POST'});
    dirty = false;
    location.replace('/admin/login');
  } catch (error) {
    byId('admin-error').textContent = error.message;
    byId('admin-error').hidden = false;
  }
});
byId('add-repository').addEventListener('click', addRepository);
catalogUpdate.addEventListener('change', markDirty);
repositoryInput.addEventListener('keydown', event => {
  if (event.key === 'Enter') { event.preventDefault(); addRepository(); }
});
byId('permission-rows').addEventListener('click', event => {
  const button = event.target.closest('button[data-remove-repository]');
  if (!button || saving) return;
  writeRepositories = writeRepositories.filter(repository => repository !== button.dataset.removeRepository);
  renderRepositories();
  markDirty();
});
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (!current || saving || !dirty) return;
  saving = true;
  save.disabled = true;
  const fields = [...form.querySelectorAll('input, button')];
  fields.forEach(field => { field.disabled = true; });
  status('Đang lưu…');
  try {
    current = await api(`/api/admin/users/${selected}/permissions`, {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        write_repositories: writeRepositories,
        catalog_update: catalogUpdate.checked,
        version: current.user.permissions_version,
      }),
    });
    dirty = false;
    status('Đã lưu quyền người dùng.');
    await refreshUsers();
  } catch (error) {
    status(error.message, true);
  } finally {
    saving = false;
    fields.forEach(field => { field.disabled = false; });
    save.disabled = !dirty;
  }
});
window.addEventListener('beforeunload', event => {
  if (dirty) { event.preventDefault(); event.returnValue = ''; }
});
async function initialize() {
  try {
    const session = await api('/api/admin/session');
    if (!session.authenticated) { location.replace('/admin/login'); return; }
    byId('admin-account').textContent = session.username;
    await refreshUsers();
    setInterval(refreshUsers, 5000);
  } catch (error) {
    byId('admin-error').textContent = error.message;
    byId('admin-error').hidden = false;
  }
}
initialize();
