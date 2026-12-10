"""Exercise skill selection, Lark gates and the dossier with fixed model responses."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import Intake
from intake_workflow import BRIEF, PLAN, IntakeWorkflow
from store import Store
from test_lark_dialogue import DOSSIER, GROUP, LarkFixture, message


SAMPLE = json.loads(DOSSIER)
SAMPLE_BRIEF = {key: SAMPLE[key] for key in BRIEF}
SAMPLE_PLAN = {key: SAMPLE[key] for key in PLAN}
FRONTIER = {
    'clarifications': [{
        'title': 'Quyền tạo ca', 'question': 'Ban điều hành có tạo ca không?',
        'recommendation': 'Giao quyền tạo ca cho Ban điều hành.',
    }],
}
IMPACT = {
    'findings': ['Dữ liệu ca gắn với số chỗ.'],
    'risks': ['Hai lượt đăng ký có thể tranh một chỗ.'],
    'unknowns': ['Cần đối chiếu schema hiện có.'],
    'verification': ['Kiểm thử hai lượt đăng ký đồng thời.'],
}
OPTIONS = {
    'complexity': 'Medium',
    'options': [
        {'id': 'A', 'title': 'Xây một trang mới', 'approach': 'Màn hình riêng cho lịch trực.',
         'tradeoffs': 'Chủ động về luồng, cần thêm màn hình.'},
        {'id': 'B', 'title': 'Dùng giao diện lịch sẵn có', 'approach': 'Hiện ca trực trong lịch hiện tại.',
         'tradeoffs': 'Tái sử dụng giao diện, cần xác minh API.'},
    ],
    'recommended': 'A',
    'reason': 'Tính năng mới có thể có luồng riêng.',
}


class SkillIntakeTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / 'intake.sqlite3'
        self.transport = LarkFixture()
        self.source = 'CLB cần tính năng mới độc lập để đăng ký ca trực.'
        self.calls = []
        self.reviewed = False
        self.route = 'spec-kit'
        self.restart()

    def restart(self):
        self.store = Store(self.database)
        self.store.recover()
        self.intake = Intake(
            self.store, 'kiro', None, lark=self.transport, chat_id=GROUP,
            dashboard_base='http://127.0.0.1:4319', workflow=IntakeWorkflow('test-only'),
        )

    def do_model(self, prompt, **kwargs):
        self.assertEqual(kwargs['agent']['tools'], [])
        header = prompt.split('\n\nCHỈ DẪN TIN CẬY\n', 1)[0]
        task = header.rsplit('\n\n', 1)[-1]
        data = json.loads(prompt.rsplit('DỮ LIỆU ĐẦU VÀO (JSON)\n', 1)[1])
        self.calls.append((task, data))
        if task.startswith('Chọn hướng đặc tả'):
            self.assertIn('SKILL openspec-explore/SKILL.md', prompt)
            self.assertIn('SKILL speckit-clarify/SKILL.md', prompt)
            return json.dumps({'route': self.route, 'reason': 'Dựa vào mô tả của người dùng.',
                               'evidence_ids': ['S1']})
        if task.startswith('Rà soát mục tiêu'):
            self.assertIn('SKILL grilling/SKILL.md', prompt)
            self.assertIn('SKILL speckit-specify/SKILL.md', prompt)
            self.assertIn('SKILL openspec-new-change/SKILL.md', prompt)
            self.assertEqual(data['routing']['route'], self.route)
            return json.dumps(SAMPLE_BRIEF if self.reviewed else FRONTIER)
        if task.startswith(('Rà ảnh hưởng kỹ thuật', 'Rà ảnh hưởng yêu cầu')):
            skill = 'codebase-design' if task.startswith('Rà ảnh hưởng kỹ thuật') else 'qa-test-planner'
            self.assertIn(f'SKILL {skill}/SKILL.md', prompt)
            self.assertNotIn('impacts', data)
            return json.dumps(IMPACT)
        if task.startswith('So sánh phương án'):
            self.assertIn('SKILL improve-codebase-architecture/SKILL.md', prompt)
            self.assertEqual(set(data['impacts']), {'impact-code', 'impact-requirements'})
            return json.dumps(OPTIONS)
        self.assertTrue(task.startswith('Lập kế hoạch tổng thể'))
        self.assertEqual(data['selected_option']['id'], 'B')
        self.assertEqual(data['brief'], SAMPLE_BRIEF)
        self.assertIn('SKILL speckit-tasks/SKILL.md', prompt)
        self.assertIn('SKILL openspec-continue-change/SKILL.md', prompt)
        self.assertEqual(data['routing']['route'], self.route)
        return json.dumps(SAMPLE_PLAN)

    def analyze(self):
        job = self.store.claim('kiro', True, GROUP)
        self.assertIsNotNone(job)
        self.intake.analyze(job)

    def deliver(self):
        turn = self.store.claim_reply(GROUP)
        self.assertIsNotNone(turn)
        self.intake.reply(turn)
        return self.transport.replies[-1][2]

    def answer(self, suffix, text):
        parent = f'om_bot_{len(self.transport.replies)}'
        return self.intake.receive_lark(message(f'om_{suffix}', text, parent_id=parent))

    def start(self):
        request_id, _ = self.intake.receive_lark(message('om_root', '/yeucau ' + self.source))
        self.assertIn('Đã nhận yêu cầu', self.deliver())
        return request_id

    def test_frontier_confirmation_and_chosen_plan_survive_restarts(self):
        with patch('intake_workflow.run_cli', side_effect=self.do_model):
            request_id = self.start()
            self.analyze()
            self.assertEqual(self.store.detail(request_id)['status'], 'awaiting_answer')
            self.assertIn('Gợi ý trả lời', self.deliver())

            self.restart()
            self.assertEqual(self.answer('answer', 'Ban điều hành tạo ca.'), (request_id, False))
            self.reviewed = True
            self.analyze()
            self.assertIn('/chot', self.deliver())
            self.assertIsNone(self.store.report(request_id))
            self.assertEqual(len(self.calls), 3)

            self.restart()
            stale = message('om_stale', '/chot', parent_id='om_bot_2')
            self.assertIsNone(self.intake.receive_lark(stale))
            self.assertIsNone(self.store.claim('kiro', True, GROUP))
            self.assertEqual(len(self.calls), 3)

            self.answer('confirmed', '/chot')
            self.analyze()
            options = self.deliver()
            self.assertIn('/chon B', options)
            self.assertIn('Đề xuất A', options)
            self.assertEqual(len(self.calls), 6)
            self.assertEqual(self.calls[3][1], self.calls[4][1])
            self.assertIsNone(self.store.report(request_id))

            self.restart()
            self.answer('selected', '/chon B')
            self.analyze()
            result = self.deliver()
            self.assertEqual(len(self.calls), 7)
            self.assertIn('Phương án đã chọn B', result)
            self.assertIn(f'/reports/{request_id}.html', result)
            html = self.store.report(request_id)
            self.assertIn('Đánh giá trước khi lập kế hoạch', html)
            self.assertIn('Ảnh hưởng yêu cầu', html)
            self.assertIn('B · Dùng giao diện lịch sẵn có', html)
            self.assertIn('Ban điều hành tạo ca.', html)
            self.assertIn('FR-01', html)
            self.assertIn('T-01', html)
            self.assertNotIn('/chot', html)
            self.assertEqual(self.store.detail(request_id)['status'], 'ready')
            self.assertIsNone(self.answer('replayed', '/chon A'))
            self.assertIsNone(self.store.claim('kiro', True, GROUP))

    def test_existing_capability_uses_openspec_and_waits_for_option(self):
        self.source = 'CLB đã có lịch trực và cần thêm thông báo vào luồng đó.'
        self.reviewed = True
        self.route = 'openspec'
        with patch('intake_workflow.run_cli', side_effect=self.do_model):
            request_id = self.start()
            self.analyze()
            options = self.deliver()
            self.assertIn('Chọn phương án lập kế hoạch', options)
            self.assertEqual(len(self.calls), 5)
            self.assertIsNone(self.store.report(request_id))
            self.assertIn('/chon B', options)
            self.answer('selected', '/chon B')
            self.analyze()
            self.assertIn('Hướng OpenSpec', self.deliver())
        self.assertIn('Hướng đặc tả · OpenSpec', self.store.report(request_id))

    def test_router_cannot_cite_a_baseline_not_in_the_thread(self):
        fake = {'route': 'openspec', 'reason': 'Yêu cầu thay đổi.', 'evidence_ids': ['S99']}
        with patch('intake_workflow.run_cli', return_value=json.dumps(fake)) as model:
            request_id = self.start()
            self.analyze()
        self.assertEqual(model.call_count, 2)
        detail = self.store.detail(request_id)
        self.assertEqual(detail['status'], 'awaiting_answer')
        self.assertNotIn('reviewing_spec', [step['stage'] for step in detail['steps']])
        self.assertIn('Hiện trạng tính năng', self.deliver())
        self.assertIsNone(self.store.report(request_id))

    def test_router_uses_the_saved_scope_reply_as_evidence(self):
        self.source = 'Viết một app To-Do đơn giản trong một file HTML.'
        answer = 'Đây là một tính năng độc lập, có thể để trong một thư mục riêng.'
        unresolved = {'route': 'unresolved', 'reason': 'Cần xác nhận hiện trạng.', 'evidence_ids': []}
        route = {'route': 'spec-kit', 'reason': 'Người dùng xác nhận phạm vi độc lập.'}
        outputs = [
            unresolved,
            route | {'evidence_ids': ['S2']},
            route | {'route': 'Spec Kit', 'evidence_ids': [' s3 ']},
            SAMPLE_BRIEF,
        ]
        with patch('intake_workflow.run_cli', side_effect=[json.dumps(output) for output in outputs]) as model:
            request_id = self.start()
            self.analyze()
            self.assertIn('Hiện trạng tính năng', self.deliver())
            self.assertEqual(self.answer('scope', answer), (request_id, False))
            self.analyze()

        self.assertEqual(model.call_count, 4)
        marker = 'DỮ LIỆU ĐẦU VÀO (JSON)\n'
        router_input = json.loads(model.call_args_list[1].args[0].rsplit(marker, 1)[1])['conversation']
        self.assertEqual(router_input[0], {'kind': 'request', 'text': self.source, 'source_id': 'S1'})
        self.assertNotIn('source_id', router_input[1])
        self.assertEqual(router_input[2], {'kind': 'answer', 'text': answer, 'source_id': 'S3'})
        self.assertIn('chỉ dùng evidence_ids', model.call_args_list[2].args[0])
        review_input = json.loads(model.call_args_list[3].args[0].rsplit(marker, 1)[1])
        self.assertEqual(review_input['routing'], route | {'evidence': [answer]})
        self.assertEqual(self.store.detail(request_id)['status'], 'awaiting_answer')
        self.assertIn('Xác nhận nội dung hồ sơ', self.deliver())

    def test_router_retries_a_reply_in_the_skill_handoff_format(self):
        yaml_reply = 'route: spec-kit\nstatus: ready_for_spec\nroute_reason: Dựa vào yêu cầu mới.'
        route = {'route': 'spec-kit', 'reason': 'Dựa vào mô tả của người dùng.', 'evidence_ids': ['S1']}
        outputs = [yaml_reply, json.dumps(route), json.dumps(FRONTIER)]
        with patch('intake_workflow.run_cli', side_effect=outputs) as model:
            request_id = self.start()
            self.analyze()

        self.assertEqual(model.call_count, 3)
        first_prompt = model.call_args_list[0].args[0]
        retry_prompt = model.call_args_list[1].args[0]
        self.assertIn('Lượt trước trả sai cấu trúc', retry_prompt)
        source_marker = 'DỮ LIỆU ĐẦU VÀO (JSON)\n'
        self.assertEqual(first_prompt.split(source_marker)[-1], retry_prompt.split(source_marker)[-1])
        self.assertEqual(self.store.detail(request_id)['status'], 'awaiting_answer')
        self.assertIn('Gợi ý trả lời', self.deliver())

    def test_router_stops_after_two_invalid_replies(self):
        with patch('intake_workflow.run_cli', return_value='Chưa đủ bối cảnh.') as model:
            request_id = self.start()
            self.analyze()

        self.assertEqual(model.call_count, 2)
        self.assertEqual(self.store.detail(request_id)['status'], 'failed')
        self.assertIsNone(self.store.claim_reply(GROUP))
        self.assertIsNone(self.store.report(request_id))
