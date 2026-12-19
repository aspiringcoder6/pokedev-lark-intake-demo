"""Lark-to-Kiro requirement intake demo. Run with Python 3.12 or newer."""

import argparse
import json
import os
import re
import socket
import sqlite3
from contextlib import ExitStack, closing
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from intake_workflow import IntakeQuestion, IntakeWorkflow
from runner.execution import KiroConversation, REMOTE_CLI
from lark_transport import COMMAND, EVENT_TYPE, MAX_MESSAGE, UPDATE_CATALOG_COMMAND, LarkTransport, ReplyRejected, normalize
from report import render_lark_summary, render_report
from utils.repo_workspace import RepoManager
from utils.lark_permissions import PermissionConflict
from utils.admin_auth import AdminAuth
from utils.delivery_workflow import DeliveryWorkflow
from utils.delivery_report import delivery_report
from utils.delivery_repos import REMOTE_CHECK
from runner.agent_decision import DecisionChannel
from spec import SAMPLE, mock_spec, run_kiro, validate_clarifications, validate_spec
from skill_steps import configure_agent
from store import Store, lock_worker


ROOT = Path(__file__).resolve().parent
FILES = {
    '/': ('index.html', 'text/html'),
    '/app.css': ('app.css', 'text/css'),
    '/dashboard.js': ('dashboard.js', 'text/javascript'),
    '/admin': ('admin.html', 'text/html'),
    '/admin/': ('admin.html', 'text/html'),
    '/admin.js': ('admin.js', 'text/javascript'),
    '/admin.css': ('admin.css', 'text/css'),
    '/admin/login': ('admin-login.html', 'text/html'),
    '/admin-login.js': ('admin-login.js', 'text/javascript'),
}
REQUEST_ID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def report_path(request_id):
    return f'/reports/{request_id}.html'


def load_env(path):
    if path.is_file():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            key, separator, value = line.partition('=')
            if separator and re.fullmatch(r'[A-Z_][A-Z0-9_]*', key.strip()):
                value = value.strip()
                if len(value) > 1 and value[0] in "\"'" and value[0] == value[-1]:
                    value = value[1:-1]
                if value:
                    os.environ.setdefault(key.strip(), value)


