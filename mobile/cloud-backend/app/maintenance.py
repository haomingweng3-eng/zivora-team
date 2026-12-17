"""Portable core-data backup. Archives contain the vault key: store offline and keep private."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet

from .vault import SECRET_SETTINGS, _protect

DB = "grokbot.db"
KEY = ".vault.key"
MCP = "mcp_servers.json"
CORE = (DB, KEY, MCP)


def regular(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("不支持链接或目录联接")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError("不支持此文件类型")
    return path


@contextmanager
def exclusive(root):
    """One restore or live server at a time. A crash releases the OS lock."""
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".workstation.lock"
    if os.path.lexists(lock):
        regular(lock)
    with lock.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("该数据目录正在使用，请先停止后端或等待恢复结束") from None
        yield


def validate(folder):
    cipher = Fernet((folder / KEY).read_bytes())

    def verify(value):
        if isinstance(value, str) and value.startswith("enc::"):
            cipher.decrypt(value[5:].encode())

    uri = (folder / DB).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite 完整性检查失败")
        for value, in db.execute("SELECT value FROM settings WHERE key IN (?,?)", SECRET_SETTINGS):
            verify(value)
        for value, in db.execute("SELECT secret_enc FROM vault_entries"):
            verify(value)
    if (folder / MCP).exists():
        value = json.loads((folder / MCP).read_text(encoding="utf8"))
        servers = value.get("servers") if isinstance(value, dict) else value
        if not isinstance(servers, list):
            raise ValueError("MCP 配置无效")
        for item in servers:
            for field in ("env", "headers"):
                for secret in item.get(field, {}).values():
                    verify(secret)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def copy_skills(source, target):
    regular(source)
    target.mkdir()
    for child in source.iterdir():
        regular(child)
        if child.is_dir():
            copy_skills(child, target / child.name)
        else:
            shutil.copyfile(child, target / child.name)


def backup(root, workspace, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        with (stage / KEY).open("xb") as f:
            _protect(stage / KEY)
            f.write(regular(root / KEY).read_bytes())
        start = time.monotonic()

        def progress(status, remaining, total):
            if time.monotonic() - start > 120:
                raise TimeoutError("数据库持续繁忙，请稍后再试")

        uri = regular(root / DB).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(stage / DB)) as dest:
            source.backup(dest, pages=256, progress=progress)
        if os.path.lexists(root / MCP):
            shutil.copyfile(regular(root / MCP), stage / MCP)
        skills = workspace / "skills"
        if os.path.lexists(skills):
            if output.resolve().is_relative_to(skills.resolve()):
                raise ValueError("请勿将备份放入技能目录")
            copy_skills(skills, stage / "skills")
        validate(stage)
        files = {f.relative_to(stage).as_posix(): digest(f) for f in stage.rglob("*") if f.is_file()}
        package = stage / "snapshot.zip"
        with package.open("xb") as stream:
            _protect(package)
            with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
                for name in files:
                    z.write(stage / name, name)
                z.writestr("manifest.json", json.dumps({"version": 1, "files": files}))
        with zipfile.ZipFile(package) as z:
            if z.testzip():
                raise ValueError("压缩包校验失败")
        result = output / datetime.now().strftime("phonework-%Y%m%d-%H%M%S-%f.zip")
        package.rename(result)
        return result


def unpack(archive, stage):
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len(set(n.casefold() for n in names)) or len(names) > 50000:
            raise ValueError("重复文件名或文件数量过多")
        if sum(f.file_size for f in z.infolist()) > shutil.disk_usage(stage).free - 64 * 1024**2:
            raise ValueError("剩余磁盘不足")
        if z.getinfo("manifest.json").file_size > 16 * 1024**2:
            raise ValueError("清单过大")
        manifest = json.loads(z.read("manifest.json"))
        files = manifest["files"]
        if (manifest.get("version") != 1 or not {DB, KEY} <= set(files)
                or set(names) != set(files) | {"manifest.json"}):
            raise ValueError("备份清单不完整")
        for name, checksum in files.items():
            if name not in CORE and not name.startswith("skills/"):
                raise ValueError("不支持的备份内容")
            if any(not part or part in (".","..") or part.endswith((" ", ".")) or ":" in part
                   or "\\" in part or Path(part).is_reserved() for part in name.split("/")):
                raise ValueError("非法路径")
            dest = stage / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with z.open(name) as src, dest.open("xb") as out:
                if name == KEY:
                    _protect(dest)
                shutil.copyfileobj(src, out)
            if digest(dest) != checksum:
                raise ValueError("文件校验失败")
    validate(stage)


def restore(root, workspace, archive, output):
    # Do not replace uploads, projects, browser sessions or other workspace data.
    with exclusive(root), tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        unpack(archive, stage)
        workspace.mkdir(exist_ok=True, parents=True)
        skills = workspace / "skills"
        if os.path.lexists(skills):
            regular(skills)
        if archive.resolve().is_relative_to(skills.resolve()):
            raise ValueError("请先将压缩包移出技能目录")
        if (root / DB).exists():
            print("Before restore:", backup(root, workspace, output))
        elif any(os.path.lexists(root / f) for f in (KEY, MCP, DB+"-wal", DB+"-shm")) or skills.exists():
            raise ValueError("目标目录含独立配置但缺少数据库，请恢复到空目录")
        with tempfile.TemporaryDirectory(dir=workspace) as wtmp:
            staged_skills = Path(wtmp) / "skills"
            if (stage / "skills").exists():
                copy_skills(stage / "skills", staged_skills)
            previous = []
            installed = []
            try:
                # Move the database first. Windows refuses this if an older backend still has it open.
                for dest in [root / f for f in (DB, DB+"-wal", DB+"-shm", DB+"-journal", KEY, MCP)] + [skills]:
                    if os.path.lexists(dest):
                        old = (Path(wtmp) if dest == skills else stage) / ("old-" + dest.name)
                        regular(dest).rename(old)
                        previous.append((old, dest))
                for source, dest in [(stage / f, root / f) for f in CORE] + [(staged_skills,skills)]:
                    if source.exists():
                        source.rename(dest)
                        installed.append((dest, source))
            except BaseException:
                for src, dst in reversed(installed):
                    src.rename(dst)
                for src, dst in reversed(previous):
                    src.rename(dst)
                raise


def main():
    default = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=os.getenv("GROKBOT_DATA_DIR", default/"data"))
    p.add_argument("--workspace", type=Path, default=os.getenv("GROKBOT_WORKSPACE_DIR"))
    p.add_argument("--output", type=Path, default=default/"backups")
    p.add_argument("--restore", type=Path)
    p.add_argument("--verify", type=Path)
    a = p.parse_args()
    root = a.data.expanduser().resolve()
    work = (a.workspace or root/"workspace").expanduser().resolve()
    if a.verify:
        with tempfile.TemporaryDirectory() as tmp:
            unpack(a.verify, Path(tmp))
        print("Verified:", a.verify)
    elif a.restore:
        restore(root, work, a.restore, a.output.resolve())
        print("Restored:", root)
    else:
        print("Backup:", backup(root, work, a.output.resolve()))
        print("Contains .vault.key. Keep private and offline.")


if __name__ == "__main__":
    main()
