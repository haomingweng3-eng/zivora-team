"""Storage accounting and cleanup restricted to disposable files."""
import contextlib
import shutil
import time
from pathlib import Path

from .config import CloudSettings
from .db import Database


def _files(root: Path):
    # Chrome may keep files open or remove entries during a scan.
    with contextlib.suppress(OSError):
        if root.is_symlink() or root.is_junction():
            return
        if root.is_file():
            yield root, root.stat()
        elif root.is_dir():
            for child in root.iterdir():
                yield from _files(child)


def _caches(profile: Path):
    if profile.is_symlink() or profile.is_junction():
        return
    for base in [profile, *profile.glob("Default"), *profile.glob("Profile *")]:
        if base.is_symlink() or base.is_junction():
            continue
        for name in ("Cache", "Code Cache", "GPUCache"):
            yield base / name
        worker = base / "Service Worker"
        if not worker.is_symlink() and not worker.is_junction():
            yield worker / "CacheStorage"


def storage_summary(cfg: CloudSettings) -> dict[str, int]:
    def size(*roots: Path) -> int:
        return sum(stat.st_size for root in roots for _, stat in _files(root))

    ws = cfg.workspace_dir
    usage = {
        "workspace_uploads_bytes": size(ws / "uploads"),
        "workspace_artifacts_bytes": size(ws / "artifacts", ws / "projects"),
        "browser_cache_bytes": size(*_caches(cfg.browser_profile_dir)),
        "db_bytes": size(cfg.db_path),
        "temporary_bytes": size(ws / "tmp", ws / "screenshots"),
    }
    disk = shutil.disk_usage(ws)
    return {**usage, "total_used_bytes": sum(usage.values()), "disk_free_bytes": disk.free,
            "quota_bytes": min(100 * 1024**3, disk.total)}


def cleanup(cfg: CloudSettings, db: Database) -> dict:
    ws = cfg.workspace_dir
    protected = {(ws / rel).resolve() for rel in db.artifact_paths()}
    cutoff = time.time() - 7 * 86400
    freed = 0
    screenshots = ws / "screenshots"
    for root in [*_caches(cfg.browser_profile_dir), ws / "tmp", screenshots]:
        for path, stat in _files(root):
            if root == screenshots and (stat.st_mtime >= cutoff or path.suffix.lower() not in
                                        {".png", ".jpg", ".jpeg", ".webp"}):
                continue
            with contextlib.suppress(OSError):
                if path.resolve() in protected or not path.resolve().is_relative_to(root.resolve()):
                    continue
                path.unlink()
                freed += stat.st_size
    before = cfg.db_path.stat().st_size
    db.vacuum()
    storage = storage_summary(cfg)
    freed += max(0, before - storage["db_bytes"])
    return {"ok": True, "freed_bytes": freed, "storage": storage}
