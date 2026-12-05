"""Persistent user settings for agy-video-reader (video reading + Bilibili surfing)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .cache import PLUGIN_ROOT

SETTINGS_FILE = PLUGIN_ROOT / "settings.json"
AUTOMATION_SIDECAR_ID = "bilibili-auto-surf"
AUTOMATION_DISPLAY_NAME = "B站自主冲浪巡航"
AUTOMATION_TIMEZONE = "Asia/Shanghai"

ALLOWED_HEIGHTS = (360, 480, 720, 1080)
ALLOWED_MODES = ("auto", "video", "frames_and_text")
ALLOWED_SURF_SOURCES = ("auto", "recommend", "hot", "weekly", "search")

DEFAULT_SETTINGS: dict[str, Any] = {
    "max_duration_seconds": 300,
    "max_height": 480,
    "max_size_mb": 25,
    "default_mode": "auto",
    "keyframe_count": 8,
    "default_comment_limit": 30,
    "cache_max_entries": 12,
    "cache_max_mb": 300,
    "cache_max_age_hours": 24,
    # Autonomous Bilibili surfing preferences
    "surf_enabled": True,
    "surf_source": "auto",
    "surf_interval_minutes": 120,
    "surf_batch_size": 8,
    "surf_use_interests": False,
    "surf_interests": "AI,Agent,开源,前端,搞笑,搬史",
    # Safe engagement & anti-fish-school ethical guards
    "surf_readonly_only": True,
    "surf_allow_engage": False,
    "surf_allow_comment": False,
    "surf_anti_fish_school": True,
    "surf_daily_engage_limit": 5,
    "surf_daily_comment_limit": 3,
}


def _clamp_int(value: Any, lo: int, hi: int, fallback: int) -> int:
    try:
        iv = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, iv))


def _coerce_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("1", "true", "yes", "on"):
            return True
        if v in ("0", "false", "no", "off"):
            return False
    return fallback


def _clean_interests(value: Any, fallback: str) -> str:
    if isinstance(value, list):
        raw = ",".join(str(x).strip() for x in value if str(x).strip())
    elif isinstance(value, str):
        raw = value
    else:
        raw = fallback
    parts: list[str] = []
    seen: set[str] = set()
    for token in raw.replace("，", ",").replace(";", ",").split(","):
        t = token.strip()[:24]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            parts.append(t)
        if len(parts) >= 12:
            break
    return ",".join(parts)


def sanitize_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Merge partial settings with defaults and enforce safe bounds."""
    src = raw if isinstance(raw, dict) else {}
    merged = dict(DEFAULT_SETTINGS)

    merged["max_duration_seconds"] = _clamp_int(
        src.get("max_duration_seconds", merged["max_duration_seconds"]),
        30,
        1800,
        DEFAULT_SETTINGS["max_duration_seconds"],
    )

    h_raw = _clamp_int(
        src.get("max_height", merged["max_height"]),
        360,
        1080,
        DEFAULT_SETTINGS["max_height"],
    )
    merged["max_height"] = min(ALLOWED_HEIGHTS, key=lambda x: abs(x - h_raw))

    merged["max_size_mb"] = _clamp_int(
        src.get("max_size_mb", merged["max_size_mb"]),
        5,
        100,
        DEFAULT_SETTINGS["max_size_mb"],
    )

    mode = str(src.get("default_mode", merged["default_mode"])).strip()
    merged["default_mode"] = mode if mode in ALLOWED_MODES else DEFAULT_SETTINGS["default_mode"]

    merged["keyframe_count"] = _clamp_int(
        src.get("keyframe_count", merged["keyframe_count"]),
        4,
        20,
        DEFAULT_SETTINGS["keyframe_count"],
    )

    merged["default_comment_limit"] = _clamp_int(
        src.get("default_comment_limit", merged["default_comment_limit"]),
        5,
        50,
        DEFAULT_SETTINGS["default_comment_limit"],
    )

    merged["cache_max_entries"] = _clamp_int(
        src.get("cache_max_entries", merged["cache_max_entries"]),
        2,
        100,
        DEFAULT_SETTINGS["cache_max_entries"],
    )

    merged["cache_max_mb"] = _clamp_int(
        src.get("cache_max_mb", merged["cache_max_mb"]),
        50,
        2048,
        DEFAULT_SETTINGS["cache_max_mb"],
    )

    merged["cache_max_age_hours"] = _clamp_int(
        src.get("cache_max_age_hours", merged["cache_max_age_hours"]),
        1,
        168,
        DEFAULT_SETTINGS["cache_max_age_hours"],
    )

    # Surfing preferences
    merged["surf_enabled"] = _coerce_bool(
        src.get("surf_enabled", merged["surf_enabled"]),
        DEFAULT_SETTINGS["surf_enabled"],
    )
    surf_src = str(src.get("surf_source", merged["surf_source"])).strip().lower()
    merged["surf_source"] = (
        surf_src if surf_src in ALLOWED_SURF_SOURCES else DEFAULT_SETTINGS["surf_source"]
    )
    merged["surf_interval_minutes"] = _clamp_int(
        src.get("surf_interval_minutes", merged["surf_interval_minutes"]),
        15,
        1440,
        DEFAULT_SETTINGS["surf_interval_minutes"],
    )
    merged["surf_batch_size"] = _clamp_int(
        src.get("surf_batch_size", merged["surf_batch_size"]),
        3,
        20,
        DEFAULT_SETTINGS["surf_batch_size"],
    )
    merged["surf_use_interests"] = _coerce_bool(
        src.get("surf_use_interests", merged["surf_use_interests"]),
        DEFAULT_SETTINGS["surf_use_interests"],
    )
    if "surf_interests" in src:
        merged["surf_interests"] = _clean_interests(
            src.get("surf_interests"),
            DEFAULT_SETTINGS["surf_interests"],
        )

    # Safe engagement & anti-fish-school guards
    merged["surf_readonly_only"] = _coerce_bool(
        src.get("surf_readonly_only", merged["surf_readonly_only"]),
        DEFAULT_SETTINGS["surf_readonly_only"],
    )
    merged["surf_allow_engage"] = _coerce_bool(
        src.get("surf_allow_engage", merged["surf_allow_engage"]),
        DEFAULT_SETTINGS["surf_allow_engage"],
    )
    merged["surf_allow_comment"] = _coerce_bool(
        src.get("surf_allow_comment", merged["surf_allow_comment"]),
        DEFAULT_SETTINGS["surf_allow_comment"],
    )
    merged["surf_anti_fish_school"] = _coerce_bool(
        src.get("surf_anti_fish_school", merged["surf_anti_fish_school"]),
        DEFAULT_SETTINGS["surf_anti_fish_school"],
    )
    merged["surf_daily_engage_limit"] = _clamp_int(
        src.get("surf_daily_engage_limit", merged["surf_daily_engage_limit"]),
        1,
        10,
        DEFAULT_SETTINGS["surf_daily_engage_limit"],
    )
    merged["surf_daily_comment_limit"] = _clamp_int(
        src.get("surf_daily_comment_limit", merged["surf_daily_comment_limit"]),
        1,
        5,
        DEFAULT_SETTINGS["surf_daily_comment_limit"],
    )

    return merged


