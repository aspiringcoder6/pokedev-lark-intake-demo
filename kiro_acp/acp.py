"""A single-turn Kiro CLI V3 ACP client."""

# Error constructors take stable codes with separate display messages.
# ruff: noqa: EM101

from __future__ import annotations

import asyncio
import inspect
import json
import math
import os
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

_AUTH_REQUIRED_RPC_CODE = -32000
_MAX_LINE_BYTES = 1024 * 1024
_MAX_STDOUT_BYTES = 8 * 1024 * 1024
_MAX_PENDING_EVENTS = 256
_MAX_PENDING_PERMISSIONS = 32
_SHUTDOWN_GRACE_SECONDS = 0.5

_ERROR_MESSAGES = {
    "agent_unavailable": "Kiro did not select the configured agent.",
    "auth_required": "The Kiro CLI requires sign-in.",
    "callback_error": "PokeDev could not handle a Kiro session event.",
    "cli_unavailable": "The Kiro CLI could not be started.",
    "invalid_configuration": "The Kiro CLI local runtime configuration is unsupported or invalid.",
    "output_limit": "The Kiro CLI exceeded its output limit.",
    "process_exited": "The Kiro CLI closed the connection before replying.",
    "protocol_error": "The Kiro CLI sent an invalid ACP message.",
    "resume_not_supported": "The Kiro CLI does not support loading sessions.",
    "session_load_failed": "The Kiro CLI could not load the saved session.",
    "rpc_error": "The Kiro CLI rejected an ACP request.",
    "timeout": "The Kiro CLI operation timed out.",
}

Payload = dict[str, Any]
EventHandler = Callable[[Payload], Awaitable[None] | None]
PermissionHandler = Callable[[Payload], Awaitable[str | None] | str | None]
SessionHandler = Callable[[str], Awaitable[None] | None]


