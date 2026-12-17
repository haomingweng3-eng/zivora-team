"""Configuration for the Grok Bot Persistent Cloud Computer backend."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CloudSettings:
    data_dir: Path
    workspace_dir: Path
    uploads_dir: Path
    browser_profile_dir: Path
    db_path: Path
    host: str
    port: int
    api_token: str
    default_base_url: str
    default_model: str
    default_vision_model: str
    default_api_key: str
    timezone: str
    shell_approval_default: bool
    use_srt_sandbox: bool
    browser_headless: bool
    browser_executable: str
    web_dist_dir: Path | None

    @classmethod
    def from_env(cls) -> "CloudSettings":
        root = Path(__file__).resolve().parents[1]
        data_dir = Path(os.environ.get("GROKBOT_DATA_DIR", str(root / "data"))).expanduser().resolve()
        workspace_dir = Path(
            os.environ.get("GROKBOT_WORKSPACE_DIR", str(data_dir / "workspace"))
        ).expanduser().resolve()
        uploads_dir = data_dir / "uploads"
        browser_profile_dir = data_dir / "browser_profile"
        db_path = data_dir / "grokbot.db"

        for d in (data_dir, workspace_dir, uploads_dir, browser_profile_dir, workspace_dir / "projects", workspace_dir / "artifacts"):
            d.mkdir(parents=True, exist_ok=True)

        default_web = root.parent / "dist"
        web_env = os.environ.get("GROKBOT_WEB_DIR", "").strip()
        web_dist = Path(web_env).expanduser().resolve() if web_env else (default_web if default_web.is_dir() else None)

        return cls(
            data_dir=data_dir,
            workspace_dir=workspace_dir,
            uploads_dir=uploads_dir,
            browser_profile_dir=browser_profile_dir,
            db_path=db_path,
            host=os.environ.get("GROKBOT_HOST", "0.0.0.0"),
            port=int(os.environ.get("GROKBOT_PORT", "18870")),
            api_token=os.environ.get("GROKBOT_API_TOKEN", "").strip(),
            default_base_url=os.environ.get(
                "GROKBOT_BASE_URL",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            ).strip(),
            default_model=os.environ.get("GROKBOT_MODEL", "qwen-plus").strip(),
            default_vision_model=os.environ.get("GROKBOT_VISION_MODEL", "qwen3.8-omni-flash").strip(),
            default_api_key=os.environ.get("GROKBOT_API_KEY", os.environ.get("DASHSCOPE_API_KEY", "")).strip(),
            timezone=os.environ.get("GROKBOT_TIMEZONE", "Asia/Shanghai"),
            shell_approval_default=os.environ.get("GROKBOT_SHELL_APPROVAL", "true").lower() != "false",
            use_srt_sandbox=os.environ.get("GROKBOT_USE_SRT", "auto").lower() == "true",
            browser_headless=os.environ.get("GROKBOT_BROWSER_HEADLESS", "true").lower() != "false",
            browser_executable=os.environ.get("GROKBOT_BROWSER_EXECUTABLE", "").strip(),
            web_dist_dir=web_dist,
        )
