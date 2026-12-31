"""公开行情/资讯采集器。

行情主源：
- 沪金 AU9999：新浪财经实时报价 + 东方财富历史/小时 K 线
- 伦敦金 XAU：新浪财经现货黄金（失败时使用 gold-api.com）
资讯来源：
- 东方财富搜索、东方财富 7×24 快讯、新浪财经 7×24 快讯
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import requests

from config import HTTP_TIMEOUT, USER_AGENT
from intelligence import classify_relevance, is_duplicate_news_title, news_title_key, score_news
from utils import now_local, parse_dt, pct_change, safe_float, strip_html

log = logging.getLogger(__name__)

SINA_QUOTE_URL = "https://hq.sinajs.cn/list={symbols}"
SINA_DAILY_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
    "GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU"
)
SINA_AU_DAILY_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
    "InnerFuturesNewService.getDailyKLine?symbol=AU0"
)
SINA_AU_HOURLY_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
    "InnerFuturesNewService.getFewMinLine?symbol=AU0&type=60"
)
GOLD_API_URL = "https://api.gold-api.com/price/XAU"
EASTMONEY_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_SEARCH_URL = "https://search-api-web.eastmoney.com/search/jsonp"
EASTMONEY_LIVE_URL = "https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_40_1_.html"
SINA_LIVE_URL = (
    "https://zhibo.sina.com.cn/api/zhibo/feed?"
    "page=1&page_size=40&zhibo_id=152&tag_id=0&dire=f&dpc=1"
)

SINA_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://finance.sina.com.cn/",
}
EASTMONEY_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://quote.eastmoney.com/",
}


class MarketDataError(RuntimeError):
    pass


def _retry_request(
    session: requests.Session,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = session.get(
                url,
                params=params,
                headers={**SINA_HEADERS, **(headers or {})},
                timeout=HTTP_TIMEOUT,
            )
            response.raise_for_status()
            return response
        except Exception as exc:  # noqa: BLE001 - 网络源需要统一重试
            last_error = exc
            log.warning("请求失败(%s/%s) %s: %s", attempt, attempts, url, exc)
            if attempt < attempts:
                time.sleep(0.65 * attempt)
    raise MarketDataError(f"请求失败：{url}") from last_error


def _scaled(value: Any) -> float | None:
    number = safe_float(value)
    return number / 100.0 if number is not None else None


class MarketCollector:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self._eastmoney_blocked_until = 0.0

    # ------------------------------------------------------------------ 行情
    def fetch_sina_quotes(self) -> dict[str, dict[str, Any]]:
        url = SINA_QUOTE_URL.format(symbols="gds_AU9999,hf_XAU,fx_susdcny")
        response = _retry_request(self.session, url, headers=SINA_HEADERS)
        text = response.content.decode("gbk", errors="replace")
        raw = {
            match.group(1): match.group(2)
            for match in re.finditer(r'var hq_str_(\w+)="(.*?)";', text, re.S)
        }
        if not raw:
            raise MarketDataError("新浪行情返回空数据")

        now = now_local()
        quotes: dict[str, dict[str, Any]] = {}

        au = raw.get("gds_AU9999", "")
        parts = au.split(",")
        if len(parts) >= 13:
            price = safe_float(parts[0])
            prev_close = safe_float(parts[7])
            if price and price > 0:
                quote_time = parse_dt(f"{parts[12]} {parts[6]}", now) or now
                quotes["AU9999"] = {
                    "symbol": "AU9999",
                    "name": "黄金9999",
                    "source": "sina",
                    "price": round(price, 2),
                    "prev_close": round(prev_close, 2) if prev_close else None,
                    "open_price": safe_float(parts[8]),
                    "high_price": safe_float(parts[4]),
                    "low_price": safe_float(parts[5]),
                    "change_pct": pct_change(price, prev_close),
                    "currency": "CNY",
                    "unit": "元/克",
                    "quote_time": quote_time,
                    "raw_text": au[:1800],
                }

        xau = raw.get("hf_XAU", "")
        parts = xau.split(",")
        if len(parts) >= 13:
            price = safe_float(parts[0])
            prev_close = safe_float(parts[7])
            if price and price > 0:
                quote_time = parse_dt(f"{parts[12]} {parts[6]}", now) or now
                quotes["XAU"] = {
                    "symbol": "XAU",
                    "name": "伦敦金现",
                    "source": "sina",
                    "price": round(price, 2),
                    "prev_close": round(prev_close, 2) if prev_close else None,
                    "open_price": safe_float(parts[8]),
                    "high_price": safe_float(parts[4]),
                    "low_price": safe_float(parts[5]),
                    "change_pct": pct_change(price, prev_close),
                    "currency": "USD",
                    "unit": "美元/盎司",
                    "quote_time": quote_time,
                    "raw_text": xau[:1800],
                }

        fx = raw.get("fx_susdcny", "")
        parts = fx.split(",")
        if len(parts) >= 9:
            usd_cny = safe_float(parts[8]) or safe_float(parts[1])
            if usd_cny and 3 < usd_cny < 12:
                quotes["USDCNY"] = {
                    "symbol": "USDCNY",
                    "price": usd_cny,
                    "quote_time": parse_dt(f"{parts[-1]} {parts[0]}", now) or now,
                }

        if not quotes:
            raise MarketDataError("新浪行情字段解析失败")
        return quotes

    def fetch_xau_fallback(self) -> dict[str, Any] | None:
        try:
            response = _retry_request(self.session, GOLD_API_URL, attempts=2)
            data = response.json()
            price = safe_float(data.get("price"))
            updated = data.get("updatedAt")
            quote_time = now_local()
            if updated:
                try:
                    utc_dt = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
                    quote_time = utc_dt.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
                except ValueError:
                    pass
            if price and price > 0:
                return {
                    "symbol": "XAU",
                    "name": "伦敦金现",
                    "source": "gold-api",
                    "price": round(price, 2),
                    "prev_close": None,
                    "open_price": None,
                    "high_price": None,
                    "low_price": None,
                    "change_pct": None,
                    "currency": "USD",
                    "unit": "美元/盎司",
                    "quote_time": quote_time,
                    "raw_text": json.dumps(data, ensure_ascii=False)[:1800],
                }
        except Exception as exc:  # noqa: BLE001
            log.warning("gold-api 备用源失败：%s", exc)
        return None

    @staticmethod
    def save_quote(db: Any, quote: dict[str, Any]) -> None:
        db.execute(
            """
            INSERT INTO gold_quotes
                (symbol, name, source, price, prev_close, open_price, high_price, low_price,
                 change_pct, currency, unit, quote_time, collected_at, raw_text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                source = VALUES(source), price = VALUES(price), prev_close = VALUES(prev_close),
                open_price = VALUES(open_price), high_price = VALUES(high_price),
                low_price = VALUES(low_price), change_pct = VALUES(change_pct),
                collected_at = VALUES(collected_at), raw_text = VALUES(raw_text)
            """,
            (
                quote["symbol"],
                quote["name"],
                quote["source"],
                quote["price"],
                quote.get("prev_close"),
                quote.get("open_price"),
                quote.get("high_price"),
                quote.get("low_price"),
                quote.get("change_pct"),
                quote["currency"],
                quote["unit"],
                quote["quote_time"],
                now_local(),
                quote.get("raw_text"),
            ),
        )

    # ------------------------------------------------------------- K 线历史
    def fetch_eastmoney_kline(self, klt: int, limit: int) -> list[dict[str, Any]]:
        if time.time() < self._eastmoney_blocked_until:
            raise MarketDataError("东方财富接口暂时熔断，直接使用备用源")
        params = {
            "secid": "118.AU9999",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
            "klt": str(klt),
            "fqt": "0",
            "lmt": str(limit),
            "end": "20500101",
        }
        try:
            response = _retry_request(
                self.session,
                EASTMONEY_KLINE_URL,
                params=params,
                headers=EASTMONEY_HEADERS,
                attempts=2,
            )
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            self._eastmoney_blocked_until = time.time() + 1800
            log.warning("东方财富 K 线不可用，30 分钟内优先使用备用源：%s", exc)
            raise MarketDataError("东方财富 K 线暂不可用") from exc
        self._eastmoney_blocked_until = 0.0
        data = payload.get("data")
        if not data or not data.get("klines"):
            raise MarketDataError("东方财富 K 线无数据")
        rows: list[dict[str, Any]] = []
        for line in data["klines"]:
            fields = str(line).split(",")
            if len(fields) < 6:
                continue
            # 日期, 开, 收, 高, 低, 成交量, 成交额, 振幅
            open_price = safe_float(fields[1])
            close_price = safe_float(fields[2])
            high_price = safe_float(fields[3])
            low_price = safe_float(fields[4])
            if not all(value and value > 0 for value in (open_price, close_price, high_price, low_price)):
                continue
            rows.append(
                {
                    "time": fields[0],
                    "open": open_price,
                    "close": close_price,
                    "high": high_price,
                    "low": low_price,
                    "volume": safe_float(fields[5], 0.0),
                }
            )
        if not rows:
            raise MarketDataError("东方财富 K 线有效行数为 0")
        return rows

    def _fetch_sina_au_jsonp(self, url: str) -> list[dict[str, Any]]:
        response = _retry_request(self.session, url, headers=SINA_HEADERS, attempts=2)
        match = re.search(r"var t=\((.*)\);?", response.text, re.S)
        if not match:
            raise MarketDataError("新浪沪金 K 线格式异常")
        records = json.loads(match.group(1))
        rows: list[dict[str, Any]] = []
        for item in records:
            open_price = safe_float(item.get("o"))
            close_price = safe_float(item.get("c"))
            high_price = safe_float(item.get("h"))
            low_price = safe_float(item.get("l"))
            if not all(value and value > 0 for value in (open_price, close_price, high_price, low_price)):
                continue
            rows.append(
                {
                    "time": item.get("d"),
                    "open": open_price,
                    "close": close_price,
                    "high": high_price,
                    "low": low_price,
                    "volume": safe_float(item.get("v"), 0.0),
                }
            )
        return rows

    def fetch_sina_au_daily(self, limit: int = 2000) -> list[dict[str, Any]]:
        rows = self._fetch_sina_au_jsonp(SINA_AU_DAILY_URL)
        return rows[-limit:]

    def fetch_sina_au_hourly(self, limit: int = 300) -> list[dict[str, Any]]:
        rows = self._fetch_sina_au_jsonp(SINA_AU_HOURLY_URL)
        return rows[-limit:]

    def sync_daily(self, db: Any, limit: int = 2000) -> int:
        try:
            rows = self.fetch_eastmoney_kline(klt=101, limit=limit)
            source = "eastmoney"
        except Exception as exc:  # noqa: BLE001
            log.warning("东方财富日线不可用，切换新浪沪金 AU0：%s", exc)
            rows = self.fetch_sina_au_daily(limit=limit)
            source = "sina_au0"
        previous: float | None = None
        payload: list[tuple[Any, ...]] = []
        now = now_local()
        for row in rows:
            trade_time = parse_dt(row["time"])
            if not trade_time:
                continue
            close_price = float(row["close"])
            payload.append(
                (
                    "AU9999",
                    "黄金9999",
                    source,
                    trade_time.date(),
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    previous,
                    pct_change(close_price, previous),
                    row["volume"],
                    "CNY",
                    "元/克",
                    now,
                )
            )
            previous = close_price
        if payload:
            db.executemany(
                """
                INSERT INTO gold_daily
                    (symbol, name, source, trade_date, open_price, high_price, low_price,
                     close_price, prev_close, change_pct, volume, currency, unit, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    name = VALUES(name), source = VALUES(source),
                    open_price = VALUES(open_price), high_price = VALUES(high_price),
                    low_price = VALUES(low_price), close_price = VALUES(close_price),
                    prev_close = COALESCE(VALUES(prev_close), prev_close),
                    change_pct = COALESCE(VALUES(change_pct), change_pct),
                    volume = VALUES(volume), updated_at = VALUES(updated_at)
                """,
                payload,
            )
        return len(payload)

    def sync_hourly(self, db: Any, limit: int = 300) -> int:
        try:
            rows = self.fetch_eastmoney_kline(klt=60, limit=limit)
            source = "eastmoney"
        except Exception as exc:  # noqa: BLE001
            log.warning("东方财富小时线不可用，切换新浪沪金 AU0：%s", exc)
            rows = self.fetch_sina_au_hourly(limit=limit)
            source = "sina_au0"
        payload: list[tuple[Any, ...]] = []
        now = now_local()
        for row in rows:
            candle_time = parse_dt(row["time"])
            if not candle_time:
                continue
            payload.append(
                (
                    "AU9999",
                    source,
                    candle_time,
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    row["volume"],
                    now,
                )
            )
        if payload:
            db.executemany(
                """
                INSERT INTO gold_hourly
                    (symbol, source, candle_time, open_price, high_price, low_price,
                     close_price, volume, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    open_price = VALUES(open_price), high_price = VALUES(high_price),
                    low_price = VALUES(low_price), close_price = VALUES(close_price),
                    volume = VALUES(volume), updated_at = VALUES(updated_at)
                """,
                payload,
            )
        return len(payload)

    def sync_xau_daily(self, db: Any) -> int:
        """伦敦金日线只用于参照展示；失败不影响主流程。"""
        try:
            response = _retry_request(self.session, SINA_DAILY_URL, headers=SINA_HEADERS, attempts=2)
            match = re.search(r"var t=\((.*)\);?", response.text, re.S)
            if not match:
                return 0
            records = json.loads(match.group(1))[-2000:]
            payload: list[tuple[Any, ...]] = []
            previous: float | None = None
            now = now_local()
            for item in records:
                trade_time = parse_dt(item.get("date"))
                close_price = safe_float(item.get("close"))
                open_price = safe_float(item.get("open"))
                high_price = safe_float(item.get("high"))
                low_price = safe_float(item.get("low"))
                if not trade_time or not (close_price and open_price and high_price and low_price):
                    continue
                payload.append(
                    (
                        "XAU",
                        "伦敦金现",
                        "sina_spot",
                        trade_time.date(),
                        open_price,
                        high_price,
                        low_price,
                        close_price,
                        previous,
                        pct_change(close_price, previous),
                        None,
                        "USD",
                        "美元/盎司",
                        now,
                    )
                )
                previous = close_price
            if payload:
                db.executemany(
                    """
                    INSERT INTO gold_daily
                        (symbol, name, source, trade_date, open_price, high_price, low_price,
                         close_price, prev_close, change_pct, volume, currency, unit, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        source = VALUES(source), open_price = VALUES(open_price),
                        high_price = VALUES(high_price), low_price = VALUES(low_price),
                        close_price = VALUES(close_price),
                        prev_close = COALESCE(VALUES(prev_close), prev_close),
                        change_pct = COALESCE(VALUES(change_pct), change_pct),
                        updated_at = VALUES(updated_at)
                    """,
                    payload,
                )
            return len(payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("伦敦金日线同步失败（不影响主流程）：%s", exc)
            return 0

    def update_today_from_quote(self, db: Any, quote: dict[str, Any]) -> None:
        if quote.get("symbol") != "AU9999":
            return
        price = safe_float(quote.get("price"))
        quote_time = quote.get("quote_time")
        if not price or not isinstance(quote_time, datetime):
            return
        open_price = safe_float(quote.get("open_price")) or price
        high_price = safe_float(quote.get("high_price")) or price
        low_price = safe_float(quote.get("low_price")) or price
        prev_close = safe_float(quote.get("prev_close"))
        db.execute(
            """
            INSERT INTO gold_daily
                (symbol, name, source, trade_date, open_price, high_price, low_price,
                 close_price, prev_close, change_pct, volume, currency, unit, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                close_price = VALUES(close_price), high_price = GREATEST(high_price, VALUES(high_price)),
                low_price = LEAST(low_price, VALUES(low_price)),
                prev_close = COALESCE(VALUES(prev_close), prev_close),
                change_pct = VALUES(change_pct), updated_at = VALUES(updated_at)
            """,
            (
                "AU9999",
                "黄金9999",
                quote.get("source", "sina"),
                quote_time.date(),
                open_price,
                high_price,
                low_price,
                price,
                prev_close,
                pct_change(price, prev_close),
                "CNY",
                "元/克",
                now_local(),
            ),
        )

    # ----------------------------------------------------------------- 资讯
    def _fetch_eastmoney_search(self, keyword: str, page_size: int = 20) -> list[dict[str, Any]]:
        param = {
            "uid": "",
            "keyword": keyword,
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {
                "cmsArticleWebOld": {
                    "searchScope": "default",
                    "sort": "time",
                    "pageIndex": 1,
                    "pageSize": page_size,
                    "preTag": "",
                    "postTag": "",
                }
            },
        }
        response = _retry_request(
            self.session,
            EASTMONEY_SEARCH_URL,
            params={"cb": "cb", "param": json.dumps(param, ensure_ascii=False)},
            headers={"Referer": "https://so.eastmoney.com/"},
            attempts=2,
        )
        match = re.search(r"^cb\((.*)\)\s*;?\s*$", response.text, re.S)
        if not match:
            return []
        data = json.loads(match.group(1))
        items = (((data.get("result") or {}).get("cmsArticleWebOld")) or [])
        result: list[dict[str, Any]] = []
        for item in items:
            result.append(
                {
                    "source": "eastmoney_search",
                    "external_id": str(item.get("code") or item.get("url") or ""),
                    "title": strip_html(item.get("title"), 500),
                    "summary": strip_html(item.get("content"), 1200),
                    "url": (item.get("url") or "")[:1000],
                    "published_at": parse_dt(item.get("date")),
                    "media": strip_html(item.get("mediaName"), 40),
                }
            )
        return result

    def _fetch_eastmoney_live(self) -> list[dict[str, Any]]:
        response = _retry_request(
            self.session,
            EASTMONEY_LIVE_URL,
            headers={"Referer": "https://finance.eastmoney.com/"},
            attempts=2,
        )
        match = re.search(r"var ajaxResult=(\{.*\});?\s*$", response.text, re.S)
        if not match:
            return []
        data = json.loads(match.group(1))
        result: list[dict[str, Any]] = []
        for item in data.get("LivesList") or []:
            result.append(
                {
                    "source": "eastmoney_live",
                    "external_id": str(item.get("id") or item.get("newsid") or ""),
                    "title": strip_html(item.get("title"), 500),
                    "summary": strip_html(item.get("digest"), 1200),
                    "url": (item.get("url_unique") or item.get("url_w") or "")[:1000],
                    "published_at": parse_dt(item.get("showtime")),
                    "media": "东方财富",
                }
            )
        return result

    def _fetch_sina_live(self) -> list[dict[str, Any]]:
        response = _retry_request(
            self.session,
            SINA_LIVE_URL,
            headers={"Referer": "https://finance.sina.com.cn/7x24/"},
            attempts=2,
        )
        data = response.json()
        items = ((((data.get("result") or {}).get("data") or {}).get("feed") or {}).get("list")) or []
        result: list[dict[str, Any]] = []
        for item in items:
            text = strip_html(item.get("rich_text"), 1600)
            title = text.split("。")[0][:500] if text else ""
            ext = None
            try:
                ext = json.loads(item.get("ext") or "{}")
            except Exception:
                ext = {}
            url = (ext.get("docurl") if isinstance(ext, dict) else "") or item.get("docurl") or ""
            result.append(
                {
                    "source": "sina_live",
                    "external_id": str(item.get("id") or ""),
                    "title": title,
                    "summary": text,
                    "url": str(url)[:1000],
                    "published_at": parse_dt(item.get("create_time")),
                    "media": "新浪财经",
                }
            )
        return result

    def fetch_news(self) -> list[dict[str, Any]]:
        batches: list[dict[str, Any]] = []
        errors: list[str] = []
        fetchers = (
            ("东方财富-黄金", lambda: self._fetch_eastmoney_search("黄金", 20)),
            ("东方财富-金价", lambda: self._fetch_eastmoney_search("金价", 20)),
            ("东方财富-现货黄金", lambda: self._fetch_eastmoney_search("现货黄金", 20)),
            ("东方财富快讯", self._fetch_eastmoney_live),
            ("新浪快讯", self._fetch_sina_live),
        )
        for name, fetcher in fetchers:
            try:
                batches.extend(fetcher())
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
                log.warning("资讯源 %s 抓取失败：%s", name, exc)
        if not batches and errors:
            raise MarketDataError("；".join(errors))

        seen_titles: set[str] = set()
        selected: list[dict[str, Any]] = []
        for item in sorted(
            batches,
            key=lambda row: row.get("published_at") or datetime.min,
            reverse=True,
        ):
            title = (item.get("title") or "").strip()
            if len(title) < 6 or not item.get("external_id"):
                continue
            relevance = classify_relevance(title, item.get("summary") or "")
            if not relevance:
                continue
            title_key = news_title_key(title)
            if is_duplicate_news_title(title_key, seen_titles):
                continue
            seen_titles.add(title_key)
            sentiment = score_news(title, item.get("summary") or "")
            item.update(sentiment)
            item["title"] = title[:500]
            item["summary"] = (item.get("summary") or "")[:1200]
            item["published_at"] = item.get("published_at") or now_local()
            selected.append(item)
        return selected[:80]

    @staticmethod
    def save_news(db: Any, items: list[dict[str, Any]]) -> int:
        if not items:
            return 0
        now = now_local()
        payload = [
            (
                item["source"],
                item["external_id"][:96],
                item["title"],
                item.get("summary"),
                item.get("url"),
                item["published_at"],
                now,
                item["sentiment_score"],
                item["sentiment_label"],
                item["relevance"],
                item.get("keywords"),
            )
            for item in items
        ]
        db.executemany(
            """
            INSERT INTO gold_news
                (source, external_id, title, summary, url, published_at, fetched_at,
                 sentiment_score, sentiment_label, relevance, keywords)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                title = VALUES(title), summary = VALUES(summary), url = VALUES(url),
                published_at = VALUES(published_at), sentiment_score = VALUES(sentiment_score),
                sentiment_label = VALUES(sentiment_label), relevance = VALUES(relevance),
                keywords = VALUES(keywords)
            """,
            payload,
        )
        return len(payload)