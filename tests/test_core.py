from __future__ import annotations

import math
import unittest
from datetime import date, timedelta

from algorithm import derive_parameter_updates
from forecast import build_forecast, normalize_params
from intelligence import (
    classify_relevance,
    is_duplicate_news_title,
    news_title_key,
    score_news,
)


class NewsIntelligenceTest(unittest.TestCase):
    def test_relevance_requires_gold_context(self) -> None:
        self.assertEqual(classify_relevance("现货黄金突破3570美元/盎司"), "gold")
        self.assertEqual(classify_relevance("金价失守3600美元关口"), "gold")
        self.assertIsNone(classify_relevance("满城尽带黄金甲：一部电影的视觉美学"))
        self.assertIsNone(
            classify_relevance("有色/贵金属 | 锌价短期震荡偏强", "锌锭库存下降，下游需求回暖。")
        )

    def test_macro_news_needs_title_driver(self) -> None:
        self.assertEqual(
            classify_relevance("美联储利率决议前瞻：通胀与就业数据成焦点"),
            "macro",
        )
        self.assertIsNone(classify_relevance("权益市场结构性行情可期", "美联储加息进程尚未结束。"))

    def test_sentiment_direction(self) -> None:
        positive = score_news("现货黄金站上3570美元/盎司，日内上涨0.8%")
        negative = score_news("现货黄金持续跳水，失守3540美元")
        neutral = score_news("上金所：元旦期间维持黄金延期品种保证金比例不变")
        self.assertEqual(positive["sentiment_label"], "利好")
        self.assertEqual(negative["sentiment_label"], "利空")
        self.assertGreater(positive["sentiment_score"], 0)
        self.assertLess(negative["sentiment_score"], 0)
        self.assertEqual(neutral["sentiment_label"], "中性")

    def test_cross_source_title_dedupe(self) -> None:
        first = news_title_key("上金所：元旦期间维持现有黄金、白银延期品种的涨跌停板和保证金比例不变")
        second = news_title_key("上海黄金交易所：元旦期间维持现有黄金、白银延期品种涨跌停板和保证金比例不变")
        self.assertTrue(is_duplicate_news_title(second, {first}))
        other = news_title_key("国际金价突破每盎司3600美元")
        self.assertFalse(is_duplicate_news_title(other, {first}))


class ForecastTest(unittest.TestCase):
    def _rows(self) -> list[dict]:
        rows = []
        start = date(2026, 1, 5)
        for index in range(90):
            day = start + timedelta(days=index)
            close = 600 + index * 1.1 + math.sin(index / 4) * 2.2
            rows.append(
                {
                    "symbol": "AU9999",
                    "trade_date": day,
                    "open_price": close - 1,
                    "high_price": close + 2.5,
                    "low_price": close - 2.5,
                    "close_price": round(close, 2),
                    "volume": 100000 + index * 100,
                }
            )
        return rows

    def test_forecast_shape_and_ordering(self) -> None:
        result = build_forecast(self._rows(), horizon=15)
        self.assertEqual(len(result["points"]), 15)
        self.assertEqual(result["horizon"], 15)
        self.assertTrue(700 < result["target_price"] < 1000)
        for point in result["points"]:
            self.assertEqual(point["target_date"].weekday() < 5, True)
            self.assertLess(point["lower_bound"], point["predicted_price"])
            self.assertGreater(point["upper_bound"], point["predicted_price"])
        self.assertGreater(result["technical_score"], 0)
        self.assertIn("80%", result["summary"])

    def test_forecast_requires_enough_samples(self) -> None:
        with self.assertRaises(ValueError):
            build_forecast(self._rows()[:10])

    def test_adjustable_parameters_change_interval(self) -> None:
        base = build_forecast(self._rows(), horizon=15, model_version="1.3.0")
        wide = build_forecast(
            self._rows(),
            horizon=15,
            params={"uncertainty_scale": 1.8},
            model_version="1.3.1",
        )
        base_width = base["range_high"] - base["range_low"]
        wide_width = wide["range_high"] - wide["range_low"]
        self.assertGreater(wide_width, base_width)
        self.assertEqual(wide["model_version"], "1.3.1")
        self.assertIn("v1.3.1", wide["model"])

    def test_parameter_clamping_and_learning_policy(self) -> None:
        params = normalize_params({"uncertainty_scale": 99, "drift_bias": -99})
        self.assertEqual(params["uncertainty_scale"], 2.0)
        self.assertEqual(params["drift_bias"], -0.002)
        metrics = {
            "n": 100,
            "coverage_pct": 60.0,
            "direction_accuracy_pct": 40.0,
            "mean_error_pct": -1.5,
            "avg_day_index": 8.0,
            "reason_counts": {"区间内方向相反：短期动量与均值回归信号冲突": 45},
        }
        updated, reasons = derive_parameter_updates(
            {"uncertainty_scale": 1.0, "drift_bias": 0.0, "learning_rate": 0.2},
            metrics,
        )
        self.assertGreater(updated["uncertainty_scale"], 1.0)
        self.assertLess(updated["drift_bias"], 0.0)
        self.assertTrue(any("覆盖率" in reason for reason in reasons))


if __name__ == "__main__":
    unittest.main()