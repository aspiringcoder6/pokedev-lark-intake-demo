"""Repository-scoped GitHub writes and PR head guards owned by the backend."""

import base64
from datetime import UTC, datetime, timedelta
from urllib.parse import quote


class DeliveryGitHub:
    def __init__(self, github):
        self.github = github
        self.tokens = {}

    def token(self, repository):
        saved = self.tokens.get(repository)
        if saved and saved[1] > datetime.now(UTC) + timedelta(minutes=2):
            return saved[0]
        owner, name = repository.split('/')
        accessible = {item['full_name'].casefold() for item in self.github.repositories()}
        if repository.casefold() not in accessible:
            raise ValueError(f'GitHub App chưa được cài cho repo {repository}.')
        result = self.github.request(f'/app/installations/{self.github.installation()}/access_tokens',
                                     self.github.jwt(), {'repositories': [name], 'permissions': {
                                         'contents': 'write', 'pull_requests': 'write'}})
        if result.get('permissions', {}).get('contents') != 'write' or result['permissions'].get('pull_requests') != 'write':
            raise ValueError('GitHub App chưa cấp đủ quyền contents:write và pull_requests:write.')
        self.tokens[repository] = (result['token'], datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00')))
        return result['token']

    def token_for_repositories(self, repositories, *, requester_id):
        """Mint a contents/PR write token restricted to exactly these repositories."""
        names = tuple(sorted(set(repositories), key=str.casefold))
        if not names or len(names) > 500:
            raise ValueError('Token write cần từ 1 đến 500 repo được cho phép.')
        key = ('agent', requester_id, *(name.casefold() for name in names))
        saved = self.tokens.get(key)
        if saved and saved[1] > datetime.now(UTC) + timedelta(minutes=2):
            return saved[0]
        accessible = {item['full_name'].casefold(): item for item in self.github.repositories()}
        if any(name.casefold() not in accessible for name in names):
            raise ValueError('Repo trong allow list không thuộc GitHub App installation; không cấp token write.')
        canonical = [accessible[name.casefold()] for name in names]
        result = self.github.request(f'/app/installations/{self.github.installation()}/access_tokens',
                                     self.github.jwt(), {'repository_ids': [repo['id'] for repo in canonical], 'permissions': {
                                         'contents': 'write', 'pull_requests': 'write'}})
        actual = {str(item.get('id')) for item in result.get('repositories', [])}
        permissions = result.get('permissions', {})
        if (actual != {str(repo['id']) for repo in canonical}
                or permissions.get('contents') != 'write'
                or permissions.get('pull_requests') != 'write'
                or any(name not in {'contents', 'pull_requests', 'metadata'} and value != 'none'
                       for name, value in permissions.items())):
            raise ValueError('GitHub trả token write khác danh sách repo hoặc quyền đã yêu cầu.')
        self.tokens[key] = (result['token'], datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00')))
        return result['token']

    def call(self, repo, suffix, body=None, method=None):
        return self.github.request(f'/repos/{repo}{suffix}', self.token(repo), body, method=method)

    def push_environment(self, repo, environment):
        credential = base64.b64encode(f'x-access-token:{self.token(repo)}'.encode()).decode()
        return environment | {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.https://github.com/.extraheader',
                              'GIT_CONFIG_VALUE_0': f'AUTHORIZATION: basic {credential}'}

    def pull_request(self, repo, branch, title, body):
        owner = repo.split('/')[0]
        existing = self.call(repo, '/pulls?state=all&head=' + quote(owner + ':' + branch, safe='') + '&base=main')
        if existing:
            pull = existing[0]
            if pull['state'] == 'closed' and not pull.get('merged_at'):
                raise ValueError(f'PR #{pull["number"]} đã đóng; không tự mở lại.')
        else:
            pull = self.call(repo, '/pulls', {'title': title[:250], 'body': body, 'head': branch, 'base': 'main'})
        return {'number': pull['number'], 'url': pull['html_url'], 'head': pull['head']['sha'],
                'merged': bool(pull.get('merged_at'))}

    def inspect(self, repo, pull):
        current = self.call(repo, f'/pulls/{pull["number"]}')
        if current['head']['sha'] != pull['head']:
            raise ValueError(f'Commit trên PR của {repo} đã đổi; kết quả review/approval cũ không còn hợp lệ.')
        if current.get('merged'):
            return True
        if current['state'] != 'open' or current.get('mergeable') is False:
            raise ValueError(f'PR của {repo} đã đóng hoặc có xung đột, chưa thể merge.')
        return True

    def merge(self, repo, pull):
        current = self.call(repo, f'/pulls/{pull["number"]}')
        if current.get('merged'):
            return
        if not self.inspect(repo, pull):
            raise ValueError(f'PR của {repo} chưa sẵn sàng merge.')
        result = self.call(repo, f'/pulls/{pull["number"]}/merge', {'sha': pull['head'], 'merge_method': 'merge'}, 'PUT')
        if not result.get('merged'):
            raise ValueError(f'GitHub chưa xác nhận merge trên {repo}.')
