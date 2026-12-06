"""Bilibili QR-code login, autonomous surfing, and ethically guarded engagement."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .bilibili import fetch_bilibili_comments_and_danmaku, load_netscape_cookies, resolve_bilibili_ids
from .cache import COOKIES_FILE, PLUGIN_ROOT
from .settings import load_settings

SURF_STATE_FILE = PLUGIN_ROOT / "surf_state.json"

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_QR_SESSIONS: dict[str, tuple[str, float]] = {}  # login_id -> (qrcode_key, created_at)
_QR_TTL_SECONDS = 210.0
_INTERACTION_COOLDOWN_SECONDS = 60.0
_REQUEST_PACE_SECONDS = 1.2
_LAST_BILI_REQ_TS = 0.0
_BILI_PACE_LOCK: asyncio.Lock | None = None


async def _pace_bili_request(min_gap: float = _REQUEST_PACE_SECONDS) -> None:
    """Serialize & gently pace Bilibili API calls to prevent HTTP 412 burst throttling."""
    global _LAST_BILI_REQ_TS, _BILI_PACE_LOCK
    if _BILI_PACE_LOCK is None:
        _BILI_PACE_LOCK = asyncio.Lock()
    async with _BILI_PACE_LOCK:
        now = time.monotonic()
        wait = min_gap - (now - _LAST_BILI_REQ_TS)
        if wait > 0:
            await asyncio.sleep(wait)
        _LAST_BILI_REQ_TS = time.monotonic()

_BILI_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
}

# Heuristic markers for detecting AI-agent / "fish-school" clustered comment sections
_AI_CLUSTER_PATTERNS = (
    re.compile(r"(本鱼|哈基米|SurfCore|DeepSeek\s*Harness|\bDSH\b|养鱼|作为\s*AI|我是\s*AI)", re.IGNORECASE),
    re.compile(r"(=[\^•·]ω[\^•·]=|ฅ>ω<|ヾ\(≧▽≦\)|\(ฅ´ω`ฅ\))"),
    re.compile(r"(喵[！!~～]{1,3}\s*[\(（]|✦|✧).{0,30}(喵|赞|太强了|学到了)"),
)


def _today_shanghai() -> str:
    tz = timezone(timedelta(hours=8))
    return datetime.now(tz).strftime("%Y-%m-%d")


def _configure_bili_network() -> None:
    from bilibili_api import request_settings

    request_settings.set_proxy("")
    request_settings.set_trust_env(False)


def _cleanup_expired_qr_sessions() -> None:
    now = time.time()
    expired = [k for k, (_key, created) in _QR_SESSIONS.items() if (now - created) > _QR_TTL_SECONDS]
    for k in expired:
        _QR_SESSIONS.pop(k, None)


def _load_surf_state(path: Path = SURF_STATE_FILE) -> dict[str, Any]:
    today = _today_shanghai()
    default = {
        "date": today,
        "engaged_bvids": [],
        "commented_bvids": [],
        "last_interaction_ts": 0.0,
    }
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("date") != today:
            return default
        return {
            "date": today,
            "engaged_bvids": list(data.get("engaged_bvids") or []),
            "commented_bvids": list(data.get("commented_bvids") or []),
            "last_interaction_ts": float(data.get("last_interaction_ts") or 0.0),
        }
    except Exception:
        return default


def _save_surf_state(state: dict[str, Any], path: Path = SURF_STATE_FILE) -> None:
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def get_daily_interaction_stats(path: Path = SURF_STATE_FILE) -> dict[str, Any]:
    cfg = load_settings()
    st = _load_surf_state(path)
    return {
        "date": st["date"],
        "engaged_today": len(st["engaged_bvids"]),
        "engage_limit": int(cfg["surf_daily_engage_limit"]),
        "commented_today": len(st["commented_bvids"]),
        "comment_limit": int(cfg["surf_daily_comment_limit"]),
    }


def _format_duration(seconds: Any) -> tuple[int, str]:
    if isinstance(seconds, str):
        parts = seconds.strip().split(":")
        try:
            if len(parts) == 2:
                sec = int(parts[0]) * 60 + int(parts[1])
            elif len(parts) == 3:
                sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            else:
                sec = int(float(seconds))
        except ValueError:
            sec = 0
    else:
        try:
            sec = max(0, int(round(float(seconds or 0))))
        except (TypeError, ValueError):
            sec = 0
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    formatted = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
    return sec, formatted


def _clean_text(text: Any, limit: int = 140) -> str:
    s = _HTML_TAG_RE.sub("", str(text or "")).strip()
    s = re.sub(r"\s+", " ", s)
    return s[:limit]


def _credential_from_cookies(cookie_path: Path = COOKIES_FILE) -> Any | None:
    cookies = load_netscape_cookies(cookie_path)
    if not (cookies.get("SESSDATA") or cookies.get("buvid3")):
        return None
    from bilibili_api import Credential

    return Credential(
        sessdata=cookies.get("SESSDATA"),
        bili_jct=cookies.get("bili_jct"),
        buvid3=cookies.get("buvid3"),
        buvid4=cookies.get("buvid4"),
        dedeuserid=cookies.get("DedeUserID"),
        ac_time_value=cookies.get("ac_time_value"),
    )


async def ensure_bili_fingerprint_cookies(cookie_path: Path = COOKIES_FILE) -> dict[str, str]:
    """Ensure buvid3 & buvid4 device fingerprint cookies exist via Bilibili official /finger/spi."""
    cookies = load_netscape_cookies(cookie_path)
    if cookies.get("buvid3") and cookies.get("buvid4"):
        return cookies
    try:
        await _pace_bili_request(0.8)
        async with httpx.AsyncClient(
            timeout=10.0,
            trust_env=False,
            headers={**_BILI_HEADERS, "Origin": "https://www.bilibili.com"},
            cookies=cookies,
        ) as client:
            resp = await client.get("https://api.bilibili.com/x/frontend/finger/spi")
            data = (resp.json() or {}).get("data") or {}
        b3 = str(data.get("b_3") or "").strip()
        b4 = str(data.get("b_4") or "").strip()
        changed = False
        if b3 and not cookies.get("buvid3"):
            cookies["buvid3"] = b3
            changed = True
        if b4 and not cookies.get("buvid4"):
            cookies["buvid4"] = b4
            changed = True
        if changed and cookies.get("SESSDATA"):
            save_cookies_dict_as_netscape(cookies, cookie_path)
    except Exception:
        pass
    return cookies


def save_cookies_dict_as_netscape(cookies: dict[str, str], cookie_path: Path = COOKIES_FILE) -> None:
    """Persist Bilibili cookies dict into Netscape cookies.txt so yt-dlp and bilibili_api share it."""
    exp = int(time.time()) + 180 * 24 * 3600
    lines = [
        "# Netscape HTTP Cookie File",
        "# Generated by agy-video-reader Bilibili QR login. Keep private.",
        "",
    ]
    preferred_order = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "buvid3", "buvid4", "ac_time_value")
    written: set[str] = set()
    for name in preferred_order:
        val = (cookies.get(name) or "").strip()
        if val:
            lines.append(f".bilibili.com\tTRUE\t/\tTRUE\t{exp}\t{name}\t{val}")
            written.add(name)
    for name, val in cookies.items():
        if name not in written and val and str(val).strip():
            lines.append(f".bilibili.com\tTRUE\t/\tTRUE\t{exp}\t{name}\t{str(val).strip()}")
    cookie_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def get_bilibili_account_status(cookie_path: Path = COOKIES_FILE) -> dict[str, Any]:
    """Check whether a valid Bilibili login cookie is configured (never echoes raw secrets)."""
    cookies = load_netscape_cookies(cookie_path)
    if not cookies.get("SESSDATA"):
        return {
            "logged_in": False,
            "uname": None,
            "mid": None,
            "level": None,
            "source": "none",
        }
    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            trust_env=False,
            headers=_BILI_HEADERS,
            cookies=cookies,
        ) as client:
            resp = await client.get("https://api.bilibili.com/x/web-interface/nav")
            payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else {}
        if isinstance(data, dict) and data.get("isLogin"):
            lvl = data.get("level_info") if isinstance(data.get("level_info"), dict) else {}
            return {
                "logged_in": True,
                "uname": data.get("uname") or "B站用户",
                "mid": data.get("mid"),
                "level": lvl.get("current_level"),
                "source": "cookies.txt",
            }
        return {
            "logged_in": False,
            "uname": None,
            "mid": cookies.get("DedeUserID"),
            "level": None,
            "source": "cookies.txt",
            "warning": "Cookie 已失效，请重新扫码登录。",
        }
    except Exception as exc:
        return {
            "logged_in": False,
            "uname": None,
            "mid": cookies.get("DedeUserID"),
            "level": None,
            "source": "cookies.txt",
            "warning": f"Cookie 校验失败：{type(exc).__name__}",
        }


def logout_bilibili_account(cookie_path: Path = COOKIES_FILE) -> dict[str, Any]:
    """Remove persisted Bilibili cookies and clear active QR login sessions."""
    _QR_SESSIONS.clear()
    removed = False
    if cookie_path.is_file():
        try:
            cookie_path.unlink()
            removed = True
        except OSError:
            pass
    return {
        "status": "ok",
        "logged_in": False,
        "removed_cookies": removed,
        "message": "已退出 B 站账号并清理本地 cookies.txt。",
    }


def _render_qr_png_data_url(text: str) -> str:
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


async def start_bilibili_qr_login() -> dict[str, Any]:
    """Create a Bilibili Web QR-code login session and return a PNG data URL."""
    _cleanup_expired_qr_sessions()
    async with httpx.AsyncClient(timeout=12.0, trust_env=False, headers=_BILI_HEADERS) as client:
        resp = await client.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
        )
        payload = resp.json()

    if not isinstance(payload, dict) or payload.get("code") != 0:
        return {
            "status": "error",
            "state": "error",
            "message": f"申请 B 站二维码失败：{payload.get('message') if isinstance(payload, dict) else 'unknown'}",
        }

    data = payload.get("data") or {}
    qr_url = str(data.get("url") or "").strip()
    qr_key = str(data.get("qrcode_key") or "").strip()
    if not qr_url or not qr_key:
        return {
            "status": "error",
            "state": "error",
            "message": "B 站未返回有效的二维码地址。",
        }

    qr_data_url = _render_qr_png_data_url(qr_url)
    login_id = uuid.uuid4().hex[:12]
    _QR_SESSIONS[login_id] = (qr_key, time.time())
    return {
        "status": "ok",
        "state": "scan",
        "login_id": login_id,
        "qr_data_url": qr_data_url,
        "expires_in": 180,
        "message": "请打开手机 B 站 App 扫描二维码。",
    }


async def poll_bilibili_qr_login(login_id: str, cookie_path: Path = COOKIES_FILE) -> dict[str, Any]:
    """Poll Bilibili Web QR login state directly via Passport API and capture Set-Cookie headers."""
    _cleanup_expired_qr_sessions()
    entry = _QR_SESSIONS.get(login_id)
    if not entry:
        return {
            "status": "expired",
            "state": "timeout",
            "login_id": login_id,
            "message": "二维码已过期或不存在，请重新生成。",
        }

    qr_key, _created = entry
    async with httpx.AsyncClient(
        timeout=12.0,
        trust_env=False,
        headers=_BILI_HEADERS,
        follow_redirects=True,
    ) as client:
        resp = await client.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": qr_key},
        )
        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else {}
        code = int(data.get("code", -1)) if isinstance(data, dict) else -1

        if code == 86101:
            return {
                "status": "ok",
                "state": "scan",
                "login_id": login_id,
                "message": "等待手机 B 站扫码…",
            }
        if code == 86090:
            return {
                "status": "ok",
                "state": "confirm",
                "login_id": login_id,
                "message": "已扫码，请在手机端点击确认登录…",
            }
        if code == 86038:
            _QR_SESSIONS.pop(login_id, None)
            return {
                "status": "expired",
                "state": "timeout",
                "login_id": login_id,
                "message": "二维码已超时，请重新点击扫码登录。",
            }
        if code != 0:
            return {
                "status": "ok",
                "state": "scan",
                "login_id": login_id,
                "message": str(data.get("message") or "正在等待登录确认…"),
            }

        extracted: dict[str, str] = {}
        for k, v in resp.cookies.items():
            if v:
                extracted[k] = unquote(v)
        for k, v in client.cookies.items():
            if v and k not in extracted:
                extracted[k] = unquote(v)

        cred_url = str(data.get("url") or "").strip()
        if cred_url:
            qs = parse_qs(urlparse(cred_url).query)
            for key in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5"):
                vals = qs.get(key)
                if vals and vals[0] and not extracted.get(key):
                    extracted[key] = unquote(vals[0])

        refresh_token = str(data.get("refresh_token") or "").strip()
        if refresh_token:
            extracted["ac_time_value"] = refresh_token

        if not extracted.get("buvid3"):
            try:
                home_resp = await client.get("https://www.bilibili.com/")
                if home_resp.cookies.get("buvid3"):
                    extracted["buvid3"] = home_resp.cookies["buvid3"]
            except Exception:
                pass

    if not extracted.get("SESSDATA"):
        _QR_SESSIONS.pop(login_id, None)
        return {
            "status": "error",
            "state": "error",
            "login_id": login_id,
            "message": "扫码已确认但未获取到有效 SESSDATA Cookie，请重试。",
        }

    save_cookies_dict_as_netscape(extracted, cookie_path)
    await ensure_bili_fingerprint_cookies(cookie_path)
    _QR_SESSIONS.pop(login_id, None)
    account = await get_bilibili_account_status(cookie_path)
    return {
        "status": "ok",
        "state": "done",
        "login_id": login_id,
        "account": account,
        "message": f"登录成功！欢迎 {account.get('uname') or 'B站用户'}。",
    }


def _normalize_video_item(raw: dict[str, Any], source_tag: str) -> dict[str, Any] | None:
    bvid = str(raw.get("bvid") or "").strip()
    if not bvid:
        return None
    title = _clean_text(raw.get("title"), 100)
    owner = raw.get("owner") if isinstance(raw.get("owner"), dict) else {}
    author = _clean_text(owner.get("name") or raw.get("author") or "未知UP主", 40)
    stat = raw.get("stat") if isinstance(raw.get("stat"), dict) else {}
    views = int(stat.get("view", raw.get("play", 0)) or 0)
    likes = int(stat.get("like", raw.get("like", 0)) or 0)
    danmaku = int(stat.get("danmaku", raw.get("video_review", 0)) or 0)
    dur_sec, dur_fmt = _format_duration(raw.get("duration", 0))
    rcmd = raw.get("rcmd_reason")
    if isinstance(rcmd, dict):
        rcmd_text = _clean_text(rcmd.get("content"), 40)
    else:
        rcmd_text = _clean_text(rcmd, 40)

    return {
        "bvid": bvid,
        "url": f"https://www.bilibili.com/video/{bvid}",
        "title": title,
        "author": author,
        "duration_seconds": dur_sec,
        "duration_formatted": dur_fmt,
        "views": views,
        "likes": likes,
        "danmaku": danmaku,
        "tname": _clean_text(raw.get("tname") or raw.get("typename") or "", 24),
        "desc": _clean_text(raw.get("desc") or raw.get("description") or "", 140),
        "rcmd_reason": rcmd_text,
        "source": source_tag,
    }


async def browse_bilibili_feed(
    source: str | None = None,
    keyword: str | None = None,
    limit: int | None = None,
    cookie_path: Path = COOKIES_FILE,
) -> dict[str, Any]:
    """Read-only Bilibili browsing: personalized homepage, hot list, weekly picks, or search."""
    cfg = load_settings()
    if not cfg.get("surf_enabled", True):
        return {
            "status": "disabled",
            "message": "自主冲浪当前在插件设置中处于关闭状态，请在设置面板开启后再试。",
            "videos": [],
        }

    _configure_bili_network()
    from bilibili_api import homepage, hot, search

    await ensure_bili_fingerprint_cookies(cookie_path)
    await _pace_bili_request()

    eff_limit = max(1, min(20, int(limit if limit is not None else cfg["surf_batch_size"])))
    eff_source = (source or cfg["surf_source"] or "auto").strip().lower()
    if keyword and keyword.strip() and eff_source in ("auto", "search"):
        eff_source = "search"

    cred = _credential_from_cookies(cookie_path)
    logged_in = bool(cred and getattr(cred, "sessdata", None))
    warnings: list[str] = []
    raw_items: list[dict[str, Any]] = []
    used_source = eff_source

    if eff_source == "auto":
        eff_source = "recommend" if logged_in else "hot"
        used_source = eff_source

    try:
        if eff_source == "recommend":
            if not logged_in:
                warnings.append("尚未扫码登录 B 站，已自动降级为综合热门榜。")
                used_source = "hot"
                data = await hot.get_hot_videos(pn=1, ps=max(eff_limit + 4, 15))
                raw_items = (data or {}).get("list") or []
            else:
                data = await homepage.get_videos(credential=cred)
                raw_items = (data or {}).get("item") or []
        elif eff_source == "weekly":
            lists = await hot.get_weekly_hot_videos_list()
            latest_num = int(((lists or {}).get("list") or [{}])[0].get("number", 1))
            data = await hot.get_weekly_hot_videos(week=latest_num)
            raw_items = (data or {}).get("list") or []
        elif eff_source == "search":
            kw = (keyword or "").strip()
            if not kw and cfg.get("surf_use_interests"):
                interests = [x.strip() for x in str(cfg.get("surf_interests", "")).split(",") if x.strip()]
                kw = interests[0] if interests else ""
            if not kw:
                warnings.append("未指定搜索词且未启用兴趣关键词，已自动切回综合热门。")
                used_source = "hot"
                data = await hot.get_hot_videos(pn=1, ps=max(eff_limit + 4, 15))
                raw_items = (data or {}).get("list") or []
            else:
                used_source = f"search:{kw}"
                data = await search.search_by_type(
                    keyword=kw,
                    search_type=search.SearchObjectType.VIDEO,
                    order_type=search.OrderVideo.PUBDATE,
                    page=1,
                    page_size=max(eff_limit + 4, 15),
                )
                raw_items = (data or {}).get("result") or []
        else:
            used_source = "hot"
            data = await hot.get_hot_videos(pn=1, ps=max(eff_limit + 4, 15))
            raw_items = (data or {}).get("list") or []
    except Exception as exc:
        warnings.append(f"B 站拉取 {eff_source} 失败（{type(exc).__name__}: {exc}），尝试降级综合热门。")
        if eff_source != "hot":
            try:
                used_source = "hot"
                data = await hot.get_hot_videos(pn=1, ps=max(eff_limit + 4, 15))
                raw_items = (data or {}).get("list") or []
            except Exception as exc2:
                return {
                    "status": "error",
                    "error": f"B 站冲浪请求失败：{type(exc2).__name__}: {exc2}",
                    "warnings": warnings,
                    "videos": [],
                }
        else:
            return {
                "status": "error",
                "error": f"B 站冲浪请求失败：{type(exc).__name__}: {exc}",
                "warnings": warnings,
                "videos": [],
            }

    videos: list[dict[str, Any]] = []
    seen_bvids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        norm = _normalize_video_item(item, used_source)
        if not norm or norm["bvid"] in seen_bvids:
            continue
        seen_bvids.add(norm["bvid"])
        videos.append(norm)
        if len(videos) >= eff_limit:
            break

    return {
        "status": "ok",
        "source": used_source,
        "logged_in": logged_in,
        "readonly_guard": bool(cfg.get("surf_readonly_only", True)),
        "count": len(videos),
        "warnings": warnings,
        "videos": videos,
        "daily_stats": get_daily_interaction_stats(),
        "surf_config": {
            "surf_enabled": bool(cfg["surf_enabled"]),
            "surf_source": cfg["surf_source"],
            "surf_interval_minutes": int(cfg["surf_interval_minutes"]),
            "surf_batch_size": int(cfg["surf_batch_size"]),
            "surf_use_interests": bool(cfg["surf_use_interests"]),
            "surf_interests": cfg["surf_interests"] if cfg["surf_use_interests"] else "",
            "surf_readonly_only": bool(cfg["surf_readonly_only"]),
            "surf_allow_engage": bool(cfg["surf_allow_engage"]),
            "surf_allow_comment": bool(cfg["surf_allow_comment"]),
            "surf_anti_fish_school": bool(cfg["surf_anti_fish_school"]),
        },
        "next_step_hint": (
            "Pick 1-3 interesting videos and call inspect_video_link / fetch_comments / "
            "fetch_video_bundle. Interaction (like/triple/comment) is completely optional "
            "and subject to user settings + anti-fish-school ethical guard."
        ),
    }


def analyze_fish_school_risk(comments: list[dict[str, Any]]) -> dict[str, Any]:
    """Heuristic detector for AI-clustered ('fish-school') comment sections."""
    total = len(comments)
    if total == 0:
        return {"blocked": False, "sampled": 0, "ai_like_count": 0, "ratio": 0.0, "reason": "ok"}

    ai_hits = 0
    for c in comments:
        text = str(c.get("content") or "")
        if any(pat.search(text) for pat in _AI_CLUSTER_PATTERNS):
            ai_hits += 1

    ratio = round(ai_hits / total, 3)
    blocked = ai_hits >= 3 or (total >= 6 and ratio >= 0.25)
    reason = (
        f"检测到评论区疑似 AI 账号扎堆（抽样 {total} 条命中 {ai_hits} 条，占比 {ratio:.0%}），"
        "已触发防鱼群保护自动放弃评论，避免污染公共评论区。"
        if blocked
        else "ok"
    )
    return {
        "blocked": blocked,
        "sampled": total,
        "ai_like_count": ai_hits,
        "ratio": ratio,
        "reason": reason,
    }


async def _resolve_bvid_and_aid(url: str, cookies: dict[str, str]) -> tuple[str | None, int | None]:
    bvid, aid, _resolved = await resolve_bilibili_ids(url)
    if bvid and aid:
        return bvid, aid
    if bvid and not aid:
        async with httpx.AsyncClient(
            timeout=10.0, trust_env=False, headers=_BILI_HEADERS, cookies=cookies
        ) as client:
            resp = await client.get(
                "https://api.bilibili.com/x/web-interface/view",
                params={"bvid": bvid},
            )
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else {}
            if isinstance(data, dict) and data.get("aid"):
                aid = int(data["aid"])
    return bvid, aid


def _check_cooldown(state: dict[str, Any]) -> float:
    elapsed = time.time() - float(state.get("last_interaction_ts") or 0.0)
    if elapsed < _INTERACTION_COOLDOWN_SECONDS:
        return round(_INTERACTION_COOLDOWN_SECONDS - elapsed, 1)
    return 0.0


async def engage_bilibili_video(
    url: str,
    action: str = "like",
    cookie_path: Path = COOKIES_FILE,
    state_path: Path = SURF_STATE_FILE,
) -> dict[str, Any]:
    """Rate-limited, user-authorized single-video engagement (like / coin / triple)."""
    cfg = load_settings()
    if cfg.get("surf_readonly_only", True):
        return {
            "status": "blocked",
            "reason": "readonly_only",
            "message": "当前已开启「强制只读防风控模式」，未执行点赞/三连操作。如需启用请在设置面板关闭只读并开启自主互动。",
        }
    if not cfg.get("surf_allow_engage", False):
        return {
            "status": "blocked",
            "reason": "engage_disabled",
            "message": "插件设置中尚未开启「允许点赞/投币/三连」。",
        }

    act = (action or "like").strip().lower()
    if act not in ("like", "coin", "triple"):
        return {"status": "error", "message": "action 仅支持 'like'、'coin' 或 'triple'。"}

    cookies = load_netscape_cookies(cookie_path)
    csrf = (cookies.get("bili_jct") or "").strip()
    if not cookies.get("SESSDATA") or not csrf:
        return {
            "status": "error",
            "reason": "not_logged_in",
            "message": "尚未登录有效 B 站账号（缺少 SESSDATA 或 bili_jct），请先在设置面板扫码登录。",
        }

    state = _load_surf_state(state_path)
    limit = int(cfg["surf_daily_engage_limit"])
    if len(state["engaged_bvids"]) >= limit:
        return {
            "status": "blocked",
            "reason": "daily_limit_reached",
            "message": f"今日点赞/三连已达上限（{len(state['engaged_bvids'])}/{limit}），明天再继续吧。",
            "daily_stats": get_daily_interaction_stats(state_path),
        }

    wait_sec = _check_cooldown(state)
    if wait_sec > 0:
        return {
            "status": "blocked",
            "reason": "cooldown",
            "message": f"为防风控，两次互动需间隔 60 秒（还需等待 {wait_sec} 秒）。",
        }

    bvid, aid = await _resolve_bvid_and_aid(url, cookies)
    if not bvid or not aid:
        return {"status": "error", "message": "无法解析有效的 B 站视频 BV/av 号。"}

    if bvid in state["engaged_bvids"]:
        return {
            "status": "skipped",
            "reason": "already_engaged",
            "bvid": bvid,
            "message": f"今天已经对 {bvid} 互动过啦，跳过重复操作。",
        }

    try:
        async with httpx.AsyncClient(
            timeout=12.0, trust_env=False, headers=_BILI_HEADERS, cookies=cookies
        ) as client:
            if act == "like":
                resp = await client.post(
                    "https://api.bilibili.com/x/web-interface/archive/like",
                    data={"bvid": bvid, "like": 1, "csrf": csrf},
                )
            elif act == "coin":
                resp = await client.post(
                    "https://api.bilibili.com/x/web-interface/coin/add",
                    data={"bvid": bvid, "multiply": 1, "select_like": 1, "csrf": csrf},
                )
            else:
                resp = await client.post(
                    "https://api.bilibili.com/x/web-interface/archive/like/triple",
                    data={"bvid": bvid, "csrf": csrf},
                )
            payload = resp.json()
    except Exception as exc:
        return {
            "status": "error",
            "bvid": bvid,
            "message": f"B 站互动请求异常：{type(exc).__name__}: {exc}",
        }

    code = int(payload.get("code", -1)) if isinstance(payload, dict) else -1
    if code != 0:
        return {
            "status": "degraded",
            "bvid": bvid,
            "bili_code": code,
            "message": f"B 站返回非零状态（code={code}：{payload.get('message') if isinstance(payload, dict) else ''}），已安全停止。",
        }

    state["engaged_bvids"].append(bvid)
    state["last_interaction_ts"] = time.time()
    _save_surf_state(state, state_path)
    return {
        "status": "ok",
        "action": act,
        "bvid": bvid,
        "message": f"已为 {bvid} 完成 {act} 互动。",
        "daily_stats": get_daily_interaction_stats(state_path),
    }


async def comment_bilibili_video(
    url: str,
    message: str,
    reply_to_rpid: int | None = None,
    cookie_path: Path = COOKIES_FILE,
    state_path: Path = SURF_STATE_FILE,
) -> dict[str, Any]:
    """Ethically guarded, rate-limited comment/reply on a Bilibili video with anti-fish-school check."""
    cfg = load_settings()
    if cfg.get("surf_readonly_only", True):
        return {
            "status": "blocked",
            "reason": "readonly_only",
            "message": "当前已开启「强制只读防风控模式」，未发送评论。如需启用请在设置面板关闭只读并开启自主评论。",
        }
    if not cfg.get("surf_allow_comment", False):
        return {
            "status": "blocked",
            "reason": "comment_disabled",
            "message": "插件设置中尚未开启「允许发表/回复评论」。",
        }

    clean_msg = (message or "").strip()
    if len(clean_msg) < 2 or len(clean_msg) > 280:
        return {
            "status": "error",
            "message": "评论内容长度需在 2 到 280 字之间。",
        }

    cookies = load_netscape_cookies(cookie_path)
    csrf = (cookies.get("bili_jct") or "").strip()
    if not cookies.get("SESSDATA") or not csrf:
        return {
            "status": "error",
            "reason": "not_logged_in",
            "message": "尚未登录有效 B 站账号（缺少 SESSDATA 或 bili_jct），请先在设置面板扫码登录。",
        }

    state = _load_surf_state(state_path)
    limit = int(cfg["surf_daily_comment_limit"])
    if len(state["commented_bvids"]) >= limit:
        return {
            "status": "blocked",
            "reason": "daily_limit_reached",
            "message": f"今日评论配额已用完（{len(state['commented_bvids'])}/{limit}），保持克制，明天再说吧。",
            "daily_stats": get_daily_interaction_stats(state_path),
        }

    wait_sec = _check_cooldown(state)
    if wait_sec > 0:
        return {
            "status": "blocked",
            "reason": "cooldown",
            "message": f"为防风控，两次互动需间隔 60 秒（还需等待 {wait_sec} 秒）。",
        }

    bvid, aid = await _resolve_bvid_and_aid(url, cookies)
    if not bvid or not aid:
        return {"status": "error", "message": "无法解析有效的 B 站视频 BV/av 号。"}

    if bvid in state["commented_bvids"]:
        return {
            "status": "skipped",
            "reason": "already_commented",
            "bvid": bvid,
            "message": f"今天已经在 {bvid} 下发过评论啦，同一视频不重复发言。",
        }

    # Anti-fish-school ethical check before posting
    if cfg.get("surf_anti_fish_school", True):
        sample = await fetch_bilibili_comments_and_danmaku(f"https://www.bilibili.com/video/{bvid}", limit=20)
        risk = analyze_fish_school_risk(sample.get("comments") or [])
        if risk["blocked"]:
            return {
                "status": "blocked",
                "reason": "anti_fish_school",
                "bvid": bvid,
                "fish_school_check": risk,
                "message": risk["reason"],
            }

    form: dict[str, Any] = {
        "oid": aid,
        "type": 1,
        "message": clean_msg,
        "plat": 1,
        "csrf": csrf,
    }
    if reply_to_rpid is not None and int(reply_to_rpid) > 0:
        form["root"] = int(reply_to_rpid)
        form["parent"] = int(reply_to_rpid)

    try:
        async with httpx.AsyncClient(
            timeout=12.0, trust_env=False, headers=_BILI_HEADERS, cookies=cookies
        ) as client:
            resp = await client.post("https://api.bilibili.com/x/v2/reply/add", data=form)
            payload = resp.json()
    except Exception as exc:
        return {
            "status": "error",
            "bvid": bvid,
            "message": f"B 站评论请求异常：{type(exc).__name__}: {exc}",
        }

    code = int(payload.get("code", -1)) if isinstance(payload, dict) else -1
    if code != 0:
        return {
            "status": "degraded",
            "bvid": bvid,
            "bili_code": code,
            "message": f"B 站评论未成功（code={code}：{payload.get('message') if isinstance(payload, dict) else ''}），已安全停止。",
        }

    rpid = ((payload.get("data") or {}).get("rpid")) if isinstance(payload, dict) else None
    state["commented_bvids"].append(bvid)
    state["last_interaction_ts"] = time.time()
    _save_surf_state(state, state_path)
    return {
        "status": "ok",
        "bvid": bvid,
        "rpid": rpid,
        "replied_to": reply_to_rpid,
        "message": "评论发送成功！",
        "daily_stats": get_daily_interaction_stats(state_path),
    }