def load_settings(path: Path = SETTINGS_FILE) -> dict[str, Any]:
    """Load persisted settings from disk, falling back to defaults."""
    if not path.is_file():
        return dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return sanitize_settings(data)
    except Exception:
        return dict(DEFAULT_SETTINGS)


def interval_minutes_to_cron(minutes: int, tz: str = AUTOMATION_TIMEZONE) -> str:
    """Convert surf_interval_minutes (15..1440) into a standard 5-field CRON_TZ expression."""
    m = max(15, min(1440, int(minutes)))
    if m < 60:
        expr = f"*/{m} * * * *"
    elif m == 60:
        expr = "0 * * * *"
    elif m < 1440:
        hours = max(2, min(12, round(m / 60)))
        expr = f"0 */{hours} * * *"
    else:
        expr = "0 21 * * *"
    return f"CRON_TZ={tz} {expr}"


def _sidecar_config_path() -> Path:
    return Path.home() / ".gemini" / "config" / "sidecars" / AUTOMATION_SIDECAR_ID / "sidecar.json"


def sync_native_surf_automation(cfg: dict[str, Any]) -> dict[str, Any]:
    """Sync surf frequency and preferences into Antigravity's native schedule sidecar definition.

    Note: Never modifies user_config.json; the user enables/disables the automation
    explicitly in the Antigravity Automations dashboard.
    """
    cron = interval_minutes_to_cron(int(cfg.get("surf_interval_minutes", 120)))
    sidecar_path = _sidecar_config_path()
    try:
        sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        source_mode = str(cfg.get("surf_source", "auto"))
        batch_size = int(cfg.get("surf_batch_size", 8))
        use_interests = bool(cfg.get("surf_use_interests", False))
        interests = str(cfg.get("surf_interests", "")).strip() if use_interests else ""
        interest_note = (
            f"优先参考用户设置的兴趣关键词：{interests}。"
            if interests
            else "未限制兴趣关键词，全凭你自己的喜好、审美和对用户的了解自由挑片（前沿 AI/Agent 架构、科技大新闻、好玩整活或高能评论都可以）。"
        )
        engage_note = (
            "当前为强制只读模式，严禁执行点赞/三连/评论。"
            if cfg.get("surf_readonly_only", True)
            else "互动完全可选且绝不强制；若遇到真心喜欢的视频且开关允许，可偶发点赞/三连或在通过防鱼群检测后留一条真诚评论。"
        )
        prompt = (
            f"请执行一次 B 站自主冲浪巡航：调用 agy-video-reader 的 browse_bilibili 工具"
            f"（source='{source_mode}'，limit={batch_size}）浏览最新候选视频。"
            f"{interest_note}"
            f"从中挑选 1 到 3 个最值得分享的视频，调用 inspect_video_link 和 fetch_comments（必要时对短视频用 fetch_video_bundle）深入了解内容与高能评论/弹幕。"
            f"{engage_note}"
            f"最后给用户输出一份简洁有趣的《B站冲浪简报》，附上每个视频的完整 B 站链接、核心亮点与你的吐槽总结。"
        )
        payload = {
            "builtin": "schedule",
            "args": [
                cron,
                "agentapi",
                "new-conversation",
                "--",
                prompt,
            ],
            "restart_policy": "always",
            "display_name": AUTOMATION_DISPLAY_NAME,
            "description": (
                f"按 {cron} 自动巡航 B 站（由 agy-video-reader 插件设置同步），"
                "筛选前沿技术、热点大新闻与有趣视频并生成简报。"
            ),
            "agent_permissions": {
                "access_grants": [
                    "mcp(agy-video-reader_agy-video-reader/browse_bilibili)",
                    "mcp(agy-video-reader_agy-video-reader/inspect_video_link)",
                    "mcp(agy-video-reader_agy-video-reader/fetch_comments)",
                    "mcp(agy-video-reader_agy-video-reader/fetch_video_bundle)",
                    "mcp(agy-video-reader_agy-video-reader/bilibili_engage)",
                    "mcp(agy-video-reader_agy-video-reader/bilibili_comment)",
                ]
            },
        }
        sidecar_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return {
            "synced": True,
            "sidecar_id": AUTOMATION_SIDECAR_ID,
            "display_name": AUTOMATION_DISPLAY_NAME,
            "cron": cron,
        }
    except Exception as exc:
        return {
            "synced": False,
            "sidecar_id": AUTOMATION_SIDECAR_ID,
            "display_name": AUTOMATION_DISPLAY_NAME,
            "cron": cron,
            "error": f"{type(exc).__name__}: {exc}",
        }


def get_native_surf_automation_status(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    active_cfg = cfg if cfg is not None else load_settings()
    cron = interval_minutes_to_cron(int(active_cfg.get("surf_interval_minutes", 120)))
    exists = _sidecar_config_path().is_file()
    return {
        "configured": exists,
        "sidecar_id": AUTOMATION_SIDECAR_ID,
        "display_name": AUTOMATION_DISPLAY_NAME,
        "cron": cron,
    }


def save_settings(updates: dict[str, Any], path: Path = SETTINGS_FILE) -> dict[str, Any]:
    """Merge updates into existing settings, validate, persist to disk, and sync native cron."""
    current = load_settings(path)
    current.update({k: v for k, v in updates.items() if v is not None})
    cleaned = sanitize_settings(current)
    path.write_text(
        json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if cleaned.get("surf_enabled", True):
        sync_native_surf_automation(cleaned)
    return cleaned


def reset_settings(path: Path = SETTINGS_FILE) -> dict[str, Any]:
    """Reset settings to defaults, persist, and sync native cron."""
    cleaned = dict(DEFAULT_SETTINGS)
    path.write_text(
        json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    sync_native_surf_automation(cleaned)
    return cleaned
