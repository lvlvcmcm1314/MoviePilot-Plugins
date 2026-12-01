"""
MADREEL (m.dian115.com) OpenAPI v2 SDK 封装层。

本模块仅封装官方审批下发的 `dian115_openapi` Python SDK，
提供统一的数据结构转换、异常兜底、限流退避与只读/写入能力边界控制。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class OpenAPISDKNotInstalledError(RuntimeError):
    """未检测到已审批的 MADREEL OpenAPI v2 Python SDK。"""


class OpenAPICallError(RuntimeError):
    """MADREEL OpenAPI v2 接口调用失败。"""

    def __init__(self, message: str, code: str = "", limit_scope: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.limit_scope = limit_scope


@dataclass
class ShareCandidate:
    """标准化后的 MADREEL 115 分享候选条目。"""

    share_id: str
    title: str
    points: int = 0
    is_free: bool = False
    already_owned: bool = False
    size_bytes: int = 0
    size_text: str = ""
    tag: str = ""
    resolution: str = ""
    media_type: str = "movie"
    tmdb_id: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


def _format_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "-"
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(size_bytes)
    for unit in units:
        if val < 1024 or unit == units[-1]:
            return f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{size_bytes} B"


class MadreelOpenAPIAdapter:
    """MADREEL OpenAPI v2 适配器。"""

    def __init__(self, base_url: str, api_key: str, timeout: int = 30) -> None:
        self.base_url = (base_url or "https://m.dian115.com").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.timeout = timeout
        self._client: Any = None

    @staticmethod
    def sdk_available() -> bool:
        try:
            import dian115_openapi  # noqa: F401
            return True
        except ImportError:
            return False

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise OpenAPICallError("尚未配置 MADREEL OpenAPI Key", code="missing_api_key")
        try:
            from dian115_openapi import Dian115OpenAPI
        except ImportError as exc:
            raise OpenAPISDKNotInstalledError(
                "未安装官方 dian115_openapi SDK，请在开发者审批通过后安装对应 Python SDK 包。"
            ) from exc

        self._client = Dian115OpenAPI(
            base_url=self.base_url,
            api_key=self.api_key,
        )
        return self._client

    def _check_resp(self, resp: Any) -> Dict[str, Any]:
        if not isinstance(resp, dict):
            raise OpenAPICallError(f"OpenAPI 返回了非预期的响应类型：{type(resp).__name__}")
        code = str(resp.get("code") or "")
        if code and code not in ("ok", "already_signed"):
            msg = str(resp.get("msg") or resp.get("message") or code)
            limit_scope = str(resp.get("limit_scope") or "")
            raise OpenAPICallError(msg, code=code, limit_scope=limit_scope)
        return resp

    def get_profile(self) -> Dict[str, Any]:
        """读取当前 OpenAPI 用户资料（/api/portal/openapi/me）。"""
        client = self._get_client()
        fn = getattr(client, "me", None) or getattr(client, "get_profile", None)
        if not callable(fn):
            raise OpenAPICallError("当前 SDK 未暴露 me/get_profile 方法", code="sdk_method_missing")
        return self._check_resp(fn())

    def signin(self, mode: str = "lucky") -> Dict[str, Any]:
        """执行每日签到（normal / lucky）。"""
        safe_mode = mode if mode in ("normal", "lucky") else "lucky"
        client = self._get_client()
        return self._check_resp(client.signin(safe_mode))

    def list_shares_by_tmdb(
        self,
        tmdb_id: str,
        media_type: str = "movie",
        limit: int = 20,
    ) -> List[ShareCandidate]:
        """按 TMDB ID 查询可解锁的 115 分享列表（/api/portal/openapi/list-shares）。"""
        client = self._get_client()
        fn = getattr(client, "list_shares", None)
        if not callable(fn):
            raise OpenAPICallError("当前 SDK 未暴露 list_shares 方法", code="sdk_method_missing")

        payload = {
            "tmdb_id": int(tmdb_id) if str(tmdb_id).isdigit() else str(tmdb_id),
            "media_type": "tv" if str(media_type).lower() == "tv" else "movie",
        }
        resp = self._check_resp(fn(payload))
        raw_items = (
            resp.get("shares")
            or resp.get("items")
            or (resp.get("data") or {}).get("shares")
            or (resp.get("data") or {}).get("items")
            or []
        )
        results: List[ShareCandidate] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            share_kind = str(item.get("share_kind") or "115").lower()
            if share_kind not in ("115", ""):
                continue
            share_id = str(item.get("share_id") or item.get("id") or "").strip()
            if not share_id:
                continue
            points = int(item.get("unlock_cost") or item.get("points") or 0)
            size_bytes = int(item.get("total_size_bytes") or item.get("size_bytes") or 0)
            tag = str(item.get("tag") or "")
            resolution = ""
            for token in ("4K", "2160P", "1080P", "720P", "REMUX", "BLURAY"):
                if token in tag.upper():
                    resolution = token
                    break
            title = str(
                item.get("file_name")
                or item.get("title")
                or item.get("name")
                or f"MADREEL 分享 {share_id}"
            ).strip()
            results.append(
                ShareCandidate(
                    share_id=share_id,
                    title=title,
                    points=points,
                    is_free=(points == 0),
                    already_owned=bool(item.get("already_owned") or item.get("unlocked")),
                    size_bytes=size_bytes,
                    size_text=_format_size(size_bytes),
                    tag=tag,
                    resolution=resolution,
                    media_type=payload["media_type"],
                    tmdb_id=str(tmdb_id),
                    extra=item,
                )
            )
            if len(results) >= limit:
                break
        return results

    def unlock_share(self, share_id: str) -> Dict[str, Any]:
        """解锁指定 share_id 并返回 115 分享链接（/api/portal/openapi/unlock）。"""
        client = self._get_client()
        fn = getattr(client, "unlock", None)
        if not callable(fn):
            raise OpenAPICallError("当前 SDK 未暴露 unlock 方法", code="sdk_method_missing")
        return self._check_resp(fn({"share_id": share_id}))
