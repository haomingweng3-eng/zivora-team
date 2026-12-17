from __future__ import annotations

import hashlib
import mimetypes
import re
import secrets
from pathlib import Path

from work_agent_sdk.core.messages import image_mime_type

from openmuse.state import app_state
from openmuse.db import StaleRevision

UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(name: str) -> str:
    name = UNSAFE_NAME.sub("_", Path(name.replace("\\", "/")).name).strip(" .") or "file"
    if len(name) > 80:
        stem, dot, suffix = name.rpartition(".")
        name = (stem[: 79 - len(suffix)] + "." + suffix) if dot and len(suffix) <= 10 else name[:80]
    return name


def guess_mime(name: str, data: bytes) -> str:
    return image_mime_type(data) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def upload_path(user_id: int, upload_id: str) -> Path:
    return app_state().settings.uploads_dir / str(user_id) / upload_id


def save_upload(
    user_id: int, name: str, data: bytes, *, chat_id: str | None = None,
    mime: str | None = None, from_agent: bool = False, source_path: str | None = None, revision_of: str = "",
) -> dict:
    upload_id = "up_" + secrets.token_hex(12)
    path = upload_path(user_id, upload_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    name = safe_name(name)
    mime = mime or guess_mime(name, data)
    try:
        app_state().db.add_upload(
            upload_id, user_id, name, mime, len(data), chat_id, from_agent=from_agent,
            source_path=source_path, revision_of=revision_of,
        )
    except StaleRevision as exc:
        from work_agent_sdk import ToolError
        path.unlink(missing_ok=True)
        raise ToolError(str(exc), code="stale_revision") from exc
    result = {"id": upload_id, "name": name, "mime": mime, "size": len(data)}
    if from_agent:
        result["revision"] = app_state().db.upload(upload_id)["revision"]
    return result


def delete_uploads_of_chat(user_id: int, chat_id: str) -> None:
    db = app_state().db
    for row in db.uploads_of_chat(chat_id):
        upload_path(user_id, row["id"]).unlink(missing_ok=True)
    db.delete_uploads_of_chat(chat_id)


def identify_reshared_files(user_id, artifacts):
    """Hash a bounded set of possible copies. Compare only within one authorized conversation."""
    sizes = {(f["size"], f["mime"]) for f in artifacts if f.get("parent_id")}
    remaining = 8 * 1024 * 1024
    for f in artifacts:
        if (f["size"], f["mime"]) not in sizes or not 0 < f["size"] <= remaining:
            continue
        remaining -= f["size"]
        try:
            with upload_path(user_id, f["id"]).open("rb") as source:
                data = source.read(f["size"] + 1)
            if len(data) == f["size"]:
                f["digest"] = hashlib.sha256(data).hexdigest()
        except OSError:
            continue


def revision_index(user_id: int, files: list[dict]) -> tuple[dict, set]:
    """Map each visible snapshot to its newest version without merging unrelated same-name files."""
    versions = {}
    by_id = {f["id"]: f for f in files}
    for f in files:
        key = f.get("series_id") or f["id"]
        if key not in versions or versions[key]["revision"] < f["revision"]:
            versions[key] = f
    newest = {f["id"]: versions[f.get("series_id") or f["id"]] for f in files}
    copies = set()
    if any(f.get("parent_id") for f in files):
        identify_reshared_files(user_id, [f for f in files if f["revision"] > 0])
        revisions = {}
        for f in files:
            parent = by_id.get(f.get("parent_id"))
            if parent and f.get("digest") and f["chat_id"] == parent["chat_id"]:
                revisions[f["chat_id"], parent["name"], f["mime"], f["digest"]] = f
        for f in files:
            if not f.get("digest") or f["revision"] != 1 or newest[f["id"]] is not f:
                continue
            rev = revisions.get((f["chat_id"], f["name"], f["mime"], f["digest"]))
            if rev and f["id"] != rev["parent_id"] and f["created_at"] <= rev["created_at"]:
                copies.add(f["id"])
                newest[f["id"]] = newest[rev["id"]]
    return newest, copies
