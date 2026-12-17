"""GitHub MCP gateway. GitHub credentials stay in the orchestrator."""

import asyncio
from contextlib import closing
from dataclasses import dataclass, field
import base64
import hmac
import json
import re
import secrets
from urllib.parse import quote, urlencode
from uuid import uuid4

from aiohttp import web
from utils.delivery_github import DeliveryGitHub


READ_TOOLS = ('get_file_contents', 'get_commit', 'search_code', 'list_pull_requests', 'pull_request_read')
WRITE_TOOLS = ('create_pull_request', 'merge_pull_request')


def tool(name, description, properties, required):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': {'owner': {'type': 'string'}, 'repo': {'type': 'string'}, **properties},
        'required': ['owner', 'repo', *required], 'additionalProperties': False}}


S = {'type': 'string'}
N = {'type': 'integer', 'minimum': 1}
TOOLS = [
    tool('get_file_contents', 'Read a GitHub file or list a directory.', {'path': S, 'ref': S}, []),
    tool('get_commit', 'Read a commit or branch HEAD.', {'sha': S}, ['sha']),
    tool('search_code', 'Search code within this repository.', {'query': S, 'page': N, 'perPage': N}, ['query']),
    tool('list_pull_requests', 'Find existing pull requests.', {'head': S, 'base': S, 'state': S}, []),
    tool('pull_request_read', 'Read PR state, diff, files, or commits.', {'pullNumber': N, 'method': S}, ['pullNumber']),
    tool('create_pull_request', 'Backend only: open a pull request.',
         {'head': S, 'base': S, 'title': S, 'body': S, 'draft': {'type': 'boolean'}}, ['head', 'base', 'title']),
    tool('merge_pull_request', 'Backend only: merge an evaluated PR at its expected HEAD.',
         {'pullNumber': N, 'expectedHeadSha': S, 'merge_method': S}, ['pullNumber', 'expectedHeadSha']),
]


@dataclass
class Grant:
    request_id: str
    requester_id: str | None
    repositories: set
    secret: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    writer: bool = False


