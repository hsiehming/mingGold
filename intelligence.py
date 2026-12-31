"""资讯情绪识别与 AI 综合研判。

采用本地可解释的词权重模型，不调用外部大模型：
1. 过滤出与黄金直接相关、或与黄金宏观驱动强相关的资讯；
2. 结合否定词、标题/正文权重和时效衰减，得到 [-1, 1] 情绪分；
3. 将技术面、消息面与预测路径合成为研究建议。
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from config import DISCLAIMER, PRIMARY_NAME, PRIMARY_SYMBOL
from indicators import compute_indicators, technical_score
from utils import now_local, safe_float

GOLD_SPECIFIC_TERMS = (
    "黄金",
    "金价",
    "现货金",
    "伦敦金",
    "沪金",
    "COMEX",
    "金条",
    "金币",
    "金饰",
    "黄金ETF",
    "金矿",
    "央行购金",
    "黄金储备",
    "上金所",
    "黄金T+D",
    "黄金延期",
    "金市",
    "金银",
    "现货黄金",
    "国际金价",
    "黄金价格",
    "黄金期货",
)
GOLD_TERMS = (
    "黄金",
    "金价",
    "现货金",
    "伦敦金",
    "沪金",
    "COMEX",
    "贵金属",
    "金条",
    "金币",
    "金饰",
    "黄金ETF",
    "金矿",
    "央行购金",
    "黄金储备",
    "上金所",
    "上海黄金交易所",
    "黄金T+D",
    "黄金延期",
    "金市",
    "金银",
    "现货黄金",
    "国际金价",
    "黄金价格",
    "黄金期货",
)
STRONG_GOLD_TITLE_TERMS = (
    "金价",
    "现货黄金",
    "黄金价格",
    "国际金价",
    "黄金期货",
    "黄金现货",
    "黄金ETF",
    "黄金股",
    "沪金",
    "伦敦金",
    "COMEX",
    "贵金属",
    "黄金储备",
    "央行购金",
    "上金所",
    "上海黄金交易所",
    "黄金T+D",
    "黄金延期",
    "金条",
    "金饰",
    "金市",
    "金银",
    "黄金资产",
    "黄金市场",
    "黄金9999",
    "Au99.99",
    "白银",
)
INCIDENTAL_GOLD_PATTERNS = (
    "黄金时代",
    "黄金周",
    "黄金甲",
    "黄金时间",
    "黄金比例",
    "黄金地段",
    "黄金档",
    "黄金分割",
)
FINANCIAL_CONTEXT_TERMS = (
    "美元",
    "盎司",
    "元/克",
    "价格",
    "上涨",
    "下跌",
    "涨",
    "跌",
    "期货",
    "现货",
    "ETF",
    "央行",
    "美联储",
    "避险",
    "投资",
    "储备",
    "板块",
    "金店",
    "首饰",
    "矿",
    "贵金属",
    "白银",
    "COMEX",
    "伦敦金",
    "沪金",
)
STRONG_MACRO_TERMS = (
    "美联储",
    "货币政策",
    "降息",
    "加息",
    "美元指数",
    "美债收益率",
    "国债收益率",
    "通胀",
    "CPI",
    "PCE",
    "非农",
    "地缘",
    "避险",
    "央行",
    "关税",
    "利率决议",
    "联邦基金利率",
    "俄乌",
    "中东",
)
CORE_MACRO_TITLE_TERMS = (
    "美联储",
    "美元指数",
    "美债收益率",
    "国债收益率",
    "通胀",
    "CPI",
    "PCE",
    "非农",
    "地缘",
    "央行",
    "利率决议",
    "俄乌",
    "中东",
)

# 正负权重均为“对金价”的方向
BULLISH: dict[str, float] = {
    "金价上涨": 2.0,
    "黄金上涨": 2.0,
    "大涨": 1.5,
    "飙升": 1.7,
    "拉升": 1.05,
    "冲上": 0.9,
    "站上": 0.8,
    "拉涨": 0.85,
    "急升": 0.85,
    "上涨": 0.65,
    "走高": 1.0,
    "涨势": 0.65,
    "涨超": 1.1,
    "反弹": 0.75,
    "历史新高": 1.45,
    "增持黄金": 1.2,
    "利多": 0.9,
    "创新高": 1.7,
    "新高": 1.1,
    "突破": 0.95,
    "避险": 1.25,
    "地缘": 0.65,
    "冲突": 0.95,
    "战争": 1.0,
    "紧张": 0.65,
    "制裁": 0.6,
    "关税": 0.65,
    "危机": 0.95,
    "不确定性": 0.75,
    "降息": 1.25,
    "宽松": 0.85,
    "鸽派": 0.95,
    "衰退": 0.75,
    "经济放缓": 0.65,
    "滞胀": 0.95,
    "美元走弱": 1.25,
    "美元下跌": 1.2,
    "美元指数走低": 1.2,
    "收益率下降": 0.8,
    "央行购金": 1.55,
    "增持": 1.05,
    "净买入": 0.95,
    "资金流入": 0.85,
    "看多": 0.95,
    "上调目标价": 0.85,
    "加息预期降温": 0.9,
}
BEARISH: dict[str, float] = {
    "金价下跌": 2.0,
    "黄金下跌": 2.0,
    "大跌": 1.5,
    "跳水": 1.45,
    "暴跌": 1.7,
    "重挫": 1.35,
    "回落": 0.7,
    "下调": 0.55,
    "跌了": 0.5,
    "走低": 1.0,
    "下探": 0.85,
    "失守": 1.0,
    "承压": 0.7,
    "偏弱": 0.55,
    "疲软": 0.55,
    "下跌": 0.65,
    "跌超": 1.0,
    "跌幅扩大": 1.1,
    "创新低": 1.6,
    "新低": 1.0,
    "跌破": 1.05,
    "利空": 0.9,
    "加息": 1.2,
    "紧缩": 0.95,
    "鹰派": 1.05,
    "美元走强": 1.2,
    "美元上涨": 1.15,
    "美元指数走高": 1.2,
    "收益率上升": 0.8,
    "强劲": 0.55,
    "停火": 0.95,
    "和平协议": 1.0,
    "缓和": 0.85,
    "风险偏好": 0.65,
    "抛售": 1.15,
    "减持": 0.95,
    "资金流出": 0.85,
    "净卖出": 0.95,
    "看空": 0.95,
    "下调目标价": 0.85,
    "不降息": 1.15,
    "暂停降息": 0.9,
    "降息预期降温": 1.05,
}
NEGATIONS = ("不", "未", "无", "难", "否认", "并非", "没有", "尚未")


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms)


def _distinct_hits(text: str, terms: tuple[str, ...]) -> list[str]:
    lowered = text.lower()
    return [term for term in terms if term.lower() in lowered]


def classify_relevance(title: str, summary: str = "") -> str | None:
    """优先保留标题中明确指向金价的资讯，避免 ETF 广告、比喻用法和泛财经噪音。"""
    title = title or ""
    summary = summary or ""
    title_strong = _distinct_hits(title, STRONG_GOLD_TITLE_TERMS)
    if title_strong:
        # “贵金属 / 白银”单独出现时可能是在讲铜锌等其它品种，需有黄金特定词佐证
        if set(title_strong) <= {"贵金属", "白银"} and not _contains_any(
            title, GOLD_SPECIFIC_TERMS
        ):
            return None
        return "gold"
    other_gold_terms = tuple(term for term in GOLD_TERMS if term != "黄金")
    if _contains_any(title, other_gold_terms):
        return "gold"
    if "黄金" in title:
        incidental = any(pattern in title for pattern in INCIDENTAL_GOLD_PATTERNS)
        if not incidental and _contains_any(title, FINANCIAL_CONTEXT_TERMS):
            return "gold"

    # 纯宏观资讯必须出现在标题中，且至少有两个宏观驱动词，防止泛泛而谈的内容混入
    title_macro = _distinct_hits(title, CORE_MACRO_TITLE_TERMS)
    all_macro = _distinct_hits(f"{title} {summary}", STRONG_MACRO_TERMS)
    if title_macro and len(all_macro) >= 2:
        return "macro"
    return None


def _lexicon_score(text: str, lexicon: dict[str, float], multiplier: float) -> tuple[float, list[str]]:
    """长词优先匹配，避免“金价上涨”与“上涨”重复计分。"""
    score = 0.0
    keywords: list[str] = []
    remaining = text or ""
    for term in sorted(lexicon, key=len, reverse=True):
        positions = [m.start() for m in re.finditer(re.escape(term), remaining)]
        if not positions:
            continue
        for position in positions[:2]:
            weight = lexicon[term]
            prefix = remaining[max(0, position - 4) : position]
            negated = any(neg in prefix for neg in NEGATIONS)
            direction = -1.0 if negated else 1.0
            score += weight * direction * multiplier
            keywords.append(term if not negated else f"非{term}")
        # 将已匹配的长词替换掉，防止其中包含的短词再次计分
        remaining = remaining.replace(term, "　")
    return score, keywords


PERCENT_MOVE = re.compile(r"(?<![上超近大])(涨|跌)(?:幅)?\s*(\d+(?:\.\d+)?)\s*%")


def _percent_move_score(text: str, multiplier: float) -> tuple[float, float, list[str]]:
    bullish = 0.0
    bearish = 0.0
    keywords: list[str] = []
    for index, match in enumerate(PERCENT_MOVE.finditer(text)):
        if index >= 2:
            break
        direction, value = match.group(1), match.group(2)
        if direction == "涨":
            bullish += 0.85 * multiplier
        else:
            bearish += 0.85 * multiplier
        keywords.append(f"{direction}{value}%")
    return bullish, bearish, keywords


def score_news(title: str, summary: str = "") -> dict[str, Any]:
    title = title or ""
    summary = summary or ""
    relevance = classify_relevance(title, summary) or "gold"

    bull_title, kw1 = _lexicon_score(title, BULLISH, 1.35)
    bear_title, kw2 = _lexicon_score(title, BEARISH, 1.35)
    bull_body, kw3 = _lexicon_score(summary, BULLISH, 0.55)
    bear_body, kw4 = _lexicon_score(summary, BEARISH, 0.55)
    title_pct_bull, title_pct_bear, kw5 = _percent_move_score(title, 1.35)
    body_pct_bull, body_pct_bear, kw6 = _percent_move_score(summary, 0.55)

    bull = bull_title + bull_body + title_pct_bull + body_pct_bull
    bear = bear_title + bear_body + title_pct_bear + body_pct_bear
    raw = (bull - bear) / max(2.2, bull + bear + 1.6)
    score = max(-1.0, min(1.0, raw))
    if score >= 0.12:
        label = "利好"
    elif score <= -0.12:
        label = "利空"
    else:
        label = "中性"

    keywords: list[str] = []
    for keyword in kw1 + kw2 + kw3 + kw4 + kw5 + kw6:
        if keyword not in keywords:
            keywords.append(keyword)
    return {
        "sentiment_score": round(score, 3),
        "sentiment_label": label,
        "relevance": relevance,
        "keywords": " / ".join(keywords[:6]),
        "bullish_hits": round(bull, 3),
        "bearish_hits": round(bear, 3),
    }


def normalize_news_title(title: Any) -> str:
    return re.sub(r"[\s“”\"'【】\[\]（）()：:，,。.!！?？·—-]", "", str(title or ""))[:72]


def news_title_key(title: Any) -> str:
    """跨来源去重键：统一交易所简称，忽略语气助词，并取标题前 40 个有效字符。"""
    canonical = str(title or "").replace("上海黄金交易所", "上金所").replace("上海金交所", "上金所")
    normalized = normalize_news_title(canonical)
    normalized = normalized.replace("的", "").replace("了", "")
    return normalized[:40]


def is_duplicate_news_title(title_key: str, seen_keys: set[str]) -> bool:
    for existing in seen_keys:
        if not existing or not title_key:
            continue
        if title_key == existing:
            return True
        if min(len(title_key), len(existing)) >= 14 and (
            title_key.startswith(existing) or existing.startswith(title_key)
        ):
            return True
        if (
            min(len(title_key), len(existing)) >= 18
            and SequenceMatcher(None, title_key, existing).ratio() >= 0.9
        ):
            return True
    return False


def aggregate_news_sentiment(news_rows: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
    now = now or now_local()
    weighted_sum = 0.0
    weight_total = 0.0
    used = 0
    positive = 0
    negative = 0
    seen_titles: set[str] = set()
    for row in news_rows:
        published = row.get("published_at")
        if not isinstance(published, datetime):
            continue
        age_hours = max(0.0, (now - published).total_seconds() / 3600)
        if age_hours > 72:
            continue
        title_key = news_title_key(row.get("title"))
        if title_key and is_duplicate_news_title(title_key, seen_titles):
            continue
        if title_key:
            seen_titles.add(title_key)
        recency = math.exp(-age_hours / 36.0)
        relevance_weight = 1.0 if row.get("relevance") == "gold" else 0.6
        weight = recency * relevance_weight
        weighted_sum += float(row.get("sentiment_score") or 0) * weight
        weight_total += weight
        used += 1
        if row.get("sentiment_label") == "利好":
            positive += 1
        elif row.get("sentiment_label") == "利空":
            negative += 1
    score = weighted_sum / weight_total if weight_total else 0.0
    score_100 = round(score * 100, 1)
    if score >= 0.12:
        label = "情绪偏多"
    elif score <= -0.12:
        label = "情绪偏空"
    else:
        label = "情绪中性"
    return {
        "score": score_100,
        "label": label,
        "sample_size": used,
        "positive": positive,
        "negative": negative,
    }


def _stance(score: float, forecast_change: float) -> str:
    if score >= 42:
        return "强势偏多"
    if score >= 18:
        return "偏多"
    if score >= 5:
        return "谨慎偏多"
    if score > -5:
        return "中性"
    if score > -18:
        return "谨慎偏空"
    if score > -42:
        return "偏空"
    return "强势偏空"


def _format_level(value: Any) -> str:
    number = safe_float(value)
    return f"{number:.2f}" if number is not None else "--"


def build_analysis(
    daily_rows: list[dict[str, Any]],
    news_rows: list[dict[str, Any]],
    forecast: dict[str, Any] | None,
    symbol: str = PRIMARY_SYMBOL,
    name: str = PRIMARY_NAME,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or now_local()
    indicators = compute_indicators(daily_rows)
    metrics = indicators["metrics"]
    tech = technical_score(metrics)
    news_sentiment = aggregate_news_sentiment(news_rows, generated_at)
    news = news_sentiment["score"]

    forecast_change = float(forecast.get("change_pct") or 0) if forecast else 0.0
    forecast_bias = max(-22.0, min(22.0, forecast_change * 5.5))
    composite = round(max(-100.0, min(100.0, 0.58 * tech + 0.27 * news + 0.15 * forecast_bias)), 1)
    stance = _stance(composite, forecast_change)
    price = safe_float(metrics.get("price")) or 0.0
    ma20 = safe_float(metrics.get("ma20"))
    ma50 = safe_float(metrics.get("ma50"))
    rsi = safe_float(metrics.get("rsi14"))
    momentum20 = safe_float(metrics.get("momentum20"))
    support = safe_float(metrics.get("low20"))
    resistance = safe_float(metrics.get("high20"))

    trend_text = "站上" if ma20 and price >= ma20 else "位于"
    ma_text = (
        f"现价 {price:.2f} {('元/克' if symbol == PRIMARY_SYMBOL else '美元/盎司')}，"
        f"{trend_text} 20 日均线 {_format_level(ma20)}，"
        f"50 日均线 {_format_level(ma50)}，"
        f"20 日动量 {momentum20:+.2f}% 。"
        if ma20 and momentum20 is not None
        else f"现价 {price:.2f}，均线样本仍在积累。"
    )
    if rsi is not None:
        rsi_state = "超买区" if rsi >= 70 else "超卖区" if rsi <= 30 else "中性区"
        ma_text += f"RSI(14) 为 {rsi:.1f}，处于{rsi_state}。"

    news_text = (
        f"近 72 小时采集 {news_sentiment['sample_size']} 条有效情报，"
        f"情绪读数 {news:+.1f}（{news_sentiment['label']}），"
        f"利好 {news_sentiment['positive']} 条 / 利空 {news_sentiment['negative']} 条。"
    )

    if forecast:
        forecast_text = (
            f"模型预测未来 {forecast['horizon']} 个交易日中枢 {forecast['target_price']:.2f}，"
            f"方向{forecast['direction']}（{forecast_change:+.2f}%），"
            f"80% 区间 {forecast['range_low']:.2f}–{forecast['range_high']:.2f}。"
        )
    else:
        forecast_text = "预测模型将在积累足够日线后生成路径。"

    summary = f"{ma_text} {news_text} {forecast_text}"

    if composite >= 18:
        recommendation = (
            f"趋势与消息面共振偏多。可重点观察 {_format_level(ma20)} 一带的支撑质量，"
            f"上方关注近 20 日高点 {_format_level(resistance)} 的突破情况。"
            "若出现放量冲高后回落、RSI 进入超买区，应避免追高，采用分批与预设风险预算的方式参与。"
        )
    elif composite <= -18:
        recommendation = (
            f"短线趋势与情绪偏空。现价若持续运行在 {_format_level(ma20)} 下方，"
            "建议以观察和等待企稳为主，关注前期低点附近的承接力度；"
            "不宜在下跌加速阶段盲目抄底，若持有仓位应预先设定可承受的回撤边界。"
        )
    elif composite >= 5:
        recommendation = (
            f"信号略偏多但确认度一般。可等待价格站稳 {_format_level(ma20)} 且 MACD 动能转正后，"
            "再评估顺势机会；当前更适合小仓位跟踪，避免把短线反弹当成趋势反转。"
        )
    elif composite <= -5:
        recommendation = (
            f"信号略偏空。关注 {_format_level(ma20)} 的压力与 {_format_level(support)} 的支撑，"
            "在区间未有效突破前保持耐心，优先控制仓位和回撤，而不是频繁猜底。"
        )
    else:
        recommendation = (
            f"多空信号交织，价格处于 {_format_level(support)}–{_format_level(resistance)} 的观察区间。"
            "建议等待方向选择，减少无效交易；若必须参与，可用更小仓位并严格执行止损纪律。"
        )
    recommendation += " " + DISCLAIMER

    highlights = [
        f"技术面：{trend_text} MA20，MA5 {'高于' if (safe_float(metrics.get('ma5')) or 0) > (ma20 or 0) else '低于'} MA20，"
        f"MACD 柱值 {_format_level(metrics.get('macd_hist'))}。",
        f"动量与波动：20 日涨跌 {momentum20:+.2f}%，20 日年化波动率 {_format_level(metrics.get('volatility20'))}% 。"
        if momentum20 is not None
        else "动量与波动：样本积累中。",
        f"消息面：{news_text}",
        (
            f"预测面：15 个交易日目标中枢 {forecast['target_price']:.2f}，"
            f"区间宽度约 {((forecast['range_high'] - forecast['range_low']) / forecast['target_price'] * 100):.1f}% 。"
            if forecast
            else "预测面：等待模型生成。"
        ),
    ]

    risks = [
        "美联储政策路径、美元指数与美债收益率是金价的核心外部变量，突发转鹰可能快速压制价格。",
        "地缘冲突与避险情绪具有脉冲性，消息驱动行情可能迅速反向，追涨杀跌风险较高。",
        "模型基于历史统计规律，无法预知突发政策、流动性冲击或极端事件，预测区间不代表价格上限/下限。",
        DISCLAIMER,
    ]

    return {
        "symbol": symbol,
        "name": name,
        "generated_at": generated_at,
        "price": round(price, 2),
        "technical_score": tech,
        "news_score": news,
        "composite_score": composite,
        "stance": stance,
        "summary": summary,
        "recommendation": recommendation,
        "highlights": highlights,
        "risks": risks,
        "news_sentiment": news_sentiment,
        "forecast_change": forecast_change,
        "metrics": metrics,
        "model": (forecast or {}).get("model", "MingGold Quant Ensemble"),
    }