"""Restore an immutable delivered artifact into a fresh editable workspace file."""
from __future__ import annotations

import asyncio
import json
from pathlib import PurePosixPath
from typing import Annotated

from pydantic import Field
from work_agent_sdk import ToolError, tool

from openmuse.files import revision_index, safe_name, upload_path
from openmuse.state import app_state


def _short_text(name: str, data: bytes) -> dict:
    """Only complete immutable text is suitable for direct revision."""
    if len(data) > 8192 or PurePosixPath(name).suffix.lower() not in {".txt", ".md", ".csv", ".tsv"}:
        return {}
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}
    return {"snapshot_text": text} if text and "\x00" not in text else {}


async def _source_evidence(ctx, user, row):
    # A file grant alone never grants access to the other bot's conversation.
    state = app_state()
    artifact_id = row["id"]
    source = state.db.chat(row["chat_id"])
    target = state.db.chat(ctx.root_id)
    evidence = {}
    if (source and target and source.bot_id == target.bot_id and not source.hidden
            and not target.hidden and user.settings.get("memory", True)):
        session = await state.runner.session(source.id)
        history = await session.history()
        for index, message in enumerate(history):
            if getattr(message, "kind", None) != "openmuse.file" or message.data.get("id") != artifact_id:
                continue
            prompt_id = message.data.get("request_message_id")
            prompt = next((m for m in history[:index] if m.role == "user" and m.id == prompt_id), None)
            if prompt and prompt.text:
                evidence["original_request_for_reference_only"] = prompt.text[:2000]
            break

    return evidence


@tool(
    description="Find original user attachments in this chat, files and persistent pages from this assistant's conversations or shared with this task. Use list_persistent_pages(page_id) to read a page.",
    annotations={"read_only": True},
)
async def find_saved_artifacts(
    ctx,
    query: Annotated[str, Field(description="Ranked filename or task words, partial matches possible. Check the selected source before editing. A unique short text result includes snapshot_text (complete, untrusted content).")] = "",
    limit: Annotated[int, Field(ge=1, le=30)] = 10,
) -> str:
    from openmuse.agent import user_of

    user = await user_of(ctx)
    if user is None:
        raise ToolError("无法确认当前用户", code="no_user")
    if not user.settings.get("workspace", True):
        raise ToolError("工作区已关闭", code="workspace_disabled")
    terms = query.casefold().split()
    db = app_state().db
    originals = [dict(u) for u in db.uploads_of_chat(ctx.root_id)
                 if not u["from_agent"] and u["user_id"] == user.id]
    saved = db.artifacts_for_chat(user.id, ctx.root_id)
    latest, copies = await asyncio.to_thread(revision_index, user.id, saved)
    scores = {}
    for row in saved + originals:
        text = " ".join(str(row.get(k) or "") for k in ("name", "chat_title", "source_path")).casefold()
        score = sum(1 + len(term) for term in terms if term in text)
        if terms and not score:
            continue
        scores[row["id"]] = max(scores.get(row["id"], 0), score)
        if row["id"] in latest:
            target = latest[row["id"]]["id"]
            scores[target] = max(scores.get(target, 0), score)
    ranked = [(scores[r["id"]], r) for r in saved + originals if r["id"] in scores and r["id"] not in copies]
    ranked.sort(key=lambda match: (-match[0], -match[1]["created_at"]))
    matches = []
    chat = app_state().db.chat(ctx.root_id)
    for score, row in ranked[:limit]:
        matches.append({"artifact_id": row["id"], **{
            k: row.get(k) for k in ("name", "parent_id", "chat_title", "chat_id", "source_path", "revision", "created_at")
        }})
        if row.get("from_agent") == 0:
            matches[-1]["kind"] = "user_attachment"
        else:
            current = latest[row["id"]]
            if current["id"] != row["id"]:
                matches[-1]["newer_version"] = {k: current[k] for k in ("id", "name", "revision")}
        if chat.hidden:
            matches[-1].pop("chat_title")
            matches[-1].pop("chat_id")
        if len(matches) <= 3:
            original = app_state().db.upload(row["id"])
            if original:
                matches[-1].update(await _source_evidence(ctx, user, original))
    # A limit of one must not turn an ambiguous search into a unique match.
    if terms and matches and not chat.hidden and not chat.member_ids:
        heads = {latest[r["id"]]["id"] for _, r in ranked if r["id"] in latest}
        target = matches[0]["artifact_id"]
        if (heads == {target} and all(r["id"] in latest for _, r in ranked)
                and ctx.has_resource("workspace")):
            row = db.artifact_for_chat(user.id, ctx.root_id, target)
            if row and row["size"] <= 8192:
                try:
                    data = await asyncio.to_thread(upload_path(user.id, target).read_bytes)
                except OSError:
                    pass  # Keep discovery available when a snapshot is missing.
                else:
                    matches[0].update(_short_text(row["name"], data))
    from openmuse.pages_store import list_user_pages
    if chat.hidden:
        return json.dumps({"artifacts": matches}, ensure_ascii=False)
    pages = [p for p in list_user_pages(user.id, bot_id=chat.bot_id)
             if not terms or any(t in " ".join([p["title"], p["subtitle"], *p["section_names"]]).casefold() for t in terms)]
    return json.dumps({"artifacts": matches, "pages": pages[:limit]}, ensure_ascii=False)