class KiroError(RuntimeError):
    """A runtime error with a stable, display-safe code and message."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES.get(code, "The Kiro request failed."))


@dataclass(frozen=True, slots=True)
class PromptResult:
    text: str
    session_id: str
    stop_reason: str


def _timeout_seconds(env: Mapping[str, str]) -> float:
    try:
        seconds = float(env.get("KIRO_TIMEOUT_SECONDS", "600"))
    except ValueError:
        raise KiroError("invalid_configuration") from None
    if seconds <= 0 or not math.isfinite(seconds):
        raise KiroError("invalid_configuration")
    return seconds


def _working_directory(cwd: str | Path) -> Path:
    try:
        directory = Path(cwd).resolve(strict=True)
        if directory.is_dir():
            return directory
    except (OSError, RuntimeError, ValueError):
        pass
    raise KiroError("invalid_configuration")


def _active_mode(result: Payload) -> str | None:
    options = result.get("configOptions")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and option.get("id") == "mode":
                value = option.get("currentValue")
                return value if isinstance(value, str) else None
    modes = result.get("modes")
    if isinstance(modes, dict):
        value = modes.get("currentModeId")
        return value if isinstance(value, str) else None
    return None


class _AcpProcess:
    """Own the subprocess, response reader and callbacks for one ACP connection."""

    def __init__(
        self,
        process: asyncio.subprocess.Process,
        on_event: EventHandler | None,
        on_permission: PermissionHandler | None,
    ) -> None:
        self.process = process
        self.stdin = cast("asyncio.StreamWriter", process.stdin)
        self.stdout = cast("asyncio.StreamReader", process.stdout)
        self.on_permission = on_permission
        self.request_id = 0
        self.pending: asyncio.Future[Payload] | None = None
        self.failure: KiroError | None = None
        self.turn_session_id: str | None = None
        self.cancelling = False
        self.chunks: list[str] = []
        self.permissions: dict[int | str, asyncio.Task[None]] = {}
        self.events: asyncio.Queue[Payload | None] = asyncio.Queue(_MAX_PENDING_EVENTS)
        self.reader = asyncio.create_task(self._read_stdout())
        self.event_worker = asyncio.create_task(self._deliver_events(on_event)) if on_event else None

    @classmethod
    async def start(
        cls,
        cwd: Path,
        on_event: EventHandler | None,
        on_permission: PermissionHandler | None,
        env: Mapping[str, str],
    ) -> _AcpProcess:
        executable = env.get("KIRO_CLI_PATH", "").strip() or "kiro-cli"
        try:
            process = await asyncio.create_subprocess_exec(
                executable,
                "acp",
                "--agent-engine=v3",
                cwd=cwd,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=_MAX_LINE_BYTES,
            )
        except (NotImplementedError, ValueError):
            raise KiroError("invalid_configuration") from None
        except OSError:
            raise KiroError("cli_unavailable") from None
        return cls(process, on_event, on_permission)

    async def _send(self, **message: Any) -> None:
        try:
            wire = json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")).encode("utf-8")
            self.stdin.write(wire + b"\n")
            await self.stdin.drain()
        except OSError:
            raise KiroError("process_exited") from None

    async def _request(self, method: str, params: Payload) -> Payload:
        if self.failure is not None:
            raise self.failure
        self.request_id += 1
        self.pending = pending = asyncio.get_running_loop().create_future()
        try:
            await self._send(id=self.request_id, method=method, params=params)
            return await pending
        finally:
            # A write can fail while the reader reports EOF to the same future.
            # Retrieve the exception even when the caller did not reach its await.
            if pending.done() and not pending.cancelled():
                pending.exception()
            else:
                pending.cancel()
            self.pending = None

    def _fail(self, error: KiroError) -> None:
        if self.failure is None:
            self.failure = error
        if self.pending is not None and not self.pending.done():
            self.pending.set_exception(self.failure)

    async def _read_stdout(self) -> None:
        try:
            stdout_bytes = 0
            while line := await self.stdout.readline():
                stdout_bytes += len(line)
                if stdout_bytes > _MAX_STDOUT_BYTES:
                    raise KiroError("output_limit")
                try:
                    message = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError):
                    raise KiroError("protocol_error") from None
                if not line.endswith(b"\n") or not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                    raise KiroError("protocol_error")
                await self._receive(message)
        except ValueError:
            self._fail(KiroError("output_limit"))
        except OSError:
            self._fail(KiroError("process_exited"))
        except KiroError as exc:
            self._fail(exc)
        else:
            self._fail(KiroError("process_exited"))
            return

        # Keep the stdout pipe moving while the owner terminates the process.
        with suppress(OSError):
            while await self.stdout.read(64 * 1024):
                pass

    async def _receive(self, message: Payload) -> None:
        if "method" in message:
            method = message["method"]
            if not isinstance(method, str):
                raise KiroError("protocol_error")
            if "id" not in message:
                if method == "session/update":
                    self._receive_update(message.get("params"))
                return
            request_id = message["id"]
            if type(request_id) not in (int, str):
                raise KiroError("protocol_error")
            if method == "session/request_permission":
                if request_id in self.permissions or len(self.permissions) >= _MAX_PENDING_PERMISSIONS:
                    raise KiroError("protocol_error")
                params = message.get("params")
                if not isinstance(params, dict):
                    raise KiroError("protocol_error")
                self.permissions[request_id] = asyncio.create_task(self._answer_permission(request_id, params))
                return
            await self._send(id=request_id, error={"code": -32601, "message": "Method not found"})
            return

        if type(message.get("id")) is not int or message["id"] != self.request_id:
            raise KiroError("protocol_error")
        pending = self.pending
        if pending is None or pending.done():
            return
        if "result" in message and "error" not in message and isinstance(message["result"], dict):
            pending.set_result(message["result"])
        elif "error" in message and "result" not in message and isinstance(message["error"], dict):
            code = message["error"].get("code")
            if type(code) is not int:
                raise KiroError("protocol_error")
            pending.set_exception(KiroError("auth_required" if code == _AUTH_REQUIRED_RPC_CODE else "rpc_error"))
        else:
            raise KiroError("protocol_error")

    def _is_active_turn(self, session_id: Any) -> bool:
        return (
            self.turn_session_id is not None
            and self.turn_session_id == session_id
            and self.pending is not None
            and not self.pending.done()
        )

    def _receive_update(self, params: Any) -> None:
        if not isinstance(params, dict) or not isinstance(params.get("sessionId"), str):
            raise KiroError("protocol_error")
        if not self._is_active_turn(params["sessionId"]):
            return
        update = params.get("update")
        if not isinstance(update, dict) or not isinstance(update.get("sessionUpdate"), str):
            raise KiroError("protocol_error")
        if update["sessionUpdate"] == "agent_message_chunk":
            content = update.get("content")
            if not isinstance(content, dict):
                raise KiroError("protocol_error")
            if content.get("type") == "text":
                if not isinstance(content.get("text"), str):
                    raise KiroError("protocol_error")
                self.chunks.append(content["text"])
        if self.event_worker is not None:
            try:
                self.events.put_nowait(params)
            except asyncio.QueueFull:
                raise KiroError("output_limit") from None

    async def _deliver_events(self, on_event: EventHandler) -> None:
        try:
            while (params := await self.events.get()) is not None:
                result = on_event(params)
                if inspect.isawaitable(result):
                    await result
        except Exception:  # noqa: BLE001 - Do not propagate application callback details.
            self._fail(KiroError("callback_error"))
            raise KiroError("callback_error") from None

    async def _answer_permission(self, request_id: int | str, params: Payload) -> None:
        try:
            await self._resolve_permission(request_id, params)
        except KiroError as exc:
            self._fail(exc)
        finally:
            self.permissions.pop(request_id, None)

    async def _resolve_permission(self, request_id: int | str, params: Payload) -> None:
        offered = params.get("options")
        options = {
            option["optionId"]: option["kind"]
            for option in (offered if isinstance(offered, list) else ())
            if isinstance(option, dict)
            and isinstance(option.get("optionId"), str)
            and option.get("kind") in ("allow_once", "reject_once")
        }
        selected = next((key for key, kind in options.items() if kind == "reject_once"), None)
        if self.on_permission is not None and self._is_active_turn(params.get("sessionId")):
            try:
                decision = self.on_permission(params)
                if inspect.isawaitable(decision):
                    decision = await decision
            except Exception:  # noqa: BLE001 - A failed callback leaves the safe default denial.
                decision = None
            if isinstance(decision, str) and decision in options and self._is_active_turn(params.get("sessionId")):
                selected = decision
        if self.cancelling:
            selected = None
        await self._send(
            id=request_id,
            result={"outcome": {"outcome": "selected", "optionId": selected} if selected else {"outcome": "cancelled"}},
        )

    async def open_session(self, cwd: Path, session_id: str | None, agent: str | None) -> str:
        initialization = await self._request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        version = initialization.get("protocolVersion")
        if type(version) is not int or version != 1:
            raise KiroError("protocol_error")
        params: Payload = {"cwd": str(cwd), "mcpServers": []}
        loading = session_id is not None
        if not loading:
            if agent:
                params["_meta"] = {"kiro": {"modeId": agent}}
            result = await self._request("session/new", params)
            session_id = result.get("sessionId")
            if not isinstance(session_id, str) or not session_id:
                raise KiroError("protocol_error")
        else:
            capabilities = initialization.get("agentCapabilities")
            if not isinstance(capabilities, dict) or capabilities.get("loadSession") is not True:
                raise KiroError("resume_not_supported")
            try:
                result = await self._request("session/load", {**params, "sessionId": session_id})
            except KiroError as error:
                if error.code == "rpc_error":
                    raise KiroError("session_load_failed") from None
                raise
        if agent and _active_mode(result) != agent:
            # Kiro can open a default-mode session when the saved ID is missing.
            raise KiroError("session_load_failed" if loading else "agent_unavailable")
        return session_id

    async def prompt(self, session_id: str, text: str) -> PromptResult:
        self.turn_session_id = session_id
        result = await self._request(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": text}],
            },
        )
        self.turn_session_id = None
        stop_reason = result.get("stopReason")
        if not isinstance(stop_reason, str) or not stop_reason:
            raise KiroError("protocol_error")
        if self.event_worker is not None:
            if self.failure is not None and self.failure.code == "callback_error":
                raise self.failure
            await self.events.put(None)
            await self.event_worker
        return PromptResult("".join(self.chunks), session_id, stop_reason)

    async def _cancel_turn(self) -> None:
        session_id, self.turn_session_id = self.turn_session_id, None
        if session_id is None:
            return
        self.cancelling = True
        pending_permissions = list(self.permissions.items())
        for _, task in pending_permissions:
            task.cancel()
        await self._send(method="session/cancel", params={"sessionId": session_id})
        for request_id, _ in pending_permissions:
            await self._send(id=request_id, result={"outcome": {"outcome": "cancelled"}})

    async def close(self) -> None:
        try:
            if self.turn_session_id is not None and self.process.returncode is None:
                with suppress(asyncio.TimeoutError, KiroError):
                    await asyncio.wait_for(self._cancel_turn(), _SHUTDOWN_GRACE_SECONDS)
            self.stdin.close()
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.process.wait(), _SHUTDOWN_GRACE_SECONDS)
                return
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.terminate()
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.process.wait(), _SHUTDOWN_GRACE_SECONDS)
        finally:
            self.stdin.close()
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.kill()
            try:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.process.wait(), _SHUTDOWN_GRACE_SECONDS)
            finally:
                tasks = [self.reader, *self.permissions.values()]
                if self.event_worker is not None:
                    tasks.append(self.event_worker)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


async def _execute(
    cwd: Path,
    *,
    env: Mapping[str, str],
    prompt: str | None = None,
    session_id: str | None = None,
    agent: str | None = None,
    on_event: EventHandler | None = None,
    on_permission: PermissionHandler | None = None,
    on_session: SessionHandler | None = None,
    completion_check: Callable[[], bool] | None = None,
) -> PromptResult | None:
    client = await _AcpProcess.start(cwd, on_event, on_permission, env)
    try:
        session_id = await client.open_session(cwd, session_id, agent)
        if on_session is not None:
            try:
                result = on_session(session_id)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - Do not expose callback internals.
                raise KiroError("callback_error") from None
        if prompt is not None:
            if completion_check is not None:
                task = asyncio.create_task(client.prompt(session_id, prompt))
                try:
                    while not task.done():
                        if completion_check():
                            # Let the MCP acknowledgement flush before closing the CLI.
                            await asyncio.sleep(0.25)
                            return PromptResult(text='', session_id=session_id, stop_reason='end_turn')
                        await asyncio.wait({task}, timeout=0.05)
                    return task.result()
                finally:
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            return await client.prompt(session_id, prompt)
        return None
    finally:
        await client.close()


async def check_readiness(*, cwd: str | Path, agent: str | None = None) -> None:
    """Check the executable, ACP connection and Kiro sign-in without sending a prompt."""
    directory = _working_directory(cwd)
    agent = agent if agent is not None else os.environ.get("KIRO_AGENT", "").strip() or None
    try:
        await asyncio.wait_for(
            _execute(directory, agent=agent, env=os.environ),
            timeout=min(_timeout_seconds(os.environ), 15),
        )
    except asyncio.TimeoutError:
        raise KiroError("timeout") from None


async def run_prompt(
    prompt: str,
    *,
    cwd: str | Path,
    role: str = "coding",  # noqa: ARG001 - Part of the application prompt contract.
    session_id: str | None = None,
    on_event: EventHandler | None = None,
    on_permission: PermissionHandler | None = None,
    on_session: SessionHandler | None = None,
    agent: str | None = None,
    env: Mapping[str, str] | None = None,
    completion_check: Callable[[], bool] | None = None,
) -> PromptResult:
    """Run one turn and close the CLI. The caller supplies the role-specific prompt.

    An explicit session ID only loads that session. Callbacks receive the new or
    loaded session ID before prompting, or standard ACP event and permission
    parameters during the turn. Permission handlers can select an offered
    one-time option by ID.
    Supply env to control the subprocess environment and its Kiro settings.
    """
    directory = _working_directory(cwd)
    environment = os.environ if env is None else env
    agent = agent if agent is not None else environment.get("KIRO_AGENT", "").strip() or None
    try:
        result = await asyncio.wait_for(
            _execute(
                directory,
                env=environment,
                prompt=prompt,
                session_id=session_id,
                agent=agent,
                on_event=on_event,
                on_permission=on_permission,
                on_session=on_session,
                completion_check=completion_check,
            ),
            timeout=_timeout_seconds(environment),
        )
    except asyncio.TimeoutError:
        raise KiroError("timeout") from None
    return cast("PromptResult", result)
