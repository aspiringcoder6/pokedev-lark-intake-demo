"""Standalone MCP gateway. Backend owns permissions and upstream credentials."""

import asyncio
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, web

CLIENT = web.AppKey('client', ClientSession)


def authenticated(value, secret):
    return hmac.compare_digest(value.encode('utf-8'), ('Bearer ' + secret).encode('utf-8'))


class GatewayClient:
    def __init__(self, url, key_file, upstream):
        self.url, self.upstream = url.rstrip('/'), upstream.rstrip('/')
        path = Path(key_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open('x', encoding='ascii') as stream:
                stream.write(secrets.token_urlsafe(48))
            path.chmod(0o600)
        except FileExistsError:
            pass
        self.secret = path.read_text(encoding='ascii').strip()
        if len(self.secret) < 32:
            raise ValueError('Invalid gateway control credential')

    @classmethod
    def from_env(cls, port):
        url = os.getenv('MCP_GATEWAY_URL', '').strip()
        if not url:
            return None
        return cls(url, os.environ['MCP_GATEWAY_KEY_FILE'],
                   os.getenv('MCP_GATEWAY_BACKEND_ORIGIN', 'http://orchestrator') + ':' + str(port))

    async def register(self, request_id, peer_ip, path, secret, *, kind):
        async with ClientSession(timeout=ClientTimeout(total=15)) as client:
            async with client.post(self.url + '/admin/routes', headers={'Authorization': 'Bearer ' + self.secret},
                                   json={'request_id': str(request_id), 'peer_ip': peer_ip, 'kind': kind,
                                         'upstream': self.upstream + path, 'secret': secret},
                                   allow_redirects=False) as response:
                if response.status != 201:
                    raise RuntimeError('Gateway route registration failed')
                grant = await response.json()
                return grant['id'], {'url': self.url + '/mcp/' + grant['id'], 'secret': grant['secret']}

    async def revoke(self, route):
        async with ClientSession(timeout=ClientTimeout(total=15)) as client:
            async with client.delete(self.url + '/admin/routes/' + route,
                                     headers={'Authorization': 'Bearer ' + self.secret}, allow_redirects=False) as response:
                if response.status != 204:
                    raise RuntimeError('Gateway route revocation failed')

    def authorize(self, control, request, request_id):
        if not authenticated(request.headers.get('X-Gateway-Authorization', ''), self.secret):
            raise web.HTTPForbidden()
        peer = request.headers.get('X-Gateway-Runner-IP', '')
        return control.matching_runner(request.clone(remote=peer), str(request_id))


def create_app(key_file, *, backend_host='orchestrator', backend_ports=(8765, 8766)):
    app = web.Application(client_max_size=4 * 1024 * 1024)
    routes = {}

    def secret():
        try:
            value = Path(key_file).read_text(encoding='ascii').strip()
            if len(value) < 32:
                raise web.HTTPServiceUnavailable()
            return value
        except OSError:
            raise web.HTTPServiceUnavailable()

    def admin(request):
        if not authenticated(request.headers.get('Authorization', ''), secret()):
            raise web.HTTPForbidden()

    async def register(request):
        admin(request)
        body = await request.json()
        try:
            upstream = urlsplit(body['upstream'])
            if (upstream.scheme != 'http' or upstream.hostname != backend_host or upstream.port not in backend_ports
                    or upstream.username or upstream.password or upstream.query or upstream.fragment
                    or body['kind'] not in {'github', 'decision', 'catalog'}
                    or not body['request_id'] or not isinstance(body['secret'], str) or not body['secret']):
                raise ValueError()
            prefix = {'github': '/mcp/github/', 'decision': '/runner/decision/', 'catalog': '/runner/catalog-result/'}[body['kind']]
            suffix = upstream.path.removeprefix(prefix)
            if not upstream.path.startswith(prefix) or not suffix or '/' in suffix or '..' in suffix:
                raise ValueError()
            ipaddress.ip_address(body['peer_ip'])
        except (KeyError, TypeError, ValueError):
            raise web.HTTPBadRequest()
        route, token = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
        routes[route] = body | {'credential': token}
        return web.json_response({'id': route, 'secret': token}, status=201)

    async def revoke(request):
        admin(request)
        routes.pop(request.match_info['route'], None)
        return web.Response(status=204)

    async def forward(request):
        grant = routes.get(request.match_info['route'])
        if (grant is None or request.remote != grant['peer_ip']
                or not authenticated(request.headers.get('Authorization', ''), grant['credential'])):
            raise web.HTTPForbidden()
        body = await request.read()
        if grant['kind'] == 'github':
            try:
                message = json.loads(body)
                params = message.get('params', {})
                if message.get('method') == 'tools/call' and params.get('name') in {'create_pull_request', 'merge_pull_request'}:
                    raise web.HTTPForbidden()
            except (ValueError, AttributeError):
                raise web.HTTPBadRequest()
        headers = {'Authorization': 'Bearer ' + grant['secret'], 'Content-Type': 'application/json',
                   'X-Gateway-Authorization': 'Bearer ' + secret(), 'X-Gateway-Runner-IP': request.remote}
        try:
            async with app[CLIENT].post(grant['upstream'], data=body, headers=headers, allow_redirects=False) as response:
                result = await response.read()
                return web.Response(body=result, status=response.status, content_type='application/json')
        except (OSError, asyncio.TimeoutError):
            raise web.HTTPBadGateway()

    async def session(app):
        app[CLIENT] = ClientSession(timeout=ClientTimeout(total=60), trust_env=False)
        yield
        await app[CLIENT].close()

    async def health(_request):
        return web.json_response({'ok': True})

    app.cleanup_ctx.append(session)
    app.router.add_get('/health', health)
    app.router.add_post('/admin/routes', register)
    app.router.add_delete('/admin/routes/{route}', revoke)
    app.router.add_post('/mcp/{route}', forward)
    return app


if __name__ == '__main__':
    web.run_app(create_app(os.environ['MCP_GATEWAY_KEY_FILE']), host='0.0.0.0', port=8770, access_log=None)