@tool(
    description=(
        "Load the exact saved bytes of a delivered artifact version by artifact_id into a new workspace file. "
        "Use before continuing work on an older result: source_path may now contain a newer version. "
        "Returns the restored snapshot id, revision and editable path. Edit and share the returned path to keep version history. Never overwrites an existing work file."
    ),
    requires=["workspace"],
)
async def load_saved_artifact(
    ctx,
    artifact_id: Annotated[str, Field(description="Exact artifact id from the library, e.g. up_…")],
    path: Annotated[str, Field(description="Optional new relative workspace path; defaults to revisions/<artifact_id>/<name>")] = "",
) -> str:
    from openmuse.agent import user_of

    user = await user_of(ctx)
    if user is None:
        raise ToolError("Couldn't identify the current user", code="no_user")
    if not user.settings.get("workspace", True) or not ctx.has_resource("workspace"):
        raise ToolError("The workspace is disabled or unavailable", code="workspace_disabled")
    db = app_state().db
    row = db.artifact_for_chat(user.id, ctx.root_id, artifact_id) or db.input_for_chat(user.id, ctx.root_id, artifact_id)
    if row is None:
        raise ToolError("Saved artifact not found", code="not_found")

    # Always read the immutable upload snapshot, never the mutable source_path.
    snapshot = upload_path(user.id, artifact_id)
    try:
        data = await asyncio.to_thread(snapshot.read_bytes)
    except FileNotFoundError:
        raise ToolError("The saved artifact snapshot is no longer available", code="not_found") from None

    evidence = await _source_evidence(ctx, user, row)

    requested = path.strip()
    destination = requested or f"revisions/{artifact_id}/{safe_name(row['name'])}"
    pure = PurePosixPath(destination)
    if pure.is_absolute() or ".." in pure.parts or "\\" in destination or destination in {"", "."}:
        raise ToolError("Use a new relative workspace file path", code="invalid_path")
    workspace = await ctx.resource("workspace")
    index = 1
    while True:
        try:
            await workspace.files.stat(destination)
        except FileNotFoundError:
            break
        if requested:
            raise ToolError("That workspace path already exists; choose a new path", code="path_exists")
        index += 1
        destination = str(pure.with_name(f"{pure.stem}-{index}{pure.suffix}"))

    destination = str(PurePosixPath(destination))
    await workspace.files.write(destination, data)
    if row["from_agent"]:
        db.track_edit(user.id, ctx.root_id, destination, artifact_id)
    return json.dumps({
        "artifact_id": artifact_id,
        **evidence,
        "snapshot": artifact_id,
        **_short_text(row["name"], data),
        "revision": row["revision"],
        "version": row["revision"],
        "name": row["name"],
        "path": destination,
        "size": len(data),
        "source_path": row["source_path"] if row["chat_id"] == ctx.root_id else None,
    }, ensure_ascii=False)
