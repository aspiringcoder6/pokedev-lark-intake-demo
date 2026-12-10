"""Run the demo's private Kiro agent through ACP or headless mode."""

import asyncio
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event, Timer
from typing import Callable

from kiro_acp import KiroError, run_prompt

# Pass the host settings and Kiro's own authentication, without bot or repository credentials.
CLI_ENVIRONMENT = frozenset({
    'APPDATA', 'COMSPEC', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'LANG', 'LC_ALL',
    'LOCALAPPDATA', 'LOGNAME', 'PATH', 'PATHEXT', 'PROGRAMDATA', 'PROGRAMFILES',
    'SYSTEMDRIVE', 'SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR', 'USER', 'USERNAME',
    'USERPROFILE', 'WINDIR', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_RUNTIME_DIR', 'XDG_STATE_HOME', 'ALL_PROXY', 'HTTPS_PROXY', 'HTTP_PROXY',
    'NO_PROXY', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
    'KIRO_API_KEY', 'KIRO_HOME', 'KIRO_RUNTIME_DIR',
})
MAX_OUTPUT = 512 * 1024


@dataclass
class KiroConversation:
    workspace: Path
    session_id: str | None
    save_session: Callable[[str], None]
    read_token: Callable[[], str] | None = None
    write_access: dict | None = field(default=None, repr=False)
    decisions: object | None = field(default=None, repr=False)

    def connected(self, session_id):
        if session_id != self.session_id:
            self.save_session(session_id)
            self.session_id = session_id

    __call__ = connected

    def options(self):
        options = {'workspace': self.workspace, 'session_id': self.session_id, 'on_session': self.connected}
        if self.read_token:
            options['github_token'] = self.read_token()
        if self.write_access:
            options['github_write_token'] = self.write_access['token']
            options['github_write_repositories'] = self.write_access['repositories']
        return options

    def access_instructions(self):
        if not self.write_access:
            return 'Không được cấp GITHUB_WRITE_TOKEN; không có quyền ghi repository.'
        repositories = ', '.join(self.write_access['repositories'])
        return (f'GITHUB_TOKEN có quyền đọc toàn bộ repository của installation. '
                f'GITHUB_WRITE_TOKEN chỉ có quyền ghi các repository: {repositories}. '
                'Chỉ dùng token ghi trong đúng danh sách này; không chia sẻ hoặc in token ra đầu ra.')


def find_executable():
    configured = os.getenv('KIRO_CLI_PATH') or os.getenv('KIRO_CLI')
    executable = shutil.which(configured or 'kiro-cli')
    if executable or configured or os.name != 'nt':
        return executable
    for variable in ('LOCALAPPDATA', 'ProgramFiles'):
        directory = os.getenv(variable)
        if directory:
            candidate = Path(directory) / 'Kiro-Cli' / 'kiro-cli.exe'
            if candidate.is_file():
                return str(candidate)
    return None


def run_acp(prompt, cwd, agent, env, on_session, session_id=None, *, completion_check=None):
    try:
        options = {'cwd': cwd, 'agent': agent, 'env': env, 'on_session': on_session}
        if completion_check:
            options['completion_check'] = completion_check
        try:
            response = asyncio.run(run_prompt(prompt, session_id=session_id, **options))
        except KiroError as error:
            if not session_id or error.code not in {'session_load_failed', 'resume_not_supported'}:
                raise
            response = asyncio.run(run_prompt(prompt, **options))
    except KiroError as error:
        messages = {
            'auth_required': 'Kiro CLI cần đăng nhập. Chạy kiro-cli login.',
            'agent_unavailable': 'Kiro ACP chưa chọn được agent lập hồ sơ. Kiểm tra phiên bản Kiro CLI.',
            'cli_unavailable': 'Không chạy được Kiro CLI. Kiểm tra quyền chạy và KIRO_CLI_PATH.',
            'timeout': 'Kiro ACP vượt thời gian xử lý.',
        }
        raise ValueError(messages.get(error.code, f'Kiro ACP: {error}')) from None
    if response.stop_reason != 'end_turn':
        raise ValueError('Kiro ACP kết thúc khi hồ sơ chưa hoàn chỉnh.')
    return response.text


def _read_headless_events(stdout, session_id, on_session):
    # The final text is JSON-escaped, so its wire size can exceed MAX_OUTPUT.
    limit = MAX_OUTPUT * 8
    terminal = (None, {})
    opened = False
    while line := stdout.readline(limit + 1):
        if len(line) > limit:
            raise ValueError('Bản ghi Kiro CLI vượt giới hạn đầu ra.')
        try:
            event = json.loads(line)
        except ValueError:
            raise ValueError('Kiro CLI trả bản ghi phiên không hợp lệ.') from None
        if not isinstance(event, dict) or not isinstance(data := event.get('data'), dict):
            continue
        kind = event.get('type')
        if kind in ('sandboxStatus', 'sessionUpdate', 'metadata', 'runFinished', 'runError'):
            active_id = data.get('sessionId')
            if isinstance(active_id, str) and active_id and not opened and (not session_id or active_id == session_id):
                if on_session is not None:
                    on_session(active_id)
                opened = True
        if kind in ('runFinished', 'runError'):
            terminal = (kind, data)
    return terminal


