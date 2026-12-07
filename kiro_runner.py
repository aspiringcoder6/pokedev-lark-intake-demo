"""Run the demo's private Kiro agent through ACP or headless mode."""

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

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


def run_acp(prompt, cwd, agent, env, on_session):
    try:
        response = asyncio.run(run_prompt(prompt, cwd=cwd, agent=agent, env=env, on_session=on_session))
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


def run_headless(prompt, cwd, agent, env, timeout):
    with TemporaryFile() as stdout:
        try:
            result = subprocess.run(
                [env['KIRO_CLI_PATH'], 'chat', '--v3', '--no-interactive', '--agent', agent],
                cwd=cwd, env=env, input=prompt.encode('utf-8'), stdout=stdout,
                stderr=subprocess.DEVNULL, timeout=timeout, check=False,
            )
        except OSError:
            raise ValueError('Không chạy được Kiro CLI. Kiểm tra quyền chạy và KIRO_CLI_PATH.') from None
        except subprocess.TimeoutExpired:
            raise ValueError(f'Kiro CLI vượt thời gian xử lý {timeout} giây.') from None
        if result.returncode != 0:
            raise ValueError(f'Kiro CLI kết thúc với mã {result.returncode}. Kiểm tra phiên bản và đăng nhập.')
        stdout.seek(0)
        output = stdout.read(MAX_OUTPUT + 1)
        return output.decode('utf-8', errors='replace')


def run_cli(prompt, *, agent, executable, timeout, on_session=None):
    env = {key: value for key, value in os.environ.items() if key.upper() in CLI_ENVIRONMENT and value}
    env.update(KIRO_CLI_PATH=str(Path(executable).resolve()), KIRO_TIMEOUT_SECONDS=str(timeout))
    agent_name = agent['name']
    # A Kiro child can still hold the working directory open after the CLI exits on Windows.
    with TemporaryDirectory(prefix='kiro-intake-', ignore_cleanup_errors=os.name == 'nt') as directory:
        cwd = Path(directory)
        agent_dir = cwd / '.kiro' / 'agents'
        agent_dir.mkdir(parents=True)
        (agent_dir / f'{agent_name}.json').write_text(json.dumps(agent, ensure_ascii=False), encoding='utf-8')
        if env.get('KIRO_API_KEY'):
            output = run_headless(prompt, cwd, agent_name, env, timeout)
        else:
            output = run_acp(prompt, cwd, agent_name, env, on_session)
    if len(output.encode('utf-8')) > MAX_OUTPUT:
        raise ValueError('Đầu ra Kiro CLI vượt giới hạn 512 KB.')
    return output
