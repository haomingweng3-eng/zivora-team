"""Standard MCP Server (stdio) querying real live 12306 train schedules & remaining tickets.

Speaks 100% standard Model Context Protocol (`FastMCP` over stdio) and connects directly to
official `kyfw.12306.cn` with direct-first network fallback.
"""
from __future__ import annotations

import datetime as dt
import os
import json
import re
from pathlib import Path
from typing import Any

import httpx
from .mcp_network import LookupClient, network_limit
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-12306")

STATION_CACHE_PATH = Path(os.getenv("GROKBOT_DATA_DIR", Path(__file__).resolve().parents[1] / "data")) / "12306_stations.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://kyfw.12306.cn/otn/leftTicket/init",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


async def _load_stations(client: httpx.AsyncClient) -> dict[str, str]:
    """Loads {station_name: telecode} from local cache or official 12306 station_name.js."""
    if STATION_CACHE_PATH.is_file():
        try:
            data = json.loads(STATION_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and len(data) > 500:
                return data
        except Exception:
            pass

    urls = [
        "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js",
        "https://www.12306.cn/index/script/core/common/station_name_v10101.js",
    ]
    raw = ""
    for u in urls:
        try:
            r = await client.get(u, headers=HEADERS)
            if r.status_code == 200 and "@" in r.text:
                raw = r.text
                break
        except Exception:
            continue

    stations: dict[str, str] = {}
    for entry in raw.split("@")[1:]:
        parts = entry.split("|")
        if len(parts) >= 3 and parts[1] and parts[2]:
            stations[parts[1].strip()] = parts[2].strip()

    if len(stations) > 500:
        STATION_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATION_CACHE_PATH.write_text(json.dumps(stations, ensure_ascii=False), encoding="utf-8")
    return stations


def _resolve_station(name: str, stations: dict[str, str]) -> tuple[str, str] | None:
    clean = re.sub(r"站$", "", name.strip())
    if clean in stations:
        return clean, stations[clean]
    if name.strip() in stations:
        return name.strip(), stations[name.strip()]
    # Fallback prefix match (e.g. 青岛 -> 青岛北 if exact missing)
    for k, v in stations.items():
        if k.startswith(clean):
            return k, v
    return None


@mcp.tool()
def get_current_date() -> str:
    """获取当前中国标准时间日期（YYYY-MM-DD），用于推算明天/后天等乘车日期。"""
    now = dt.datetime.now()
    return now.strftime("%Y-%m-%d %H:%M (%A)")


@mcp.tool()
@network_limit
async def query_train_tickets(
    from_station: str,
    to_station: str,
    date: str,
    train_types: str = "G,D,C",
    max_results: int = 35,
) -> str:
    """直连官方 12306 查询指定日期两地之间的实时高铁/动车/火车车次、发到时间、历时与各席别余票。

    Args:
        from_station: 出发城市或车站名，如 "青岛"、"北京"、"上海"
        to_station: 到达城市或车站名，如 "济南"、"杭州"、"南京"
        date: 乘车日期，格式 YYYY-MM-DD（如 "2026-12-13"）
        train_types: 车次类型过滤，逗号分隔，默认 "G,D,C"（高铁/动车/城际）；传 "ALL" 返回全部车型
        max_results: 最多返回车次数量，默认 35
    """
    date_str = date.strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        return json.dumps({"ok": False, "error": f"日期格式必须是 YYYY-MM-DD，收到：{date_str}"}, ensure_ascii=False)

    async with LookupClient(direct_first=True, follow_redirects=True) as client:
        stations = await _load_stations(client)
        if not stations:
            return json.dumps({"ok": False, "error": "无法获取 12306 车站编码表，请检查网络连接"}, ensure_ascii=False)

        src = _resolve_station(from_station, stations)
        dst = _resolve_station(to_station, stations)
        if not src:
            return json.dumps({"ok": False, "error": f"未找到出发站：{from_station}"}, ensure_ascii=False)
        if not dst:
            return json.dumps({"ok": False, "error": f"未找到到达站：{to_station}"}, ensure_ascii=False)

        # Warm up cookies from official init page
        try:
            await client.get("https://kyfw.12306.cn/otn/leftTicket/init", headers=HEADERS)
        except Exception:
            pass

        params = {
            "leftTicketDTO.train_date": date_str,
            "leftTicketDTO.from_station": src[1],
            "leftTicketDTO.to_station": dst[1],
            "purpose_codes": "ADULT",
        }
        data: dict[str, Any] | None = None
        last_err = ""
        for ep in ("queryG", "queryZ", "query", "queryA", "queryE"):
            url = f"https://kyfw.12306.cn/otn/leftTicket/{ep}"
            try:
                r = await client.get(url, params=params, headers=HEADERS)
                if r.status_code == 200 and r.text.strip().startswith("{"):
                    j = r.json()
                    if j.get("status") and isinstance(j.get("data"), dict) and "result" in j["data"]:
                        data = j["data"]
                        break
                    last_err = str(j.get("messages") or r.text[:120])
                else:
                    last_err = f"HTTP {r.status_code}"
            except httpx.TransportError:
                last_err = "无法连接，请检查网络或系统代理"
                break
            except (ValueError, TypeError):
                last_err = "数据格式异常"

        if data is None:
            return json.dumps(
                {
                    "ok": False,
                    "error": f"12306 实时余票接口返回异常（{last_err}）。注意：12306 仅支持查询当前真实日期起 15 天内车票。",
                },
                ensure_ascii=False,
            )

        code_map: dict[str, str] = data.get("map") or {}
        raw_list: list[str] = data.get("result") or []
        allow_all = train_types.strip().upper() in ("", "ALL")
        allowed_prefixes = tuple(t.strip().upper() for t in train_types.split(",") if t.strip())

        trains: list[dict[str, str]] = []
        for row in raw_list:
            f = row.split("|")
            if len(f) < 33:
                continue
            code = f[3].strip()
            if not allow_all and allowed_prefixes and not code.startswith(allowed_prefixes):
                continue
            dep_name = code_map.get(f[6], f[6])
            arr_name = code_map.get(f[7], f[7])
            trains.append({
                "车次": code,
                "出发站": dep_name,
                "到达站": arr_name,
                "发车": f[8],
                "到达": f[9],
                "历时": f[10],
                "商务/特等": f[32] or f[25] or "--",
                "一等座": f[31] or "--",
                "二等座": f[30] or "--",
                "无座": f[26] or "--",
                "状态": f[1] or "预订",
            })
            if len(trains) >= max(1, min(60, int(max_results))):
                break

        return json.dumps(
            {
                "ok": True,
                "query": {"from": src[0], "to": dst[0], "date": date_str, "train_types": train_types},
                "total_matched": len(trains),
                "trains": trains,
            },
            ensure_ascii=False,
        )


if __name__ == "__main__":
    mcp.run(transport="stdio")