class GitHubGateway:
    def __init__(self, github, permissions=None, connect=None):
        self.github, self.permissions, self.connect = github, permissions, connect
        self.delivery = DeliveryGitHub(github)
        self.grants = {}

    def issue(self, request_id, *, requester_id=None, repositories=None, writer=False):
        accessible = {row['full_name'].casefold() for row in self.github.repositories()}
        selected = accessible if repositories is None else {name.casefold() for name in repositories}
        if not selected <= accessible:
            raise ValueError('Gateway không được cấp repo ngoài installation GitHub App.')
        key = str(uuid4())
        grant = Grant(str(request_id), requester_id, selected, writer=writer)
        self.grants[key] = grant
        return key, {'path': '/mcp/github/' + key, 'secret': grant.secret}

    def revoke(self, key):
        self.grants.pop(key, None)

    def add_routes(self, app, authorize_peer):
        async def receive(request):
            grant = self.grants.get(request.match_info['grant'])
            if grant is None or not hmac.compare_digest(
                    request.headers.get('Authorization', '').encode(), ('Bearer ' + grant.secret).encode()):
                raise web.HTTPForbidden()
            authorize_peer(request, grant.request_id)
            try:
                message = await request.json()
                if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
                    raise ValueError('Invalid MCP request')
                if 'id' not in message:
                    return web.Response(status=202)
                method, params = message.get('method'), message.get('params', {})
                if method == 'initialize':
                    result = {'protocolVersion': params.get('protocolVersion', '2025-03-26'),
                              'capabilities': {'tools': {}}, 'serverInfo': {'name': 'github-gateway', 'version': '1.0.0'}}
                elif method == 'ping':
                    result = {}
                elif method == 'tools/list':
                    result = {'tools': [row for row in TOOLS if grant.writer or row['name'] in READ_TOOLS]}
                elif method == 'tools/call':
                    try:
                        value = await asyncio.to_thread(self.execute, grant, params.get('name'), params.get('arguments', {}))
                        result = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False)}]}
                    except ValueError as error:
                        result = {'isError': True, 'content': [{'type': 'text', 'text': str(error)}]}
                else:
                    raise ValueError('Unknown MCP method')
                return web.json_response({'jsonrpc': '2.0', 'id': message['id'], 'result': result})
            except (ValueError, TypeError, AttributeError):
                return web.json_response({'jsonrpc': '2.0', 'id': None,
                    'error': {'code': -32602, 'message': 'Invalid gateway request'}}, status=400)
        app.router.add_post('/mcp/github/{grant}', receive)

    def execute(self, grant, name, args):
        definition = next((row for row in TOOLS if row['name'] == name), None)
        if not definition or not isinstance(args, dict):
            raise ValueError('Tool GitHub không được hỗ trợ.')
        schema = definition['inputSchema']
        if set(args) - schema['properties'].keys() or set(schema['required']) - args.keys():
            raise ValueError('Thiếu hoặc thừa tham số tool GitHub.')
        for key, value in args.items():
            kind = schema['properties'][key]['type']
            if ((kind == 'string' and (not isinstance(value, str) or len(value) > 6000))
                    or (kind == 'integer' and (type(value) is not int or value < 1))
                    or (kind == 'boolean' and type(value) is not bool)):
                raise ValueError('Tham số tool GitHub không hợp lệ.')
        owner, repo = args['owner'], args['repo']
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', owner) or not re.fullmatch(r'[A-Za-z0-9_.-]+', repo):
            raise ValueError('Repository không hợp lệ.')
        repository = owner + '/' + repo
        if repository.casefold() not in grant.repositories:
            raise ValueError('Gateway không cấp quyền truy cập repo này.')
        if name in WRITE_TOOLS:
            user = self.permissions.get(grant.requester_id) if self.permissions and grant.writer else None
            if not user or repository.casefold() not in {x.casefold() for x in user['write_repositories']}:
                raise ValueError('Không có quyền ghi repo theo người tạo /yeucau.')
        prefix = '/repos/' + repository
        token = self.github.token('pull_read' if name in {'list_pull_requests', 'pull_request_read'} else 'read').token
        if name == 'get_file_contents':
            path = args.get('path', '')
            if path.startswith('/') or '\\' in path or '..' in path.split('/'):
                raise ValueError('Đường dẫn file không hợp lệ.')
            suffix = '/contents/' + quote(path, safe='/')
            if args.get('ref'):
                suffix += '?' + urlencode({'ref': args['ref']})
            result = self.github.request(prefix + suffix, token)
            if isinstance(result, list):
                return [{key: row.get(key) for key in ('name', 'path', 'type', 'sha')} for row in result]
            output = {key: result.get(key) for key in ('name', 'path', 'type', 'sha', 'encoding', 'content')}
            if output.get('encoding') == 'base64' and isinstance(output.get('content'), str):
                try:
                    output.update(content=base64.b64decode(output['content']).decode('utf-8'), encoding='utf-8')
                except (ValueError, UnicodeError):
                    pass
            return output
        if name == 'get_commit':
            return self.github.request(prefix + '/commits/' + quote(args['sha'], safe=''), token)
        if name == 'search_code':
            query = args['query'] + ' repo:' + repository
            result = self.github.request('/search/code?' + urlencode({
                'q': query, 'page': args.get('page', 1), 'per_page': min(args.get('perPage', 20), 100)}), token)
            # Do not trust caller-controlled search qualifiers to enforce repo boundaries.
            items = [row for row in result.get('items', [])
                     if row.get('repository', {}).get('full_name', '').casefold() == repository.casefold()]
            return {'items': items, 'incomplete_results': result.get('incomplete_results', False)}
        if name == 'list_pull_requests':
            state = args.get('state', 'open')
            if state not in {'open', 'closed', 'all'}:
                raise ValueError('Trạng thái PR không hợp lệ.')
            return self.github.request(prefix + '/pulls?' + urlencode({
                key: value for key, value in (args | {'state': state}).items() if key in {'state', 'head', 'base'}}), token)
        if name == 'pull_request_read':
            method = args.get('method', 'get')
            if method not in {'get', 'get_diff', 'get_files', 'get_commits'}:
                raise ValueError('Phương thức đọc PR không được hỗ trợ.')
            if method == 'get_diff':
                return self.github.request(prefix + f'/pulls/{args["pullNumber"]}', token,
                                           accept='application/vnd.github.diff')
            suffix = {'get': '', 'get_files': '/files', 'get_commits': '/commits'}[method]
            return self.github.request(prefix + f'/pulls/{args["pullNumber"]}' + suffix, token)
        if name == 'create_pull_request':
            return self.delivery.call(repository, '/pulls', {key: value for key, value in args.items()
                                                           if key not in {'owner', 'repo'}})
        if name == 'merge_pull_request':
            if args.get('merge_method', 'merge') not in {'merge', 'squash', 'rebase'}:
                raise ValueError('Phương thức merge không hợp lệ.')
            self.check_merge(grant, repository, args)
            return self.delivery.call(repository, f'/pulls/{args["pullNumber"]}/merge',
                                      {'sha': args['expectedHeadSha'], 'merge_method': args.get('merge_method', 'merge')}, 'PUT')

    def check_merge(self, grant, repository, args):
        if not self.connect:
            raise ValueError('Gateway chưa gắn trạng thái review/approve của hồ sơ.')
        with closing(self.connect()) as db:
            row = db.execute('SELECT requester_id, workflow_json FROM requests WHERE id = ?', (grant.request_id,)).fetchone()
        execution = json.loads(row['workflow_json'] or '{}').get('execution', {}) if row else {}
        pull = execution.get('pulls', {}).get(repository, {})
        if (not row or row['requester_id'] != grant.requester_id or execution.get('phase') != 'merging'
                or not execution.get('final_review', {}).get('passed')
                or pull.get('number') != args['pullNumber'] or pull.get('head') != args['expectedHeadSha']):
            raise ValueError('PR chưa ở bước merge hoặc HEAD không khớp review/approve.')
