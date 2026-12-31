"""给已有 mingGold 数据库的所有字段回填 schema.sql 中的中文注释。

用法：
    python tools/backfill_column_comments.py --dry-run
    python tools/backfill_column_comments.py

建库时 schema.sql 已包含字段注释；本脚本用于给早期创建、尚无注释的库补齐。
只修改字段 COMMENT，不改变字段类型、默认值、索引和数据。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pymysql

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import DB_CONFIG  # noqa: E402


def parse_comments(schema_path: Path) -> dict[tuple[str, str], str]:
    sql_text = schema_path.read_text(encoding="utf-8")
    comments: dict[tuple[str, str], str] = {}
    for table_match in re.finditer(
        r"CREATE TABLE IF NOT EXISTS\s+`?(\w+)`?\s*\((.*?)\)\s*ENGINE\s*=",
        sql_text,
        re.S,
    ):
        table, body = table_match.group(1), table_match.group(2)
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            comment_match = re.search(r"COMMENT\s+'((?:[^']|'')*)'\s*$", line)
            if not comment_match:
                continue
            column = line.split(None, 1)[0].strip("`")
            comments[(table, column)] = comment_match.group(1).replace("''", "'")
    return comments


def quote(value: str) -> str:
    return "'" + pymysql.converters.escape_string(str(value)) + "'"


def build_ddl(columns: list[dict], comments: dict[tuple[str, str], str]) -> dict[str, list[str]]:
    by_table: dict[str, list[str]] = {}
    missing = []
    for row in columns:
        table = row["TABLE_NAME"]
        column = row["COLUMN_NAME"]
        comment = comments.get((table, column))
        if not comment:
            missing.append(f"{table}.{column}")
            continue

        column_type = row["COLUMN_TYPE"]
        base_type = column_type.split("(", 1)[0].lower()
        parts = [f"`{column}`", column_type]
        if row["CHARACTER_SET_NAME"]:
            parts.append(f"CHARACTER SET {row['CHARACTER_SET_NAME']}")
            parts.append(f"COLLATE {row['COLLATION_NAME']}")
        parts.append("NOT NULL" if row["IS_NULLABLE"] == "NO" else "NULL")

        default = row["COLUMN_DEFAULT"]
        if default is not None:
            numeric_types = {
                "decimal",
                "int",
                "bigint",
                "smallint",
                "tinyint",
                "mediumint",
                "float",
                "double",
            }
            parts.append(f"DEFAULT {default}" if base_type in numeric_types else f"DEFAULT {quote(default)}")
        elif row["IS_NULLABLE"] == "YES" and base_type not in {
            "text",
            "tinytext",
            "mediumtext",
            "longtext",
            "blob",
        }:
            parts.append("DEFAULT NULL")

        if "AUTO_INCREMENT" in (row["EXTRA"] or "").upper():
            parts.append("AUTO_INCREMENT")
        parts.append("COMMENT " + quote(comment))
        by_table.setdefault(table, []).append("  MODIFY COLUMN " + " ".join(parts))

    if missing:
        raise SystemExit("以下字段在 schema.sql 中缺少中文注释映射：" + "、".join(missing))
    return by_table


def main() -> None:
    parser = argparse.ArgumentParser(description="回填 mingGold 字段中文注释")
    parser.add_argument("--dry-run", action="store_true", help="只打印 SQL，不执行")
    args = parser.parse_args()

    comments = parse_comments(BASE_DIR / "schema.sql")
    kwargs = dict(DB_CONFIG)
    kwargs.pop("charset", None)
    conn = pymysql.connect(
        cursorclass=pymysql.cursors.DictCursor,
        charset="utf8mb4",
        autocommit=True,
        **kwargs,
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT,
                   EXTRA, CHARACTER_SET_NAME, COLLATION_NAME
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s
            ORDER BY TABLE_NAME, ORDINAL_POSITION
            """,
            (DB_CONFIG["database"],),
        )
        columns = list(cur.fetchall())
        by_table = build_ddl(columns, comments)
        print(f"共 {len(columns)} 个字段，分布 {len(by_table)} 张表")
        if args.dry_run:
            table = sorted(by_table)[0]
            print(f"\n-- {table}（示例）")
            print("ALTER TABLE `" + table + "`\n" + ",\n".join(by_table[table]) + ";")
            return

        for table, clauses in by_table.items():
            cur.execute(f"ALTER TABLE `{table}`\n" + ",\n".join(clauses))
            print(f"  [OK] {table}: {len(clauses)} 个字段")

        cur.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN COLUMN_COMMENT = '' THEN 1 ELSE 0 END) AS missing
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s
            """,
            (DB_CONFIG["database"],),
        )
        result = cur.fetchone()
        print(f"完成：{result['total']} 个字段，无注释字段 {result['missing']} 个")


if __name__ == "__main__":
    main()