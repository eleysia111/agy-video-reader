"""Persistent user settings for agy-video-reader (video reading + Bilibili surfing)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .cache import PLUGIN_ROOT

SETTINGS_FILE = PLUGIN_ROOT / "settings.json"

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


def save_settings(updates: dict[str, Any], path: Path = SETTINGS_FILE) -> dict[str, Any]:
    """Merge updates into existing settings, validate, persist to disk, and return result."""
    current = load_settings(path)
    current.update({k: v for k, v in updates.items() if v is not None})
    cleaned = sanitize_settings(current)
    path.write_text(
        json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return cleaned


def reset_settings(path: Path = SETTINGS_FILE) -> dict[str, Any]:
    """Reset settings to defaults and persist."""
    cleaned = dict(DEFAULT_SETTINGS)
    path.write_text(
        json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return cleaned
