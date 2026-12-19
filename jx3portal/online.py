"""角色在线查询：JX3API 角色详情 + 第三方在线接口。

JX3API 本身没有“角色是否在线”接口；名片的 ``showActive`` 只表示名片是否在
展示，不是游戏在线。这里按参考插件的约定接入第三方在线服务：

    GET https://<host>/role_online
        ?zone=电信区&server=梦江南&name=张三
        &role_id=...&global_role_id=...&token=<第三方令牌>

响应约定：

    {"code": 0, "data": [{"gameLogin": true}]}

只接受明确的 ``gameLogin`` 布尔/0/1/"true"/"false" 证据，避免把“名片展示中”
误报成在线。
"""

from __future__ import annotations

import urllib.parse
from typing import Any

from .http import HttpClient, HttpError, NetworkError
from .jx3api import JX3APIClient, describe_jx3_error
from .settings import Settings, mask_secret
from .telemetry import Telemetry


class OnlineError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def parse_online(payload: Any) -> bool | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("code", 0) not in (0, 200, "0", "200"):
        return None
    rows = payload.get("data")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    value = rows[0].get("gameLogin")
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        return {"true": True, "false": False, "1": True, "0": False}.get(
            value.strip().lower()
        )
    return None


def _to_bool(value: Any) -> bool | None:
    """把各种在线字段转成 bool ✅"""
    if value is None:
        return None
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        return {"true": True, "false": False, "1": True, "0": False,
                "online": True, "offline": False, "在线": True, "离线": False,
                "yes": True, "no": False}.get(value.strip().lower())
    return None


_ONLINE_KEYS = ("online", "gameLogin", "game_login", "isOnline", "is_online",
                "status", "status_online", "gameStatus", "game_status", "login")


def parse_jx3api_online(payload: Any) -> bool | None:
    """解析 JX3API /role/online/status 返回 ✅

    真实结构（2026-11 实测）：
        {"status":200,"detail":[{"roleName":"...","onlineStatus":false,
                                 "gameLogin":false,"appLogin":false,...}]}
    """
    if not isinstance(payload, dict):
        return None
    # 错误响应：{"status":404,"detail":"未找到有效角色数据"} ✅
    st = payload.get("status")
    if st not in (None, 0, 200, "0", "200", True):
        return None
    # ★ 官方结构：detail 是数组 ✅
    d = payload.get("detail")
    if isinstance(d, list):
        if not d or not isinstance(d[0], dict):
            return None
        row = d[0]
        # onlineStatus 是官方在线字段 ✅（优先）
        for key in ("onlineStatus", "online_status", "gameLogin", "online",
                    "isOnline", "is_online", "login"):
            b = _to_bool(row.get(key))
            if b is not None:
                return b
        return None
    # ① 顶层直接有在线字段 ✅
    for key in _ONLINE_KEYS:
        b = _to_bool(payload.get(key))
        if b is not None:
            return b
    # ② data 里 ✅
    data = payload.get("data")
    if isinstance(data, list):
        if not data:
            return None
        data = data[0]
    if isinstance(data, dict):
        for key in _ONLINE_KEYS:
            b = _to_bool(data.get(key))
            if b is not None:
                return b
    return None


def jx3api_error_text(payload: Any) -> str:
    """从 JX3API 错误响应里取提示 ✅"""
    if not isinstance(payload, dict):
        return ""
    for key in ("detail", "message", "msg", "error"):
        v = payload.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


