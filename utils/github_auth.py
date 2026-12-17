"""GitHub App installation tokens. Repository-specific scopes are deferred."""

import argparse
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
from threading import RLock
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class InstallationToken:
    token: str = field(repr=False)
    expires_at: datetime
    permissions: dict


class GitHubApp:
    def __init__(self, client_id, key_path, installation_id=None):
        self.client_id = client_id
        self.key_path = Path(key_path)
        self.installation_id = str(installation_id) if installation_id else None
        self._tokens = {}
        self._lock = RLock()

    @classmethod
    def from_env(cls):
        issuer = os.getenv('GITHUB_APP_CLIENT_ID') or os.getenv('GITHUB_APP_ID')
        path = os.getenv('GITHUB_APP_PRIVATE_KEY_PATH')
        if not issuer or not path:
            raise ValueError('Cần GITHUB_APP_CLIENT_ID và GITHUB_APP_PRIVATE_KEY_PATH trong .env.')
        return cls(issuer, path, os.getenv('GITHUB_INSTALLATION_ID'))

    def jwt(self):
        import jwt
        try:
            return jwt.encode({'iat': int(time.time()) - 60, 'exp': int(time.time()) + 540,
                               'iss': self.client_id}, self.key_path.read_bytes(), algorithm='RS256')
        except (OSError, ValueError, jwt.PyJWTError):
            raise ValueError('Không ký được JWT GitHub App. Kiểm tra đường dẫn và định dạng PEM.') from None

    @staticmethod
    def request(path, token, body=None, *, method=None, accept='application/vnd.github+json'):
        request = Request('https://api.github.com' + path,
                          data=json.dumps(body).encode() if body is not None else None,
                          method=method,
                          headers={'Authorization': f'Bearer {token}', 'Accept': accept,
                                   'X-GitHub-Api-Version': '2026-03-10', 'User-Agent': 'pokedev-intake',
                                   'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=30) as response:
                return response.read().decode('utf-8') if accept == 'application/vnd.github.diff' else json.load(response)
        except HTTPError as error:
            raise ValueError(f'GitHub API trả HTTP {error.code}. Kiểm tra App, installation và quyền đã cấp.') from None
        except (URLError, TimeoutError):
            raise ValueError('Không kết nối được GitHub API.') from None

    def installation(self):
        with self._lock:
            if not self.installation_id:
                installations = self.request('/app/installations?per_page=100', self.jwt())
                if len(installations) != 1:
                    raise ValueError('App có nhiều hoặc chưa có installation. Đặt GITHUB_INSTALLATION_ID trong .env.')
                self.installation_id = str(installations[0]['id'])
            if not self.installation_id.isdigit():
                raise ValueError('GITHUB_INSTALLATION_ID phải là số.')
            return self.installation_id

    def token(self, access):
        if access not in {'read', 'write', 'pull_read'}:
            raise ValueError('Quyền contents chỉ nhận read hoặc write.')
        with self._lock:
            saved = self._tokens.get(access)
            if saved and saved.expires_at > datetime.now(UTC) + timedelta(minutes=2):
                return saved
            # Explicit permission subset; repo-specific scoping is intentionally deferred.
            requested = {'contents': 'read', 'pull_requests': 'read'} if access == 'pull_read' else {'contents': access}
            result = self.request(f'/app/installations/{self.installation()}/access_tokens', self.jwt(),
                                  {'permissions': requested})
            permissions = result['permissions']
            if any(permissions.get(key) != value for key, value in requested.items()) or any(
                key not in {*requested, 'metadata'} and value != 'none' for key, value in permissions.items()
            ):
                raise ValueError('GitHub trả quyền token khác subset contents đã yêu cầu.')
            saved = InstallationToken(result['token'], datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00')),
                                      permissions)
            self._tokens[access] = saved
            return saved

    def repositories(self):
        repositories = []
        page = 1
        while True:
            batch = self.request(f'/installation/repositories?per_page=100&page={page}',
                                 create_read_token(self).token)['repositories']
            repositories.extend(batch)
            if len(batch) < 100:
                return repositories
            page += 1


def create_read_token(app=None):
    """Create/reuse a contents:read installation token, never a write token."""
    return (app or GitHubApp.from_env()).token('read')


def create_write_token(app=None):
    """Create/reuse contents:write (GitHub includes read access in write)."""
    return (app or GitHubApp.from_env()).token('write')


def main():
    from app import ROOT, load_env
    load_env(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('access', choices=('read', 'write'))
    parser.add_argument('--output', type=Path, help='Optional ignored .env file for the generated token')
    args = parser.parse_args()
    try:
        token = create_read_token() if args.access == 'read' else create_write_token()
        if args.output:
            path = args.output.resolve()
            if not path.name.startswith('.env') or path.name == '.env.example':
                raise ValueError('Đầu ra token phải là file .env riêng, ví dụ .env.github-read.')
            # Exclusive create: never overwrite the project's existing configuration.
            with path.open('x', encoding='utf-8') as output:
                output.write(f'GITHUB_TOKEN={token.token}\nGITHUB_TOKEN_EXPIRES_AT={token.expires_at.isoformat()}\n')
            if os.name != 'nt':
                path.chmod(0o600)
        print(json.dumps({'permissions': token.permissions, 'expires_at': token.expires_at.isoformat()}, ensure_ascii=False))
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
