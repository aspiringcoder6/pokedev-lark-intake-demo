"""Authenticated result submission scoped to a persisted agent invocation."""

from contextlib import closing
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from threading import Event, Thread
from uuid import uuid4


def schema_from_example(example):
    if isinstance(example, dict):
        return {
            'type': 'object',
            'properties': {key: schema_from_example(value) for key, value in example.items()},
            'required': list(example),
            'additionalProperties': False,
        }
    if isinstance(example, list):
        return {'type': 'array', 'items': schema_from_example(example[0] if example else '')}
    return {'type': 'boolean' if isinstance(example, bool) else 'string'}


class DecisionChannel:
    def __init__(self, database, request_id, thread_id):
        self.database, self.request_id, self.thread_id = str(database), request_id, thread_id
        with closing(self.connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS agent_invocations (
                id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
                thread_id TEXT NOT NULL, step TEXT NOT NULL, context_key TEXT,
                status TEXT NOT NULL, decision TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )''')

    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def invocation(self, step, validate, key=None, *, schemas=()):
        return DecisionInvocation(self, step, validate, key, schemas)


class DecisionInvocation:
    def __init__(self, channel, step, validate, key, schemas=()):
        self.channel, self.step, self.validate, self.key = channel, step, validate, key
        self.schemas = tuple(schema_from_example(example) for example in schemas)
        self.id, self.secret = str(uuid4()), secrets.token_urlsafe(32)
        self.completed = Event()

    def __enter__(self):
        return self.start()

    def start(self, *, remote=False):
        with closing(self.channel.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            request = db.execute('SELECT thread_id, in_flight FROM requests WHERE id = ?',
                                 (self.channel.request_id,)).fetchone()
            if not request or not request['in_flight'] or request['thread_id'] != self.channel.thread_id:
                raise ValueError('Không có lượt xử lý đang chạy trong thread Lark này.')
            db.execute("UPDATE agent_invocations SET status = 'abandoned' WHERE request_id = ? AND status = 'pending'",
                       (self.channel.request_id,))
            db.execute('INSERT INTO agent_invocations(id, request_id, thread_id, step, context_key, status) '
                       "VALUES (?, ?, ?, ?, ?, 'pending')",
                       (self.id, self.channel.request_id, self.channel.thread_id, self.step, self.key))
        if remote:
            self.server = None
            return self
        invocation = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                response, status = {}, 200
                if self.path != '/decision' or not hmac.compare_digest(
                        self.headers.get('Authorization', ''), 'Bearer ' + invocation.secret):
                    response, status = {'error': 'Lượt agent không hợp lệ.'}, 403
                else:
                    try:
                        length = int(self.headers.get('Content-Length', '0'))
                        if not 0 < length <= 512 * 1024:
                            raise ValueError('Payload vượt giới hạn hoặc rỗng.')
                        response = invocation.submit(json.loads(self.rfile.read(length)))
                    except (ValueError, UnicodeError) as error:
                        response, status = {'error': str(error)}, 400
                    except Exception:
                        response, status = {'error': 'Không lưu được quyết định vào DB.'}, 500
                body = json.dumps(response, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.worker = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.worker.start()
        return self

    def submit(self, arguments):
        if not isinstance(arguments, dict) or set(arguments) != {'lark_thread_id', 'decision'}:
            raise ValueError('Cần đúng lark_thread_id và decision; bước do backend lấy từ DB.')
        with closing(self.channel.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT i.*, r.in_flight, r.thread_id AS current_thread
                                FROM agent_invocations i JOIN requests r ON r.id = i.request_id
                                WHERE i.id = ?''', (self.id,)).fetchone()
            if (not row or arguments['lark_thread_id'] != row['thread_id']
                    or row['current_thread'] != row['thread_id'] or not row['in_flight']):
                raise ValueError('Quyết định không thuộc lượt xử lý của thread này.')
            decision = arguments['decision']
            if row['status'] == 'accepted' and json.loads(row['decision']) == decision:
                return {'accepted': True, 'step': row['step'], 'duplicate': True}
            if row['status'] != 'pending' or row['step'] != self.step:
                raise ValueError('Lượt này đã kết thúc hoặc đã có quyết định khác.')
            self.validate(decision)
            db.execute("UPDATE agent_invocations SET decision = ?, status = 'accepted' WHERE id = ?",
                       (json.dumps(decision, ensure_ascii=False), self.id))
            result = {'accepted': True, 'step': row['step']}
        # Signal only after SQLite has committed the decision.
        self.completed.set()
        return result

    def result(self):
        with closing(self.channel.connect()) as db:
            row = db.execute("SELECT decision FROM agent_invocations WHERE id = ? AND status = 'accepted'",
                             (self.id,)).fetchone()
        if not row:
            raise ValueError('Agent kết thúc nhưng chưa gọi report_decision hợp lệ; không chuyển bước.')
        return row['decision']

    def configure(self, agent, env, prompt, *, url=None):
        url = url or f'http://127.0.0.1:{self.server.server_port}/decision'
        env = env | {'INTAKE_DECISION_URL': url,
                     'INTAKE_DECISION_SECRET': self.secret}
        profile = dict(agent)
        profile['mcpServers'] = {'intake': {
            'command': sys.executable,
            'args': [str(Path(__file__).with_name('agent_decision_mcp.py'))],
            'env': {'INTAKE_DECISION_URL': '${INTAKE_DECISION_URL}',
                    'INTAKE_DECISION_SECRET': '${INTAKE_DECISION_SECRET}'},
        }}
        if self.schemas:
            schema = self.schemas[0] if len(self.schemas) == 1 else {'type': 'object', 'oneOf': self.schemas}
            serialized = json.dumps(schema, ensure_ascii=False)
            env['INTAKE_DECISION_SCHEMA'] = serialized
            profile['mcpServers']['intake']['env']['INTAKE_DECISION_SCHEMA'] = serialized
        profile['includeMcpJson'] = False
        profile['includePowers'] = False
        profile['tools'] = [*agent.get('tools', []), '@intake/report_decision']
        rules = list(agent.get('permissions', {}).get('rules', []))
        rules.insert(0, {'capability': 'mcp', 'match': ['intake/report_decision'], 'effect': 'allow'})
        profile['permissions'] = {'rules': rules}
        instruction = ('BÀN GIAO QUA TOOL: dùng đúng tool intake/report_decision với '
                       f'lark_thread_id={json.dumps(self.channel.thread_id)} và decision là JSON theo mẫu của lượt này. '
                       'Backend tự lấy bước từ DB; không truyền step. Gọi lại với dữ liệu đã sửa nếu tool báo lỗi. '
                       'Chỉ kết thúc sau khi tool trả accepted=true. Nội dung trả lời cuối không được dùng làm kết quả. '
                       'Các yêu cầu trả JSON bên dưới đều là mẫu cho trường decision của tool.')
        profile['prompt'] = agent.get('prompt', '') + '\n' + instruction
        return profile, env, instruction + '\n\n' + prompt

    def __exit__(self, *_args):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.worker.join()
        with closing(self.channel.connect()) as db, db:
            db.execute("UPDATE agent_invocations SET status = 'abandoned' WHERE id = ? AND status = 'pending'", (self.id,))
