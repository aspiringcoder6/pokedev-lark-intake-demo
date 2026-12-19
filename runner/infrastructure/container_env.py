"""Environment variables passed to a runner at container creation."""

from dataclasses import dataclass, field
import json
from uuid import UUID


@dataclass(frozen=True)
class RunnerContainerEnv:
    request_id: UUID
    control_url: str | None = None
    turn_workspace: str | None = None
    kiro_api_key: str | None = field(default=None, repr=False)
    kiro_login: dict | None = field(default=None, repr=False)

    def credential_environment(self) -> dict[str, str]:
        if self.kiro_login:
            return {'KIRO_LOGIN_JSON': json.dumps(self.kiro_login)}
        if self.kiro_api_key:
            return {'KIRO_API_KEY': self.kiro_api_key}
        return {}

    def docker_arguments(self) -> list[str]:
        variables = {
            'REQUEST_ID': self.request_id,
            'CONTROL_URL': self.control_url,
            'RUNNER_TURN_WORKSPACE': self.turn_workspace,
        }
        args = []
        for name, value in variables.items():
            if value is not None:
                args.extend(['--env', f'{name}={value}'])
        # Docker inherits these values from its process environment, keeping them out of argv.
        for name in self.credential_environment():
            args.extend(['--env', name])
        return args
