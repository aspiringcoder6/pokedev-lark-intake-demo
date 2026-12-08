"""Maintain shared main copies and copy selected repositories into Lark workspaces."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import base64
import json
import os
import platform
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from threading import Lock
from uuid import uuid4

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


def copy_ignored(directory, names):
    ignored = shutil.ignore_patterns('node_modules', '.venv', '__pycache__', '.codegraph', '.env', '.env.*', '*.pem')(directory, names)
    ignored.discard('.env.example')
    return ignored


class RepoManager:
    def __init__(self, root, github, codegraph):
        self.root = Path(root).resolve()
        self.github = github
        self.codegraph = codegraph
        self._locks = {}
        self._guard = Lock()

    @classmethod
    def from_env(cls):
        configured = os.getenv('CODEGRAPH_CLI_PATH')
        executable = shutil.which(configured or 'codegraph')
        local = ROOT / '.runtime' / 'codegraph' / 'node_modules' / '.bin' / ('codegraph.cmd' if os.name == 'nt' else 'codegraph')
        executable = executable or (str(local) if local.is_file() else None)
        if not executable:
            raise ValueError('Chưa có CodeGraph. Cài CLI hoặc đặt CODEGRAPH_CLI_PATH.')
        if os.name == 'nt' and Path(executable).suffix.lower() in {'.cmd', '.bat'}:
            # User messages are arguments; never route them through a Windows batch shell.
            launcher = Path(executable).resolve()
            target = 'arm64' if platform.machine().lower() in {'arm64', 'aarch64'} else 'x64'
            package = f'codegraph-win32-{target}'
            candidates = [launcher.parent.parent / '@colbymchenry' / package,
                          launcher.parent / 'node_modules' / '@colbymchenry' / package,
                          launcher.parent.parent]
            bundle = next((path for path in candidates if (path / 'node.exe').is_file()
                           and (path / 'lib/dist/bin/codegraph.js').is_file()), None)
            if not bundle:
                raise ValueError('Cần CodeGraph executable trực tiếp hoặc bản npm bundle; không chạy batch với nội dung Lark.')
            executable = [str(bundle / 'node.exe'), '--liftoff-only', '--disable-warning=ExperimentalWarning',
                          '--max-semi-space-size=16', str(bundle / 'lib/dist/bin/codegraph.js')]
        return cls(os.getenv('REPOSITORY_ROOT') or ROOT / '.runtime' / 'repos', GitHubApp.from_env(), executable)

    def lock(self, name):
        with self._guard:
            return self._locks.setdefault(name, Lock())

    def read_token(self):
        return create_read_token(self.github).token

    @staticmethod
    def run(command, *, cwd=None, env=None, label, timeout=300):
        try:
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError(f'{label}: không chạy được hoặc quá thời gian.') from None
        if result.returncode:
            # Do not forward stderr: git/CLI diagnostics can contain credentials.
            raise ValueError(f'{label}: tiến trình trả mã {result.returncode}.')
        return result.stdout

    def git(self, arguments, *, cwd=None):
        env = dict(os.environ)
        credential = base64.b64encode(f'x-access-token:{self.read_token()}'.encode()).decode()
        env.update(GIT_TERMINAL_PROMPT='0', GIT_CONFIG_COUNT='1',
                   GIT_CONFIG_KEY_0='http.https://github.com/.extraheader',
                   GIT_CONFIG_VALUE_0=f'AUTHORIZATION: basic {credential}')
        return self.run(['git', '-c', 'credential.helper=', '-c', f'core.hooksPath={os.devnull}', *arguments],
                        cwd=cwd, env=env, label='Cập nhật main')

    def graph(self, arguments, path):
        prefix = self.codegraph if isinstance(self.codegraph, list) else [self.codegraph]
        return self.run([*prefix, *arguments], cwd=path, label='CodeGraph', timeout=600)

    def catalog(self):
        selected = {name.strip().casefold() for name in os.getenv('GITHUB_REPOSITORIES', '').split(',') if name.strip()}
        repositories = []
        for repo in self.github.repositories():
            if selected and repo['full_name'].casefold() not in selected:
                continue
            owner, name = repo['full_name'].split('/')
            safe_part(owner)
            safe_part(name)
            if repo.get('archived') or repo.get('disabled'):
                continue
            repositories.append({'name': repo['full_name'], 'description': repo.get('description') or '', 'branch': 'main'})
        if not repositories or (selected and selected != {repo['name'].casefold() for repo in repositories}):
            raise ValueError('Danh sách repo rỗng hoặc GITHUB_REPOSITORIES có repo không truy cập được.')
        return repositories

    def main_path(self, repo):
        owner, name = repo['name'].split('/')
        return self.root / 'main' / safe_part(owner) / safe_part(name)

    def refresh(self, repo):
        path = self.main_path(repo)
        with self.lock(repo['name']):
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                # Clone only the shared main copy; workspaces are always local copies.
                self.git(['clone', '--depth', '1', '--single-branch', '--branch', 'main',
                          f'https://github.com/{repo["name"]}.git', str(path)])
            else:
                origin = self.run(['git', 'remote', 'get-url', 'origin'], cwd=path, label='Kiểm tra main').strip()
                if origin != f'https://github.com/{repo["name"]}.git':
                    raise ValueError('Origin của bản main khác repo đã cấu hình.')
                self.git(['fetch', '--depth', '1', 'origin', '+refs/heads/main:refs/remotes/origin/main'], cwd=path)
                self.run(['git', '-c', f'core.hooksPath={os.devnull}', 'checkout', '-B', 'main', 'origin/main'],
                         cwd=path, label='Cập nhật main')
            sha = self.run(['git', 'rev-parse', 'HEAD'], cwd=path, label='Đọc commit main').strip()
            self.graph(['sync'] if (path / '.codegraph').is_dir() else ['init', '--yes', '--local-only'], path)
            return repo | {'commit': sha, 'path': str(path)}

    def workspace(self, chat_id, thread_id):
        return self.root / 'threads' / safe_part(chat_id) / safe_part(thread_id)

    def prepare(self, job, select, step):
        workspace = self.workspace(job['chat_id'], job['thread_id'])
        with self.lock(f'workspace:{workspace}'):
            manifest = workspace / 'workspace.json'
            if manifest.exists():
                return json.loads(manifest.read_text(encoding='utf-8'))
            workspace.mkdir(parents=True, exist_ok=True)
            # Persist the per-thread refresh so ordinary replies do not refresh all mains again.
            snapshot = workspace / 'main-snapshot.json'
            if snapshot.exists():
                catalog = json.loads(snapshot.read_text(encoding='utf-8'))
            else:
                step('syncing_main', 'Đang cập nhật các repo main và đồng bộ CodeGraph cho thread mới.')
                repos = self.catalog()
                with ThreadPoolExecutor(max_workers=min(4, len(repos))) as executor:
                    catalog = list(executor.map(self.refresh, repos))
                write_json(snapshot, catalog)
            selection = workspace / 'selected-repositories.json'
            known = {repo['name']: repo for repo in catalog}
            if selection.exists():
                names = json.loads(selection.read_text(encoding='utf-8'))
            else:
                step('selecting_repos', 'Đang đối chiếu yêu cầu với CodeGraph để chọn repo.')
                candidates = []
                for repo in catalog:
                    with self.lock(repo['name']):
                        path = self.main_path(repo)
                        sha = self.run(['git', 'rev-parse', 'HEAD'], cwd=path, label='Đọc commit bằng chứng').strip()
                        candidates.append(repo | {'commit': sha, 'codegraph': self.graph(['context', '--', job['message']], path)[:24000]})
                names = select(candidates)
                known = {repo['name']: repo for repo in candidates}
            if not names or len(names) != len(set(names)) or any(name not in known for name in names):
                raise ValueError('Chưa xác định được repo hợp lệ cho yêu cầu.')
            write_json(selection, names)
            copied = []
            for name in names:
                repo = known[name]
                destination = workspace / 'repos' / name
                # Copy + source SHA are protected together against another thread's refresh.
                with self.lock(name):
                    if destination.exists():
                        marker = destination / '.pokedev-source.json'
                        if not marker.is_file():
                            raise ValueError('Workspace có bản copy chưa được ghi nhận; cần kiểm tra trước khi dùng lại.')
                        self.graph(['sync'], destination)
                        copied.append(json.loads(marker.read_text(encoding='utf-8')))
                        continue
                    source = self.main_path(repo)
                    sha = self.run(['git', 'rev-parse', 'HEAD'], cwd=source, label='Đọc commit copy').strip()
                    # Refresh evidence if a different thread advanced main during model selection.
                    evidence = repo.get('codegraph') if repo['commit'] == sha else None
                    if evidence is None:
                        evidence = self.graph(['context', '--', job['message']], source)[:24000]
                    temporary = destination.with_name(destination.name + f'.copy-{uuid4().hex}')
                    temporary.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(source, temporary, symlinks=True,
                                    ignore=copy_ignored)
                    # SQLite backup includes committed WAL data without copying a live database file.
                    graph = temporary / '.codegraph'
                    graph.mkdir()
                    with closing(sqlite3.connect(source / '.codegraph' / 'codegraph.db')) as original, \
                            closing(sqlite3.connect(graph / 'codegraph.db')) as duplicate:
                        original.backup(duplicate)
                    metadata = {key: repo[key] for key in ('name', 'description', 'branch')} | {
                        'commit': sha, 'path': str(destination), 'selection_evidence': evidence,
                    }
                    write_json(temporary / '.pokedev-source.json', metadata)
                    temporary.rename(destination)
                    # Reconcile the copied index against its new local root before the first query.
                    self.graph(['sync'], destination)
                    copied.append(metadata)
            result = {'chat_id': job['chat_id'], 'thread_id': job['thread_id'], 'workspace': str(workspace), 'repositories': copied}
            write_json(manifest, result)
            step('workspace_ready', 'Đã copy repo từ main local vào workspace riêng của thread.')
            return result

    def context(self, snapshot, task):
        return [{'repository': repo['name'], 'commit': repo['commit'],
                 'source': self.graph(['context', '--', task], Path(repo['path']))[:24000]}
                for repo in snapshot['repositories']]


if __name__ == '__main__':
    from app import load_env
    load_env(ROOT / '.env')
    manager = RepoManager.from_env()
    for repository in manager.catalog():
        refreshed = manager.refresh(repository)
        print(f'{refreshed["name"]}: main {refreshed["commit"]}')
