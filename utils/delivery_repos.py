"""Git changes and bounded verification commands inside copied thread repos."""

import os
from contextvars import ContextVar
import re
from pathlib import Path
import shutil
import subprocess

from utils.process_environment import PROCESS_ENVIRONMENT

REMOTE_CHECK = ContextVar('remote_delivery_check', default=None)


def environment():
    return {key: value for key, value in os.environ.items() if key.upper() in PROCESS_ENVIRONMENT} | {
        'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
    }


def validate_command(command):
    if (not isinstance(command, list) or not command or any(not isinstance(arg, str) or
            not re.fullmatch(r'[A-Za-z0-9_./:@=-]+', arg) for arg in command)):
        raise ValueError('Lệnh kiểm tra phải là danh sách đối số, không chứa cú pháp shell.')
    valid = (command == ['git', 'diff', '--check'] or command in [
        ['npm', 'test'], ['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'],
        ['npm', 'install', '--ignore-scripts', '--no-audit', '--no-fund']]
        or (len(command) == 3 and command[:2] == ['npm', 'run'] and command[2] in {'test', 'build', 'lint', 'typecheck', 'check'})
        or (command[:2] == ['node', '--check'] and len(command) == 3 and
            not Path(command[2]).is_absolute() and '..' not in Path(command[2]).parts)
        or (len(command) == 3 and command[:2] == ['python', '-m'] and command[2] in {'pytest', 'unittest'}))
    if not valid:
        raise ValueError('Lệnh kiểm tra chưa được hỗ trợ; dùng npm test/build/lint, python unittest/pytest hoặc node --check.')
    return command


class DeliveryRepos:
    def __init__(self, manifest, request_id):
        self.workspace = Path(manifest['workspace']).resolve()
        self.branch = 'pokedev/' + request_id
        self.repos = {}
        self.bases = {}
        for repo in manifest['repositories']:
            path = Path(repo['path']).resolve()
            if not path.is_relative_to(self.workspace / 'repos') or not (path / '.git').is_dir():
                raise ValueError('Repo triển khai phải là bản copy trong workspace thread.')
            self.repos[repo['name']] = path
            self.bases[repo['name']] = repo['commit']

    def git(self, repo, *args, env=None):
        result = subprocess.run(['git', '-c', f'safe.directory={self.repos[repo].as_posix()}',
                                 '-c', 'credential.helper=', '-c', f'core.hooksPath={os.devnull}',
                                 '-c', 'user.name=PokeDev', '-c', 'user.email=pokedev@localhost', *args],
                                cwd=self.repos[repo], env=env or environment(), capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=120)
        if result.returncode:
            raise ValueError(f'Git {args[0]} thất bại trên {repo} (mã {result.returncode}).')
        return result.stdout.strip()

    def prepare(self):
        for name, path in self.repos.items():
            exclude = path / '.git' / 'info' / 'exclude'
            exclude.parent.mkdir(exist_ok=True)
            with exclude.open('a', encoding='utf-8') as output:
                output.write('\n/.kiro/\n/.codegraph/\n/.pokedev-source.json\n')
            branch = self.git(name, 'branch', '--show-current')
            if branch != self.branch:
                if self.git(name, 'diff', '--name-only', 'HEAD'):
                    raise ValueError(f'Workspace {name} có thay đổi trước khi triển khai; không tự commit thay đổi ngoài task.')
                self.git(name, 'checkout', '-b', self.branch)

    def diff(self, names=None, bases=None):
        result = {}
        for name in names or self.repos:
            # Includes staged and unstaged changes against the original main snapshot.
            content = self.git(name, 'diff', '--no-ext-diff', '--no-textconv', (bases or self.bases)[name], '--', '.')
            untracked = self.git(name, 'ls-files', '--others', '--exclude-standard').splitlines()
            for filename in untracked:
                path = self.repos[name] / filename
                if path.resolve().is_relative_to(self.repos[name]) and path.is_file() and path.stat().st_size <= 100_000:
                    content += '\nNEW FILE ' + filename + '\n' + path.read_text(encoding='utf-8', errors='replace')
            result[name] = content[:140_000]
        return result

    def commit(self, names, message):
        commits = {}
        for name in names:
            self.git(name, 'diff', '--check')
            self.git(name, 'add', '-A')
            self.git(name, 'diff', '--cached', '--check')
            if self.git(name, 'diff', '--cached', '--name-only'):
                self.git(name, 'commit', '-m', message)
            commits[name] = self.git(name, 'rev-parse', 'HEAD')
        return commits

    def changed(self):
        return [name for name in self.repos if self.git(name, 'rev-parse', 'HEAD') != self.bases[name]]

    def changed_files(self):
        return {name: self.git(name, 'diff', '--name-only', self.bases[name], 'HEAD').splitlines() for name in self.repos}

    def check(self, check):
        repo, command = check['repository'], check['command']
        if repo not in self.repos or not isinstance(command, list) or not command or any(
                not isinstance(arg, str) or not arg or '\x00' in arg for arg in command):
            raise ValueError('Lệnh kiểm tra hoặc repo không hợp lệ.')
        validate_command(command)
        if remote := REMOTE_CHECK.get():
            checked = remote(self.workspace, self.repos[repo], command)
            return check | checked
        actual = list(command)
        if os.name == 'nt' and command[0] == 'npm':
            node = shutil.which('node')
            npm = Path(node or '').parent / 'node_modules' / 'npm' / 'bin' / 'npm-cli.js'
            if not node or not npm.is_file():
                raise ValueError('Không tìm thấy npm-cli.js để chạy kiểm tra trực tiếp trên Windows.')
            actual = [node, str(npm), *command[1:]]
        try:
            result = subprocess.run(actual, cwd=self.repos[repo], env=environment(), capture_output=True,
                                    text=True, encoding='utf-8', errors='replace', timeout=300)
            return check | {'passed': result.returncode == 0, 'exit_code': result.returncode,
                            'output': (result.stdout + result.stderr)[-24000:]}
        except (OSError, subprocess.TimeoutExpired):
            return check | {'passed': False, 'exit_code': None, 'output': 'Không chạy được lệnh hoặc quá 300 giây.'}
