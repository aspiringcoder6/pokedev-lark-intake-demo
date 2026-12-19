"""Select repositories from the Service Catalog and clone into each Lark workspace."""

import base64
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from utils.delivery_repos import environment
from utils.github_auth import GitHubApp, create_read_token


ROOT = Path(__file__).resolve().parents[1]


def safe_part(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,160}', value) or value in {'.', '..'}:
        raise ValueError('ID hoặc tên thư mục repository không hợp lệ.')
    return value


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f'.{uuid4().hex}.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


class RepoManager:
    def __init__(self, root, github, catalog_path=None):
        self.root = Path(root).resolve()
        self.github = github
        self.catalog_path = Path(catalog_path).resolve() if catalog_path else None
        self._locks = {}
        self._guard = Lock()

    @classmethod
    def from_env(cls):
        catalog_path = os.getenv('SERVICE_CATALOG_PATH', '').strip() or ROOT / '.runtime' / 'service-catalog.json'
        return cls(os.getenv('REPOSITORY_ROOT') or ROOT / '.runtime' / 'repos', GitHubApp.from_env(), catalog_path)

    def lock(self, name):
        with self._guard:
            return self._locks.setdefault(name, Lock())

    def read_token(self):
        return create_read_token(self.github).token

    def _accessible_repositories(self):
        return {repo['full_name'].casefold(): repo['full_name'] for repo in self.github.repositories()
                if not repo.get('archived') and not repo.get('disabled')}

    @staticmethod
    def run(command, *, cwd=None, env=None, label, timeout=300):
        try:
            result = subprocess.run(command, cwd=cwd, env=environment() if env is None else env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError(f'{label}: không chạy được hoặc quá thời gian.') from None
        if result.returncode:
            # Git diagnostics may contain credentials.
            raise ValueError(f'{label}: tiến trình trả mã {result.returncode}.')
        return result.stdout

    def git(self, arguments, *, cwd=None):
        env = environment()
        credential = base64.b64encode(f'x-access-token:{self.read_token()}'.encode()).decode()
        env.update(GIT_TERMINAL_PROMPT='0', GIT_CONFIG_COUNT='1',
                   GIT_CONFIG_KEY_0='http.https://github.com/.extraheader',
                   GIT_CONFIG_VALUE_0=f'AUTHORIZATION: basic {credential}')
        return self.run(['git', '-c', 'credential.helper=', '-c', f'core.hooksPath={os.devnull}', *arguments],
                        cwd=cwd, env=env, label='Clone repository cho hồ sơ')

    @staticmethod
    def configured_repositories():
        return {name.strip().casefold() for name in os.getenv('GITHUB_REPOSITORIES', '').split(',') if name.strip()}

    def read_catalog(self):
        if self.catalog_path is None:
            raise ValueError('Chưa cấu hình SERVICE_CATALOG_PATH.')
        try:
            data = json.loads(self.catalog_path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            raise ValueError('Chưa có Service Catalog. Dùng /updateCatalog để tạo catalog.') from None
        except (OSError, ValueError):
            raise ValueError('Không đọc được JSON Service Catalog.') from None
        if not isinstance(data, dict) or not isinstance(data.get('repositories'), list):
            raise ValueError('Service Catalog cần object chứa danh sách repositories.')
        return data

    @staticmethod
    def validate_catalog(data, accessible, selected):
        if not isinstance(data, dict) or not isinstance(data.get('repositories'), list):
            raise ValueError('Service Catalog cần trường repositories dạng danh sách.')
        repositories = {}
        for repo in data['repositories']:
            if not isinstance(repo, dict) or not isinstance(name := repo.get('name'), str) or name.count('/') != 1:
                raise ValueError('Tên repository trong Service Catalog phải có dạng owner/repo.')
            for part in name.split('/'):
                safe_part(part)
            key = name.casefold()
            if selected and key not in selected:
                continue
            if key not in accessible or key in repositories:
                raise ValueError(f'Service Catalog có repo trùng hoặc GitHub App không truy cập được: {name}.')
            if not isinstance(repo.get('description'), str) or not repo['description'].strip():
                raise ValueError(f'Service Catalog cần mô tả cho {name}.')
            for field in ('features', 'flows'):
                items = repo.get(field)
                if not isinstance(items, list) or not items or any(
                    not isinstance(item, str) or not item.strip() for item in items
                ):
                    raise ValueError(f'Service Catalog cần danh sách {field} cho {name}.')
            if repo.get('branch', 'main') != 'main':
                raise ValueError(f'Luồng delivery hiện yêu cầu nhánh main cho {name}.')
            repositories[key] = {'name': accessible[key], 'description': repo['description'],
                                 'features': repo['features'], 'flows': repo['flows'], 'branch': 'main'}
        if not repositories or (selected and selected != repositories.keys()):
            raise ValueError('Service Catalog rỗng hoặc thiếu repo trong GITHUB_REPOSITORIES.')
        return list(repositories.values())

    def catalog(self):
        return self.validate_catalog(self.read_catalog(), self._accessible_repositories(), self.configured_repositories())

    def repositories_for_update(self):
        selected = self.configured_repositories()
        accessible = self._accessible_repositories()
        if selected and not selected <= accessible.keys():
            raise ValueError('GitHub App không truy cập được tất cả repo trong GITHUB_REPOSITORIES.')
        repos = [{'name': name, 'branch': 'main'} for key, name in accessible.items() if not selected or key in selected]
        if not repos:
            raise ValueError('Không có repository nào để cập nhật Service Catalog.')
        return repos

    def save_catalog_update(self, data, repositories):
        selected = {repo['name'].casefold() for repo in repositories}
        rows = data.get('repositories') if isinstance(data, dict) else None
        if (not selected or not isinstance(rows, list) or set(data) != {'repositories'} or len(rows) != len(selected) or any(
            not isinstance(row, dict) or not isinstance(row.get('name'), str) or row['name'].casefold() not in selected
            for row in rows
        )):
            raise ValueError('Kết quả catalog phải bao phủ đúng các repo được giao.')
        current = self.validate_catalog(data, self._accessible_repositories(), selected)
        if self.catalog_path is None:
            raise ValueError('Chưa cấu hình SERVICE_CATALOG_PATH.')
        untouched = []
        if self.configured_repositories() and self.catalog_path.exists():
            untouched = [row for row in self.read_catalog()['repositories'] if isinstance(row, dict)
                         and isinstance(row.get('name'), str) and row['name'].casefold() not in selected]
        write_json(self.catalog_path, {'repositories': [*untouched, *current]})
        return current

    def workspace(self, chat_id, thread_id):
        return self.root / 'threads' / safe_part(chat_id) / safe_part(thread_id)

    def rebind_workspace(self, snapshot, workspace):
        if Path(snapshot['workspace']).resolve() == workspace.resolve():
            return snapshot
        checkouts = []
        for repo in snapshot['repositories']:
            owner, name = repo['name'].split('/')
            path = workspace / 'repos' / safe_part(owner) / safe_part(name)
            marker = path / '.git' / 'pokedev-source.json'
            if not marker.is_file():
                marker = path / '.pokedev-source.json'
            if (not path.resolve().is_relative_to(workspace.resolve()) or not (path / '.git').is_dir()
                    or not marker.is_file() or json.loads(marker.read_text(encoding='utf-8'))['commit'] != repo['commit']):
                raise ValueError('Cần chuyển checkout và commit gốc của hồ sơ vào workspace runner trước khi tiếp tục.')
            checkouts.append(repo | {'path': str(path)})
        current = snapshot | {'workspace': str(workspace), 'repositories': checkouts}
        write_json(workspace / 'workspace.json', current)
        return current

    def prepare(self, job, select, step, *, confirm):
        workspace = self.workspace(job['chat_id'], job['thread_id'])
        with self.lock(f'workspace:{workspace}'):
            manifest = workspace / 'workspace.json'
            if manifest.exists():
                return self.rebind_workspace(json.loads(manifest.read_text(encoding='utf-8')), workspace)
            selection = workspace / 'selected-repositories.json'
            saved = json.loads(selection.read_text(encoding='utf-8')) if selection.exists() else None
            if saved and all(isinstance(repo, dict) for repo in saved):
                chosen = saved
            else:
                catalog = self.catalog()
                known = {repo['name']: repo for repo in catalog}
                if saved is None:
                    step('selecting_repos', 'Đang đối chiếu yêu cầu với mô tả chức năng và luồng trong Service Catalog.')
                names = saved if saved is not None else select(catalog)
                if not names or len(names) != len(set(names)) or any(name not in known for name in names):
                    raise ValueError('Chưa xác định được repo hợp lệ cho yêu cầu.')
                chosen = [known[name] for name in names]
                write_json(selection, chosen)

            if not confirm([repo['name'] for repo in chosen]):
                return None

            checkouts = []
            accessible = None
            for repo in chosen:
                name = repo['name']
                owner, project = name.split('/')
                destination = workspace / 'repos' / safe_part(owner) / safe_part(project)
                if destination.exists():
                    marker = destination / '.git' / 'pokedev-source.json'
                    if not marker.is_file():
                        marker = destination / '.pokedev-source.json'
                    if not marker.is_file() or not (destination / '.git').is_dir():
                        raise ValueError('Workspace có checkout chưa được ghi nhận; cần kiểm tra trước khi dùng lại.')
                    # Keep the original base even after delivery has advanced HEAD.
                    previous = json.loads(marker.read_text(encoding='utf-8'))
                    checkouts.append(repo | {'commit': previous['commit'], 'path': str(destination)})
                    continue
                if accessible is None:
                    accessible = self._accessible_repositories()
                if name.casefold() not in accessible:
                    raise ValueError(f'GitHub App không còn quyền truy cập repo {name}.')
                destination.parent.mkdir(parents=True, exist_ok=True)
                step('cloning_repos', f'Đang clone {name} vào workspace của thread.')
                with TemporaryDirectory(prefix='checkout-', dir=destination.parent, ignore_cleanup_errors=os.name == 'nt') as folder:
                    temporary = Path(folder) / 'repo'
                    self.git(['clone', '--depth', '1', '--single-branch', '--branch', 'main',
                              '--no-recurse-submodules', f'https://github.com/{name}.git', str(temporary)])
                    sha = self.run(['git', 'rev-parse', 'HEAD'], cwd=temporary, label='Đọc commit gốc').strip()
                    metadata = repo | {'commit': sha, 'path': str(destination)}
                    write_json(temporary / '.git' / 'pokedev-source.json', metadata)
                    temporary.rename(destination)
                checkouts.append(metadata)

            result = {'chat_id': job['chat_id'], 'thread_id': job['thread_id'], 'workspace': str(workspace),
                      'repositories': checkouts}
            write_json(manifest, result)
            step('workspace_ready', 'Đã chuẩn bị checkout riêng cho các repository được chọn.')
            return result

    def context(self, snapshot, task):
        return [{'repository': repo['name'], 'commit': repo['commit'], 'description': repo.get('description', ''),
                 'features': repo.get('features', []), 'flows': repo.get('flows', [])}
                for repo in snapshot['repositories']]


if __name__ == '__main__':
    from app import load_env
    load_env(ROOT / '.env')
    for repository in RepoManager.from_env().catalog():
        print(f'{repository["name"]}: {repository["description"]}')
