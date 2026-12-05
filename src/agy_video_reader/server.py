"""FastMCP / MCPServer stdio server for agy-video-reader with MCP App settings UI."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

# Keep stderr clean for MCP stdio clients
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

from mcp.types import ImageContent, TextContent

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP

from .bilibili import fetch_bilibili_comments_and_danmaku, is_bilibili_url
from .bilibili_surf import (
    browse_bilibili_feed,
    comment_bilibili_video,
    engage_bilibili_video,
    get_bilibili_account_status,
    get_daily_interaction_stats,
    logout_bilibili_account,
    poll_bilibili_qr_login,
    start_bilibili_qr_login,
)
from .cache import COOKIES_FILE, cleanup_all_cache, evict_lru_cache, get_cache_stats
from .media import fetch_generic_comments, fetch_media_bundle, find_ffmpeg, inspect_video
from .settings import (
    get_native_surf_automation_status,
    load_settings,
    reset_settings,
    save_settings,
)

SETTINGS_UI_URI = "ui://agy-video-reader/settings.html"
SETTINGS_UI_MIME = "text/html;profile=mcp-app"
SETTINGS_HTML_PATH = Path(__file__).resolve().parent / "ui" / "settings_panel.html"

SETTINGS_PANE_META = {
    "ui": {"resourceUri": SETTINGS_UI_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "🎬 视频与冲浪设置"},
        ]
    },
}

mcp = FastMCP(
    "agy-video-reader",
    instructions=(
        "Tools for inspecting web video links, downloading lightweight MP4 videos "
        "or keyframes+subtitles, fetching hot comments and Bilibili danmaku summaries, "
        "autonomously surfing Bilibili feeds, managing Bilibili QR-code login, "
        "optional rate-limited & anti-fish-school guarded engagement (like/triple/comment), "
        "managing local cache, and adjusting settings. "
        "Never attempt to bypass paywalls or CAPTCHAs."
    ),
)


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


async def _settings_payload(include_account: bool = True) -> dict[str, Any]:
    def _sync_part() -> dict[str, Any]:
        cfg = load_settings()
        return {
            "settings": cfg,
            "automation": get_native_surf_automation_status(cfg),
            "cache": get_cache_stats(),
            "daily_stats": get_daily_interaction_stats(),
            "ffmpeg_available": bool(find_ffmpeg()),
            "used_cookies": COOKIES_FILE.is_file(),
        }

    payload = await asyncio.to_thread(_sync_part)
    if include_account:
        account = await get_bilibili_account_status()
        payload["bilibili_account"] = account
        payload["used_cookies"] = bool(account.get("logged_in"))
    return payload


@mcp.resource(
    SETTINGS_UI_URI,
    name="AGY Video Reader Settings",
    mime_type=SETTINGS_UI_MIME,
    meta={"ui": {"prefersBorder": False}},
)
def settings_panel_html() -> str:
    """Interactive MCP App panel for Bilibili QR login, surfing preferences, ethical guards, and cache."""
    return SETTINGS_HTML_PATH.read_text(encoding="utf-8")


@mcp.tool(title="视频与冲浪设置面板", meta=SETTINGS_PANE_META)
async def open_settings(include_cache_stats: bool = True) -> dict[str, Any]:
    """Open the interactive settings panel (Antigravity / DSH MCP Apps) and return current settings.

    Note: Keeping an optional parameter avoids empty-object tool schemas that some
    DSH/Gemini API gateways reject with 400 errors.

    Args:
        include_cache_stats: Include local cache directory usage stats (default True).
    """
    payload = await _settings_payload(include_account=True)
    if not include_cache_stats:
        payload.pop("cache", None)
    return payload


@mcp.tool()
async def update_settings(
    max_duration_seconds: int | None = None,
    max_height: int | None = None,
    max_size_mb: int | None = None,
    default_mode: str | None = None,
    keyframe_count: int | None = None,
    default_comment_limit: int | None = None,
    cache_max_entries: int | None = None,
    cache_max_mb: int | None = None,
    cache_max_age_hours: int | None = None,
    surf_enabled: bool | None = None,
    surf_source: str | None = None,
    surf_interval_minutes: int | None = None,
    surf_batch_size: int | None = None,
    surf_use_interests: bool | None = None,
    surf_interests: str | None = None,
    surf_readonly_only: bool | None = None,
    surf_allow_engage: bool | None = None,
    surf_allow_comment: bool | None = None,
    surf_anti_fish_school: bool | None = None,
    surf_daily_engage_limit: int | None = None,
    surf_daily_comment_limit: int | None = None,
    reset: bool = False,
) -> dict[str, Any]:
    """Update and persist agy-video-reader settings (takes effect immediately)."""
    def _apply() -> None:
        if reset:
            reset_settings()
        else:
            save_settings(
                {
                    "max_duration_seconds": max_duration_seconds,
                    "max_height": max_height,
                    "max_size_mb": max_size_mb,
                    "default_mode": default_mode,
                    "keyframe_count": keyframe_count,
                    "default_comment_limit": default_comment_limit,
                    "cache_max_entries": cache_max_entries,
                    "cache_max_mb": cache_max_mb,
                    "cache_max_age_hours": cache_max_age_hours,
                    "surf_enabled": surf_enabled,
                    "surf_source": surf_source,
                    "surf_interval_minutes": surf_interval_minutes,
                    "surf_batch_size": surf_batch_size,
                    "surf_use_interests": surf_use_interests,
                    "surf_interests": surf_interests,
                    "surf_readonly_only": surf_readonly_only,
                    "surf_allow_engage": surf_allow_engage,
                    "surf_allow_comment": surf_allow_comment,
                    "surf_anti_fish_school": surf_anti_fish_school,
                    "surf_daily_engage_limit": surf_daily_engage_limit,
                    "surf_daily_comment_limit": surf_daily_comment_limit,
                }
            )

    await asyncio.to_thread(_apply)
    return await _settings_payload(include_account=True)


@mcp.tool()
async def bilibili_qr_login(
    action: str = "status",
    login_id: str | None = None,
) -> dict[str, Any]:
    """Manage Bilibili QR-code login (start, poll, status, or logout).

    Args:
        action: 'status' (check current login), 'start' (generate QR code),
                'poll' (poll scan status for login_id), or 'logout' (clear cookies.txt).
        login_id: Session ID returned by action='start' (required when action='poll').
    """
    act = (action or "status").strip().lower()
    if act == "start":
        return await start_bilibili_qr_login()
    if act == "poll":
        if not login_id:
            return {"status": "error", "state": "error", "message": "缺少 login_id 参数。"}
        return await poll_bilibili_qr_login(login_id.strip())
    if act == "logout":
        return await asyncio.to_thread(logout_bilibili_account)
    account = await get_bilibili_account_status()
    return {"status": "ok", "account": account}


@mcp.tool()
async def browse_bilibili(
    source: str | None = None,
    keyword: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Autonomously surf Bilibili in read-only mode and return candidate videos.

    Args:
        source: Feed source: 'auto' (personalized homepage if logged in, else hot),
                'recommend' (personalized homepage), 'hot' (trending),
                'weekly' (weekly must-watch), or 'search' (keyword search).
        keyword: Optional search keyword (used when source='search' or 'auto').
        limit: Number of candidate videos to return (1..20; defaults to surf_batch_size).
    """
    return await browse_bilibili_feed(source=source, keyword=keyword, limit=limit)


