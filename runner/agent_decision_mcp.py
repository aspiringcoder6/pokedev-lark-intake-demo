"""Stdio MCP adapter for the agent's result submission tool."""

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler


TOOL = {
    'name': 'report_decision',
    'description': 'Gửi quyết định/kết quả cho thread Lark hiện tại. Backend lấy bước từ DB. '
                   'Nếu báo lỗi, sửa decision và gọi lại; accepted=true mới hoàn tất bàn giao.',
    'inputSchema': {'type': 'object', 'properties': {
        'lark_thread_id': {'type': 'string'},
        'decision': {'type': 'object', 'additionalProperties': True},
    }, 'required': ['lark_thread_id', 'decision'], 'additionalProperties': False},
}


def call(arguments):
    request = Request(os.environ['INTAKE_DECISION_URL'], data=json.dumps(arguments).encode('utf-8'),
                      headers={'Authorization': 'Bearer ' + os.environ['INTAKE_DECISION_SECRET'],
                               'Content-Type': 'application/json'})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as error:
        result = json.load(error)
    except (URLError, TimeoutError):
        result = {'error': 'Không kết nối được backend; chưa ghi nhận kết quả.'}
    if result.get('accepted') is True and os.getenv('INTAKE_DECISION_ACCEPTED_FILE'):
        Path(os.environ['INTAKE_DECISION_ACCEPTED_FILE']).write_text('accepted', encoding='utf-8')
    return {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
            'isError': 'error' in result}


def main():
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    tool = TOOL
    if schema := os.getenv('INTAKE_DECISION_SCHEMA'):
        inputs = TOOL['inputSchema']
        tool = TOOL | {'inputSchema': inputs | {
            'properties': inputs['properties'] | {'decision': json.loads(schema)},
        }}
    for line in sys.stdin:
        message = {}
        try:
            message = json.loads(line)
            if 'id' not in message:
                continue
            method, params = message.get('method'), message.get('params', {})
            if method == 'initialize':
                result = {'protocolVersion': params.get('protocolVersion', '2024-11-05'),
                          'capabilities': {'tools': {}}, 'serverInfo': {'name': 'intake', 'version': '1.0.0'}}
            elif method == 'tools/list':
                result = {'tools': [tool]}
            elif method == 'tools/call' and params.get('name') == TOOL['name']:
                result = call(params.get('arguments', {}))
            elif method == 'ping':
                result = {}
            else:
                raise ValueError('Unsupported MCP method or tool')
            reply = {'jsonrpc': '2.0', 'id': message['id'], 'result': result}
        except Exception:
            reply = {'jsonrpc': '2.0', 'id': message.get('id'),
                     'error': {'code': -32602, 'message': 'Invalid MCP request'}}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
