"""Create a private runner, exercise its handshake and remove it."""

import argparse
import asyncio
from contextlib import suppress
from pathlib import Path
import signal
import sys
from uuid import UUID, uuid4

from aiohttp import web

from ..control import RunnerControl
from .docker import DockerLifecycle


async def run_pilot(request_id: UUID, port: int = 8765, *, checkpoint_root=None) -> None:
    control = RunnerControl()
    lifecycle = DockerLifecycle()
    server = web.AppRunner(control.create_http_app(checkpoint_root=checkpoint_root), shutdown_timeout=2)
    await server.setup()
    handle = None
    try:
        await web.TCPSite(server, '0.0.0.0', port).start()
        handle = await control.launch(request_id, lifecycle)
        print(f'runner ready and connected request_id={request_id}', flush=True)
        if not await control.probe(request_id):
            raise RuntimeError('Runner reported an unsuccessful probe')
        print(f'probe accepted request_id={request_id}', flush=True)
    finally:
        try:
            if handle is not None:
                await control.shutdown(request_id, lifecycle, handle)
        finally:
            await server.cleanup()


async def run_until_signalled(request_id: UUID, *, checkpoint_root=None) -> None:
    loop = asyncio.get_running_loop()
    operation = asyncio.create_task(run_pilot(request_id, checkpoint_root=checkpoint_root))
    with suppress(NotImplementedError):
        loop.add_signal_handler(signal.SIGTERM, operation.cancel)
    try:
        await operation
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request-id', type=UUID, default=uuid4())
    parser.add_argument('--checkpoint-root', type=Path)
    args = parser.parse_args()
    try:
        asyncio.run(run_until_signalled(args.request_id, checkpoint_root=args.checkpoint_root))
    except (OSError, RuntimeError, ValueError, TimeoutError) as error:
        print(f'Runner pilot failed: {error or type(error).__name__}', file=sys.stderr)
        return 1
    except (asyncio.CancelledError, KeyboardInterrupt):
        return 130
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
