"""
MoviePilot v2 / v3 插件：MADREEL 115 助手（MadreelAssistant）

功能：
1. 每日定时签到（支持 normal / lucky 模式）
2. 接入 MoviePilot 原生资源搜索框，按 TMDB ID 检索 MADREEL 115 资源
3. 按需解锁分享并生成下载接管令牌（含每日积分上限保护与 TMDB 级缓存）
"""

import asyncio
import base64
import hashlib
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from apscheduler.triggers.cron import CronTrigger

from app.log import logger
from app.plugins import _PluginBase
from app.schemas import NotificationType

from .openapi_adapter import (
    MadreelOpenAPIAdapter,
    OpenAPICallError,
    OpenAPISDKNotInstalledError,
    ShareCandidate,
)


class MadreelAssistant(_PluginBase):
    # 插件基本信息
    plugin_name = "MADREEL 115 助手"
    plugin_desc = "基于 MADREEL OpenAPI v2 的原生资源搜索、每日签到与 115 分享解锁助手。"
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/cloud.png"
    plugin_version = "1.0.0"
    plugin_author = "lvlvcmcm1314"
    author_url = "https://github.com/lvlvcmcm1314/MoviePilot-Plugins"
    plugin_config_prefix = "madreelassistant_"
    plugin_order = 25
    auth_level = 1

    # 配置状态
    _enabled: bool = False
    _base_url: str = "https://m.dian115.com"
    _api_key: str = ""
    _native_search_enabled: bool = True
    _checkin_enabled: bool = True
    _checkin_mode: str = "lucky"
    _cron: str = "30 7 * * *"
    _notify: bool = True
    _max_unlock_points: int = 10
    _cache_ttl: int = 21600
    _empty_cache_ttl: int = 1800

    def init_plugin(self, config: Optional[dict] = None) -> None:
        if not config:
            return
        self._enabled = bool(config.get("enabled", False))
        self._base_url = str(config.get("base_url") or "https://m.dian115.com").strip().rstrip("/")
        self._api_key = str(config.get("api_key") or "").strip()
        self._native_search_enabled = bool(config.get("native_search_enabled", True))
        self._checkin_enabled = bool(config.get("checkin_enabled", True))
        mode = str(config.get("checkin_mode") or "lucky").strip().lower()
        self._checkin_mode = mode if mode in ("normal", "lucky") else "lucky"
        self._cron = str(config.get("cron") or "30 7 * * *").strip()
        self._notify = bool(config.get("notify", True))
        try:
            self._max_unlock_points = max(0, int(config.get("max_unlock_points", 10)))
        except (TypeError, ValueError):
            self._max_unlock_points = 10

    def get_state(self) -> bool:
        return self._enabled

    def get_module(self) -> Dict[str, Any]:
        """向 MoviePilot 注册原生搜索源与下载接管模块。"""
        if not (self._enabled and self._native_search_enabled):
            return {}
        return {
            "search_torrents": self.search_torrents,
            "async_search_torrents": self.async_search_torrents,
            "download": self.download_share,
        }

    def get_service(self) -> List[Dict[str, Any]]:
        if not (self._enabled and self._checkin_enabled and self._cron):
            return []
        try:
            trigger = CronTrigger.from_crontab(self._cron)
        except Exception as err:
            logger.warning(f"[MadreelAssistant] 无效的 cron 表达式 {self._cron!r}：{err}")
            return []
        return [
            {
                "id": "madreel_daily_checkin",
                "name": "MADREEL 每日签到",
                "trigger": trigger,
                "func": self.run_daily_checkin,
                "kwargs": {},
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/checkin",
                "endpoint": self.api_checkin,
                "methods": ["POST"],
                "summary": "立即执行一次 MADREEL OpenAPI 签到",
            },
            {
                "path": "/status",
                "endpoint": self.api_status,
                "methods": ["GET"],
                "summary": "查看 SDK 就绪状态与最近签到/查询记录",
            },
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        return (
            [
                {
                    "component": "VForm",
                    "content": [
                        {
                            "component": "VRow",
                            "content": [
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VSwitch",
                                            "props": {"model": "enabled", "label": "启用插件"},
                                        }
                                    ],
                                },
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VSwitch",
                                            "props": {
                                                "model": "native_search_enabled",
                                                "label": "接入原生资源搜索",
                                            },
                                        }
                                    ],
                                },
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VSwitch",
                                            "props": {
                                                "model": "checkin_enabled",
                                                "label": "启用每日定时签到",
                                            },
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "component": "VRow",
                            "content": [
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 6},
                                    "content": [
                                        {
                                            "component": "VTextField",
                                            "props": {
                                                "model": "base_url",
                                                "label": "MADREEL 站点地址",
                                                "placeholder": "https://m.dian115.com",
                                            },
                                        }
                                    ],
                                },
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 6},
                                    "content": [
                                        {
                                            "component": "VTextField",
                                            "props": {
                                                "model": "api_key",
                                                "label": "OpenAPI Key",
                                                "type": "password",
                                                "placeholder": "dys_xxxxxxxx",
                                            },
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "component": "VRow",
                            "content": [
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VSelect",
                                            "props": {
                                                "model": "checkin_mode",
                                                "label": "签到模式",
                                                "items": [
                                                    {"title": "运气签到 (lucky)", "value": "lucky"},
                                                    {"title": "稳健签到 (normal)", "value": "normal"},
                                                ],
                                            },
                                        }
                                    ],
                                },
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VTextField",
                                            "props": {
                                                "model": "cron",
                                                "label": "签到 Cron",
                                                "placeholder": "30 7 * * *",
                                            },
                                        }
                                    ],
                                },
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VTextField",
                                            "props": {
                                                "model": "max_unlock_points",
                                                "label": "单次解锁积分上限",
                                                "type": "number",
                                            },
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "component": "VRow",
                            "content": [
                                {
                                    "component": "VCol",
                                    "props": {"cols": 12, "md": 4},
                                    "content": [
                                        {
                                            "component": "VSwitch",
                                            "props": {"model": "notify", "label": "发送系统通知"},
                                        }
                                    ],
                                }
                            ],
                        },
                    ],
                }
            ],
            {
                "enabled": False,
                "base_url": "https://m.dian115.com",
                "api_key": "",
                "native_search_enabled": True,
                "checkin_enabled": True,
                "checkin_mode": "lucky",
                "cron": "30 7 * * *",
                "max_unlock_points": 10,
                "notify": True,
            },
        )

    def get_page(self) -> List[dict]:
        sdk_ok = MadreelOpenAPIAdapter.sdk_available()
        last_checkin = self.get_data("last_checkin") or {}
        status_text = (
            f"SDK 状态：{'已就绪' if sdk_ok else '未安装（等待审批后安装官方 Python SDK）'} | "
            f"最近签到：{last_checkin.get('time') or '暂无记录'} — {last_checkin.get('message') or '-'}"
        )
        return [
            {
                "component": "VAlert",
                "props": {
                    "type": "success" if sdk_ok else "info",
                    "variant": "tonal",
                    "text": status_text,
                },
            }
        ]

    def stop_service(self) -> None:
        return None

    # ------------------------------------------------------------------
    # OpenAPI 适配器与签到
    # ------------------------------------------------------------------

    def _adapter(self) -> MadreelOpenAPIAdapter:
        return MadreelOpenAPIAdapter(base_url=self._base_url, api_key=self._api_key)

    def run_daily_checkin(self) -> Dict[str, Any]:
        """执行每日签到并记录结果。"""
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            resp = self._adapter().signin(self._checkin_mode)
            code = str(resp.get("code") or "")
            if code == "already_signed":
                msg = "今日已签到"
            else:
                award = resp.get("award")
                balance = resp.get("new_balance")
                msg = f"签到成功，获得 {award} 积分（余额 {balance}）"
            record = {"success": True, "time": now_str, "message": msg}
            self.save_data("last_checkin", record)
            logger.info(f"[MadreelAssistant] {msg}")
            if self._notify:
                self.post_message(
                    mtype=NotificationType.SiteMessage,
                    title="MADREEL 每日签到",
                    text=msg,
                )
            return record
        except (OpenAPISDKNotInstalledError, OpenAPICallError) as err:
            msg = f"签到未完成：{err}"
            record = {"success": False, "time": now_str, "message": msg}
            self.save_data("last_checkin", record)
            logger.warning(f"[MadreelAssistant] {msg}")
            return record
        except Exception as err:
            msg = f"签到异常：{err}"
            record = {"success": False, "time": now_str, "message": msg}
            self.save_data("last_checkin", record)
            logger.error(f"[MadreelAssistant] {msg}")
            return record

    def api_checkin(self) -> Dict[str, Any]:
        res = self.run_daily_checkin()
        return {"success": bool(res.get("success")), "message": res.get("message", ""), "data": res}

    def api_status(self) -> Dict[str, Any]:
        return {
            "success": True,
            "message": "ok",
            "data": {
                "sdk_available": MadreelOpenAPIAdapter.sdk_available(),
                "enabled": self._enabled,
                "last_checkin": self.get_data("last_checkin") or {},
            },
        }

    # ------------------------------------------------------------------
    # MP 原生资源搜索与下载接管
    # ------------------------------------------------------------------

    @staticmethod
    def _norm_title(value: Any) -> str:
        text = str(value or "").strip().lower()
        return re.sub(r"[\s\-_·:：()（）\[\]【】.]+", "", text)

    def _resolve_tmdb(self, keyword: str, mtype: Any = None) -> Optional[Dict[str, str]]:
        try:
            from app.modules.themoviedb import TmdbApi

            rows = TmdbApi().search_multiis(keyword) or []
        except Exception as err:
            logger.warning(f"[MadreelAssistant] TMDB 检索失败：{err}")
            return None
        if not rows:
            return None

        want = str(getattr(mtype, "value", mtype) or "")
        want_type = "电影" if want in ("电影", "movie") else ("电视剧" if want in ("电视剧", "tv") else "")
        pool = [
            r for r in rows
            if not want_type or str(getattr(r.get("media_type"), "value", r.get("media_type")) or "") == want_type
        ] or rows

        norm = self._norm_title(keyword)

        def score(item: Dict[str, Any]) -> tuple:
            t = self._norm_title(item.get("title") or item.get("name"))
            ot = self._norm_title(item.get("original_title") or item.get("original_name"))
            return (
                1 if (t == norm or ot == norm) else 0,
                1 if (t.startswith(norm) or norm.startswith(t)) else 0,
                1 if (norm and norm in t) else 0,
                float(item.get("popularity") or 0),
            )

        best = sorted(pool, key=score, reverse=True)[0]
        media_type = str(getattr(best.get("media_type"), "value", best.get("media_type")) or "")
        return {
            "tmdb_id": str(best.get("id") or ""),
            "title": str(best.get("title") or best.get("name") or keyword),
            "year": str(best.get("release_date") or best.get("first_air_date") or "")[:4],
            "type": "tv" if media_type == "电视剧" else "movie",
        }

    @staticmethod
    def _encode_token(payload: Dict[str, Any]) -> str:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha1(raw).hexdigest()
        encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        return f"magnet:?xt=urn:btih:{digest}&x.madreel={encoded}"

    @staticmethod
    def _decode_token(content: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(content, str) or not content.startswith("magnet:"):
            return None
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(content).query)
            encoded = (qs.get("x.madreel") or [""])[0]
            if not encoded:
                return None
            encoded += "=" * (-len(encoded) % 4)
            data = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _to_torrent_info(self, row: Dict[str, Any]) -> Any:
        try:
            from app.sdk.media import TorrentInfo
        except ImportError:
            from app.schemas.context import TorrentInfo

        points = int(row.get("points") or 0)
        is_free = bool(row.get("is_free") or points == 0)
        owned = bool(row.get("already_owned"))
        price = "已拥有" if owned else ("免费" if is_free else f"{points}分")
        title = (
            f"[MADREEL·115] {row.get('title') or ''} "
            f"｜{price}｜{row.get('size_text') or '-'}｜{row.get('resolution') or '-'}"
        )
        payload = {
            "p": "madreel",
            "sid": row.get("share_id") or "",
            "pts": points,
            "owned": owned,
            "mt": row.get("media_type") or "movie",
            "mid": row.get("tmdb_id") or "",
        }
        return TorrentInfo(
            site=-2,
            site_name="MADREEL·115",
            site_downloader="MadreelAssistant",
            title=title,
            description=(
                f"MADREEL 115 资源：{row.get('media_title') or ''} {row.get('media_year') or ''}"
                f"（{'不扣积分' if (is_free or owned) else f'预计消耗 {points} 积分'}）"
            ),
            media_source="themoviedb",
            media_id=str(row.get("tmdb_id") or ""),
            enclosure=self._encode_token(payload),
            size=float(row.get("size_bytes") or 0),
            seeders=1,
            uploadvolumefactor=1.0,
            downloadvolumefactor=1.0,
            labels=["MADREEL", "115", price],
            pri_order=10 if (is_free or owned) else 20,
            category="电视剧" if row.get("media_type") == "tv" else "电影",
        )

    def search_torrents(
        self,
        site: Dict[str, Any] = None,
        keyword: str = "",
        mtype: Any = None,
        page: Optional[int] = 0,
        **kwargs: Any,
    ) -> List[Any]:
        del site, kwargs
        if not (self._enabled and self._native_search_enabled and self._api_key):
            return []
        keyword = str(keyword or "").strip()
        if not keyword or int(page or 0) > 0:
            return []

        target = self._resolve_tmdb(keyword, mtype)
        if not target or not target.get("tmdb_id"):
            return []

        # 按 TMDB ID 级缓存，避免多别名重复消耗 API 次数
        cache_key = f"tmdb:{target['type']}:{target['tmdb_id']}"
        cache = self.get_data("search_cache") or {}
        hit = cache.get(cache_key)
        if isinstance(hit, dict):
            rows = hit.get("rows") or []
            ttl = self._cache_ttl if rows else self._empty_cache_ttl
            if time.time() - float(hit.get("ts") or 0) < ttl:
                return [self._to_torrent_info(r) for r in rows]

        try:
            candidates: List[ShareCandidate] = self._adapter().list_shares_by_tmdb(
                tmdb_id=target["tmdb_id"],
                media_type=target["type"],
                limit=20,
            )
        except (OpenAPISDKNotInstalledError, OpenAPICallError) as err:
            logger.warning(f"[MadreelAssistant] 查询失败：{err}")
            return []
        except Exception as err:
            logger.error(f"[MadreelAssistant] 查询异常：{err}")
            return []

        rows = [
            {
                "share_id": c.share_id,
                "title": c.title,
                "points": c.points,
                "is_free": c.is_free,
                "already_owned": c.already_owned,
                "size_bytes": c.size_bytes,
                "size_text": c.size_text,
                "resolution": c.resolution,
                "media_title": target["title"],
                "media_year": target["year"],
                "media_type": target["type"],
                "tmdb_id": target["tmdb_id"],
            }
            for c in candidates
        ]
        if len(cache) > 100:
            cache = dict(
                sorted(cache.items(), key=lambda kv: float((kv[1] or {}).get("ts") or 0), reverse=True)[:100]
            )
        cache[cache_key] = {"ts": time.time(), "rows": rows}
        self.save_data("search_cache", cache)
        return [self._to_torrent_info(r) for r in rows]

    async def async_search_torrents(self, **kwargs: Any) -> List[Any]:
        return await asyncio.to_thread(self.search_torrents, **kwargs)

    def download_share(
        self,
        content: Any,
        download_dir: Path,
        cookie: str = "",
        episodes: Any = None,
        category: Optional[str] = None,
        label: Optional[str] = None,
        downloader: Optional[str] = None,
        **kwargs: Any,
    ) -> Optional[Tuple[Optional[str], Optional[str], Optional[str], str]]:
        """只接管本插件生成的 MADREEL 令牌；其他资源返回 None 交还系统。"""
        del download_dir, cookie, episodes, category, label, downloader, kwargs
        payload = self._decode_token(content)
        if not payload or payload.get("p") != "madreel":
            return None

        share_id = str(payload.get("sid") or "").strip()
        if not share_id:
            return "MadreelAssistant", None, None, "缺少 share_id"

        points = int(payload.get("pts") or 0)
        owned = bool(payload.get("owned"))
        if not owned and points > self._max_unlock_points:
            return (
                "MadreelAssistant",
                None,
                None,
                f"该资源需 {points} 积分，超出设定的单次上限 {self._max_unlock_points} 积分",
            )

        try:
            resp = self._adapter().unlock_share(share_id)
            share_url = str(resp.get("share_url") or (resp.get("data") or {}).get("share_url") or "").strip()
            if not share_url:
                return "MadreelAssistant", None, None, "解锁成功但未返回 115 分享链接"
            logger.info(f"[MadreelAssistant] 已解锁 share_id={share_id}")
            digest = hashlib.sha1(share_url.encode("utf-8")).hexdigest()
            return "MadreelAssistant", digest, None, ""
        except (OpenAPISDKNotInstalledError, OpenAPICallError) as err:
            return "MadreelAssistant", None, None, f"解锁失败：{err}"
        except Exception as err:
            return "MadreelAssistant", None, None, f"解锁异常：{err}"
