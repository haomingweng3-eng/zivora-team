"""Open-Meteo forecast in the city's local time."""
import httpx
from .mcp_network import LookupClient, network_limit
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("grokbot-weather")


@mcp.tool()
@network_limit
async def get_weather(city: str, days: int = 7) -> dict:
    """查询城市未来 1 至 15 天的天气、温度、降水和最大风速。"""
    city = city.strip()
    if not city:
        raise ValueError("请提供城市名")
    async with LookupClient() as client:
        async def find(name):
            geo = await client.get("https://geocoding-api.open-meteo.com/v1/search",
                                   params={"name": name, "count": 10, "language": "zh"})
            geo.raise_for_status()
            return geo.json().get("results", [])

        # Short Chinese transliterations can return a domestic village instead.
        aliases = {"东京":("Tokyo","JP"),"日本东京":("Tokyo","JP"),"伦敦":("London","GB"),
                   "巴黎":("Paris","FR"),"纽约":("New York","US"),"首尔":("Seoul","KR"),
                   "新加坡":("Singapore","SG"),"大阪":("Osaka","JP"),"悉尼":("Sydney","AU")}
        query, country = aliases.get(city,(city,None))
        matches = [m for m in await find(query) if not country or m.get("country_code")==country]
        if (not country and all("\u4e00" <= c <= "\u9fff" for c in city) and not city.endswith("市")
                and not any(m.get("population") for m in matches)):
            matches = await find(city + "市") or matches
        if not matches:
            raise ValueError("未找到城市，请补充地区或使用英文城市名")
        loc = max(matches, key=lambda m: m.get("population") or 0)
        response = await client.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": loc["latitude"], "longitude": loc["longitude"], "timezone": "auto",
            "forecast_days": min(15, max(1, days)),
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max",
        })
        response.raise_for_status()
        data = response.json()
        return {"city": loc["name"], "region": loc.get("admin1"), "country": loc.get("country"),
                "timezone": data["timezone"], "units": data["daily_units"], "daily": data["daily"],
                "source": "Open-Meteo"}


if __name__ == "__main__":
    mcp.run(transport="stdio")
