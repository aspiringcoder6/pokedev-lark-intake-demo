"""Private pilot endpoint for a single runner instance per dossier."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from aiohttp import WSMsgType, web

from .checkpoint import add_checkpoint_routes, checkpoint_file

MAX_FRAME_SIZE = 4 * 1024 * 1024
STARTUP_TIMEOUT = 60
STOP_GRACE = 10


@dataclass(frozen=True)
class RunnerHandle:
    container_id: str
    container_name: str
    peer_ip: str


async def cleanup(control, lifecycle, request_id: UUID, handle: RunnerHandle) -> None:
    try:
        deadline = asyncio.get_running_loop().time() + STOP_GRACE
        with suppress(ConnectionError, RuntimeError, TimeoutError):
            await asyncio.wait_for(control.stop(request_id), STOP_GRACE)
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining > 0:
                await asyncio.to_thread(lifecycle.wait_stopped, handle, remaining)
    finally:
        await asyncio.to_thread(lifecycle.remove, handle)
        print(f'runner removed request_id={request_id}', flush=True)


@dataclass
class RunnerConnection:
    checkpoint_id: UUID | None = None
    handle: RunnerHandle | None = None
    ready: bool = False
    socket: web.WebSocketResponse | None = None
    connected: asyncio.Event = field(default_factory=asyncio.Event)
    pending: tuple[str, asyncio.Future] | None = None


class RunnerControl:
    def __init__(self):
        self.runners: dict[UUID, RunnerConnection] = {}
        self.checkpoint_root = None

    def begin(self, request_id: UUID, *, checkpoint_id: UUID | None = None) -> None:
        if request_id in self.runners:
            raise ValueError('A runner has already been assigned to this dossier')
        self.runners[request_id] = RunnerConnection(checkpoint_id=checkpoint_id)

    def register(self, request_id: UUID, handle: RunnerHandle) -> None:
        runner = self.runners[request_id]
        if runner.handle is not None:
            raise ValueError('A container is already registered for this dossier')
        runner.handle = handle

    def forget(self, request_id: UUID) -> None:
        self.runners.pop(request_id, None)

    async def launch(self, request_id: UUID, lifecycle, *, checkpoint_id: UUID | None = None) -> RunnerHandle:
        self.begin(request_id, checkpoint_id=checkpoint_id)
        handle = None
        try:
            launch = asyncio.create_task(asyncio.to_thread(lifecycle.start, request_id))
            try:
                handle = await asyncio.shield(launch)
            except asyncio.CancelledError:
                # A background launch can finish after cancellation and still needs cleanup.
                handle = await launch
                raise
            await asyncio.to_thread(lifecycle.verify_isolation, handle)
            self.register(request_id, handle)
            await self.wait_connected(request_id, timeout=STARTUP_TIMEOUT)
            return handle
        except BaseException:
            if handle is None:
                self.forget(request_id)
            else:
                await self.shutdown(request_id, lifecycle, handle)
            raise

    async def shutdown(self, request_id: UUID, lifecycle, handle: RunnerHandle) -> None:
        try:
            await cleanup(self, lifecycle, request_id, handle)
        finally:
            self.forget(request_id)

    def create_http_app(self, *, client_max_size=65_536, checkpoint_root=None):
        app = web.Application(client_max_size=client_max_size)
        app.router.add_post('/runner/ready', self.ready)
        app.router.add_get('/runner/ws', self.websocket)
        if checkpoint_root is not None:
            self.checkpoint_root = checkpoint_root
            add_checkpoint_routes(app, self, checkpoint_root)
        return app

    async def save_checkpoint(self, request_id: UUID, checkpoint_id: UUID, *, session_id, timeout=150) -> UUID:
        if self.checkpoint_root is None:
            raise RuntimeError('Runner checkpoint storage is unavailable')
        saved = await self.dispatch(request_id, 'save_checkpoint',
                                    payload={'checkpoint_id': str(checkpoint_id), 'session_id': session_id},
                                    timeout=timeout)
        if not saved or not checkpoint_file(self.checkpoint_root, request_id, checkpoint_id).is_file():
            raise RuntimeError('Runner failed to save its checkpoint')
        return checkpoint_id

    async def ask(self, store, request_id: UUID, text: str, *, gate=None, session_id) -> None:
        checkpoint_id = await self.save_checkpoint(request_id, uuid4(), session_id=session_id)
        await asyncio.to_thread(store.ask, str(request_id), text, gate=gate, runner_checkpoint=checkpoint_id)

    def matching_runner(self, request: web.Request, raw_id: str) -> RunnerConnection:
        try:
            request_id = UUID(raw_id)
        except (AttributeError, TypeError, ValueError):
            raise web.HTTPBadRequest(text='A valid request_id is required') from None
        runner = self.runners.get(request_id)
        if runner is None:
            raise web.HTTPForbidden()
        if runner.handle is None:
            raise web.HTTPServiceUnavailable(text='Runner identity is being inspected')
        if request.remote != runner.handle.peer_ip:
            raise web.HTTPForbidden()
        return runner

    async def ready(self, request: web.Request):
        try:
            payload = await request.json()
        except (UnicodeError, ValueError):
            raise web.HTTPBadRequest(text='Invalid ready callback JSON') from None
        if not isinstance(payload, dict) or set(payload) != {'request_id'}:
            raise web.HTTPBadRequest(text='Expected request_id only')
        runner = self.matching_runner(request, payload['request_id'])
        runner.ready = True
        return web.Response(status=204)

    async def websocket(self, request: web.Request):
        runner = self.matching_runner(request, request.query.get('request_id', ''))
        if not runner.ready or runner.socket is not None:
            raise web.HTTPConflict(text='Runner is not ready or already connected')
        socket = web.WebSocketResponse(heartbeat=15, max_msg_size=MAX_FRAME_SIZE)
        # Reserve the slot before awaiting the upgrade, which may yield to another connection.
        runner.socket = socket
        try:
            await socket.prepare(request)
            runner.connected.set()
            async for message in socket:
                if message.type is not WSMsgType.TEXT:
                    continue
                try:
                    result = message.json()
                except ValueError:
                    await socket.close(code=1007)
                    break
                if not isinstance(result, dict) or result.get('type') != 'result' or type(result.get('ok')) is not bool:
                    await socket.close(code=1008)
                    break
                if runner.pending is not None:
                    command_id, pending = runner.pending
                    if not pending.done() and result.get('command_id') == command_id:
                        pending.set_result(result)
        finally:
            runner.connected.clear()
            runner.socket = None
            if runner.pending is not None:
                _, pending = runner.pending
                if not pending.done():
                    pending.set_exception(ConnectionError('Runner disconnected before returning a result'))
        return socket

    async def wait_connected(self, request_id: UUID, timeout: float) -> None:
        await asyncio.wait_for(self.runners[request_id].connected.wait(), timeout)

    async def dispatch(self, request_id: UUID, name: str, *, payload=None, timeout=10) -> bool:
        result = await self.dispatch_result(request_id, name, payload=payload, timeout=timeout)
        return result['ok']

    async def dispatch_result(self, request_id: UUID, name: str, *, payload=None, timeout=10) -> dict:
        runner = self.runners[request_id]
        if not runner.connected.is_set() or runner.socket is None or runner.socket.closed:
            raise ConnectionError('Runner WebSocket is not connected')
        if runner.pending is not None:
            raise RuntimeError('Runner already has a command in flight')
        command_id = str(uuid4())
        result = asyncio.get_running_loop().create_future()
        runner.pending = (command_id, result)
        try:
            command = {'type': 'command', 'command_id': command_id, 'name': name}
            if payload is not None:
                command['payload'] = payload
            await runner.socket.send_json(command)
            return await asyncio.wait_for(result, timeout=timeout)
        finally:
            runner.pending = None
            if not result.done():
                result.cancel()
            elif not result.cancelled():
                result.exception()

    async def probe(self, request_id: UUID) -> bool:
        return await self.dispatch(request_id, 'probe')

    async def stop(self, request_id: UUID) -> bool:
        return await self.dispatch(request_id, 'stop')
