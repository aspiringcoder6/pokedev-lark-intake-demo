"""Local test lifecycle for mounting only one dossier's persistent workspace."""

import os
import re

from ..control import RunnerHandle
from .docker import DockerLifecycle
from skill_steps import DOCUMENTS


class WorkspaceDockerLifecycle(DockerLifecycle):
    network = 'pokedev-runner-catalog'
    control_url = 'http://orchestrator:8766'
    turn_workspace = '/dossier'

    def __init__(self, volume, root, workspace, *, kiro_api_key=None, kiro_login=None):
        super().__init__(kiro_api_key=kiro_api_key, kiro_login=kiro_login)
        self.volume = volume
        self.workspace = workspace.resolve()
        self.subpath = self.workspace.relative_to(root.resolve()).as_posix()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', volume) or not re.fullmatch(r'[A-Za-z0-9_./-]+', self.subpath):
            raise ValueError('Đường dẫn volume workspace của runner không hợp lệ.')
        if self.subpath == '.':
            raise ValueError('Runner chỉ được gắn workspace của một hồ sơ.')

    def allow_workspace_access(self):
        self.workspace.mkdir(parents=True, exist_ok=True)
        documents = self.workspace / DOCUMENTS
        if documents.is_symlink():
            raise ValueError('Thư mục tài liệu của hồ sơ không được là symlink.')
        documents.mkdir(exist_ok=True)
        if hasattr(os, 'chown') and os.geteuid() == 0:
            for _, directories, files, descriptor in os.fwalk(self.workspace, follow_symlinks=False):
                owner = os.fstat(descriptor)
                if (owner.st_uid, owner.st_gid) != (10001, 10001):
                    os.fchown(descriptor, 10001, 10001)
                for child in directories + files:
                    owner = os.stat(child, dir_fd=descriptor, follow_symlinks=False)
                    if (owner.st_uid, owner.st_gid) != (10001, 10001):
                        os.chown(child, 10001, 10001, dir_fd=descriptor, follow_symlinks=False)

    def run_arguments(self, request_id, attempt_id):
        args = super().run_arguments(request_id, attempt_id)
        mount = f'type=volume,src={self.volume},dst={self.turn_workspace},volume-subpath={self.subpath},volume-nocopy'
        return [*args[:-1], '--label', 'pokedev.workspace=1', '--mount', mount, args[-1]]

    def start(self, request_id):
        self.allow_workspace_access()
        name = self.container_name(request_id)
        old = self.run(['docker', 'ps', '-aq', '--no-trunc', '--filter', f'name=^/{name}$',
                        '--filter', 'label=pokedev.workspace=1'])
        for container_id in old.stdout.splitlines():
            self.remove(RunnerHandle(container_id, name, ''))
        return super().start(request_id)

    def valid_mounts(self, mounts):
        workspace = [mount for mount in mounts if mount.get('Destination') == self.turn_workspace]
        return (len(workspace) == 1 and workspace[0].get('Type') == 'volume'
                and workspace[0].get('Name') == self.volume and workspace[0].get('RW') is True
                and super().valid_mounts([mount for mount in mounts if mount not in workspace]))
