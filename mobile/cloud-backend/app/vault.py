"""Per-data-directory encryption. Plaintext is only resolved by server-side consumers."""
import logging
import os
import re
import secrets
import sqlite3
import time
import weakref
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

SECRET_SETTINGS = ("llm_api_key", "email_pass")
MASK = "***REDACTED***"
_PUBLIC_TWO_LEVEL_TLDS = {
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
    "co.uk", "org.uk", "ac.uk", "co.jp", "ne.jp", "or.jp",
    "com.hk", "com.tw", "com.sg", "com.au", "co.kr",
}
_active = weakref.WeakSet()
_factory = logging.getLogRecordFactory()


def _extract_host(raw: str) -> str:
    txt = (raw or "").strip().lower()
    if not txt:
        return ""
    if "://" not in txt:
        txt = "https://" + txt.lstrip("/")
    return (urlsplit(txt).hostname or "").strip(".").lower()


def _registrable_root(host: str) -> str:
    parts = [p for p in host.strip(".").lower().split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    tail2 = ".".join(parts[-2:])
    if tail2 in _PUBLIC_TWO_LEVEL_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail2


def domain_matches(scope: str, current_url: str) -> bool:
    """Safely matches a saved website scope (e.g. mail.qq.com) against current page host (e.g. wx.mail.qq.com or xui.ptlogin2.qq.com)."""
    cur_host = _extract_host(current_url)
    if not cur_host:
        return False
    tokens = [t.strip() for t in re.split(r"[,;\s]+", scope or "") if t.strip()]
    if not tokens:
        return True
    cur_root = _registrable_root(cur_host)
    for tok in tokens:
        target = _extract_host(tok)
        if not target:
            continue
        if cur_host == target or cur_host.endswith("." + target) or target.endswith("." + cur_host):
            return True
        if cur_root and cur_root == _registrable_root(target) and "." in cur_root:
            return True
    return False


def _log_record(*args, **kwargs):
    record = _factory(*args, **kwargs)
    if _active:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            # AccessFormatter unpacks a five-item tuple before rendering.
            for vault in list(_active):
                record.args = tuple(vault.clean(arg) for arg in record.args)
            return record
        message = record.getMessage()
        for vault in list(_active):
            message = vault.redact_secrets(message)
        if message != record.getMessage():
            record.msg, record.args = message, ()
    return record


def _protect(path: Path):
    if os.name == "nt":
        import win32api
        import win32security as sec
        token = sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        sid = sec.GetTokenInformation(token, sec.TokenUser)[0]
        acl = sec.ACL()
        acl.AddAccessAllowedAce(sec.ACL_REVISION, 0x1F01FF, sid)
        sec.SetNamedSecurityInfo(str(path), sec.SE_FILE_OBJECT,
                                 sec.DACL_SECURITY_INFORMATION | sec.PROTECTED_DACL_SECURITY_INFORMATION,
                                 None, None, acl, None)
    else:
        path.chmod(0o600)


class Vault:
    def __init__(self, db):
        self.db = db
        path = db.db_path.parent / ".vault.key"
        if path.is_symlink():
            raise ValueError("保险库密钥不能使用符号链接")
        conn = db._conn
        with db._lock, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not path.exists():
                if (conn.execute("SELECT 1 FROM vault_entries LIMIT 1").fetchone()
                        or conn.execute("SELECT 1 FROM settings WHERE key IN (?,?) AND value LIKE 'enc::%'",
                                        SECRET_SETTINGS).fetchone()):
                    raise RuntimeError("请从备份恢复原 .vault.key，无法解密现有数据")
                with path.open("xb") as f:
                    _protect(path)
                    f.write(Fernet.generate_key())
            else:
                _protect(path)
            self.cipher = Fernet(path.read_bytes())
            self._values = set()
            for key in SECRET_SETTINGS:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                if row and row[0]:
                    if not row[0].startswith("enc::"):
                        conn.execute("UPDATE settings SET value=? WHERE key=?", (self.encrypt(row[0]), key))
                    self.remember(self.decrypt(row[0]))
            for row in conn.execute("SELECT secret_enc FROM vault_entries"):
                self.remember(self.decrypt(row[0]))
        _active.add(self)
        if logging.getLogRecordFactory() is _factory:
            logging.setLogRecordFactory(_log_record)

    def remember(self, value):
        if value:
            self._values = self._values | {value}

    def encrypt(self, plain: str):
        return "enc::" + self.cipher.encrypt(plain.encode()).decode()

    def decrypt(self, value: str):
        return self.cipher.decrypt(value[5:].encode()).decode() if value.startswith("enc::") else value

    def redact_secrets(self, text: str, partial=False):
        for secret in sorted(self._values, key=len, reverse=True):
            text = text.replace(secret, MASK)
            if partial:
                # Do not stream an incomplete prefix of a known key across two SSE frames.
                for n in range(min(len(text), len(secret) - 1), 0, -1):
                    if text.endswith(secret[:n]):
                        text = text[:-n]
                        break
        return text

    def clean(self, obj):
        if isinstance(obj, str):
            return self.redact_secrets(obj)
        if isinstance(obj, dict):
            return {k: self.clean(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.clean(v) for v in obj]
        return obj

    def lookup(self, name: str):
        with self.db._lock:
            row = self.db._conn.execute("SELECT secret_enc FROM vault_entries WHERE name=? COLLATE NOCASE",
                                        (name,)).fetchone()
            return self.decrypt(row[0]) if row else ""

    def resolve(self, value: str):
        if not value.startswith("vault://"):
            return value
        secret = self.lookup(value[8:])
        if not secret:
            raise ValueError("请在保险库中配置 " + value[8:])
        return secret

    def _public(self, row):
        data = dict(row)
        value = self.decrypt(data.pop("secret_enc"))
        data = self.clean(data)
        data["mask"] = (value[:3] + "****" + value[-4:]) if len(value) >= 12 else "****"
        return data

    def entries(self):
        with self.db._lock:
            return [self._public(r) for r in self.db._conn.execute("SELECT * FROM vault_entries ORDER BY updated_at DESC")]

    def save(self, fields, entry_id=None):
        conn = self.db._conn
        with self.db._lock, conn:
            if entry_id:
                old = conn.execute("SELECT * FROM vault_entries WHERE id=?", (entry_id,)).fetchone()
                if not old:
                    raise KeyError(entry_id)
                values = dict(old)
            else:
                values = dict(id="vault-" + secrets.token_hex(8), name="", category="generic",
                              host_or_scope="", username="", notes="", created_at=time.time())
            secret = fields.get("secret")
            if secret:
                values["secret_enc"] = self.encrypt(secret)
            values.update({k: v.strip() for k, v in fields.items() if k in
                           ("name", "category", "host_or_scope", "username", "notes")})
            if not values["name"] or not values.get("secret_enc"):
                raise ValueError("请填写名称和凭证")
            if values["name"].upper() in ("FEISHU_WEBHOOK", "DINGTALK_WEBHOOK", "WECOM_WEBHOOK", "BARK_URL"):
                from urllib.parse import urlsplit
                url = urlsplit(self.decrypt(values["secret_enc"]))
                if url.scheme != "https" or not url.hostname:
                    raise ValueError("推送地址必须是完整的 HTTPS 地址")
            values["updated_at"] = time.time()
            try:
                conn.execute("""INSERT INTO vault_entries VALUES
                    (:id,:name,:category,:host_or_scope,:username,:secret_enc,:notes,:updated_at,:created_at)
                    ON CONFLICT(id) DO UPDATE SET name=:name,category=:category,host_or_scope=:host_or_scope,
                    username=:username,secret_enc=:secret_enc,notes=:notes,updated_at=:updated_at""", values)
            except sqlite3.IntegrityError:
                raise ValueError("凭证名称重复") from None
            self.remember(secret)
            return self._public(values)

    def delete(self, entry_id):
        with self.db._lock, self.db._conn:
            if not self.db._conn.execute("DELETE FROM vault_entries WHERE id=?", (entry_id,)).rowcount:
                raise KeyError(entry_id)

    def list_website_logins(self, current_url: str = "") -> list[dict]:
        """Returns safe website login metadata only (NEVER plaintext passwords), sorted by domain match."""
        rows = self.entries()
        out = []
        for item in rows:
            is_web = (
                item.get("category") in ("website", "email")
                or bool(item.get("username"))
                or bool(item.get("host_or_scope"))
            )
            if not is_web:
                continue
            scope = item.get("host_or_scope", "")
            matched = bool(current_url and scope and domain_matches(scope, current_url))
            out.append({
                "id": item["id"],
                "name": item["name"],
                "category": item.get("category", "website"),
                "host_or_scope": scope,
                "username": item.get("username", ""),
                "mask": item.get("mask", "****"),
                "notes": item.get("notes", ""),
                "domain_matched": matched,
            })
        out.sort(key=lambda x: (0 if x["domain_matched"] else 1, x["name"].lower()))
        return out

    def resolve_login_for_fill(self, identifier: str, current_url: str = "") -> tuple[dict, str, str]:
        """Server-side only: decrypts saved login in memory after verifying domain scope."""
        ident = (identifier or "").strip()
        if not ident:
            raise ValueError("请指定密码箱条目 ID 或名称")
        with self.db._lock:
            row = self.db._conn.execute(
                "SELECT * FROM vault_entries WHERE id = ? OR name = ? COLLATE NOCASE LIMIT 1",
                (ident, ident),
            ).fetchone()
        if not row:
            raise KeyError(f"密码箱中未找到条目：{ident}")
        data = dict(row)
        scope = (data.get("host_or_scope") or "").strip()
        if scope and current_url and current_url.startswith(("http://", "https://")):
            if not domain_matches(scope, current_url):
                raise ValueError(
                    f"安全拦截：当前网页（{_extract_host(current_url)}）与密码箱条目「{data['name']}」的适用网站（{scope}）不匹配，拒绝自动填写。"
                )
        secret = self.decrypt(data["secret_enc"])
        if secret:
            self.remember(secret)
        return self._public(row), (data.get("username") or "").strip(), secret

    def save_website_login(self, name: str, host_or_scope: str, username: str, password: str) -> dict:
        """Upserts a website credential into the encrypted vault (never exposes plaintext)."""
        clean_host = _extract_host(host_or_scope) or host_or_scope.strip()
        clean_name = (name or "").strip() or (f"{clean_host} 登录" if clean_host else "网站登录")
        existing_id = None
        with self.db._lock:
            row = self.db._conn.execute(
                "SELECT id FROM vault_entries WHERE name = ? COLLATE NOCASE LIMIT 1",
                (clean_name,),
            ).fetchone()
            if not row and clean_host and username.strip():
                row = self.db._conn.execute(
                    "SELECT id FROM vault_entries WHERE category = 'website' AND host_or_scope = ? COLLATE NOCASE AND username = ? COLLATE NOCASE LIMIT 1",
                    (clean_host, username.strip()),
                ).fetchone()
            if row:
                existing_id = row[0]
        return self.save(
            {
                "name": clean_name,
                "category": "website",
                "host_or_scope": clean_host,
                "username": username.strip(),
                "secret": password,
            },
            entry_id=existing_id,
        )
