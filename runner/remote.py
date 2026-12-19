"""Dispatch dossier Kiro turns to an isolated runner through the control socket."""

import asyncio
import hmac
import json
import os
from pathlib import Path
from threading import Thread
from uuid import UUID

from aiohttp import web

from skill_steps import ROOT, SKILLS
from utils.kiro_login import load_login

from .control import MAX_FRAME_SIZE, RunnerControl
from .github_gateway import GitHubGateway
from .mcp_gateway import GatewayClient


PORT = 8766
DECISION_ADAPTER = Path(__file__).with_name('agent_decision_mcp.py')


class RemoteKiro:
    def __init__(self, store, root, api_key, lifecycle, *, port=PORT, gate_wait=10800, model=None, login=None, github=None):
        self.store, self.root, self.api_key, self.lifecycle = store, root, api_key, lifecycle
        self.port, self.gate_wait = port, gate_wait
        self.model = model
        self.login = login
        self.github_gateway = GitHubGateway(github, store.permissions, store.connect) if github else None
        self.mcp_gateway = GatewayClient.from_env(port)
        self.loop = asyncio.new_event_loop()
        self.control = RunnerControl()
        self.instances = {}
        self.locks = {}
        self.sessions = {}
        self.decisions = {}
        self.timers = {}
        self.thread = Thread(target=self.loop.run_forever, name='runner-control', daemon=True)
        self.thread.start()
        try:
            self.submit(self.start())
        except BaseException:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()
            raise

    @classmethod
    def from_env(cls, store):
        from .infrastructure.workspace import WorkspaceDockerLifecycle

        api_key = os.getenv('KIRO_API_KEY', '').strip()
        login_path = os.getenv('KIRO_LOGIN_PATH', '').strip()
        login = load_login(login_path) if login_path else None
        volume = os.getenv('RUNNER_WORKSPACE_VOLUME', '').strip()
        root = os.getenv('RUNNER_WORKSPACE_ROOT', '').strip()
        if not (api_key or login) or not volume or not root:
            raise ValueError('Cần KIRO_API_KEY hoặc KIRO_LOGIN_PATH cùng RUNNER_WORKSPACE_VOLUME và RUNNER_WORKSPACE_ROOT.')
        gate_wait = int(os.getenv('RUNNER_GATE_WAIT_SECONDS', '10800'))
        if gate_wait <= 0:
            raise ValueError('RUNNER_GATE_WAIT_SECONDS phải lớn hơn 0.')
        root = Path(root).resolve()
        from utils.github_auth import GitHubApp
        github = GitHubApp.from_env() if os.getenv('GITHUB_APP_PRIVATE_KEY_PATH') else None
        return cls(store, root, api_key,
                   lambda workspace: WorkspaceDockerLifecycle(volume, root, workspace,
                                                             kiro_api_key=api_key, kiro_login=login),
                   gate_wait=gate_wait, model=os.getenv('KIRO_TEST_MODEL', '').strip() or None, login=login, github=github)

    def submit(self, operation):
        return asyncio.run_coroutine_threadsafe(operation, self.loop).result()

    async def start(self):
        app = self.control.create_http_app(client_max_size=512 * 1024,
                                           checkpoint_root=self.store.path.parent / 'runner-checkpoints')
        app.router.add_post('/runner/decision/{id}', self.receive_decision)
        if self.github_gateway:
            self.github_gateway.add_routes(app, self.authorize_tool)
        self.server = web.AppRunner(app, shutdown_timeout=2)
        await self.server.setup()
        try:
            await web.TCPSite(self.server, '0.0.0.0', self.port).start()
        except BaseException:
            await self.server.cleanup()
            raise

    async def receive_decision(self, request):
        invocation = self.decisions.get(request.match_info['id'])
        if invocation is None:
            raise web.HTTPForbidden()
        self.authorize_tool(request, invocation.channel.request_id)
        authorization = request.headers.get('Authorization', '').encode('utf-8', errors='surrogateescape')
        if not hmac.compare_digest(authorization, f'Bearer {invocation.secret}'.encode('ascii')):
            raise web.HTTPForbidden()
        try:
            result = await asyncio.to_thread(invocation.submit, await request.json())
        except ValueError as error:
            return web.json_response({'error': str(error)}, status=400)
        return web.json_response(result)

    def authorize_tool(self, request, request_id):
        if self.mcp_gateway:
            return self.mcp_gateway.authorize(self.control, request, request_id)
        return self.control.matching_runner(request, str(request_id))

    def workspace(self, job, repositories=None):
        if repositories is not None:
            workspace = repositories.workspace(job['chat_id'], job['thread_id'])
        else:
            workspace = self.root / 'requests' / job['id']
        if workspace.resolve() == self.root or not workspace.resolve().is_relative_to(self.root):
            raise ValueError('Workspace của hồ sơ phải nằm trong RUNNER_WORKSPACE_ROOT.')
        return workspace

    async def ensure(self, job, workspace):
        request_id = UUID(job['id'])
        if request_id in self.instances:
            if self.control.runners[request_id].connected.is_set():
                return
            await self.remove(request_id)
        reference = job.get('runner_checkpoint')
        lifecycle = self.lifecycle(workspace)
        handle = await self.control.launch(request_id, lifecycle, checkpoint_id=UUID(reference) if reference else None)
        self.instances[request_id] = lifecycle, handle

    async def remove(self, request_id):
        instance = self.instances.pop(request_id, None)
        if instance is not None:
            lifecycle, handle = instance
            await self.control.shutdown(request_id, lifecycle, handle)

    async def dispatch(self, job, workspace, name, payload, *, timeout, invocation=None):
        request_id = UUID(job['id'])
        async with self.locks.setdefault(request_id, asyncio.Lock()):
            await self.ensure(job, workspace)
            lifecycle, handle = self.instances[request_id]
            await asyncio.to_thread(lifecycle.allow_workspace_access)
            if invocation is not None:
                self.decisions[invocation.id] = invocation
            grant_id = None
            routes = []
            try:
                if name == 'kiro_turn' and self.github_gateway:
                    grant_id, grant = await asyncio.to_thread(self.github_gateway.issue, str(request_id),
                                                             requester_id=job.get('requester_id'))
                    payload = payload | {'github_gateway': grant}
                    if self.mcp_gateway:
                        route, credential = await self.mcp_gateway.register(request_id, handle.peer_ip,
                                                                          grant['path'], grant['secret'], kind='github')
                        routes.append(route)
                        payload = payload | {'github_gateway': credential}
                if invocation is not None and self.mcp_gateway:
                    route, credential = await self.mcp_gateway.register(request_id, handle.peer_ip,
                        '/runner/decision/' + invocation.id, invocation.secret, kind='decision')
                    routes.append(route)
                    payload = payload | {'decision': payload['decision'] | credential}
                return await self.control.dispatch_result(request_id, name, payload=payload, timeout=timeout)
            except (RuntimeError, ConnectionError, TimeoutError):
                await self.remove(request_id)
                raise
            finally:
                if grant_id:
                    self.github_gateway.revoke(grant_id)
                if invocation is not None:
                    self.decisions.pop(invocation.id, None)
                if routes:
                    await asyncio.gather(*(self.mcp_gateway.revoke(route) for route in routes), return_exceptions=True)

    async def invoke(self, job, workspace, payload, invocation):
        try:
            result = await self.dispatch(job, workspace, 'kiro_turn', payload,
                                         timeout=None, invocation=invocation)
        except (RuntimeError, ConnectionError, TimeoutError):
            if invocation is None or not invocation.completed.is_set():
                raise
            return {'ok': True, 'session_id': payload.get('session_id')}
        if invocation is not None and invocation.completed.is_set():
            return result
        if not result['ok'] or not isinstance(result.get('session_id'), str) or not result['session_id']:
            code = result.get('error_code')
            if code == 'UsageLimitReachedError':
                raise ValueError('Kiro đã hết hạn mức sử dụng của tài khoản đang đăng nhập.')
            suffix = f' (Kiro: {code})' if isinstance(code, str) and code.isidentifier() and len(code) <= 80 else ''
            raise ValueError('Runner không hoàn thành lượt Kiro' + suffix + '.')
        return result

    @staticmethod
    def resources(agent):
        selected, files = [], {}
        for uri in agent.get('resources', []):
            if not uri.startswith('skill://'):
                raise ValueError('Runner chỉ hỗ trợ tài liệu skill đã khai báo.')
            path = (ROOT / uri.removeprefix('skill://')).resolve()
            if not path.is_relative_to(SKILLS) or not path.is_file():
                raise ValueError('Tài liệu skill nằm ngoài phạm vi runner.')
            selected.append(path.relative_to(SKILLS).as_posix())
            for resource in path.parent.rglob('*'):
                if resource.is_file() and resource.resolve().is_relative_to(SKILLS):
                    files[resource.relative_to(SKILLS).as_posix()] = resource.read_text(encoding='utf-8')
        return selected, files

    def call(self, job, base, prompt, *, agent, timeout, on_session, workspace, session_id, github_token, decision):
        if workspace is not None and Path(workspace).resolve() != base.resolve():
            raise ValueError('Lượt Kiro dùng workspace khác hồ sơ đã cấp.')
        selected, files = self.resources(agent)
        payload = {'agent': dict(agent, resources=selected), 'skills': files,
                   'session_id': session_id, 'kiro_model': self.model}

        def run(prompt, invocation=None):
            payload['prompt'] = prompt
            if len(json.dumps(payload).encode('utf-8')) >= MAX_FRAME_SIZE - 1024:
                raise ValueError('Prompt và tài liệu vượt giới hạn đầu vào runner.')
            result = self.submit(self.invoke(job, base, payload, invocation))
            if on_session and isinstance(result.get('session_id'), str) and result['session_id']:
                self.sessions[job['id']] = result['session_id']
                on_session(result['session_id'])
            return result

        if decision is None:
            result = run(prompt)
            if not isinstance(result.get('output'), str):
                raise ValueError('Runner chưa trả văn bản Kiro.')
            return result['output']
        invocation = decision.start(remote=True)
        try:
            agent, _, prompt = invocation.configure(payload['agent'], {}, prompt,
                                                   url=f'/runner/decision/{invocation.id}')
            payload['agent'] = agent
            payload['decision'] = {'id': invocation.id, 'secret': invocation.secret,
                                   'adapter': DECISION_ADAPTER.read_text(encoding='utf-8')}
            run(prompt, invocation)
            return invocation.result()
        finally:
            invocation.__exit__(None, None, None)

    def check(self, job, workspace, repo, command):
        relative = repo.resolve().relative_to(workspace.resolve()).as_posix()
        result = self.submit(self.dispatch(job, workspace, 'delivery_check',
                                          {'path': relative, 'command': command}, timeout=315))
        return {'passed': result['ok'], 'exit_code': result.get('exit_code'), 'output': result.get('output', '')}

    async def ask(self, job, workspace, text, gate):
        request_id = UUID(job['id'])
        async with self.locks.setdefault(request_id, asyncio.Lock()):
            session_id = (self.sessions.get(job['id'])
                          or await asyncio.to_thread(self.store.kiro_session_id, job['id'])
                          or job.get('kiro_session_id'))
            if not session_id and gate and gate['kind'] == 'repository_confirmation':
                await asyncio.to_thread(self.store.ask, str(request_id), text, gate=gate)
                return
            await self.ensure(job, workspace)
            await self.control.ask(self.store, request_id, text, gate=gate, session_id=session_id)

    def question_sent(self, request_id, sequence):
        self.loop.call_soon_threadsafe(self.arm_gate, UUID(request_id), sequence)

    def arm_gate(self, request_id, sequence):
        if request_id in self.instances:
            self.cancel_gate(request_id)
            timer = self.loop.call_later(
                self.gate_wait, lambda: self.loop.create_task(self.expire_gate(request_id, sequence)))
            self.timers[request_id] = sequence, timer

    def cancel_gate(self, request_id):
        timer = self.timers.pop(request_id, None)
        if timer is not None:
            timer[1].cancel()

    async def expire_gate(self, request_id, sequence):
        async with self.locks.setdefault(request_id, asyncio.Lock()):
            timer = self.timers.get(request_id)
            if timer is not None and timer[0] == sequence:
                self.timers.pop(request_id)
                if await asyncio.to_thread(self.store.runner_gate_waiting, str(request_id), sequence):
                    await self.remove(request_id)

    async def finish(self, request_id, *, only_finished=False):
        async with self.locks.setdefault(request_id, asyncio.Lock()):
            if not only_finished or await asyncio.to_thread(self.store.runner_finished, str(request_id)):
                self.cancel_gate(request_id)
                await self.remove(request_id)

    def close(self):
        async def shutdown():
            await asyncio.gather(*(self.finish(request_id) for request_id in list(self.instances)),
                                 return_exceptions=True)
            await self.server.cleanup()
        try:
            self.submit(shutdown())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()
