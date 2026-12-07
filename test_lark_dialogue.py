"""Exercise Lark dialogue, durable delivery, and report updates without external calls."""

import json
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import Intake
from lark_transport import EVENT_TYPE
from spec import run_kiro
from store import Store


GROUP = 'oc_demo_group'
DOSSIER = Path(__file__).with_name('sample-spec.json').read_text(encoding='utf-8')


class LarkFixture:
    app_id = 'cli_demo'

    def __init__(self):
        self.replies = []

    def reply(self, message_id, key, text):
        self.replies.append((message_id, key, text))
        return f'om_bot_{len(self.replies)}', 'omt_demo_thread'


def message(message_id, text, *, chat_id=GROUP, **anchors):
    return {
        'header': {'event_type': EVENT_TYPE, 'app_id': LarkFixture.app_id, 'event_id': f'evt_{message_id}'},
        'event': {
            'sender': {'sender_type': 'user'},
            'message': {'chat_type': 'group', 'chat_id': chat_id, 'message_type': 'text',
                        'message_id': message_id, 'content': json.dumps({'text': f'@_user_1 {text}'}), **anchors},
        },
    }


class LarkDialogueTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / 'intake.sqlite3'
        self.transport = LarkFixture()
        self.generate = partial(run_kiro, executable='fixture-only', timeout=3)
        self.restart()

    def restart(self):
        self.store = Store(self.database)
        self.store.recover()
        self.intake = Intake(self.store, 'kiro', self.generate, lark=self.transport, chat_id=GROUP,
                             dashboard_base='http://127.0.0.1:4319')

    def analyze_next(self):
        job = self.store.claim('kiro', True, GROUP)
        self.assertIsNotNone(job)
        self.intake.analyze(job)

    def send_next(self):
        turn = self.store.claim_reply(GROUP)
        self.assertIsNotNone(turn)
        self.intake.reply(turn)

    def test_multi_turn_dossier_with_restart_and_no_public_url(self):
        prompts = []
        outputs = iter([
            'Status\n```json\n{"clarifications":["Ai có quyền tạo ca?"]}\n```',
            '{"clarifications":["Mỗi ca giới hạn bao nhiêu người?"]}',
            DOSSIER,
            DOSSIER,
        ])

        def generate(prompt, **_kwargs):
            prompts.append(json.loads(prompt.split('TIN NHẮN NGUỒN (JSON)\n', 1)[1]))
            return next(outputs)

        with patch('spec.run_cli', side_effect=generate):
            request_id, _ = self.intake.receive_lark(message('om_root', '/yeucau Làm trang đăng ký ca trực'))
            self.analyze_next()
            self.assertEqual(self.store.detail(request_id)['status'], 'awaiting_answer')
            self.assertIsNone(self.store.report(request_id))
            self.send_next()

            self.restart()
            answer = message('om_answer_1', 'Ban điều hành tạo ca.', parent_id='om_bot_1')
            self.assertEqual(self.intake.receive_lark(answer), (request_id, False))
            self.assertEqual(self.intake.receive_lark(answer), (request_id, True))
            self.analyze_next()
            self.send_next()

            answer = message('om_answer_2', 'Giới hạn 5 người.', thread_id='omt_demo_thread')
            self.assertEqual(self.intake.receive_lark(answer), (request_id, False))
            self.analyze_next()
            self.send_next()

            detail = self.store.detail(request_id)
            self.assertEqual(detail['status'], 'ready')
            self.assertEqual(detail['delivery'], 'sent')
            self.assertEqual([turn['kind'] for turn in detail['conversation']],
                             ['question', 'answer', 'question', 'answer', 'report'])
            self.assertIn('Giới hạn 5 người.', self.store.report(request_id))
            self.assertIn('Kế hoạch thực hiện', self.transport.replies[2][2])
            local_link = f'http://127.0.0.1:4319/reports/{request_id}.html'
            self.assertIn(local_link, self.transport.replies[2][2])
            self.assertEqual([turn['kind'] for turn in prompts[2]['conversation']],
                             ['question', 'answer', 'question', 'answer'])
            self.assertEqual({root for root, _, _ in self.transport.replies}, {'om_root'})
            self.assertEqual(len({key for _, key, _ in self.transport.replies}), 3)

            self.intake.public_base = 'https://reports.example.test'
            self.assertEqual(self.intake.receive_lark(message('om_update', 'Thêm ca chiều.', parent_id='om_bot_3')),
                             (request_id, False))
            self.assertIsNotNone(self.store.report(request_id))
            self.analyze_next()
            self.send_next()
            self.assertIn(f'https://reports.example.test/reports/{request_id}.html', self.transport.replies[-1][2])
            self.assertNotIn(local_link, self.transport.replies[-1][2])
            self.assertIn('Thêm ca chiều.', self.store.report(request_id))

    def test_ignores_unbound_and_conflicting_replies_and_discards_stale_result(self):
        request_id, _ = self.intake.receive_lark(message('om_first', '/yeucau Lập hồ sơ A'))
        self.intake.receive_lark(message('om_second', '/yeucau Lập hồ sơ B'))
        self.assertIsNone(self.intake.receive_lark(message('om_unbound', 'Nội dung rời')))
        self.assertIsNone(self.intake.receive_lark(message('om_other_group', 'Bổ sung', chat_id='oc_other',
                                                          root_id='om_first')))
        self.assertIsNone(self.intake.receive_lark(message('om_conflict', 'Bổ sung', root_id='om_first',
                                                          parent_id='om_second')))
        job = self.store.claim('kiro', True, GROUP)
        self.assertEqual(job['id'], request_id)
        self.intake.receive_lark(message('om_new', 'Cần thêm dữ liệu này.', root_id='om_first'))
        with patch('spec.run_cli', return_value=DOSSIER):
            self.intake.analyze(job)
        self.assertEqual(self.store.detail(request_id)['status'], 'queued')
        self.assertIsNone(self.store.claim_reply(GROUP))

    def test_recovers_legacy_pending_report_and_preserves_ambiguous_delivery(self):
        request_id, _ = self.intake.receive_lark(message('om_root', '/yeucau Lập hồ sơ cũ'))
        with closing(self.store.connect()) as db, db:
            db.execute('''
                UPDATE requests SET status = 'ready', title = ?, html = ?, delivery = 'pending' WHERE id = ?
            ''', ('Hồ sơ cũ', '<html>Hồ sơ cũ</html>', request_id))
        self.restart()
        self.restart()
        pending = self.store.claim_reply(GROUP)
        self.assertEqual(pending['request_id'], request_id)
        self.assertEqual(pending['reply_key'], request_id)
        self.restart()
        self.assertIsNone(self.store.claim_reply(GROUP))
        self.assertEqual(self.store.detail(request_id)['delivery'], 'unconfirmed')
        self.assertEqual(self.store.report(request_id), '<html>Hồ sơ cũ</html>')