@mcp.tool()
async def bilibili_engage(
    url: str,
    action: str = "like",
) -> dict[str, Any]:
    """Optionally like, coin, or triple a Bilibili video (strictly guarded by user settings & daily limits).

    Requires readonly mode disabled and engage permission explicitly enabled in settings.
    Enforces 60s cooldown, daily cap, and per-video deduplication.

    Args:
        url: Bilibili video URL or BV ID.
        action: 'like', 'coin' (1 coin + like), or 'triple' (like + coin + favorite).
    """
    return await engage_bilibili_video(url.strip(), action=action)


@mcp.tool()
async def bilibili_comment(
    url: str,
    message: str,
    reply_to_rpid: int | None = None,
) -> dict[str, Any]:
    """Optionally post or reply to a Bilibili comment with anti-fish-school ethical protection.

    Requires readonly mode disabled and comment permission explicitly enabled in settings.
    Automatically checks the comment section for AI-agent clustering ('fish-school') and aborts
    if the section already has too many AI-like comments. Never forced; use only when genuinely appropriate.

    Args:
        url: Bilibili video URL or BV ID.
        message: Comment text (2..280 characters).
        reply_to_rpid: Optional parent comment rpid to reply to.
    """
    return await comment_bilibili_video(url.strip(), message=message, reply_to_rpid=reply_to_rpid)


