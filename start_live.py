"""Start or resume the standalone Lark intake demo."""

import argparse
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from importlib.util import find_spec
from uuid import UUID

from app import ROOT, load_env
from store import Store, lock_worker


DATABASE = ROOT / '.runtime' / 'intake-live.sqlite3'
PORT = 4319


def requeue_failed(request_id, chat_id):
    if not DATABASE.is_file():
        raise ValueError('Chưa có dữ liệu demo để chạy lại yêu cầu.')
    with closing(lock_worker(DATABASE)), closing(Store(DATABASE).connect()) as db, db:
        row = db.execute('''
            SELECT status FROM requests WHERE id = ? AND source = 'lark' AND engine = 'kiro'
            AND (? IS NULL OR chat_id = ?)
        ''', (request_id, chat_id, chat_id)).fetchone()
        if not row or row['status'] not in {'failed', 'queued'}:
            raise ValueError('Yêu cầu chưa ở trạng thái có thể chạy lại trong nhóm Lark đã cấu hình.')
        if row['status'] == 'failed':
            db.execute("UPDATE requests SET status = 'queued' WHERE id = ?", (request_id,))
            Store.log(db, request_id, 'queued', 'Đã đưa yêu cầu Lark trở lại hàng đợi để chạy lại.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check runner, Lark SDK, and bot settings')
    parser.add_argument('--retry', type=UUID, metavar='REQUEST_ID', help='Retry a failed Lark request')
    args = parser.parse_args()
    try:
        load_env(ROOT / '.env')
        if not all(os.getenv(name, '').strip() for name in
                   ('KIRO_API_KEY', 'RUNNER_WORKSPACE_VOLUME', 'RUNNER_WORKSPACE_ROOT')):
            raise ValueError('Cần cấu hình KIRO_API_KEY, RUNNER_WORKSPACE_VOLUME và RUNNER_WORKSPACE_ROOT cho runner.')
        if find_spec('lark_oapi') is None:
            raise ValueError('Cài SDK Lark bằng python -m pip install -r requirements.txt.')
        if not (os.getenv('LARK_APP_ID') and os.getenv('LARK_APP_SECRET')):
            raise ValueError('Cần cấu hình LARK_APP_ID và LARK_APP_SECRET của bot demo.')
        chat_id = os.getenv('LARK_CHAT_ID') or None
        if chat_id and not chat_id.startswith('oc_'):
            raise ValueError('LARK_CHAT_ID phải là ID nhóm Lark bắt đầu bằng oc_.')
        if os.getenv('GITHUB_APP_PRIVATE_KEY_PATH'):
            from utils.repo_workspace import RepoManager
            from utils.github_auth import create_read_token
            manager = RepoManager.from_env()
            create_read_token(manager.github)
            if args.check and manager.catalog_path.is_file():
                manager.catalog()
        if args.check:
            print('Đã kiểm tra cấu hình runner, SDK Lark và cấu hình bot.')
            return 0
        if args.retry:
            requeue_failed(str(args.retry), chat_id)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))

    return subprocess.run(
        [sys.executable, '-X', 'utf8', str(ROOT / 'app.py'), '--engine', 'kiro', '--lark',
         '--port', str(PORT), '--database', str(DATABASE)],
        cwd=ROOT, check=False,
    ).returncode


if __name__ == '__main__':
    raise SystemExit(main())
