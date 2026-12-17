"""Run a catalog refresh in a dedicated Docker runner and accept its MCP result."""

import asyncio
from contextlib import closing
import hmac
import logging
import secrets
from threading import Lock, Thread
from uuid import uuid4

from aiohttp import web

from .control import RunnerControl
from .github_gateway import GitHubGateway
from .mcp_gateway import GatewayClient
from .infrastructure.docker import CatalogDockerLifecycle


LOG = logging.getLogger(__name__)


class CatalogUpdate:
    def __init__(self, connect, manager, allowed, *, run):
        self.connect, self.manager, self.allowed, self.run = connect, manager, allowed, run
        self.lock = Lock()
        with closing(connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS catalog_update_events (
                event_id TEXT PRIMARY KEY, message_id TEXT NOT NULL UNIQUE
            )''')

    def submit(self, event, reply):
        if not self.allowed(event):
            reply('denied', 'Bạn chưa được cấp quyền cập nhật Service Catalog.')
            return
        if not self.lock.acquire(blocking=False):
            reply('busy', 'Đang cập nhật Service Catalog. Thử lại sau.')
            return
        started = False
        try:
            with closing(self.connect()) as db, db:
                recorded = db.execute('''INSERT INTO catalog_update_events(event_id, message_id)
                    VALUES (?, ?) ON CONFLICT DO NOTHING''', (event['event_id'], event['message_id'])).rowcount
            if not recorded:
                return
            reply('started', 'Đang cập nhật Service Catalog.')
            Thread(target=self.update, args=(event, reply), name='catalog-update', daemon=True).start()
            started = True
        finally:
            if not started:
                self.lock.release()

    def update(self, event, reply):
        request_id = uuid4()
        try:
            repositories = self.manager.repositories_for_update()

            def save(payload):
                if not self.allowed(event):
                    raise ValueError('Quyền cập nhật Service Catalog đã bị thu hồi.')
                return self.manager.save_catalog_update(payload, repositories)

            updated = self.run(request_id, repositories, self.manager.read_token(), save)
            names = ', '.join(repo['name'] for repo in updated)
            kind, text = 'complete', f'Đã cập nhật Service Catalog cho {len(updated)} repo. {names[:3500]}'
        except Exception as error:
            LOG.warning('Catalog update %s failed (%s)', request_id, type(error).__name__)
            kind, text = 'failed', 'Lượt cập nhật Service Catalog gặp lỗi. Kiểm tra runner, cấu hình Kiro và GitHub.'
        finally:
            self.lock.release()
        reply(kind, text)


class CatalogResult:
    def __init__(self, request_id, save):
        self.request_id = request_id
        self.save = save
        self.secret = secrets.token_urlsafe(32)
        self.accepted = None
        self.payload = None
        self.lock = asyncio.Lock()

    def create_http_app(self, authorize_peer, *, app=None):
        if app is None:
            app = web.Application(client_max_size=512 * 1024)

        async def submit(request):
            if request.match_info['id'] != str(self.request_id) or not hmac.compare_digest(
                request.headers.get('Authorization', '').encode('utf-8', errors='surrogateescape'),
                f'Bearer {self.secret}'.encode('ascii'),
            ):
                raise web.HTTPForbidden()
            authorize_peer(request)
            try:
                payload = await request.json()
                if not isinstance(payload, dict):
                    raise ValueError('Catalog phải là object JSON.')
                async with self.lock:
                    if self.accepted is not None:
                        if payload != self.payload:
                            raise web.HTTPConflict(text='Lượt này đã ghi một catalog khác.')
                    else:
                        self.accepted = await asyncio.to_thread(self.save, payload)
                        self.payload = payload
            except (UnicodeError, ValueError) as error:
                return web.json_response({'accepted': False, 'error': str(error)}, status=400)
            return web.json_response({'accepted': True})

        app.router.add_post('/runner/catalog-result/{id}', submit)
        return app


async def run_catalog_runner(request_id, repositories, github_token, kiro_api_key, save, *,
                             port=8765, model=None, login=None, github=None):
    from utils.github_auth import GitHubApp
    gateway = GitHubGateway(github or GitHubApp.from_env())
    control = RunnerControl()
    proxy = GatewayClient.from_env(port)
    def authorize(request, request_id):
        if proxy:
            return proxy.authorize(control, request, request_id)
        return control.matching_runner(request, str(request_id))
    lifecycle = CatalogDockerLifecycle()
    result = CatalogResult(request_id, save)
    app = result.create_http_app(lambda request: authorize(request, request_id),
                                 app=control.create_http_app(client_max_size=512 * 1024))
    gateway.add_routes(app, authorize)
    server = web.AppRunner(app, shutdown_timeout=2)
    await server.setup()
    handle = None
    grant_id = None
    routes = []
    try:
        await web.TCPSite(server, '0.0.0.0', port).start()
        handle = await control.launch(request_id, lifecycle)
        grant_id, grant = await asyncio.to_thread(gateway.issue, request_id,
                                                repositories=[row['name'] for row in repositories])
        decision = {'decision_secret': result.secret}
        if proxy:
            route, grant = await proxy.register(request_id, handle.peer_ip, grant['path'], grant['secret'], kind='github')
            routes.append(route)
            route, credential = await proxy.register(request_id, handle.peer_ip,
                '/runner/catalog-result/' + str(request_id), result.secret, kind='catalog')
            routes.append(route)
            decision = {'decision_secret': credential['secret'], 'decision_url': credential['url']}
        try:
            await control.dispatch(request_id, 'update_catalog', payload={
                'repositories': repositories, 'github_gateway': grant, 'kiro_api_key': kiro_api_key,
                **decision, 'kiro_model': model,
                'kiro_login': login,
            }, timeout=None)
        except (ConnectionError, RuntimeError, TimeoutError):
            if result.accepted is None:
                raise
        if result.accepted is None:
            raise ValueError('Agent chưa gọi update_catalog với kết quả hợp lệ.')
        return result.accepted
    finally:
        gateway.revoke(grant_id)
        if routes:
            await asyncio.gather(*(proxy.revoke(route) for route in routes), return_exceptions=True)
        try:
            if handle is not None:
                await control.shutdown(request_id, lifecycle, handle)
        finally:
            await server.cleanup()
