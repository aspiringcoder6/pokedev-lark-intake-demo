"""Authenticate fixed .env admin accounts and keep opaque browser sessions in memory."""

from hashlib import pbkdf2_hmac
import hmac
from http.cookies import CookieError, SimpleCookie
import json
import os
import secrets
from threading import Lock
import time


COOKIE_NAME = 'intake_admin_session'


class AdminAuth:
    def __init__(self, accounts, *, lifetime=8 * 60 * 60):
        if not isinstance(accounts, list):
            raise ValueError('ADMIN_ACCOUNTS phải là mảng JSON gồm các object taikhoan, matkhau.')
        self._salt = secrets.token_bytes(32)
        self._passwords = {}
        self._sessions = {}
        self._lock = Lock()
        self.lifetime = lifetime
        for account in accounts:
            if not isinstance(account, dict) or set(account) != {'taikhoan', 'matkhau'}:
                raise ValueError('Mỗi tài khoản Admin phải có đúng hai trường taikhoan và matkhau.')
            username, password = account['taikhoan'], account['matkhau']
            if (not isinstance(username, str) or not username.strip() or len(username) > 128
                    or not isinstance(password, str) or not password or len(password) > 1024):
                raise ValueError('Tài khoản và mật khẩu Admin phải là chuỗi không rỗng, có độ dài hợp lệ.')
            username = username.strip()
            if username in self._passwords:
                raise ValueError('ADMIN_ACCOUNTS có tên tài khoản trùng nhau.')
            self._passwords[username] = self._digest(password)

    @classmethod
    def from_env(cls):
        try:
            accounts = json.loads(os.getenv('ADMIN_ACCOUNTS') or '[]')
            return cls(accounts)
        except (json.JSONDecodeError, UnicodeError):
            raise ValueError('ADMIN_ACCOUNTS không phải JSON hợp lệ. Kiểm tra danh sách tài khoản trong .env.') from None

    @property
    def configured(self):
        return bool(self._passwords)

    def _digest(self, password):
        return pbkdf2_hmac('sha256', password.encode('utf-8'), self._salt, 200_000)

    def login(self, username, password):
        if (not isinstance(username, str) or not isinstance(password, str)
                or len(username) > 128 or len(password) > 1024):
            return None
        username = username.strip()
        try:
            actual = self._digest(password)
        except UnicodeError:
            return None
        expected = self._passwords.get(username, b'\x00' * 32)
        if not hmac.compare_digest(actual, expected) or username not in self._passwords:
            return None
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._sessions = {key: value for key, value in self._sessions.items() if value[1] > now}
            self._sessions[token] = (username, now + self.lifetime)
        return token

    @staticmethod
    def _token(cookie_header):
        try:
            cookies = SimpleCookie()
            cookies.load(cookie_header or '')
            item = cookies.get(COOKIE_NAME)
            return item.value if item and len(item.value) <= 256 else None
        except CookieError:
            return None

    def user(self, cookie_header):
        token = self._token(cookie_header)
        with self._lock:
            session = self._sessions.get(token)
            if not session:
                return None
            username, expires = session
            if expires <= time.monotonic():
                self._sessions.pop(token, None)
                return None
            return username

    def logout(self, cookie_header):
        with self._lock:
            self._sessions.pop(self._token(cookie_header), None)

    @staticmethod
    def cookie(token=None):
        value = f'{COOKIE_NAME}={token or ""}; Path=/; HttpOnly; SameSite=Strict'
        return value if token else value + '; Max-Age=0'