@mcp.tool()
async def inspect_video_link(url: str) -> str:
    """Quickly inspect a web video link (Bilibili, YouTube, etc.) without downloading media."""
    result = await asyncio.to_thread(inspect_video, url.strip())
    return _dump(result)


@mcp.tool()
async def fetch_comments(url: str, limit: int | None = None) -> str:
    """Fetch top-liked hot comments and (for Bilibili) high-energy danmaku summary."""
    clean_url = url.strip()
    effective_limit = int(limit) if limit is not None else int(load_settings()["default_comment_limit"])
    if is_bilibili_url(clean_url):
        result = await fetch_bilibili_comments_and_danmaku(clean_url, limit=effective_limit)
    else:
        result = await asyncio.to_thread(fetch_generic_comments, clean_url, effective_limit)
    return _dump(result)


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


@mcp.tool()
async def fetch_video_bundle(
    url: str,
    mode: str = "auto",
    start_time: str | float | None = None,
    end_time: str | float | None = None,
    inline_storyboard: bool | None = None,
) -> list[TextContent | ImageContent]:
    """Download a lightweight video bundle (<=max_height, <=max_size_mb MP4) or keyframes + storyboard + subtitles,
    along with hot comments / danmaku summary.
    """
    clean_url = url.strip()
    media_result = await asyncio.to_thread(
        fetch_media_bundle, clean_url, mode, start_time, end_time
    )

    if media_result.get("status") in ("ok", "duration_exceeded"):
        try:
            comment_limit = min(15, int(load_settings()["default_comment_limit"]))
            if is_bilibili_url(clean_url):
                comments_result = await fetch_bilibili_comments_and_danmaku(
                    clean_url, limit=comment_limit
                )
            else:
                comments_result = await asyncio.to_thread(
                    fetch_generic_comments, clean_url, comment_limit
                )
        except Exception as exc:
            comments_result = {
                "status": "degraded",
                "warnings": [f"Comment fetch skipped due to error: {exc}"],
                "comment_count": 0,
                "comments": [],
                "danmaku_summary": None,
            }
        media_result["comments_summary"] = comments_result

    blocks: list[TextContent | ImageContent] = [
        TextContent(type="text", text=_dump(media_result))
    ]

    want_inline = (
        inline_storyboard
        if inline_storyboard is not None
        else _env_truthy("AGY_VIDEO_INLINE_STORYBOARD")
    )
    sb_path_str = media_result.get("storyboard_path")
    if want_inline and sb_path_str:
        sb_path = Path(sb_path_str)
        if sb_path.is_file():
            try:
                raw_bytes = await asyncio.to_thread(sb_path.read_bytes)
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                blocks.append(
                    ImageContent(type="image", data=b64, mimeType="image/jpeg")
                )
            except Exception:
                pass

    return blocks


@mcp.tool()
async def cleanup_cache(max_age_hours: float | None = None) -> dict[str, Any]:
    """Clean up downloaded video/keyframe cache files."""
    return await asyncio.to_thread(cleanup_all_cache, max_age_hours)


def main() -> None:
    try:
        cfg = load_settings()
        evict_lru_cache(
            max_entries=int(cfg["cache_max_entries"]),
            max_age_hours=float(cfg["cache_max_age_hours"]),
            max_total_bytes=int(cfg["cache_max_mb"]) * 1024 * 1024,
        )
    except Exception:
        pass
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
