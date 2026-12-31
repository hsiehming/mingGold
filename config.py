"""MingGold 配置。"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

DB_CONFIG = {
    "host": os.getenv("MINGGOLD_DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("MINGGOLD_DB_PORT", "3306")),
    "user": os.getenv("MINGGOLD_DB_USER", "root"),
    "password": os.getenv("MINGGOLD_DB_PASSWORD", ""),
    "database": os.getenv("MINGGOLD_DB_NAME", "mingGold"),
    "charset": "utf8mb4",
    "connect_timeout": 8,
}

APP_HOST = os.getenv("MINGGOLD_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("MINGGOLD_PORT", "5000"))
OPEN_BROWSER = os.getenv("MINGGOLD_OPEN_BROWSER", "0").strip() == "1"

# 软件版本，写入使用日志与错误档案，便于升级后对照问题
APP_VERSION = "1.4.0"

# 使用日志与错误档案保留天数（由每日维护任务自动清理）
OPERATION_LOG_RETENTION_DAYS = int(os.getenv("MINGGOLD_OP_LOG_DAYS", "180"))
ERROR_LOG_RETENTION_DAYS = int(os.getenv("MINGGOLD_ERROR_LOG_DAYS", "365"))

PRIMARY_SYMBOL = "AU9999"
PRIMARY_NAME = "黄金9999"
PRIMARY_CURRENCY = "CNY"
PRIMARY_UNIT = "元/克"

FORECAST_HORIZON = int(os.getenv("MINGGOLD_FORECAST_DAYS", "15"))

# 调度时间（Asia/Shanghai）
PRICE_SYNC_MINUTE = 2          # 每小时第 2 分钟抓取一次行情
NEWS_SYNC_MINUTES = 15         # 每 15 分钟抓取一次资讯
MAINTENANCE_HOUR = 3           # 每天 03:20 自动清理过期数据
MAINTENANCE_MINUTE = 20
SIM_TRADING_HOUR = 15          # 交易日 15:10 执行模拟交易
SIM_TRADING_MINUTE = 10

HTTP_TIMEOUT = 12
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

DISCLAIMER = "本系统输出由量化模型与公开资讯自动生成，仅供研究学习，不构成任何投资建议。市场有风险，决策需谨慎。"