class OnlineService:
    def __init__(
        self,
        settings: Settings,
        api: JX3APIClient,
        http: HttpClient,
        telemetry: Telemetry | None = None,
    ) -> None:
        self.settings = settings
        self.api = api
        self.http = http
        self.telemetry = telemetry

    def summary(self) -> dict[str, Any]:
        token = self.settings.online_api_token
        return {
            "configured": bool(self.settings.online_api_url and token),
            "api_url": self.settings.online_api_url,
            "token_configured": bool(token),
            "token_masked": mask_secret(token),
        }

    @staticmethod
    def _endpoint(base: str) -> str:
        text = str(base or "").strip()
        if "://" not in text:
            text = "https://" + text
        parsed = urllib.parse.urlsplit(text)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise OnlineError("在线查询服务地址无效，请填写域名或完整接口地址")
        if parsed.path.strip("/"):
            return urllib.parse.urlunsplit(
                (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
            )
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, "/role_online", parsed.query, "")
        )


    async def _query_jx3api(self, server: str, name: str) -> dict[str, Any]:
        """调用 JX3API 官方 /role/online/status ✅（POST，需要 token + ticket）"""
        token = str(getattr(self.settings, "token", "") or "")
        ticket = str(getattr(self.settings, "ticket", "") or "")
        if not token or not ticket:
            raise OnlineError("JX3API 在线状态接口需要 Token 和推栏 Ticket，请在后台填写。")

        # ① 官方接口自带角色信息，不需要先查 role/detail ✅
        server_name = str(server or "").strip()
        role_name = str(name or "").strip()
        if not role_name:
            raise OnlineError("请提供角色名，例如：在线 梦江南 张三")
        if not server_name:
            raise OnlineError("请提供区服，例如：在线 梦江南 张三")
        zone = ""
        role_id = ""
        global_id = ""

        base = str(getattr(self.settings, "jx3api_base", "") or "https://www.jx3api.com").rstrip("/")
        url = f"{base}/role/online/status"

        # ② POST 请求 ✅（官方文档：query 是【数组】，每项 server + name）
        body = {
            "token": token,
            "ticket": ticket,
            "query": [{"server": server_name, "name": role_name}],
        }
        try:
            result = await self.http.request_json(
                "POST", url, json_body=body, timeout=20, retries=0,
                source="online", telemetry=self.telemetry,
            )
        except NetworkError as exc:
            raise OnlineError(f"JX3API 在线接口连接失败：{exc.message}") from exc
        except HttpError as exc:
            raise OnlineError(f"JX3API 在线接口返回 HTTP {exc.status or '错误'}") from exc

        payload = result.data if hasattr(result, "data") else result
        online = parse_jx3api_online(payload)
        if online is None:
            raise OnlineError(jx3api_error_text(payload) or "JX3API 在线接口没有返回可识别的在线状态。")

        # 官方 detail[0] 里还有更多信息 ✅
        row = {}
        try:
            rows = payload.get("detail") if isinstance(payload, dict) else None
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                row = rows[0]
        except Exception:
            pass

        return {
            "online": online,
            "zone": str(row.get("zoneName") or zone),
            "server": str(row.get("serverName") or server_name),
            "name": str(row.get("roleName") or role_name),
            "role_id": str(row.get("roleId") or role_id),
            "force": str(row.get("forceName") or ""),
            "camp": str(row.get("campName") or ""),
            "body": str(row.get("bodyName") or ""),
            "tong": str(row.get("tongName") or ""),
            "game_login": row.get("gameLogin"),
            "app_login": row.get("appLogin"),
            "endpoint": url,
            "source": "jx3api",
        }

    async def query(self, server: str, name: str) -> dict[str, Any]:
        """角色在线：只走 JX3API 官方 /role/online/status ✅（不回退第三方）"""
        name = str(name or "").strip()
        if not name:
            raise OnlineError("请提供角色名，例如：在线 梦江南 张三")
        return await self._query_jx3api(str(server or "").strip(), name)

    async def _query_third_party_legacy(self, server: str, name: str) -> dict[str, Any]:
        name = str(name or "").strip()
        server = str(server or "").strip()
        if not name:
            raise OnlineError("请提供角色名，例如：在线 梦江南 张三")

        # ★ ① 优先走 JX3API 官方接口 ✅
        try:
            return await self._query_jx3api(server, name)
        except OnlineError as exc:
            primary_error = exc
            if self.telemetry is not None:
                try:
                    self.telemetry.log("info", "online", f"JX3API 在线接口失败，回退第三方：{exc}")
                except Exception:
                    pass
        except Exception as exc:
            primary_error = OnlineError(f"JX3API 在线接口异常：{type(exc).__name__}")
            if self.telemetry is not None:
                try:
                    self.telemetry.log("warn", "online", str(primary_error))
                except Exception:
                    pass
        else:
            primary_error = None

        # ★ ② 回退到第三方在线服务 ✅
        if not self.settings.online_api_url:
            msg = "尚未配置第三方在线服务地址（后台「接口配置 → 角色在线」）。"
            try:
                if primary_error is not None:
                    msg = f"JX3API 在线接口失败：{primary_error.message}\n同时也{msg}"
            except Exception:
                pass
            raise OnlineError(msg)
        if not self.settings.online_api_token:
            raise OnlineError(
                "尚未配置在线查询令牌。请在后台「接口配置 → 角色在线」填写第三方服务令牌。"
            )
        try:
            detail = await self.api.role_detail(server, name)
        except Exception as exc:
            raise OnlineError(f"查询角色信息失败：{describe_jx3_error(exc)}") from exc
        if not isinstance(detail, dict) or not detail.get("roleName"):
            raise OnlineError(f"没有找到角色「{name}」，请检查区服和角色名。")
        zone = str(detail.get("zoneName") or detail.get("zone") or "")
        server_name = str(detail.get("serverName") or detail.get("server") or server)
        params = {
            "zone": zone,
            "server": server_name,
            "name": str(detail.get("roleName") or name),
            "role_id": detail.get("roleId") or detail.get("role_id") or "",
            "global_role_id": detail.get("globalId") or detail.get("global_role_id") or "",
            "token": self.settings.online_api_token,
        }
        endpoint = self._endpoint(self.settings.online_api_url)
        try:
            result = await self.http.request_json(
                "GET",
                endpoint,
                params=params,
                timeout=15,
                retries=0,
                source="online",
                telemetry=self.telemetry,
            )
        except NetworkError as exc:
            raise OnlineError(f"在线服务连接失败：{exc.message}") from exc
        except HttpError as exc:
            raise OnlineError(f"在线服务返回 HTTP {exc.status or '错误'}") from exc
        online = parse_online(result.data)
        if online is None:
            raise OnlineError("在线服务没有返回可识别的在线状态（gameLogin 字段缺失）。")
        return {
            "online": online,
            "zone": zone,
            "server": server_name,
            "name": str(detail.get("roleName") or name),
            "role_id": params["role_id"],
            "endpoint": endpoint,
        }

    async def probe(self, server: str, name: str) -> dict[str, Any]:
        result = await self.query(server, name)
        return {
            "ok": True,
            "message": (
                f"[{result['server']}·{result['name']}] "
                f"当前{'在线' if result['online'] else '离线'}"
            ),
            "online": result["online"],
            "detail": result,
        }
