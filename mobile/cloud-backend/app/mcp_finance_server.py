"""Standard MCP Server (stdio) for live currency exchange, A/HK/US stock quotes, and crypto prices.

Zero API keys required. Uses public endpoints with direct/proxy fallback via LookupClient.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .mcp_network import LookupClient, network_limit

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

mcp = MCPServer("grokbot-finance")

_CURRENCY_ALIASES: dict[str, str] = {
    "人民币": "CNY", "元": "CNY", "rmb": "CNY", "cny": "CNY", "cnh": "CNY",
    "美元": "USD", "美金": "USD", "美刀": "USD", "usd": "USD", "$": "USD",
    "欧元": "EUR", "eur": "EUR", "€": "EUR",
    "日元": "JPY", "日币": "JPY", "jpy": "JPY",
    "港币": "HKD", "港元": "HKD", "hkd": "HKD",
    "英镑": "GBP", "gbp": "GBP", "£": "GBP",
    "新加坡元": "SGD", "新币": "SGD", "sgd": "SGD",
    "韩元": "KRW", "krw": "KRW",
    "澳元": "AUD", "澳币": "AUD", "aud": "AUD",
    "加元": "CAD", "加币": "CAD", "cad": "CAD",
    "瑞士法郎": "CHF", "瑞郎": "CHF", "chf": "CHF",
    "新台币": "TWD", "台币": "TWD", "twd": "TWD",
    "泰铢": "THB", "thb": "THB",
    "林吉特": "MYR", "马币": "MYR", "myr": "MYR",
    "卢布": "RUB", "rub": "RUB",
}

_STOCK_ALIASES: dict[str, str] = {
    "上证指数": "sh000001", "上证": "sh000001", "大盘": "sh000001",
    "深证成指": "sz399001", "创业板指": "sz399006", "沪深300": "sh000300",
    "科创50": "sh000688", "恒生指数": "hkHSI", "恒指": "hkHSI",
    "恒生科技": "hkHSTECH", "茅台": "sh600519", "贵州茅台": "sh600519",
    "宁德时代": "sz300750", "比亚迪": "sz002594", "工商银行": "sh601398",
    "招商银行": "sh600036", "中国平安": "sh601318", "中芯国际": "sh688981",
    "腾讯": "hk00700", "腾讯控股": "hk00700", "阿里巴巴": "hk09988", "阿里": "hk09988",
    "美团": "hk03690", "小米": "hk01810", "小米集团": "hk01810", "京东": "hk09618",
    "苹果": "usAAPL", "微软": "usMSFT", "英伟达": "usNVDA", "特斯拉": "usTSLA",
    "谷歌": "usGOOGL", "亚马逊": "usAMZN", "meta": "usMETA", "amd": "usAMD",
    "拼多多": "usPDD", "b站": "usBILI", "哔哩哔哩": "usBILI",
    "标普500": "us.INX", "纳斯达克": "us.IXIC", "道琼斯": "us.DJI",
}

_CRYPTO_CG_IDS: dict[str, str] = {
    "BTC": "bitcoin", "BITCOIN": "bitcoin", "比特币": "bitcoin",
    "ETH": "ethereum", "ETHEREUM": "ethereum", "以太坊": "ethereum",
    "SOL": "solana", "SOLANA": "solana",
    "BNB": "binancecoin", "XRP": "ripple", "DOGE": "dogecoin", "狗狗币": "dogecoin",
    "ADA": "cardano", "AVAX": "avalanche-2", "DOT": "polkadot",
    "LINK": "chainlink", "TON": "the-open-network", "SUI": "sui", "USDT": "tether",
}


def _norm_currency(raw: str) -> str:
    key = raw.strip().lower()
    if key in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[key]
    up = raw.strip().upper()
    if re.fullmatch(r"[A-Z]{3}", up):
        return up
    raise ValueError(f"无法识别的货币代码：{raw}（示例：CNY、USD、JPY、EUR、HKD、SGD）")


def _norm_stock_code(raw: str) -> str:
    s = raw.strip()
    if not s:
        raise ValueError("请提供股票代码或简称（如 600519、00700、AAPL、茅台、英伟达）")
    if s in _STOCK_ALIASES:
        return _STOCK_ALIASES[s]
    low = s.lower()
    if low in _STOCK_ALIASES:
        return _STOCK_ALIASES[low]
    if re.fullmatch(r"(sh|sz|bj|hk|us)[a-zA-Z0-9._-]+", s, re.I):
        prefix = s[:2].lower()
        rest = s[2:]
        return f"{prefix}{rest.upper() if prefix in ('hk', 'us') else rest}"
    # 6-digit A-share
    if re.fullmatch(r"\d{6}", s):
        if s.startswith(("6", "5", "9")):
            return f"sh{s}"
        if s.startswith(("4", "8", "92")):
            return f"bj{s}"
        return f"sz{s}"
    # 5-digit HK stock (e.g. 00700 or 700.HK)
    m_hk = re.fullmatch(r"(\d{1,5})(?:\.hk)?", low)
    if m_hk and (low.endswith(".hk") or len(m_hk.group(1)) == 5):
        return f"hk{m_hk.group(1).zfill(5)}"
    # US ticker (e.g. AAPL, NVDA, BRK.B)
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,9}", s):
        clean = re.sub(r"\.US$", "", s.upper())
        return f"us{clean}"
    return s


@mcp.tool()
@network_limit
async def convert_currency(amount: float = 1.0, from_currency: str = "USD", to_currency: str = "CNY") -> dict[str, Any]:
    """实时查询外汇汇率并换算货币金额（支持 CNY/USD/EUR/JPY/HKD/GBP/SGD/KRW 等 150+ 货币，免 Key）。

    Args:
        amount: 待换算金额，默认 1
        from_currency: 源货币代码或中文名，如 "USD"、"美元"、"JPY"
        to_currency: 目标货币代码或中文名，如 "CNY"、"人民币"、"SGD"
    """
    src = _norm_currency(from_currency)
    dst = _norm_currency(to_currency)
    if src == dst:
        return {
            "ok": True,
            "amount": amount,
            "from": src,
            "to": dst,
            "rate": 1.0,
            "converted": round(float(amount), 4),
            "source": "identity",
        }

    async with LookupClient(follow_redirects=True) as client:
        # Provider 1: open.er-api.com (150+ currencies, zero key)
        try:
            r = await client.get(f"https://open.er-api.com/v6/latest/{src}")
            if r.status_code == 200:
                data = r.json()
                rates = data.get("rates") or {}
                if dst in rates:
                    rate = float(rates[dst])
                    return {
                        "ok": True,
                        "amount": amount,
                        "from": src,
                        "to": dst,
                        "rate": round(rate, 6),
                        "converted": round(float(amount) * rate, 4),
                        "updated_utc": data.get("time_last_update_utc", ""),
                        "source": "ExchangeRate-API (open.er-api.com)",
                    }
        except Exception:
            pass

        # Provider 2: ECB Frankfurter API
        r2 = await client.get(
            "https://api.frankfurter.app/latest",
            params={"amount": 1, "from": src, "to": dst},
        )
        r2.raise_for_status()
        d2 = r2.json()
        rate = float((d2.get("rates") or {})[dst])
        return {
            "ok": True,
            "amount": amount,
            "from": src,
            "to": dst,
            "rate": round(rate, 6),
            "converted": round(float(amount) * rate, 4),
            "date": d2.get("date", ""),
            "source": "European Central Bank (frankfurter.app)",
        }


@mcp.tool()
@network_limit
async def get_stock_quote(symbol: str) -> dict[str, Any]:
    """查询 A 股、港股、美股实时行情、涨跌幅、最高/最低价与成交额（免 Key，国内秒回）。

    Args:
        symbol: 股票代码或常见中文简称，如 "600519"、"茅台"、"00700"、"腾讯"、"AAPL"、"NVDA"、"上证指数"
    """
    code = _norm_stock_code(symbol)
    async with LookupClient(direct_first=True, follow_redirects=True) as client:
        r = await client.get(
            f"https://qt.gtimg.cn/q={code}",
            headers={"Referer": "https://gu.qq.com/", "User-Agent": "Mozilla/5.0"},
        )
        r.raise_for_status()
        text = r.content.decode("gbk", errors="replace").strip()
        m = re.search(r'="([^"]+)"', text)
        if not m or "~" not in m.group(1):
            return {"ok": False, "error": f"未查到股票行情：{symbol}（规范化代码 {code}），请确认股票代码。"}
        parts = m.group(1).split("~")
        if len(parts) < 35:
            return {"ok": False, "error": f"行情字段不完整：{symbol}"}

        def _f(idx: int) -> str:
            return parts[idx].strip() if idx < len(parts) else ""

        market_map = {"1": "沪市 A 股", "51": "深市 A 股", "62": "北交所", "100": "港股", "200": "美股"}
        currency_map = {"1": "CNY", "51": "CNY", "62": "CNY", "100": "HKD", "200": "USD"}
        mkt_id = _f(0)
        return {
            "ok": True,
            "query": symbol,
            "code": code,
            "market": market_map.get(mkt_id, mkt_id),
            "currency": currency_map.get(mkt_id, ""),
            "name": _f(1),
            "ticker": _f(2),
            "price": _f(3),
            "prev_close": _f(4),
            "open": _f(5),
            "change": _f(31),
            "change_percent": f"{_f(32)}%" if _f(32) else "",
            "high": _f(33),
            "low": _f(34),
            "volume": _f(6),
            "turnover": _f(37),
            "pe_ratio": _f(39),
            "market_cap_yi": _f(45),
            "quote_time": _f(30),
            "source": "腾讯财经实时行情 (qt.gtimg.cn)",
        }


@mcp.tool()
@network_limit
async def get_crypto_price(symbols: str = "BTC,ETH,SOL") -> dict[str, Any]:
    """查询主流加密货币实时价格（美元与人民币计价）及 24 小时涨跌幅（免 Key）。

    Args:
        symbols: 逗号分隔币种，如 "BTC,ETH,SOL" 或 "比特币,以太坊"
    """
    raw_items = [x.strip() for x in re.split(r"[,，\s]+", symbols) if x.strip()][:10]
    if not raw_items:
        raw_items = ["BTC", "ETH", "SOL"]

    # Normalize to canonical uppercase symbols + CoinGecko IDs
    pairs: list[tuple[str, str]] = []
    for item in raw_items:
        up = item.upper()
        cg_id = _CRYPTO_CG_IDS.get(up) or _CRYPTO_CG_IDS.get(item) or item.lower()
        sym = up if re.fullmatch(r"[A-Z0-9]{2,10}", up) else cg_id.upper()
        pairs.append((sym, cg_id))

    async with LookupClient(follow_redirects=True) as client:
        # Provider 1: CoinGecko simple price (supports USD + CNY + 24h change in 1 call)
        try:
            ids_param = ",".join(dict.fromkeys(cg for _, cg in pairs))
            r = await client.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={
                    "ids": ids_param,
                    "vs_currencies": "usd,cny",
                    "include_24hr_change": "true",
                },
                headers={"User-Agent": "Mozilla/5.0"},
            )
            if r.status_code == 200:
                data = r.json()
                quotes = []
                for sym, cg_id in pairs:
                    info = data.get(cg_id)
                    if isinstance(info, dict) and info.get("usd") is not None:
                        quotes.append({
                            "symbol": sym,
                            "id": cg_id,
                            "price_usd": info.get("usd"),
                            "price_cny": info.get("cny"),
                            "change_24h_pct": round(float(info.get("usd_24h_change") or 0.0), 2),
                        })
                if quotes:
                    return {"ok": True, "quotes": quotes, "source": "CoinGecko"}
        except Exception:
            pass

        # Provider 2: OKX public spot ticker fallback
        quotes = []
        for sym, _ in pairs[:6]:
            if sym == "USDT":
                quotes.append({"symbol": "USDT", "price_usd": 1.0, "change_24h_pct": 0.0})
                continue
            try:
                r = await client.get(
                    "https://www.okx.com/api/v5/market/ticker",
                    params={"instId": f"{sym}-USDT"},
                )
                if r.status_code == 200:
                    rows = (r.json().get("data") or [])
                    if rows:
                        row = rows[0]
                        last = float(row.get("last") or 0)
                        open24 = float(row.get("open24h") or last or 1)
                        pct = round(((last - open24) / open24) * 100, 2) if open24 else 0.0
                        quotes.append({
                            "symbol": sym,
                            "price_usd": last,
                            "high_24h_usd": float(row.get("high24h") or 0),
                            "low_24h_usd": float(row.get("low24h") or 0),
                            "change_24h_pct": pct,
                        })
            except Exception:
                continue
        if quotes:
            return {"ok": True, "quotes": quotes, "source": "OKX Public Spot API"}
        return {"ok": False, "error": f"未能获取 {symbols} 的实时行情，请稍后重试或检查网络代理。"}


if __name__ == "__main__":
    mcp.run(transport="stdio")
