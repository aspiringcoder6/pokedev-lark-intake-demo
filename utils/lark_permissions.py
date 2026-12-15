"""Persist Lark identities, Git write allow lists, and catalog update grants."""

from contextlib import closing
from datetime import UTC, datetime
import re
from uuid import uuid4


class PermissionConflict(ValueError):
    pass


class LarkPermissions:
    def __init__(self, connect):
        self.connect = connect
        with closing(connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS lark_users (
                    id TEXT PRIMARY KEY, tenant_key TEXT NOT NULL, open_id TEXT NOT NULL,
                    created TEXT NOT NULL, last_seen TEXT NOT NULL,
                    permissions_version INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(tenant_key, open_id)
                );
                CREATE TABLE IF NOT EXISTS lark_repo_permissions (
                    user_id TEXT NOT NULL REFERENCES lark_users(id), repository TEXT NOT NULL,
                    access TEXT NOT NULL CHECK(access IN ('read', 'write')), updated TEXT NOT NULL,
                    PRIMARY KEY(user_id, repository)
                );
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(lark_users)')}
            if 'registered' not in columns:
                db.execute('ALTER TABLE lark_users ADD COLUMN registered INTEGER NOT NULL DEFAULT 0')
            if 'display_name' not in columns:
                db.execute('ALTER TABLE lark_users ADD COLUMN display_name TEXT')
            if 'catalog_update' not in columns:
                db.execute('''ALTER TABLE lark_users ADD COLUMN catalog_update INTEGER NOT NULL DEFAULT 0
                              CHECK (catalog_update IN (0, 1))''')
            for table, column in (('requests', 'requester_id'), ('lark_turns', 'sender_id')):
                columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
                if column not in columns:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT REFERENCES lark_users(id)')

    @staticmethod
    def remember_sender(db, event):
        tenant, sender = event.get('tenant_key'), event.get('sender_open_id')
        if not tenant or not sender:
            return None
        timestamp = datetime.now(UTC).isoformat(timespec='milliseconds')
        db.execute('''
            INSERT INTO lark_users(id, tenant_key, open_id, created, last_seen) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(tenant_key, open_id) DO UPDATE SET last_seen = excluded.last_seen
        ''', (str(uuid4()), tenant, sender, timestamp, timestamp))
        return db.execute('SELECT id FROM lark_users WHERE tenant_key = ? AND open_id = ?',
                          (tenant, sender)).fetchone()['id']

    def register(self, event, display_name=None):
        with closing(self.connect()) as db, db:
            user_id = self.remember_sender(db, event)
            if not user_id:
                return None
            db.execute('''
                UPDATE lark_users SET registered = 1, display_name = COALESCE(?, display_name) WHERE id = ?
            ''', (display_name, user_id))
        return self.get(user_id)

    def users(self):
        with closing(self.connect()) as db:
            users = db.execute('''
                SELECT u.id, u.tenant_key, u.open_id, u.display_name, u.last_seen, u.permissions_version,
                    COUNT(r.id) AS request_count,
                    (SELECT COUNT(*) FROM lark_repo_permissions p WHERE p.user_id = u.id AND p.access = 'write') AS repository_count
                FROM lark_users u LEFT JOIN requests r ON r.requester_id = u.id AND r.source = 'lark'
                WHERE u.registered = 1 OR r.id IS NOT NULL
                GROUP BY u.id ORDER BY u.last_seen DESC, u.id
            ''')
            missing = db.execute("SELECT COUNT(*) FROM requests WHERE source = 'lark' AND requester_id IS NULL").fetchone()[0]
            return {'users': [dict(user) for user in users], 'unidentified_requests': missing}

    def get(self, user_id):
        with closing(self.connect()) as db:
            user = db.execute('''
                SELECT u.id, u.tenant_key, u.open_id, u.display_name, u.last_seen, u.permissions_version,
                    u.catalog_update
                FROM lark_users u WHERE u.id = ? AND (u.registered = 1 OR EXISTS (
                    SELECT 1 FROM requests r WHERE r.requester_id = u.id AND r.source = 'lark'
                ))
            ''', (user_id,)).fetchone()
            if not user:
                return None
            repositories = db.execute('''
                SELECT repository FROM lark_repo_permissions WHERE user_id = ? AND access = 'write' ORDER BY repository
            ''', (user_id,))
            user = dict(user)
            catalog_update = bool(user.pop('catalog_update'))
            return {'user': user, 'read_access': 'all', 'catalog_update': catalog_update,
                    'write_repositories': [row['repository'] for row in repositories]}

    def can_update_catalog(self, event):
        tenant, sender = event.get('tenant_key'), event.get('sender_open_id')
        if not tenant or not sender:
            return False
        with closing(self.connect()) as db:
            return db.execute('''
                SELECT 1 FROM lark_users WHERE tenant_key = ? AND open_id = ? AND catalog_update = 1
            ''', (tenant, sender)).fetchone() is not None

    def set(self, user_id, write_repositories, version, *, catalog_update=None):
        if (type(version) is not int or version < 0 or not isinstance(write_repositories, list)
                or len(write_repositories) > 500):
            raise ValueError('Allow list quyền ghi hoặc phiên bản dữ liệu không hợp lệ.')
        if catalog_update is not None and type(catalog_update) is not bool:
            raise ValueError('Quyền cập nhật catalog phải là giá trị bật hoặc tắt.')
        cleaned = []
        seen = set()
        for repo in write_repositories:
            if (not isinstance(repo, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo)
                    or len(repo) > 250 or repo.casefold() in seen):
                raise ValueError('Repo phải có dạng owner/repo; mỗi repo chỉ được khai báo một lần.')
            seen.add(repo.casefold())
            cleaned.append(repo)
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            updated = db.execute('''
                UPDATE lark_users SET permissions_version = permissions_version + 1,
                    catalog_update = COALESCE(?, catalog_update) WHERE id = ?
                AND permissions_version = ? AND (registered = 1 OR EXISTS (
                    SELECT 1 FROM requests r WHERE r.requester_id = lark_users.id AND r.source = 'lark'
                ))
            ''', (catalog_update, user_id, version))
            if not updated.rowcount:
                raise PermissionConflict('Quyền đã được thay đổi ở nơi khác. Tải lại người dùng trước khi lưu.')
            current_writes = {row['repository'] for row in db.execute('''
                SELECT repository FROM lark_repo_permissions WHERE user_id = ? AND access = 'write'
            ''', (user_id,))}
            if current_writes != set(cleaned):
                db.execute('DELETE FROM lark_repo_permissions WHERE user_id = ?', (user_id,))
                timestamp = datetime.now(UTC).isoformat(timespec='milliseconds')
                db.executemany('''
                    INSERT INTO lark_repo_permissions(user_id, repository, access, updated) VALUES (?, ?, ?, ?)
                ''', [(user_id, repo, 'write', timestamp) for repo in cleaned])
        return self.get(user_id)
