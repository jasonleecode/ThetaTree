"""Single local login shared by the GUI and the watchlist diagnostic."""
from getpass import GetPassWarning, getpass
import hashlib
import hmac
import secrets
import sqlite3
import sys
import warnings


SCHEME = "scrypt-n131072-r8-p1"


class PasswordError(ValueError):
    """An error safe to display without including any login data."""


def derive(password, salt):
    try:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**17, r=8, p=1,
                              maxmem=192 * 1024 * 1024, dklen=32)
    except (ValueError, MemoryError, AttributeError) as exc:
        raise PasswordError("无法计算密码哈希，请检查系统内存和 Python 环境。") from exc


class PasswordStore:
    def __init__(self, db):
        self.db = db

    def _record(self):
        record = self.db.execute("SELECT scheme,salt,digest FROM app_login WHERE id=1").fetchone()
        if record == (None, None, None):
            return None
        if not record or record[0] != SCHEME or not isinstance(record[1], bytes) or len(record[1]) != 16 \
                or not isinstance(record[2], bytes) or len(record[2]) != 32:
            raise PasswordError("登录信息缺失或损坏，请检查数据库备份。")
        return record

    def configured(self):
        return self._record() is not None

    def _authenticate(self, password):
        record = self._record()
        if not record or not password or not hmac.compare_digest(derive(password, record[1]), record[2]):
            raise PasswordError("密码不正确，请重新输入。")
        return record

    def verify(self, password):
        self._authenticate(password)

    def save(self, new, confirmation, *, current=None):
        if not new.strip() or len(new) < 8:
            raise PasswordError("密码至少需要 8 个字符，不能全为空格。")
        if new != confirmation:
            raise PasswordError("两次输入的新密码不一致。")
        old = self._authenticate(current) if current is not None else None
        salt = secrets.token_bytes(16)
        digest = derive(new, salt)
        # Compare and set so a second instance cannot overwrite a password it never verified.
        with self.db:
            result = self.db.execute("""
                UPDATE app_login SET scheme=?,salt=?,digest=?
                WHERE id=1 AND digest IS ?
            """, (SCHEME, salt, digest, old[2] if old else None))
            if result.rowcount != 1:
                raise PasswordError("登录信息已变更，请重新启动程序。")


def terminal_login(db):
    passwords = PasswordStore(db)
    try:
        if not passwords.configured():
            print("请先运行 ./run.sh 在本机设置登录密码。")
            return False
        if not sys.stdin.isatty():
            print("自检需要在交互式终端输入登录密码。")
            return False
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            passwords.verify(getpass("本机登录密码（输入时不显示） "))
        return True
    except PasswordError as exc:
        print(exc)
    except (GetPassWarning, EOFError, KeyboardInterrupt, OSError, sqlite3.Error):
        print("未能安全完成登录，自检已取消。")
    return False
