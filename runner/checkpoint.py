"""Store and retrieve runner checkpoints."""

from os import fsync
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from aiohttp import web


MAX_CHECKPOINT_BYTES = 512 * 1024 * 1024


def checkpoint_file(root, request_id, checkpoint_id):
    return Path(root) / str(request_id) / f'{checkpoint_id}.json'


def add_checkpoint_routes(app, control, root):
    def checkpoint_path(request):
        request_id = request.match_info['request_id']
        control.matching_runner(request, request_id)
        try:
            checkpoint_id = UUID(request.match_info['checkpoint_id'])
        except ValueError:
            raise web.HTTPBadRequest(text='Invalid checkpoint ID') from None
        return checkpoint_file(root, UUID(request_id), checkpoint_id)

    async def save(request):
        path = checkpoint_path(request)
        if request.content_length is not None and request.content_length > MAX_CHECKPOINT_BYTES:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_CHECKPOINT_BYTES, actual_size=request.content_length)
        if path.is_file():
            return web.Response(status=204)
        path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        output = NamedTemporaryFile(dir=path.parent, delete=False)
        temporary = Path(output.name)
        try:
            with output:
                async for chunk in request.content.iter_chunked(256 * 1024):
                    size += len(chunk)
                    if size > MAX_CHECKPOINT_BYTES:
                        raise web.HTTPRequestEntityTooLarge(max_size=MAX_CHECKPOINT_BYTES, actual_size=size)
                    output.write(chunk)
                output.flush()
                fsync(output.fileno())
            if not size:
                raise web.HTTPBadRequest(text='Empty runner checkpoint')
            try:
                path.hardlink_to(temporary)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
        return web.Response(status=204)

    async def load(request):
        request_id = request.match_info['request_id']
        runner = control.matching_runner(request, request_id)
        if runner.checkpoint_id is None:
            return web.Response(status=204)
        path = checkpoint_file(root, UUID(request_id), runner.checkpoint_id)
        if not path.is_file():
            return web.Response(status=204)
        return web.FileResponse(path)

    app.router.add_put('/runner/checkpoints/{request_id}/{checkpoint_id}', save)
    app.router.add_get('/runner/checkpoints/{request_id}', load)
