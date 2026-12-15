"""Read only Kiro authentication from an explicitly configured local snapshot."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


def load_login(path):
    snapshot = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro', uri=True)) as db:
        auth = dict(db.execute('SELECT key,value FROM auth_kv'))
        profile = db.execute("SELECT value FROM state WHERE key='api.codewhisperer.profile'").fetchone()
    if not auth or any(not isinstance(key, str) or not isinstance(value, str) for key, value in auth.items()):
        raise ValueError('Snapshot chưa có phiên đăng nhập Kiro hợp lệ.')
    return {'auth': auth, 'profile': profile[0] if profile else None}


def export_login(source, target):
    login = load_login(source)
    target = Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix='.sqlite3', delete=False) as output:
        temporary = Path(output.name)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.executescript('CREATE TABLE auth_kv(key TEXT PRIMARY KEY,value TEXT); '
                             'CREATE TABLE state(key TEXT PRIMARY KEY,value TEXT);')
            db.executemany('INSERT INTO auth_kv VALUES (?,?)', login['auth'].items())
            if login['profile']:
                db.execute("INSERT INTO state VALUES ('api.codewhisperer.profile',?)", (login['profile'],))
        temporary.chmod(0o600)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