class Intake:
    def __init__(self, store, engine, generate, lark=None, chat_id=None, public_base=None, dashboard_base=None,
                 workflow=None, repositories=None, admin_auth=None, delivery=None, catalog_update=None, runner=None):
        self.store = store
        self.engine = engine
        self.generate = generate
        self.lark = lark
        self.chat_id = chat_id
        self.public_base = public_base
        self.dashboard_base = dashboard_base
        self.workflow = workflow
        self.repositories = repositories
        self.delivery = delivery
        self.catalog_update = catalog_update
        self.runner = runner
        self.admin_auth = admin_auth if admin_auth is not None else AdminAuth.from_env()
        self.wake = Event()

    def record(self, payload, source, app_id, chat_id):
        event = normalize(payload, app_id=app_id, chat_id=chat_id)
        if not event:
            return None
        if event.get('registers_user'):
            if source != 'lark':
                return None
            return self.register_lark_user(event)
        if event.get('updates_catalog'):
            if source == 'lark':
                self.update_service_catalog(event)
            return None
        result = self.store.add(event, source, self.engine, require_thread=bool(self.workflow or self.repositories),
                                auto_implement=bool(self.delivery))
        if result:
            self.wake.set()
        return result

    def simulate(self, text):
        key = uuid4().hex
        payload = {
            'header': {'event_type': EVENT_TYPE, 'app_id': 'cli_demo', 'event_id': f'evt_{key}'},
            'event': {
                'sender': {'sender_type': 'user'},
                'message': {
                    'chat_type': 'group', 'message_type': 'text', 'message_id': f'om_{key}',
                    'chat_id': 'oc_demo', 'content': json.dumps({'text': f'@_user_1 {COMMAND} {text}'}),
                },
            },
        }
        request_id, _ = self.record(payload, 'simulation', 'cli_demo', 'oc_demo')
        return request_id

    def receive_lark(self, payload):
        return self.record(payload, 'lark', self.lark.app_id, self.chat_id)

    def update_service_catalog(self, event):
        def reply(kind, text):
            key = str(uuid5(NAMESPACE_URL, f"catalog:{event['chat_id']}:{event['message_id']}:{kind}"))
            try:
                self.lark.reply(event['message_id'], key, text)
            except Exception:
                print('Lark: chưa xác nhận được phản hồi cập nhật catalog.', flush=True)

        if event['message'] != UPDATE_CATALOG_COMMAND:
            reply('usage', 'Chỉ gửi /updateCatalog. Agent tự đọc mô tả các repo.')
        elif self.catalog_update is None:
            reply('disabled', 'Orchestrator chưa cấu hình runner cập nhật Service Catalog.')
        else:
            self.catalog_update.submit(event, reply)

    def register_lark_user(self, event):
        name = None
        if event.get('sender_open_id') and event.get('tenant_key'):
            try:
                name = self.lark.user_name(event['sender_open_id'])
            except Exception:
                # A missing contact scope or unavailable API must not prevent registration.
                pass
        user = self.store.permissions.register(event, name)
        if user:
            text = 'Đã ghi danh. Admin có thể xem và cấu hình quyền repo cho bạn.'
            if not name:
                text += ' Chưa lấy được tên Lark; hiện hiển thị bằng Open ID.'
        else:
            text = 'Chưa ghi danh được vì sự kiện thiếu Open ID hoặc tenant của người gửi.'
        key = str(uuid5(NAMESPACE_URL, f"lark-register:{event['chat_id']}:{event['message_id']}"))
        try:
            self.lark.reply(event['message_id'], key, text)
        except Exception:
            print('Lark: chưa xác nhận được tin trả lời ghi danh.', flush=True)
        return user

    def analyze(self, job):
        request_id = job['id']
        interactive = job['source'] == 'lark'
        review = None
        token = None
        check_token = None

        def ask(text, *, gate=None):
            if self.runner:
                self.runner.submit(self.runner.ask(job, workspace, text, gate))
            else:
                self.store.ask(request_id, text, gate=gate)

        try:
            if self.engine == 'kiro':
                if interactive and (self.workflow or self.repositories) and not job.get('thread_id'):
                    raise ValueError('Chưa nhận được thread_id từ Lark. Kiểm tra tin nhận yêu cầu trước khi thử lại.')
                if self.runner:
                    workspace = self.runner.workspace(job, self.repositories if interactive else None)
                    workflow_state = job.get('workflow', {})
                    if interactive and self.repositories and workflow_state.get('repositories'):
                        previous = workflow_state['repositories']
                        rebound = self.repositories.rebind_workspace(previous, workspace)
                        if rebound is not previous:
                            workflow_state['repositories'] = rebound
                            self.store.checkpoint(request_id, workflow_state)
                    token = REMOTE_CLI.set(partial(self.runner.call, job, workspace))
                    check_token = REMOTE_CHECK.set(partial(self.runner.check, job))
                    self.runner.loop.call_soon_threadsafe(self.runner.cancel_gate, UUID(request_id))
                def connected(_session_id):
                    self.store.step(request_id, 'kiro_session', 'Đã mở phiên Kiro với agent lập hồ sơ.')

                if interactive:
                    if not self.runner:
                        workspace = self.store.path.with_name(self.store.path.name + '-kiro') / request_id
                        if self.repositories:
                            workspace = self.repositories.workspace(job['chat_id'], job['thread_id'])
                    session = KiroConversation(
                        workspace,
                        job.get('kiro_session_id'), partial(self.store.save_kiro_session, request_id),
                        self.repositories.read_token if self.repositories else None,
                        decisions=(DecisionChannel(self.store.path, request_id, job['thread_id'])
                                   if job.get('thread_id') else None),
                    )
                if interactive and self.workflow:
                    execution = job['workflow'].get('execution')
                    if execution:
                        draft, review = execution['dossier'], execution['intake_review']
                    else:
                        result = self.workflow(job, step=partial(self.store.step, request_id), on_session=session,
                                               checkpoint=partial(self.store.checkpoint, request_id),
                                               repositories=self.repositories, permissions=self.store.permissions)
                        if isinstance(result, IntakeQuestion):
                            ask(result.text, gate=result.gate)
                            return
                        draft, review = result
                    if self.delivery and job['workflow'].get('pipeline_version') == 2:
                        if self.store.has_new_answers(request_id):
                            return
                        def save_execution(data):
                            self.store.checkpoint(request_id, data)
                            document = delivery_report(render_report(draft, job, self.engine, job['created'], review=review),
                                                       data['execution'])
                            self.store.document(request_id, draft['title'], document)
                            path = workspace / 'documents' / f'{request_id}.html'
                            path.parent.mkdir(parents=True, exist_ok=True)
                            temporary = path.with_suffix('.tmp')
                            temporary.write_text(document, encoding='utf-8')
                            temporary.replace(path)
                        base = self.public_base or self.dashboard_base or ''
                        document_url = base + report_path(request_id)
                        self.store.notice(request_id, 'execution-start', 'Kế hoạch đã sẵn sàng; đang xử lý đánh giá và tiến độ triển khai.\n' + document_url)
                        result = self.delivery(job, draft, review, self.repositories, checkpoint=save_execution,
                                               step=partial(self.store.step, request_id),
                                               notice=partial(self.store.notice, request_id), decisions=session.decisions)
                        if isinstance(result, IntakeQuestion):
                            ask(result.text + '\nTài liệu triển khai: ' + document_url, gate=result.gate)
                            return
                else:
                    options = {'on_session': connected}
                    if interactive:
                        options = {'dialogue': job['dialogue'], **session.options(), 'decision_channel': session.decisions}
                    draft = self.generate(job['message'], **options)
            else:
                draft = self.generate(job['message'])
            if interactive and isinstance(draft, dict) and 'clarifications' in draft:
                questions = validate_clarifications(draft)
                numbered = '\n'.join(f'{i}. {question}' for i, question in enumerate(questions, 1))
                ask(f'Mình cần làm rõ thêm.\n\n{numbered}\n\nBạn @mention bot khi trả lời trong thread này.')
                return
            self.store.step(request_id, 'validating', 'Đang kiểm tra cấu trúc và đối chiếu yêu cầu với kế hoạch.')
            spec = validate_spec(draft)
            html = render_report(spec, job, self.engine, job['created'], review=review)
            reply_text = render_lark_summary(spec, review=review) if interactive else None
            if execution := job.get('workflow', {}).get('execution'):
                html = delivery_report(html, execution)
                if execution.get('outcome') == 'deferred':
                    readiness = execution['readiness']
                    reply_text = ('Đã có plan; chưa triển khai theo đánh giá domain và tech.\n'
                                  + '\n'.join(f'{axis}: {readiness[axis]["reason"]}' for axis in ('domain', 'tech')))
                else:
                    reply_text = ('Đã hoàn thành triển khai và merge PR.' if execution.get('outcome') == 'merged'
                                  else 'Đã hoàn thành kiểm tra; yêu cầu không cần thay đổi code.')
                reply_text += '\n' + spec['title']
        except ValueError as error:
            if execution := job.get('workflow', {}).get('execution'):
                execution['error'] = str(error)
                self.store.checkpoint(request_id, job['workflow'])
            self.store.step(request_id, 'failed', str(error))
            if job.get('workflow', {}).get('execution'):
                self.store.notice(request_id, f'failure:{job.get("input_sequence", 0)}', 'Triển khai dừng: ' + str(error))
            return
        except Exception as error:
            self.store.step(request_id, 'failed', f'Không thể tạo hồ sơ ({type(error).__name__}).')
            if job.get('workflow', {}).get('execution'):
                self.store.notice(request_id, f'failure:{job.get("input_sequence", 0)}',
                                  f'Triển khai dừng do lỗi {type(error).__name__}. Xem tiến độ trên dashboard.')
            return
        else:
            self.store.publish(request_id, spec['title'], html, reply_text)
        finally:
            if token is not None:
                REMOTE_CLI.reset(token)
            if check_token is not None:
                REMOTE_CHECK.reset(check_token)
            self.store.release(request_id)
            if self.runner and self.store.runner_finished(request_id):
                try:
                    self.runner.submit(self.runner.finish(UUID(request_id), only_finished=True))
                except (OSError, RuntimeError, TimeoutError):
                    print(f'Không thu hồi được runner của hồ sơ {request_id}.', flush=True)

    def reply(self, job):
        sequence = job['sequence']
        text = job['text']
        report_base = self.public_base or self.dashboard_base
        if job['kind'] == 'report' and report_base:
            label = 'Hồ sơ HTML' if self.public_base else 'Hồ sơ HTML trên máy chạy dashboard'
            text += f"\n\n{label}\n{report_base}{report_path(job['request_id'])}"
        try:
            reply_id, thread_id = self.lark.reply(job['message_id'], job['reply_key'], text)
        except ReplyRejected as error:
            self.store.finish_reply(sequence, 'reply_failed', str(error))
        except Exception:
            self.store.finish_reply(sequence, 'unconfirmed', 'Chưa xác nhận được kết quả gửi. Kiểm tra thread Lark.')
        else:
            state = self.store.finish_reply(sequence, 'sent', 'Lark đã xác nhận tin trả lời trong thread.',
                                            reply_id, thread_id)
            if self.runner and job['kind'] == 'question' and state == 'sent':
                self.runner.question_sent(job['request_id'], sequence)

    def run(self):
        while True:
            try:
                if self.lark:
                    delivery = self.store.claim_reply(self.chat_id)
                    if delivery:
                        self.reply(delivery)
                        continue
                job = self.store.claim(self.engine, bool(self.lark), self.chat_id)
                if job:
                    self.analyze(job)
                    continue
            except sqlite3.Error as error:
                print(f'Nhật ký yêu cầu: {type(error).__name__}', flush=True)
            self.wake.wait(1)
            self.wake.clear()

    def deliver(self):
        # Keep Lark progress flowing even when all analysis workers are occupied.
        while True:
            try:
                delivery = self.store.claim_reply(self.chat_id)
                if delivery:
                    self.reply(delivery)
                    continue
            except sqlite3.Error as error:
                print(f'Outbox Lark: {type(error).__name__}', flush=True)
            self.wake.wait(1)
            self.wake.clear()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, intake, reports_only=False, **kwargs):
        self.intake = intake
        self.reports_only = reports_only
        super().__init__(*args, **kwargs)

    def log_message(self, _format, *_args):
        pass

    def send(self, status, body, mime, headers=None):
        data = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Robots-Tag', 'noindex, nofollow')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def json(self, status, value, headers=None):
        self.send(status, json.dumps(value, ensure_ascii=False), 'application/json', headers)

    def admin_user(self):
        return self.intake.admin_auth.user(self.headers.get('Cookie'))

    def local_host(self):
        port = self.server.server_port
        return self.headers.get('Host') in {f'127.0.0.1:{port}', f'localhost:{port}'}

    def do_GET(self):
        path = urlsplit(self.path).path
        if not self.reports_only and not self.local_host():
            return self.send(403, 'Dashboard chỉ nhận kết nối qua localhost.', 'text/plain')
        report = re.fullmatch(f'/reports/({REQUEST_ID})\\.html', path)
        store = self.intake.store
        if report:
            html = store.report(report[1])
            return self.send(200 if html else 404, html or 'Hồ sơ chưa sẵn sàng.', 'text/html' if html else 'text/plain')
        if self.reports_only:
            return self.send(404, 'Không tìm thấy hồ sơ.', 'text/plain')
        if path == '/api/admin/session':
            user = self.admin_user()
            return self.json(200, {'authenticated': user is not None, 'username': user,
                                   'configured': self.intake.admin_auth.configured})
        if path in {'/admin', '/admin/'} and not self.admin_user():
            return self.send(302, '', 'text/plain', {'Location': '/admin/login'})
        if path == '/admin/login' and self.admin_user():
            return self.send(302, '', 'text/plain', {'Location': '/admin'})
        if path.startswith('/api/admin/') and not self.admin_user():
            return self.json(401, {'error': 'Cần đăng nhập Admin.'})
        if path in FILES:
            name, mime = FILES[path]
            return self.send(200, (ROOT / 'web' / name).read_text(encoding='utf-8'), mime)
        if path == '/api/requests':
            counts, rows = store.overview()
            return self.json(200, {'counts': counts, 'requests': rows, 'engine': self.intake.engine,
                                   'lark': self.intake.lark.state if self.intake.lark else 'off',
                                   'share': bool(self.intake.public_base)})
        if path == '/api/sample':
            return self.json(200, {'message': SAMPLE})
        if path == '/api/admin/users':
            return self.json(200, store.permissions.users())
        if path == '/api/admin/repositories':
            if not self.intake.repositories:
                return self.json(200, {'configured': False, 'repositories': []})
            try:
                return self.json(200, {'configured': True, 'repositories': self.intake.repositories.catalog()})
            except ValueError as error:
                return self.json(502, {'error': str(error)})
        user = re.fullmatch(f'/api/admin/users/({REQUEST_ID})/permissions', path)
        if user:
            detail = store.permissions.get(user[1])
            return self.json(200 if detail else 404, detail or {'error': 'Không tìm thấy người yêu cầu.'})
        match = re.fullmatch(f'/api/requests/({REQUEST_ID})', path)
        if match and (detail := store.detail(match[1])):
            if detail.pop('has_report'):
                detail['report'] = report_path(detail['id'])
            return self.json(200, detail)
        return self.send(404, 'Không tìm thấy yêu cầu.', 'text/plain')

    do_HEAD = do_GET

    def do_PUT(self):
        match = re.fullmatch(f'/api/admin/users/({REQUEST_ID})/permissions', self.path)
        if self.reports_only or not match:
            return self.json(404, {'error': 'Không tìm thấy đường dẫn.'})
        origin = self.headers.get('Origin')
        if not self.local_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.json(403, {'error': 'Admin chỉ nhận yêu cầu cùng nguồn.'})
        if not self.admin_user():
            return self.json(401, {'error': 'Cần đăng nhập Admin.'})
        if self.headers.get_content_type() != 'application/json':
            return self.json(415, {'error': 'Cần nội dung application/json.'})
        current = self.intake.store.permissions.get(match[1])
        if not current:
            return self.json(404, {'error': 'Không tìm thấy người yêu cầu.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536:
                return self.json(413, {'error': 'Kích thước cấu hình không hợp lệ.'})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError('Cấu hình quyền phải là một đối tượng JSON.')
            if 'catalog_update' in body and type(body['catalog_update']) is not bool:
                raise ValueError('Quyền cập nhật catalog phải là true hoặc false.')
            saved = self.intake.store.permissions.set(match[1], body.get('write_repositories'), body.get('version'),
                                                      catalog_update=body.get('catalog_update'))
            return self.json(200, saved)
        except PermissionConflict as error:
            return self.json(409, {'error': str(error)})
        except (ValueError, UnicodeError) as error:
            return self.json(400, {'error': str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError)
                                   else 'Nội dung cấu hình không hợp lệ.'})

    def do_POST(self):
        if not self.reports_only and self.path in {'/api/admin/login', '/api/admin/logout'}:
            return self.handle_admin_login()
        if self.reports_only or self.path != '/api/simulate':
            return self.json(404, {'error': 'Không tìm thấy đường dẫn.'})
        origin = self.headers.get('Origin')
        if not self.local_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.json(403, {'error': 'Dashboard chỉ nhận yêu cầu cùng nguồn.'})
        if self.headers.get_content_type() != 'application/json':
            return self.json(415, {'error': 'Cần nội dung application/json.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 32768:
                return self.json(413, {'error': 'Kích thước sự kiện không hợp lệ.'})
            body = json.loads(self.rfile.read(length))
            text = body.get('message') if isinstance(body, dict) else None
        except (ValueError, UnicodeError):
            text = None
        if not isinstance(text, str) or not 0 < len(text.strip()) <= MAX_MESSAGE:
            return self.json(400, {'error': f'Nhập nội dung từ 1 đến {MAX_MESSAGE} ký tự.'})
        try:
            text.encode('utf-8')
        except UnicodeEncodeError:
            return self.json(400, {'error': 'Nội dung phải là văn bản Unicode hợp lệ.'})
        request_id = self.intake.simulate(text.strip())
        return self.json(202, {'id': request_id})

    def handle_admin_login(self):
        origin = self.headers.get('Origin')
        if not self.local_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.json(403, {'error': 'Đăng nhập chỉ nhận yêu cầu cùng nguồn.'})
        auth = self.intake.admin_auth
        if self.path == '/api/admin/logout':
            auth.logout(self.headers.get('Cookie'))
            return self.json(200, {'ok': True}, {'Set-Cookie': auth.cookie()})
        if not auth.configured:
            return self.json(503, {'error': 'Chưa cấu hình tài khoản Admin trong ADMIN_ACCOUNTS.'})
        if self.headers.get_content_type() != 'application/json':
            return self.json(415, {'error': 'Cần nội dung application/json.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                return self.json(413, {'error': 'Kích thước thông tin đăng nhập không hợp lệ.'})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                return self.json(400, {'error': 'Thông tin đăng nhập không hợp lệ.'})
            token = auth.login(body.get('taikhoan'), body.get('matkhau'))
        except (ValueError, UnicodeError):
            return self.json(400, {'error': 'Thông tin đăng nhập không hợp lệ.'})
        if not token:
            return self.json(401, {'error': 'Tài khoản hoặc mật khẩu không đúng.'})
        return self.json(200, {'username': auth.user(auth.cookie(token))}, {'Set-Cookie': auth.cookie(token)})


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        if os.name == 'nt':
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    load_env(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=('mock', 'kiro'), default='mock')
    parser.add_argument('--lark', action='store_true', help='Listen for real Lark events')
    parser.add_argument('--port', type=int, default=4317)
    parser.add_argument('--listen-host', default='127.0.0.1')
    parser.add_argument('--report-port', type=int, default=4318)
    parser.add_argument('--database', type=Path, default=ROOT / '.runtime' / 'intake.sqlite3')
    parser.add_argument('--workers', type=int, default=int(os.getenv('INTAKE_WORKERS', '4')))
    args = parser.parse_args()
    if not 1 <= args.workers <= 32:
        parser.error('--workers phải từ 1 đến 32.')
    try:
        admin_auth = AdminAuth.from_env()
    except ValueError as error:
        parser.error(str(error))

    try:
        configure_agent()
    except (OSError, ValueError) as error:
        parser.error(f'Không cấu hình được skill Kiro: {error}')

    generate = mock_spec
    if args.engine == 'kiro':
        generate = partial(run_kiro, executable=None, timeout=None)

    lark = chat_id = public_base = None
    if args.lark:
        if args.engine != 'kiro':
            parser.error('--lark cần --engine kiro.')
        app_id, secret = os.getenv('LARK_APP_ID'), os.getenv('LARK_APP_SECRET')
        chat_id = os.getenv('LARK_CHAT_ID') or None
        if not (app_id and secret):
            parser.error('Cần cấu hình LARK_APP_ID và LARK_APP_SECRET của bot demo.')
        if chat_id and not chat_id.startswith('oc_'):
            parser.error('LARK_CHAT_ID phải là ID nhóm Lark bắt đầu bằng oc_.')
        try:
            lark = LarkTransport(app_id, secret)
        except ImportError:
            parser.error('Cài SDK Lark bằng python -m pip install -r requirements.txt.')
        public_base = os.getenv('PUBLIC_BASE_URL', '').strip().rstrip('/') or None
        if public_base:
            url = urlsplit(public_base)
            if url.scheme != 'https' or not url.hostname or url.path or url.query or url.fragment or url.username:
                parser.error('PUBLIC_BASE_URL phải là origin HTTPS, ví dụ https://reports.example.com.')

    try:
        worker_lock = lock_worker(args.database)
    except sqlite3.OperationalError as error:
        parser.error(f'Không mở được worker cho database: {error}.')
    with closing(worker_lock), ExitStack() as resources:
        store = Store(args.database)
        runner = None
        if args.engine == 'kiro':
            try:
                from runner.remote import RemoteKiro
                runner = RemoteKiro.from_env(store)
            except (ImportError, OSError, ValueError) as error:
                parser.error(f'Không cấu hình được runner: {error}')
            resources.callback(runner.close)
        workflow = IntakeWorkflow(None) if lark else None
        repositories = None
        if lark and os.getenv('GITHUB_APP_PRIVATE_KEY_PATH'):
            try:
                repositories = RepoManager.from_env()
            except ValueError as error:
                parser.error(str(error))
        delivery = DeliveryWorkflow(None, repositories.github, store.permissions) if repositories else None
        catalog_update = None
        if repositories and os.getenv('CATALOG_RUNNER_ENABLED') == '1':
            import asyncio
            from runner.catalog import CatalogUpdate, run_catalog_runner

            catalog_key = '' if runner.login else runner.api_key
            if not catalog_key and not runner.login:
                parser.error('CATALOG_RUNNER_ENABLED cần KIRO_API_KEY hoặc KIRO_LOGIN_PATH.')

            def run_catalog(request_id, repos, github_token, save):
                return asyncio.run(run_catalog_runner(request_id, repos, github_token, catalog_key, save,
                                                      model=runner.model, login=runner.login, github=repositories.github))

            catalog_update = CatalogUpdate(store.connect, repositories, store.permissions.can_update_catalog,
                                           run=run_catalog)
        intake = Intake(store, args.engine, generate, lark=lark, chat_id=chat_id, public_base=public_base,
                        workflow=workflow, repositories=repositories, admin_auth=admin_auth, delivery=delivery,
                        catalog_update=catalog_update, runner=runner)
        with LocalServer((args.listen_host, args.port), partial(Handler, intake=intake)) as dashboard:
            intake.dashboard_base = f'http://127.0.0.1:{dashboard.server_port}'
            if public_base:
                reports = LocalServer(('127.0.0.1', args.report_port), partial(Handler, intake=intake, reports_only=True))
                Thread(target=reports.serve_forever, daemon=True).start()
                print(f'Report listener: http://127.0.0.1:{reports.server_port}', flush=True)
            store.recover()
            for number in range(args.workers):
                Thread(target=intake.run, name=f'intake-worker-{number + 1}', daemon=True).start()
            if lark:
                Thread(target=intake.deliver, name='lark-outbox', daemon=True).start()
                Thread(target=lark.listen, args=(intake.receive_lark,), name='lark-websocket', daemon=True).start()
            print(f'Dashboard: http://127.0.0.1:{dashboard.server_port}', flush=True)
            try:
                dashboard.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
