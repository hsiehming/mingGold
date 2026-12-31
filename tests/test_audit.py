from __future__ import annotations

import unittest

import audit


class AuditLogTest(unittest.TestCase):
    def test_fingerprint_groups_dynamic_parts(self) -> None:
        first = audit.make_fingerprint(
            "warning",
            "market",
            "MarketDataError",
            "请求失败(1/2) https://example.com:1234 2026-12-31 09:00:00",
        )
        second = audit.make_fingerprint(
            "warning",
            "market",
            "MarketDataError",
            "请求失败(2/2) https://example.com:9876 2026-12-31 10:30:15",
        )
        self.assertEqual(first, second)
        self.assertEqual(len(first), 40)

    def test_fingerprint_separates_level_and_source(self) -> None:
        base = audit.make_fingerprint("warning", "market", "MarketDataError", "接口失败")
        self.assertNotEqual(
            base, audit.make_fingerprint("error", "market", "MarketDataError", "接口失败")
        )
        self.assertNotEqual(
            base, audit.make_fingerprint("warning", "news", "MarketDataError", "接口失败")
        )

    def test_normalize_message(self) -> None:
        normalized = audit.normalize_message(
            "2026-12-31 09:00:00 请求 3 次，耗时 12.5 秒，ID=deadbeef1234"
        )
        self.assertIn("<时间>", normalized)
        self.assertIn("请求 #", normalized)
        self.assertNotIn("deadbeef", normalized)

    def test_error_category(self) -> None:
        self.assertEqual(
            audit.classify_error("Connection aborted", "market", "ConnectionError"), "网络"
        )
        self.assertEqual(
            audit.classify_error("Access denied for user", "db", "OperationalError"),
            "数据库",
        )
        self.assertEqual(
            audit.classify_error("千帆调用失败", "ai_assistant", "AIClientError"), "AI"
        )
        self.assertEqual(audit.classify_error("test is not defined", "frontend"), "前端")
        self.assertEqual(
            audit.classify_error("未知参数 foo", "algorithm", "ValueError"), "算法"
        )
        self.assertEqual(audit.classify_error("意料之外的问题", "service"), "系统")

    def test_csv_export_has_bom_and_chinese_headers(self) -> None:
        text = audit._csv_report(
            "operations",
            [
                {
                    "occurred_at": "2026-12-31 09:00:00",
                    "category": "行情",
                    "action": "行情抓取",
                    "trigger": "auto",
                    "status": "success",
                    "duration_ms": 120,
                    "detail": "2 个品种",
                }
            ],
        )
        self.assertEqual(ord(text[0]), 0xFEFF)
        self.assertIn("时间,类别,操作,触发方式,结果,耗时(ms),详情", text)
        self.assertIn("行情抓取", text)

    def test_markdown_export_contains_traceback(self) -> None:
        text = audit._md_report(
            "errors",
            [
                {
                    "first_seen_at": "2026-12-31 09:00:00",
                    "last_seen_at": "2026-12-31 09:30:00",
                    "occurrences": 2,
                    "level": "error",
                    "category": "网络",
                    "source": "market",
                    "message": "接口失败",
                    "exception_type": "ConnectionError",
                    "status": "open",
                    "app_version": "1.4.0",
                    "note": None,
                    "context": {"path": "/api/refresh"},
                    "traceback": "ConnectionError: boom",
                }
            ],
            {"days": "all"},
        )
        self.assertIn("明金 MingGold 错误档案", text)
        self.assertIn("异常堆栈", text)
        self.assertIn("ConnectionError: boom", text)


if __name__ == "__main__":
    unittest.main()