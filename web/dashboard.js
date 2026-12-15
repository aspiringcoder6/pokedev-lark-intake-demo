const byId = id => document.getElementById(id);
const statuses = {
  queued: 'Đang chờ', analyzing: 'Đang xử lý', awaiting_answer: 'Chờ trả lời Lark',
  ready: 'Có hồ sơ', failed: 'Lỗi',
};
const stages = {
  received: 'Nhận sự kiện', queued: 'Xếp hàng', analyzing: 'Phân tích',
  kiro_session: 'Kết nối Kiro ACP', validating: 'Kiểm tra hồ sơ',
  routing_spec: 'Chọn hướng đặc tả', reviewing_spec: 'Kiểm định yêu cầu',
  analyzing_impact: 'Đánh giá ảnh hưởng', assessing_options: 'Đề xuất phương án',
  planning: 'Lập kế hoạch',
  implementation_readiness: 'Đánh giá triển khai: domain và tech', implementation_deferred: 'Chưa triển khai theo đánh giá',
  task_plans: 'Plan chi tiết task', implementing: 'Triển khai task', reviewing_task: 'Review task',
  creating_pr: 'Tạo Pull Request', reviewing_pr: 'Đánh giá PR', merged: 'Đã merge',
  syncing_main: 'Cập nhật main và CodeGraph', selecting_repos: 'Chọn repository',
  cloning_repos: 'Chuẩn bị checkout', workspace_ready: 'Workspace sẵn sàng',
  awaiting_answer: 'Chờ trả lời', answer_received: 'Nhận tin bổ sung',
  ready: 'Xuất hồ sơ HTML', sending: 'Gửi qua Lark', sent: 'Đã gửi qua Lark',
  skipped: 'Link trên dashboard', failed: 'Lỗi tạo hồ sơ', reply_failed: 'Lỗi gửi tin',
  unconfirmed: 'Chưa xác nhận gửi tin', pending: 'Chờ gửi', superseded: 'Có thông tin mới',
};
const turnLabels = {
  progress: 'Tiến độ triển khai',
  ack: 'Bot nhận yêu cầu',
  question: 'Bot hỏi', answer: 'Người dùng trả lời', report: 'Bot gửi hồ sơ', report_link: 'Bot gửi link HTML',
};
const larkStatus = {
  off: 'Nguồn sự kiện mô phỏng', waiting: 'Đang chờ sự kiện', receiving: 'Đã nhận sự kiện',
  reconnecting: 'Đang kết nối lại', error: 'Lỗi kết nối',
};
const timeFormat = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});
const dateFormat = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit',
});
const text = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
const source = request => request.source === 'lark' ? 'Lark' : 'Mô phỏng';
const engine = request => request.engine === 'kiro' ? 'Kiro CLI' : 'Dữ liệu mẫu';
const date = value => new Date(value);
const time = value => `<time datetime="${text(value)}">${timeFormat.format(date(value))}</time>`;

const dialog = byId('simulation-dialog');
const message = byId('message');
let selected = null;
let lastList = '';
let lastDetail = '';
let refreshing = false;

async function api(path, options) {
  const response = await fetch(path, options);
  if (response.ok) return response.json();
  const problem = await response.json().catch(() => ({}));
  throw new Error(problem.error || 'Không đọc được dữ liệu từ app.');
}

function renderList(rows) {
  const fingerprint = JSON.stringify([selected, rows]);
  if (fingerprint === lastList) return;
  lastList = fingerprint;
  const focusId = document.activeElement?.dataset?.requestId;
  byId('requests').innerHTML = rows.length ? `<ol class="request-list">${rows.map(row => `
    <li><button type="button" data-request-id="${text(row.id)}" aria-pressed="${row.id === selected}">
      <span class="row-top"><strong class="row-title" title="${text(row.title)}">${text(row.title)}</strong>
      <span class="status status-${text(row.status)}">${text(statuses[row.status])}</span></span>
      <span class="row-bottom"><span>${source(row)} · ${engine(row)}</span>
      <span>${dateFormat.format(date(row.created))} · ${time(row.created)}</span></span>
    </button></li>`).join('')}</ol>` : '<p class="empty-state">Chưa có yêu cầu. Gửi một sự kiện thử để xem luồng xử lý.</p>';
  if (focusId) document.querySelector(`[data-request-id="${CSS.escape(focusId)}"]`)?.focus({ preventScroll: true });
}

