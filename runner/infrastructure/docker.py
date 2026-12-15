"""Docker lifecycle for local runner tests."""

from ipaddress import IPv4Address
import json
import subprocess
from uuid import UUID, uuid4


from ..control import RunnerHandle


class DockerLifecycle:
    network = 'pokedev-runner-pilot'
    image = 'pokedev-agent-runner:pilot'

    def __init__(self, execute=subprocess.run):
        self.execute = execute

    @staticmethod
    def container_name(request_id: UUID) -> str:
        return f'pokedev-runner-{UUID(str(request_id)).hex}'

    @classmethod
    def run_arguments(cls, request_id: UUID, attempt_id: UUID) -> list[str]:
        return [
            'docker', 'run', '-d', '--name', cls.container_name(request_id),
            '--network', cls.network, '--pull', 'never', '--label', 'pokedev.pilot=runner',
            '--label', f'pokedev.pilot.attempt={attempt_id}', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--read-only', '--user', '10001:10001',
            '--tmpfs', '/workspace:rw,nosuid,nodev,noexec,uid=10001,gid=10001,mode=0700',
            '--env', f'REQUEST_ID={request_id}', cls.image,
        ]

    def run(self, argv: list[str], timeout: float = 15):
        result = self.execute(argv, shell=False, capture_output=True, timeout=timeout,
                              text=True, encoding='utf-8', errors='replace', check=False)
        if result.returncode:
            raise RuntimeError(f'Docker {argv[1]} failed with exit code {result.returncode}')
        return result

    def inspect(self, container: str) -> dict:
        return json.loads(self.run(['docker', 'inspect', '--type', 'container', container]).stdout)[0]

    def start(self, request_id: UUID) -> RunnerHandle:
        name = self.container_name(request_id)
        attempt = uuid4()
        container_id = ''
        try:
            container_id = self.run(self.run_arguments(request_id, attempt), timeout=30).stdout.strip()
            if not container_id:
                raise RuntimeError('Docker did not return a container ID')
            state = self.inspect(container_id)
            peer = IPv4Address(state['NetworkSettings']['Networks'][self.network]['IPAddress'])
            if not state['State']['Running'] or peer.is_unspecified or peer.is_loopback:
                raise RuntimeError('Runner container is not running on the pilot network')
            return RunnerHandle(state['Id'], name, str(peer))
        except (OSError, RuntimeError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
            if container_id:
                self.remove(RunnerHandle(container_id, name, ''))
            elif isinstance(error, subprocess.TimeoutExpired):
                # A timed-out client can leave a container behind. Remove only this launch attempt.
                self.remove_attempt(name, attempt)
            raise RuntimeError(f'Cannot start runner container {name}') from error

    def remove_attempt(self, name: str, attempt: UUID) -> None:
        result = self.run(['docker', 'ps', '-aq', '--no-trunc', '--filter', f'name=^/{name}$',
                           '--filter', f'label=pokedev.pilot.attempt={attempt}'])
        for container_id in result.stdout.splitlines():
            self.remove(RunnerHandle(container_id, name, ''))

    def wait_stopped(self, handle: RunnerHandle, timeout: float) -> bool:
        try:
            self.run(['docker', 'wait', handle.container_id], timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True

    def verify_isolation(self, handle: RunnerHandle) -> None:
        state = self.inspect(handle.container_id)
        host = state['HostConfig']
        mounts = state.get('Mounts', [])
        if (state['Config'].get('User') != '10001:10001'
                or host.get('NetworkMode') != self.network
                or host.get('Privileged') or not host.get('ReadonlyRootfs')
                or 'ALL' not in (host.get('CapDrop') or [])
                or not any(option in {'no-new-privileges', 'no-new-privileges:true'}
                           for option in host.get('SecurityOpt') or [])
                or not self.valid_mounts(mounts)):
            raise RuntimeError('Runner container isolation does not match the pilot configuration')

    def valid_mounts(self, mounts) -> bool:
        return all(mount.get('Type') == 'tmpfs' and mount.get('Destination') == '/workspace' for mount in mounts)

    def remove(self, handle: RunnerHandle) -> None:
        self.run(['docker', 'rm', '-f', handle.container_id])


class CatalogDockerLifecycle(DockerLifecycle):
    network = 'pokedev-runner-catalog'

    @staticmethod
    def container_name(request_id):
        return 'pokedev-catalog-update'

    @classmethod
    def run_arguments(cls, request_id, attempt_id):
        args = super().run_arguments(request_id, attempt_id)
        return [*args[:-1], '--label', 'pokedev.catalog=update', args[-1]]

    def start(self, request_id):
        name = self.container_name(request_id)
        exited = self.run(['docker', 'ps', '-aq', '--no-trunc', '--filter', f'name=^/{name}$',
                           '--filter', 'label=pokedev.catalog=update', '--filter', 'status=exited'])
        for container_id in exited.stdout.splitlines():
            self.remove(RunnerHandle(container_id, name, ''))
        return super().start(request_id)
