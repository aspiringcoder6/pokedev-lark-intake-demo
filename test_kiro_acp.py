"""Exercise the demo against a local ACP test process, without model calls."""

import os
import sys
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import kiro_runner
from app import Intake
from spec import SAMPLE, run_kiro
from store import Store


ACP_FIXTURE = '''
import json
import os
import sys
from pathlib import Path

assert sys.argv[1:] == ['--agent-engine=v3']
assert not {'LARK_APP_SECRET', 'GITHUB_TOKEN', 'GITHUB_WRITE_TOKEN'} & os.environ.keys()
agent = json.loads(Path('.kiro/agents/intake-dossier.json').read_text(encoding='utf-8'))
assert agent['tools'] == [] and agent['includeMcpJson'] is False

def send(**message):
    print(json.dumps({'jsonrpc': '2.0', **message}), flush=True)

for line in sys.stdin:
    request = json.loads(line)
    request_id = request['id']
    method, params = request['method'], request['params']
    if method == 'initialize':
        send(id=request_id, result={'protocolVersion': 1})
    elif method == 'session/new':
        assert params['cwd'] == str(Path.cwd()) and params['mcpServers'] == []
        assert params['_meta']['kiro']['modeId'] == agent['name']
        mode = Path('mode.txt').read_text(encoding='utf-8')
        send(id=request_id, result={'sessionId': 'acp-demo', 'configOptions': [
            {'id': 'mode', 'currentValue': mode},
        ]})
    elif method == 'session/prompt':
        assert mode == agent['name'] and 'TIN NHẮN NGUỒN' in params['prompt'][0]['text']
        session_id = params['sessionId']
        send(id='permission-test', method='session/request_permission', params={
            'sessionId': session_id, 'options': [
                {'optionId': 'allow', 'kind': 'allow_once'}, {'optionId': 'deny', 'kind': 'reject_once'},
            ],
        })
        permission = json.loads(sys.stdin.readline())
        assert permission['id'] == 'permission-test' and permission['result']['outcome']['optionId'] == 'deny'
        text = Path('answer.json').read_text(encoding='utf-8')
        midpoint = len(text) // 2
        for chunk in (text[:midpoint], text[midpoint:]):
            send(method='session/update', params={'sessionId': session_id, 'update': {
                'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': chunk},
            }})
        send(id=request_id, result={'stopReason': 'end_turn'})
    else:
        raise AssertionError(method)
'''


class IntakeAcpTest(unittest.TestCase):
    def run_intake(self, directory, mode):
        store = Store(Path(directory) / 'intake.sqlite3')
        generate = partial(run_kiro, executable=sys.executable, timeout=15)
        intake = Intake(store, 'kiro', generate)
        request_id = intake.simulate(SAMPLE)

        def make_agent_workspace(**kwargs):
            # On each platform the Python executable can run a fixture script named `acp`.
            folder = TemporaryDirectory(**kwargs)
            workspace = Path(folder.name)
            (workspace / 'acp').write_text(ACP_FIXTURE, encoding='utf-8')
            (workspace / 'mode.txt').write_text(mode, encoding='utf-8')
            (workspace / 'answer.json').write_bytes(Path(__file__).with_name('sample-spec.json').read_bytes())
            return folder

        with patch.object(kiro_runner, 'TemporaryDirectory', make_agent_workspace), patch.dict(os.environ, {
            'KIRO_API_KEY': '', 'LARK_APP_SECRET': 'fixture-only', 'GITHUB_TOKEN': 'fixture-only',
            'GITHUB_WRITE_TOKEN': 'fixture-only',
        }):
            intake.analyze(store.claim('kiro', False, None))
        return store.detail(request_id), store.report(request_id)

    def test_acp_run_publishes_dossier_and_keeps_session_history(self):
        with TemporaryDirectory() as directory:
            request, html = self.run_intake(directory, 'intake-dossier')
        self.assertEqual(request['status'], 'ready')
        self.assertEqual([step['stage'] for step in request['steps']], [
            'received', 'queued', 'analyzing', 'kiro_session', 'validating', 'ready', 'skipped',
        ])
        self.assertIn('Kế hoạch thực hiện', html)
        self.assertIn('FR-01', html)

    def test_unexpected_agent_stops_before_generating_html(self):
        with TemporaryDirectory() as directory:
            request, html = self.run_intake(directory, 'default')
        self.assertEqual(request['status'], 'failed')
        self.assertNotIn('kiro_session', [step['stage'] for step in request['steps']])
        self.assertIn('chưa chọn được agent', request['steps'][-1]['detail'])
        self.assertIsNone(html)


if __name__ == '__main__':
    unittest.main()