function renderDetail(detail) {
  const fingerprint = JSON.stringify(detail);
  if (fingerprint === lastDetail) return;
  lastDetail = fingerprint;
  const element = byId('detail');
  const idsOpen = element.querySelector('details')?.open;
  const activeLink = element.contains(document.activeElement) && document.activeElement.id;
  const output = detail.report ? `<div class="output">
    <span class="output-title">${text(detail.title)}</span><div class="output-links">
    <a class="secondary" id="download-report" href="${text(detail.report)}" download>Tải HTML</a>
    <a class="primary" id="open-report" href="${text(detail.report)}" target="_blank" rel="noopener noreferrer">Mở hồ sơ ↗</a></div>
    </div>` : '';
  const reply = detail.reply_message_id ? `<dt>Reply ID</dt><dd><code>${text(detail.reply_message_id)}</code></dd>` : '';
  const conversation = detail.conversation?.length ? `<h3>Hỏi đáp trong Lark</h3><ol class="timeline">
    ${detail.conversation.map(turn => `<li><div class="event-top">
      <strong>${text(turnLabels[turn.kind])}</strong>${time(turn.created)}</div>
      ${turn.delivery ? `<p>${text(stages[turn.delivery])}</p>` : ''}
      <blockquote class="message">${text(turn.text)}</blockquote></li>`).join('')}
    </ol>` : '';
  element.innerHTML = `<div class="detail-content">
    <h3>Tin nhắn nguồn</h3><blockquote class="message">${text(detail.message)}</blockquote>
    <div class="metadata"><span>${source(detail)} · ${engine(detail)}</span>
    ${detail.duplicates ? `<span>Nhận lại ${text(detail.duplicates)} lần</span>` : ''}
    <details ${idsOpen ? 'open' : ''}><summary>ID sự kiện</summary>
      <dl class="ids"><dt>Event</dt><dd><code>${text(detail.event_id)}</code></dd>
      <dt>Tin nhắn</dt><dd><code>${text(detail.message_id)}</code></dd>
      <dt>Nhóm</dt><dd><code>${text(detail.chat_id)}</code></dd>${reply}</dl></details></div>${output}${conversation}
    <h3>Vòng đời yêu cầu</h3><ol class="timeline">
    ${detail.steps.map(step => `<li data-stage="${text(step.stage)}"><div class="event-top">
      <strong>${text(stages[step.stage] || step.stage)}</strong>${time(step.time)}</div><p>${text(step.detail)}</p></li>`).join('')}
    </ol></div>`;
  if (activeLink) byId(activeLink)?.focus({ preventScroll: true });
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  const error = byId('connection-error');
  try {
    const overview = await api('/api/requests');
    const counts = overview.counts;
    byId('stat-total').textContent = Object.values(counts).reduce((sum, count) => sum + count, 0);
    byId('stat-active').textContent = (counts.queued || 0) + (counts.analyzing || 0) + (counts.awaiting_answer || 0);
    byId('stat-ready').textContent = counts.ready || 0;
    byId('stat-failed').textContent = counts.failed || 0;
    const mode = overview.lark !== 'off' ? 'Đã kết nối được Lark' : 'Chế độ mô phỏng';
    const modeElement = byId('mode');
    if (modeElement.textContent !== mode) modeElement.innerHTML = `<i></i>${mode}`;
    byId('lark-state').textContent = larkStatus[overview.lark];
    byId('engine-state').textContent = overview.engine === 'kiro' ? 'Phân tích bằng CLI' : 'Bộ tạo hồ sơ mẫu';
    byId('share-state').textContent = overview.lark === 'off' ? 'Xem trên máy này'
      : overview.share ? 'Trả kết quả và link qua Lark' : 'Trả kết quả qua Lark';
    selected ||= overview.requests[0]?.id;
    renderList(overview.requests);
    if (selected) {
      const requestId = selected;
      const detail = await api(`/api/requests/${requestId}`);
      if (requestId === selected) renderDetail(detail);
    }
    error.hidden = true;
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
  } finally {
    refreshing = false;
  }
}

byId('requests').addEventListener('click', event => {
  const btn = event.target.closest('button[data-request-id]');
  if (!btn) return;
  selected = btn.dataset.requestId;
  refresh();
});

byId('simulate').addEventListener('click', () => {
  byId('form-error').hidden = true;
  dialog.showModal();
  message.focus();
});
for (const id of ['close-dialog', 'cancel-dialog']) byId(id).addEventListener('click', () => dialog.close());

function formError(problem) {
  const error = byId('form-error');
  error.textContent = problem.message;
  error.hidden = false;
}

byId('load-sample').addEventListener('click', async () => {
  try {
    message.value = (await api('/api/sample')).message;
    byId('form-error').hidden = true;
    message.focus();
  } catch (problem) { formError(problem); }
});

byId('simulation-form').addEventListener('submit', async event => {
  event.preventDefault();
  const submit = byId('submit-request');
  submit.disabled = true;
  try {
    const receipt = await api('/api/simulate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message: message.value }),
    });
    selected = receipt.id;
    message.value = '';
    dialog.close();
    refresh();
  } catch (problem) {
    formError(problem);
  } finally {
    submit.disabled = false;
  }
});

refresh();
setInterval(refresh, 850);
