"""Agent session metadata and runner dispatch."""

from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


REMOTE_CLI = ContextVar('remote_kiro_cli', default=None)
RUNNER_SOURCE = '/dossier'


@dataclass
class KiroConversation:
    workspace: Path
    session_id: str | None
    save_session: Callable[[str], None]
    read_token: Callable[[], str] | None = None
    decisions: object | None = None

    def connected(self, session_id):
        if session_id != self.session_id:
            self.save_session(session_id)
            self.session_id = session_id

    __call__ = connected

    def options(self):
        options = {'workspace': self.workspace, 'session_id': self.session_id, 'on_session': self.connected}
        if self.read_token:
            options['github_token'] = self.read_token()
        return options

    def access_instructions(self):
        if self.read_token:
            return 'GITHUB_TOKEN chỉ có quyền đọc. Backend thực hiện push, tạo PR và merge.'
        return 'Phiên này dùng dữ liệu trong workspace. Backend điều phối các thao tác GitHub.'


def run_cli(prompt, *, agent, timeout, executable=None, on_session=None, workspace=None, session_id=None,
            github_token=None, decision=None):
    remote = REMOTE_CLI.get()
    if remote is None:
        raise ValueError('Chưa có runner cho lượt chạy agent.')
    return remote(prompt, agent=agent, timeout=timeout, on_session=on_session, workspace=workspace,
                  session_id=session_id, github_token=github_token, decision=decision)