def _run_headless_session(command, prompt, cwd, env, timeout, session_id, on_session):
    expired = Event()
    with TemporaryFile() as stdin:
        stdin.write(prompt.encode('utf-8'))
        stdin.seek(0)
        with subprocess.Popen(command, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            # Stream the ID before waiting for the model, with a deadline even if stdout is idle.
            def expire():
                if process.poll() is None:
                    expired.set()
                    process.kill()

            timer = Timer(timeout, expire)
            timer.start()
            try:
                event, data = _read_headless_events(process.stdout, session_id, on_session)
                returncode = process.wait()
            finally:
                timer.cancel()
                timer.join()
                if process.poll() is None:
                    process.kill()
    if expired.is_set():
        raise subprocess.TimeoutExpired(command, timeout)
    return returncode, event, data


def run_headless(prompt, cwd, agent, env, timeout, *, persistent=False, session_id=None, on_session=None):
    command = [env['KIRO_CLI_PATH'], 'chat', '--v3', '--no-interactive', '--agent', agent]
    if persistent:
        command += ['--output-format', 'stream-json']
    if session_id:
        command += ['--resume-id', session_id]
    try:
        if persistent:
            returncode, event, data = _run_headless_session(command, prompt, cwd, env, timeout, session_id, on_session)
        else:
            with TemporaryFile() as stdout:
                returncode = subprocess.run(command, cwd=cwd, env=env, input=prompt.encode('utf-8'), stdout=stdout,
                                            stderr=subprocess.DEVNULL, timeout=timeout, check=False).returncode
                if returncode == 0:
                    stdout.seek(0)
                    return stdout.read(MAX_OUTPUT + 1).decode('utf-8', errors='replace')
            event, data = None, {}
    except OSError:
        raise ValueError('Không chạy được Kiro CLI. Kiểm tra quyền chạy và KIRO_CLI_PATH.') from None
    except subprocess.TimeoutExpired:
        raise ValueError(f'Kiro CLI vượt thời gian xử lý {timeout} giây.') from None
    if returncode == 0 and event == 'runFinished':
        active_id, output = data.get('sessionId'), data.get('finalText')
        if (not isinstance(active_id, str) or not active_id or (session_id and session_id != active_id)
                or not isinstance(output, str) or data.get('finalTextTruncated')
                or data.get('stopReason') != 'end_turn'):
            raise ValueError('Kiro CLI kết thúc khi phiên hoặc hồ sơ chưa hoàn chỉnh.')
        return output
    if (persistent and session_id and event == 'runError' and data.get('stage') == 'init'
            and data.get('message') == f"Session '{session_id}' not found"):
        return run_headless(prompt, cwd, agent, env, timeout, persistent=True, on_session=on_session)
    raise ValueError(f'Kiro CLI kết thúc với mã {returncode}. Kiểm tra phiên bản và đăng nhập.')


def run_cli(prompt, *, agent, executable, timeout, on_session=None, workspace=None, session_id=None,
            github_token=None, github_write_token=None, github_write_repositories=(), decision=None):
    if decision is not None:
        with decision as invocation:
            # Configure the sole exported tool, then ignore the agent's final prose entirely.
            profile, environment, prompt = invocation.configure(agent, {}, prompt)
            return _run_decision_cli(prompt, profile, environment, invocation, executable=executable,
                                     timeout=timeout, on_session=on_session, workspace=workspace,
                                     session_id=session_id, github_token=github_token,
                                     github_write_token=github_write_token,
                                     github_write_repositories=github_write_repositories)
    return _run_cli(prompt, agent=agent, executable=executable, timeout=timeout, on_session=on_session,
                    workspace=workspace, session_id=session_id, github_token=github_token,
                    github_write_token=github_write_token, github_write_repositories=github_write_repositories)


def _run_decision_cli(prompt, agent, environment, invocation, **options):
    try:
        _run_cli(prompt, agent=agent, extra_env=environment,
                 completion_check=invocation.completed.is_set, **options)
    except ValueError:
        # A committed tool decision remains authoritative if CLI exit/timeout races it.
        if not invocation.completed.is_set():
            raise
    return invocation.result()


def _run_cli(prompt, *, agent, executable, timeout, on_session=None, workspace=None, session_id=None,
             github_token=None, github_write_token=None, github_write_repositories=(), extra_env=None,
             completion_check=None):
    env = {key: value for key, value in os.environ.items() if key.upper() in CLI_ENVIRONMENT and value}
    env.update(KIRO_CLI_PATH=str(Path(executable).resolve()), KIRO_TIMEOUT_SECONDS=str(timeout))
    env.update(extra_env or {})
    # Only explicitly minted read tokens are passed by the intake host; never inherit an ambient token or PEM.
    if github_token:
        env['GITHUB_TOKEN'] = github_token
    if github_write_token and github_write_repositories:
        env['GITHUB_WRITE_TOKEN'] = github_write_token
        env['GITHUB_WRITE_REPOSITORIES'] = json.dumps(github_write_repositories, ensure_ascii=False)
    agent_name = agent['name']

    def run_in(cwd):
        agent_dir = cwd / '.kiro' / 'agents'
        agent_dir.mkdir(parents=True, exist_ok=True)
        (agent_dir / f'{agent_name}.json').write_text(json.dumps(agent, ensure_ascii=False), encoding='utf-8')
        if env.get('KIRO_API_KEY'):
            return run_headless(prompt, cwd, agent_name, env, timeout, persistent=workspace is not None,
                                session_id=session_id, on_session=on_session)
        options = {'completion_check': completion_check} if completion_check else {}
        return run_acp(prompt, cwd, agent_name, env, on_session, session_id, **options)

    if workspace is not None:
        output = run_in(Path(workspace).resolve())
    else:
        # A Kiro child can still hold the working directory open after the CLI exits on Windows.
        with TemporaryDirectory(prefix='kiro-intake-', ignore_cleanup_errors=os.name == 'nt') as directory:
            output = run_in(Path(directory))
    if len(output.encode('utf-8')) > MAX_OUTPUT:
        raise ValueError('Đầu ra Kiro CLI vượt giới hạn 512 KB.')
    return output
