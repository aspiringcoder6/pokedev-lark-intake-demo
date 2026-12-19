import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from lark_transport import intake_control
from utils.lark_permissions import LarkPermissions


def now():
    return datetime.now(UTC).isoformat(timespec='milliseconds')


def lock_worker(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(path.with_name(path.name + '-worker'), timeout=0)
    try:
        lock.execute('BEGIN EXCLUSIVE')
    except sqlite3.Error:
        lock.close()
        raise
    return lock


class Store:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript('''
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, source TEXT NOT NULL, engine TEXT NOT NULL,
                    event_id TEXT NOT NULL, message_id TEXT NOT NULL, chat_id TEXT NOT NULL,
                    message TEXT NOT NULL, created TEXT NOT NULL, status TEXT NOT NULL,
                    duplicates INTEGER NOT NULL DEFAULT 0, title TEXT, html TEXT,
                    delivery TEXT, reply_message_id TEXT,
                    UNIQUE (source, event_id), UNIQUE (source, message_id)
                );
                CREATE TABLE IF NOT EXISTS steps (
                    sequence INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
                    stage TEXT NOT NULL, detail TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS request_steps ON steps(request_id, sequence);
                CREATE TABLE IF NOT EXISTS lark_turns (
                    sequence INTEGER PRIMARY KEY,
                    request_id TEXT NOT NULL REFERENCES requests(id),
                    kind TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL,
                    event_id TEXT UNIQUE, message_id TEXT UNIQUE, thread_id TEXT,
                    delivery TEXT, reply_key TEXT UNIQUE
                );
                CREATE INDEX IF NOT EXISTS lark_request_turns ON lark_turns(request_id, sequence);
                CREATE TABLE IF NOT EXISTS lark_skill_gates (
                    sequence INTEGER PRIMARY KEY REFERENCES lark_turns(sequence),
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runner_gate_checkpoints (
                    sequence INTEGER PRIMARY KEY REFERENCES lark_turns(sequence),
                    checkpoint_id TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS kiro_sessions (
                    request_id TEXT PRIMARY KEY REFERENCES requests(id),
                    session_id TEXT NOT NULL UNIQUE
                );
            ''')
            # Keep one canonical Lark thread per request, including across restarts.
            with db:
                columns = {row['name'] for row in db.execute('PRAGMA table_info(requests)')}
                if 'thread_id' not in columns:
                    db.execute('ALTER TABLE requests ADD COLUMN thread_id TEXT')
                for name, definition in (
                    ('in_flight', 'INTEGER NOT NULL DEFAULT 0'),
                    ('processed_sequence', 'INTEGER NOT NULL DEFAULT 0'),
                    ('claimed_sequence', 'INTEGER NOT NULL DEFAULT 0'),
                    ('workflow_json', 'TEXT'),
                ):
                    if name not in columns:
                        db.execute(f'ALTER TABLE requests ADD COLUMN {name} {definition}')
                if 'processed_sequence' not in columns:
                    # Everything before a previously delivered gate/report was already incorporated.
                    db.execute('''
                        UPDATE requests SET processed_sequence = COALESCE((
                            SELECT MAX(sequence) FROM lark_turns t WHERE t.request_id = requests.id
                            AND kind IN ('question', 'report') AND delivery IN ('sent', 'unconfirmed')
                        ), 0)
                    ''')
                db.execute('''
                    CREATE UNIQUE INDEX IF NOT EXISTS lark_thread_request
                    ON requests(chat_id, thread_id) WHERE source = 'lark' AND thread_id IS NOT NULL
                ''')
                # Backfill only unambiguous legacy associations; never guess an owner.
                db.execute('''
                    WITH candidates AS (
                        SELECT r.id, r.chat_id, MIN(t.thread_id) AS thread_id
                        FROM requests r JOIN lark_turns t ON t.request_id = r.id
                        WHERE r.source = 'lark' AND t.thread_id IS NOT NULL
                        GROUP BY r.id HAVING COUNT(DISTINCT t.thread_id) = 1
                    )
                    UPDATE requests SET thread_id = (
                        SELECT c.thread_id FROM candidates c WHERE c.id = requests.id
                    ) WHERE source = 'lark' AND thread_id IS NULL AND id IN (
                        SELECT c.id FROM candidates c WHERE NOT EXISTS (
                            SELECT 1 FROM requests other JOIN lark_turns t ON t.request_id = other.id
                            WHERE other.source = 'lark' AND other.chat_id = c.chat_id
                                AND other.id != c.id AND t.thread_id = c.thread_id
                        ) AND NOT EXISTS (
                            SELECT 1 FROM requests other WHERE other.source = 'lark'
                                AND other.chat_id = c.chat_id AND other.thread_id = c.thread_id
                                AND other.id != c.id
                        )
                    )
                ''')

        self.permissions = LarkPermissions(self.connect)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def log(db, request_id, stage, detail):
        db.execute(
            'INSERT INTO steps(request_id, stage, detail, time) VALUES (?, ?, ?, ?)',
            (request_id, stage, detail, now()),
        )

    def add(self, event, source, engine, *, require_thread=False, auto_implement=False):
        request_id = str(uuid4())
        with closing(self.connect()) as db, db:
            if source == 'lark':
                db.execute('BEGIN IMMEDIATE')
                existing = db.execute('''
                    SELECT id FROM requests WHERE source = 'lark'
                        AND (event_id = :event_id OR message_id = :message_id)
                    UNION ALL
                    SELECT request_id FROM lark_turns WHERE kind = 'answer'
                        AND (event_id = :event_id OR message_id = :message_id)
                    LIMIT 1
                ''', event).fetchone()
                if existing:
                    db.execute('UPDATE requests SET duplicates = duplicates + 1 WHERE id = ?', (existing[0],))
                    return existing[0], True
                if not event.get('starts_request', True):
                    return self.add_answer(db, event, engine)
                if any(event.get(key) and event[key] != event['message_id'] for key in ('parent_id', 'root_id')):
                    # /yeucau opens a request only as a new group message.
                    # It must never create another dossier inside an existing thread.
                    return None
                if event.get('thread_id') and db.execute('''
                    SELECT 1 FROM requests r WHERE r.source = 'lark' AND r.chat_id = ?
                        AND (r.thread_id = ? OR EXISTS (SELECT 1 FROM lark_turns t
                             WHERE t.request_id = r.id AND t.thread_id = ?)) LIMIT 1
                ''', (event['chat_id'], event['thread_id'], event['thread_id'])).fetchone():
                    return None

            requester_id = self.permissions.remember_sender(db, event) if source == 'lark' else None
            inserted = db.execute('''
                INSERT INTO requests(id, source, engine, event_id, message_id, chat_id, message, created, status, requester_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?) ON CONFLICT DO NOTHING
            ''', (request_id, source, engine, event['event_id'], event['message_id'],
                  event['chat_id'], event['message'], now(), requester_id)).rowcount
            if not inserted:
                row = db.execute('''
                    SELECT id FROM requests WHERE source = ? AND (event_id = ? OR message_id = ?)
                    ORDER BY (event_id = ?) DESC LIMIT 1
                ''', (source, event['event_id'], event['message_id'], event['event_id'])).fetchone()
                request_id = row['id']
                db.execute('UPDATE requests SET duplicates = duplicates + 1 WHERE id = ?', (request_id,))
                return request_id, True
            if source == 'lark' and auto_implement:
                db.execute('UPDATE requests SET workflow_json = ? WHERE id = ?',
                           (json.dumps({'pipeline_version': 2}), request_id))
            self.log(db, request_id, 'received', 'Đã lưu sự kiện im.message.receive_v1.')
            if source == 'lark' and event.get('thread_id'):
                self.bind_thread(db, request_id, event['thread_id'])
            elif source == 'lark' and require_thread:
                # Atomic with INSERT: no worker can claim before the thread-establishing ack is queued.
                self.queue_reply(db, request_id, 'ack', 'Đã nhận yêu cầu. Mình sẽ xử lý hồ sơ trong thread này.')
            self.log(db, request_id, 'queued', 'Yêu cầu đã vào hàng đợi xử lý.')
            return request_id, False

    def add_answer(self, db, event, engine):
        # Native IDs bind a reply to one conversation in the same group.
        matches = db.execute('''
            SELECT r.id, r.status FROM requests r
            WHERE r.source = 'lark' AND r.chat_id = :chat_id AND r.engine = :engine
                AND (
                    r.message_id IN (:parent_id, :root_id)
                    OR r.reply_message_id IN (:parent_id, :root_id)
                    OR r.thread_id = :thread_id
                    OR EXISTS (
                        SELECT 1 FROM lark_turns t WHERE t.request_id = r.id
                            AND (t.message_id IN (:parent_id, :root_id) OR t.thread_id = :thread_id)
                    )
                )
            LIMIT 2
        ''', {
            'chat_id': event['chat_id'], 'engine': engine,
            'parent_id': event.get('parent_id'), 'root_id': event.get('root_id'), 'thread_id': event.get('thread_id'),
        }).fetchall()

        if len(matches) != 1:
            return None
        request_id, status = matches[0]
        current = db.execute('SELECT requester_id, workflow_json FROM requests WHERE id = ?', (request_id,)).fetchone()
        execution = (json.loads(current['workflow_json']) if current['workflow_json'] else {}).get('execution')
        sender_id = None
        if execution:
            # Execution accepts user input only at the merge approval gate, from the request owner.
            if execution['phase'] != 'awaiting_approval' or event['message'].strip() != '/chot':
                return None
            sender_id = self.permissions.remember_sender(db, event)
            if not sender_id or sender_id != current['requester_id']:
                return None
        if intake_control(event['message']):
            active_gate = db.execute('''
                SELECT g.payload, t.message_id FROM lark_turns t
                LEFT JOIN lark_skill_gates g ON t.sequence = g.sequence
                WHERE t.request_id = ? AND t.kind IN ('question', 'report')
                    AND t.delivery IN ('sending', 'sent', 'unconfirmed')
                ORDER BY t.sequence DESC LIMIT 1
            ''', (request_id,)).fetchone()
            if status != 'awaiting_answer' or not active_gate or not active_gate['payload']:
                return None
            kind = json.loads(active_gate['payload'])['kind']
            if kind not in {'confirmation', 'choice', 'merge_approval', 'repository_confirmation'}:
                return None
            if kind == 'repository_confirmation':
                if event['message'].strip() != '/chot' or not current['requester_id']:
                    return None
                sender_id = self.permissions.remember_sender(db, event)
                if sender_id != current['requester_id']:
                    return None
            parent = event.get('parent_id')
            if parent and parent != active_gate['message_id'] and db.execute('''
                SELECT 1 FROM lark_turns WHERE request_id = ? AND message_id = ?
                    AND kind IN ('question', 'report') LIMIT 1
            ''', (request_id, parent)).fetchone():
                # A reply to an old bot gate cannot approve the currently displayed gate.
                return None
        if not self.bind_thread(db, request_id, event.get('thread_id')):
            return None
        if sender_id is None:
            sender_id = self.permissions.remember_sender(db, event)
        db.execute('''
            INSERT INTO lark_turns(request_id, kind, text, created, event_id, message_id, thread_id, sender_id)
            VALUES (?, 'answer', ?, ?, ?, ?, ?, ?)
        ''', (request_id, event['message'], now(), event['event_id'], event['message_id'], event.get('thread_id'), sender_id))
        db.execute("UPDATE lark_turns SET delivery = 'superseded' WHERE request_id = ? AND delivery = 'pending' AND kind != 'ack'",
                   (request_id,))
        db.execute('''
            UPDATE requests SET status = 'queued',
                delivery = CASE WHEN delivery = 'pending' THEN 'superseded' ELSE delivery END
            WHERE id = ?
        ''', (request_id,))
        self.log(db, request_id, 'answer_received', 'Đã lưu tin bổ sung trong thread Lark.')
        self.log(db, request_id, 'queued', 'Đã xếp hàng lượt phân tích với thông tin bổ sung.')
        return request_id, False

    @staticmethod
    def bind_thread(db, request_id, thread_id):
        if not thread_id:
            return True
        request = db.execute('SELECT chat_id, thread_id FROM requests WHERE id = ?', (request_id,)).fetchone()
        if request['thread_id']:
            return request['thread_id'] == thread_id
        if db.execute('''
            SELECT 1 FROM lark_turns WHERE request_id = ? AND thread_id IS NOT NULL AND thread_id != ? LIMIT 1
        ''', (request_id, thread_id)).fetchone():
            return False
        # Legacy turns also count: an ambiguous old thread cannot be reassigned.
        conflict = db.execute('''
            SELECT 1 FROM requests r WHERE r.source = 'lark' AND r.chat_id = ? AND r.id != ?
                AND (r.thread_id = ? OR EXISTS (
                    SELECT 1 FROM lark_turns t WHERE t.request_id = r.id AND t.thread_id = ?
                )) LIMIT 1
        ''', (request['chat_id'], request_id, thread_id, thread_id)).fetchone()
        if conflict:
            return False
        db.execute('UPDATE requests SET thread_id = ? WHERE id = ?', (thread_id, request_id))
        return True

    def claim(self, engine, live, chat_id):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''
                UPDATE requests SET status = 'analyzing', in_flight = 1 WHERE id = (
                    SELECT id FROM requests r WHERE status = 'queued' AND in_flight = 0 AND engine = ?
                    AND (source = 'simulation' OR (? AND (? IS NULL OR chat_id = ?)))
                    AND NOT EXISTS (SELECT 1 FROM lark_turns t WHERE t.request_id = r.id
                                    AND t.delivery IN ('pending', 'sending'))
                    ORDER BY created, rowid LIMIT 1
                ) RETURNING id, source, message, created, chat_id, thread_id, workflow_json, processed_sequence, requester_id
            ''', (engine, live, chat_id, chat_id)).fetchone()
            if not row:
                return None
            label = 'Kiro CLI đang phân tích tin nhắn.' if engine == 'kiro' else 'Đang chạy bộ tạo hồ sơ mẫu.'
            self.log(db, row['id'], 'analyzing', label)
            turns = db.execute('''
                SELECT t.sequence, t.kind, t.text, t.sender_id, g.payload FROM lark_turns t
                LEFT JOIN lark_skill_gates g ON g.sequence = t.sequence
                WHERE t.request_id = ? AND (t.kind = 'answer'
                    OR (t.kind IN ('question', 'report') AND t.delivery IN ('sent', 'unconfirmed')))
                ORDER BY t.sequence
            ''', (row['id'],))
            history = list(turns)
            job = {**dict(row), 'dialogue': [{'kind': t['kind'], 'text': t['text']} for t in history]}
            claimed = max((t['sequence'] for t in history if t['kind'] == 'answer'), default=0)
            db.execute('UPDATE requests SET claimed_sequence = ? WHERE id = ?', (claimed, row['id']))
            job['workflow'] = json.loads(row['workflow_json']) if row['workflow_json'] else {}
            consumed = max(row['processed_sequence'], job['workflow'].get('input_sequence', 0))
            job['new_answers'] = [t['text'] for t in history if t['kind'] == 'answer' and t['sequence'] > consumed]
            job['new_answer_turns'] = [dict(t) for t in history if t['kind'] == 'answer' and t['sequence'] > consumed]
            job['input_sequence'] = claimed
            session = db.execute('SELECT session_id FROM kiro_sessions WHERE request_id = ?', (row['id'],)).fetchone()
            job['kiro_session_id'] = session['session_id'] if session else None
            checkpoint = db.execute('''
                SELECT c.checkpoint_id FROM runner_gate_checkpoints c JOIN lark_turns t ON t.sequence = c.sequence
                WHERE t.request_id = ? ORDER BY c.sequence DESC LIMIT 1
            ''', (row['id'],)).fetchone()
            if checkpoint:
                job['runner_checkpoint'] = checkpoint['checkpoint_id']
            outgoing = next((turn for turn in reversed(history) if turn['kind'] != 'answer'), None)
            if outgoing and outgoing['payload']:
                job['skill_gate'] = json.loads(outgoing['payload'])
                job['answers_since_gate'] = [
                    turn['text'] for turn in history
                    if turn['kind'] == 'answer' and turn['sequence'] > outgoing['sequence']
                ]
            elif outgoing and outgoing['kind'] == 'report' and not job['workflow']:
                # Legacy completed dossiers kept their brief in the preceding choice gate.
                previous = next((turn for turn in reversed(history) if turn['payload']), None)
                if previous:
                    legacy = json.loads(previous['payload']).get('state')
                    if legacy and legacy.get('brief') and legacy.get('routing'):
                        job['workflow'] = {'phase': 'ready', 'state': legacy | {'previous_report': outgoing['text']},
                                           'input_sequence': row['processed_sequence']}
            return job

    def checkpoint(self, request_id, state):
        with closing(self.connect()) as db, db:
            db.execute('UPDATE requests SET workflow_json = ? WHERE id = ? AND in_flight = 1',
                       (json.dumps(state, ensure_ascii=False), request_id))

    def document(self, request_id, title, html):
        with closing(self.connect()) as db, db:
            db.execute('UPDATE requests SET title = ?, html = ? WHERE id = ?', (title, html, request_id))

    def notice(self, request_id, key, text):
        reply_key = str(uuid5(NAMESPACE_URL, f'progress:{request_id}:{key}'))
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM lark_turns WHERE reply_key = ?', (reply_key,)).fetchone():
                self.queue_reply(db, request_id, 'progress', text, reply_key)

    def has_new_answers(self, request_id):
        with closing(self.connect()) as db:
            return self.newer_answers(db, request_id)

    @staticmethod
    def newer_answers(db, request_id):
        return db.execute('''
            SELECT 1 FROM lark_turns t JOIN requests r ON r.id = t.request_id
            WHERE r.id = ? AND t.kind = 'answer' AND t.sequence > r.claimed_sequence LIMIT 1
        ''', (request_id,)).fetchone() is not None

    def release(self, request_id):
        with closing(self.connect()) as db, db:
            # An input received during analysis cannot make the same thread claimable until release.
            db.execute('''
                UPDATE requests SET in_flight = 0 WHERE id = ?
            ''', (request_id,))

    def save_kiro_session(self, request_id, session_id):
        with closing(self.connect()) as db, db:
            db.execute('''
                INSERT INTO kiro_sessions(request_id, session_id) VALUES (?, ?)
                ON CONFLICT(request_id) DO UPDATE SET session_id = excluded.session_id
            ''', (request_id, session_id))
            self.log(db, request_id, 'kiro_session', 'Đã lưu phiên Kiro với agent lập hồ sơ.')

    def kiro_session_id(self, request_id):
        with closing(self.connect()) as db:
            row = db.execute('SELECT session_id FROM kiro_sessions WHERE request_id = ?', (request_id,)).fetchone()
            return row['session_id'] if row else None

    def step(self, request_id, stage, detail):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            status = db.execute('SELECT status, in_flight FROM requests WHERE id = ?', (request_id,)).fetchone()
            if not status or not (status['status'] == 'analyzing' or status['in_flight']):
                return
            self.log(db, request_id, stage, detail)
            if stage == 'failed':
                db.execute("UPDATE requests SET status = 'failed' WHERE id = ?", (request_id,))

    @staticmethod
    def queue_reply(db, request_id, kind, text, reply_key=None):
        return db.execute('''
            INSERT INTO lark_turns(request_id, kind, text, created, delivery, reply_key)
            VALUES (?, ?, ?, ?, 'pending', ?)
        ''', (request_id, kind, text, now(), reply_key or str(uuid4()))).lastrowid

    def ask(self, request_id, text, *, gate=None, runner_checkpoint=None):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self.newer_answers(db, request_id):
                db.execute("UPDATE requests SET status = 'queued', processed_sequence = claimed_sequence WHERE id = ?",
                           (request_id,))
                return
            updated = db.execute('''
                UPDATE requests SET status = 'awaiting_answer', processed_sequence = claimed_sequence
                WHERE id = ? AND status = 'analyzing'
            ''', (request_id,))
            if updated.rowcount:
                sequence = self.queue_reply(db, request_id, 'question', text)
                if runner_checkpoint is not None:
                    db.execute('INSERT INTO runner_gate_checkpoints(sequence, checkpoint_id) VALUES (?, ?)',
                               (sequence, str(runner_checkpoint)))
                if gate:
                    db.execute('INSERT INTO lark_skill_gates(sequence, payload) VALUES (?, ?)',
                               (sequence, json.dumps(gate, ensure_ascii=False)))
                detail = {
                    'confirmation': 'Đang chờ người dùng xác nhận nội dung hồ sơ.',
                    'choice': 'Đang chờ người dùng chọn phương án để lập kế hoạch.',
                    'repository_confirmation': 'Đang chờ người tạo hồ sơ xác nhận danh sách repo.',
                    'merge_approval': 'Đang chờ người tạo hồ sơ approve kết quả trước khi merge.',
                }.get(gate['kind'] if gate else None, 'Kiro cần thông tin bổ sung để lập hồ sơ.')
                self.log(db, request_id, 'awaiting_answer', detail)

    def publish(self, request_id, title, html, reply_text=None):
        delivery = 'pending' if reply_text is not None else 'skipped'
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self.newer_answers(db, request_id):
                db.execute("UPDATE requests SET status = 'queued', processed_sequence = claimed_sequence WHERE id = ?",
                           (request_id,))
                return
            updated = db.execute('''
                UPDATE requests SET status = 'ready', title = ?, html = ?, delivery = ?,
                    processed_sequence = claimed_sequence WHERE id = ?
                    AND status = 'analyzing'
            ''', (title, html, delivery, request_id))
            if not updated.rowcount:
                return
            self.log(db, request_id, 'ready', 'Hồ sơ và kế hoạch đã có trang HTML.')
            if reply_text is None:
                self.log(db, request_id, 'skipped', 'Sự kiện mô phỏng. Link có sẵn trên dashboard.')
            else:
                self.queue_reply(db, request_id, 'report', reply_text)

    def claim_reply(self, chat_id):
        with closing(self.connect()) as db, db:
            turn = db.execute('''
                UPDATE lark_turns SET delivery = 'sending' WHERE sequence = (
                    SELECT t.sequence FROM lark_turns t JOIN requests r ON r.id = t.request_id
                    WHERE t.delivery = 'pending' AND r.source = 'lark' AND (? IS NULL OR r.chat_id = ?)
                    AND (r.in_flight = 0 OR t.kind = 'progress') AND NOT EXISTS (
                        SELECT 1 FROM lark_turns other WHERE other.request_id = t.request_id AND other.delivery = 'sending'
                    )
                    ORDER BY t.sequence LIMIT 1
                ) RETURNING sequence, request_id, kind, text, reply_key
            ''', (chat_id, chat_id)).fetchone()
            if not turn:
                return None
            request_id = turn['request_id']
            root = db.execute('SELECT message_id FROM requests WHERE id = ?', (request_id,)).fetchone()
            if turn['kind'] == 'report':
                db.execute("UPDATE requests SET delivery = 'sending' WHERE id = ?", (request_id,))
            self.log(db, request_id, 'sending', 'Đang gửi tin trả lời trong thread Lark.')
            return {**dict(turn), 'message_id': root['message_id']}

    def finish_reply(self, sequence, state, note, reply_id=None, thread_id=None):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            pending = db.execute('''
                SELECT request_id FROM lark_turns WHERE sequence = ? AND delivery = 'sending'
            ''', (sequence,)).fetchone()
            if pending and not self.bind_thread(db, pending['request_id'], thread_id):
                state, thread_id = 'unconfirmed', None
                note = 'Thread Lark không khớp hồ sơ hoặc đã thuộc yêu cầu khác. Cần kiểm tra tin đã gửi.'
            turn = db.execute('''
                UPDATE lark_turns SET delivery = ?, message_id = ?, thread_id = ?
                WHERE sequence = ? AND delivery = 'sending' RETURNING request_id, kind
            ''', (state, reply_id, thread_id, sequence)).fetchone()
            if turn:
                request_id = turn['request_id']
                if turn['kind'] == 'report':
                    db.execute('''
                        UPDATE requests SET delivery = ?, reply_message_id = COALESCE(?, reply_message_id)
                        WHERE id = ?
                    ''', (state, reply_id, request_id))
                self.log(db, request_id, state, note)
                return state

    def runner_gate_waiting(self, request_id, sequence):
        with closing(self.connect()) as db:
            return db.execute('''
                SELECT 1 FROM lark_turns t JOIN requests r ON r.id = t.request_id
                JOIN runner_gate_checkpoints c ON c.sequence = t.sequence
                WHERE r.id = ? AND t.sequence = ? AND t.delivery = 'sent'
                    AND r.status = 'awaiting_answer' AND r.in_flight = 0
                    AND NOT EXISTS (SELECT 1 FROM lark_turns newer WHERE newer.request_id = r.id
                                    AND newer.kind IN ('question', 'answer') AND newer.sequence > t.sequence)
            ''', (request_id, sequence)).fetchone() is not None

    def runner_finished(self, request_id):
        with closing(self.connect()) as db:
            return db.execute('''
                SELECT 1 FROM requests WHERE id = ? AND in_flight = 0 AND status IN ('ready', 'failed')
            ''', (request_id,)).fetchone() is not None

    def recover(self):
        with closing(self.connect()) as db, db:
            resumed = db.execute('''
                UPDATE requests SET status = 'queued'
                WHERE status = 'analyzing' AND source = 'lark' RETURNING id
            ''').fetchall()
            for row in resumed:
                self.log(db, row['id'], 'queued', 'Tiếp tục phân tích yêu cầu Lark sau khi khởi động lại.')
            for row in db.execute("UPDATE requests SET status = 'failed' WHERE status = 'analyzing' RETURNING id"):
                self.log(db, row['id'], 'failed', 'App dừng giữa lượt phân tích. Có thể gửi lại yêu cầu.')
            interrupted = db.execute('''
                UPDATE lark_turns SET delivery = 'unconfirmed' WHERE delivery = 'sending'
                RETURNING request_id, kind
            ''').fetchall()
            for turn in interrupted:
                if turn['kind'] == 'report':
                    db.execute("UPDATE requests SET delivery = 'unconfirmed' WHERE id = ?", (turn['request_id'],))
                self.log(db, turn['request_id'], 'unconfirmed', 'App dừng khi gửi tin. Kiểm tra thread Lark.')
            for row in db.execute("UPDATE requests SET delivery = 'unconfirmed' WHERE delivery = 'sending' RETURNING id"):
                self.log(db, row['id'], 'unconfirmed', 'App dừng khi gửi link. Kiểm tra tin trả lời trong Lark.')
            # The previous schema kept pending report replies on the request.
            pending_links = db.execute('''
                SELECT r.id, r.title FROM requests r
                WHERE r.source = 'lark' AND r.status = 'ready' AND r.delivery = 'pending'
                    AND NOT EXISTS (SELECT 1 FROM lark_turns t WHERE t.request_id = r.id AND t.kind = 'report')
            ''').fetchall()
            for row in pending_links:
                self.queue_reply(db, row['id'], 'report', f"Hồ sơ đã sẵn sàng. {row['title']}", reply_key=row['id'])
            db.execute('UPDATE requests SET in_flight = 0')

    def overview(self):
        with closing(self.connect()) as db:
            counts = dict(db.execute('SELECT status, COUNT(*) FROM requests GROUP BY status'))
            rows = db.execute('''
                SELECT id, source, engine, status, created, COALESCE(title, SUBSTR(message, 1, 130)) AS title
                FROM requests ORDER BY created DESC, rowid DESC LIMIT 50
            ''')
            return counts, [dict(row) for row in rows]

    def detail(self, request_id):
        with closing(self.connect()) as db:
            row = db.execute('''
                SELECT id, source, engine, event_id, message_id, chat_id, message, created, status,
                       duplicates, title, delivery, reply_message_id, thread_id, html IS NOT NULL AS has_report
                FROM requests WHERE id = ?
            ''', (request_id,)).fetchone()
            if not row:
                return None
            steps = db.execute(
                'SELECT stage, detail, time FROM steps WHERE request_id = ? ORDER BY sequence', (request_id,)
            )
            conversation = db.execute('''
                SELECT kind, text, created, delivery FROM lark_turns WHERE request_id = ? AND kind != 'root'
                ORDER BY sequence
            ''', (request_id,))
            return {**dict(row), 'steps': [dict(step) for step in steps],
                    'conversation': [dict(turn) for turn in conversation]}

    def report(self, request_id):
        with closing(self.connect()) as db:
            row = db.execute('SELECT html FROM requests WHERE id = ?', (request_id,)).fetchone()
            return row['html'] if row else None
