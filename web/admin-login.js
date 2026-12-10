const form = document.getElementById('admin-login-form');
const submit = document.getElementById('login-submit');
const error = document.getElementById('login-error');

async function initialize() {
  try {
    const response = await fetch('/api/admin/session');
    if (!response.ok) throw new Error('Không kiểm tra được trạng thái đăng nhập.');
    const session = await response.json();
    if (session.authenticated) {
      location.replace('/admin');
      return;
    }
    if (!session.configured) throw new Error('Chưa cấu hình tài khoản Admin trong ADMIN_ACCOUNTS.');
    submit.disabled = false;
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
  }
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  submit.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch('/api/admin/login', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({taikhoan: form.elements.taikhoan.value, matkhau: form.elements.matkhau.value}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Không đăng nhập được.');
    form.elements.matkhau.value = '';
    location.replace('/admin');
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
    form.elements.matkhau.value = '';
    form.elements.matkhau.focus();
  } finally {
    submit.disabled = false;
  }
});
initialize();
