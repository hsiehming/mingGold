-- MingGold 数据库结构（MySQL 5.7+）
-- 应用启动时会自动创建 mingGold 数据库并执行本文件中的建表语句。
-- 所有字段均带中文注释，便于数据库维护与二次开发。

CREATE TABLE IF NOT EXISTS gold_quotes (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金 / XAU 伦敦金）',
    name VARCHAR(64) NOT NULL COMMENT '品种中文名称',
    source VARCHAR(32) NOT NULL COMMENT '数据来源（sina/eastmoney/gold-api）',
    price DECIMAL(14, 4) NOT NULL COMMENT '最新成交价',
    prev_close DECIMAL(14, 4) DEFAULT NULL COMMENT '上一交易日收盘价',
    open_price DECIMAL(14, 4) DEFAULT NULL COMMENT '当日开盘价',
    high_price DECIMAL(14, 4) DEFAULT NULL COMMENT '当日最高价',
    low_price DECIMAL(14, 4) DEFAULT NULL COMMENT '当日最低价',
    change_pct DECIMAL(10, 4) DEFAULT NULL COMMENT '当日涨跌幅（%）',
    currency VARCHAR(8) NOT NULL COMMENT '计价币种（CNY/USD）',
    unit VARCHAR(24) NOT NULL COMMENT '计价单位（元/克、美元/盎司）',
    quote_time DATETIME NOT NULL COMMENT '行情源报价时间',
    collected_at DATETIME NOT NULL COMMENT '本地采集时间',
    raw_text TEXT COMMENT '原始行情响应文本',
    PRIMARY KEY (id),
    UNIQUE KEY uk_quote_symbol_time (symbol, quote_time),
    KEY idx_quote_time (quote_time)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '实时行情快照';

CREATE TABLE IF NOT EXISTS gold_daily (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金 / XAU 伦敦金）',
    name VARCHAR(64) NOT NULL COMMENT '品种中文名称',
    source VARCHAR(32) NOT NULL COMMENT '数据来源（eastmoney/sina_au0/sina_spot）',
    trade_date DATE NOT NULL COMMENT '交易日期',
    open_price DECIMAL(14, 4) NOT NULL COMMENT '开盘价',
    high_price DECIMAL(14, 4) NOT NULL COMMENT '最高价',
    low_price DECIMAL(14, 4) NOT NULL COMMENT '最低价',
    close_price DECIMAL(14, 4) NOT NULL COMMENT '收盘价（当日动态更新为最新价）',
    prev_close DECIMAL(14, 4) DEFAULT NULL COMMENT '前一交易日收盘价',
    change_pct DECIMAL(10, 4) DEFAULT NULL COMMENT '日涨跌幅（%）',
    volume DECIMAL(22, 2) DEFAULT NULL COMMENT '成交量',
    currency VARCHAR(8) NOT NULL COMMENT '计价币种（CNY/USD）',
    unit VARCHAR(24) NOT NULL COMMENT '计价单位（元/克、美元/盎司）',
    updated_at DATETIME NOT NULL COMMENT '记录更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_daily_symbol_date (symbol, trade_date),
    KEY idx_daily_date (trade_date)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '黄金日线行情';

CREATE TABLE IF NOT EXISTS gold_hourly (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金）',
    source VARCHAR(32) NOT NULL COMMENT '数据来源（eastmoney/sina_au0）',
    candle_time DATETIME NOT NULL COMMENT '小时K线开始时间',
    open_price DECIMAL(14, 4) NOT NULL COMMENT '小时开盘价',
    high_price DECIMAL(14, 4) NOT NULL COMMENT '小时最高价',
    low_price DECIMAL(14, 4) NOT NULL COMMENT '小时最低价',
    close_price DECIMAL(14, 4) NOT NULL COMMENT '小时收盘价',
    volume DECIMAL(22, 2) DEFAULT NULL COMMENT '小时成交量',
    updated_at DATETIME NOT NULL COMMENT '记录更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_hourly_symbol_time (symbol, candle_time),
    KEY idx_hourly_time (candle_time)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '黄金小时线行情';

CREATE TABLE IF NOT EXISTS gold_news (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    source VARCHAR(32) NOT NULL COMMENT '资讯来源（东方财富/新浪财经等）',
    external_id VARCHAR(96) NOT NULL COMMENT '来源方资讯ID，用于去重',
    title VARCHAR(500) NOT NULL COMMENT '资讯标题',
    summary TEXT COMMENT '资讯摘要或正文节选',
    url VARCHAR(1024) DEFAULT NULL COMMENT '原文链接',
    published_at DATETIME NOT NULL COMMENT '资讯发布时间',
    fetched_at DATETIME NOT NULL COMMENT '本地抓取时间',
    sentiment_score DECIMAL(6, 3) NOT NULL DEFAULT 0.000 COMMENT '情绪分（-1利空 ～ +1利好）',
    sentiment_label VARCHAR(12) NOT NULL DEFAULT '中性' COMMENT '情绪标签（利好/中性/利空）',
    relevance VARCHAR(12) NOT NULL DEFAULT 'gold' COMMENT '相关性（gold黄金相关/macro宏观驱动）',
    keywords VARCHAR(255) DEFAULT NULL COMMENT '命中的情绪关键词',
    PRIMARY KEY (id),
    UNIQUE KEY uk_news_source_ext (source, external_id),
    KEY idx_news_published (published_at),
    KEY idx_news_relevance (relevance)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '黄金相关资讯及情绪评分';

CREATE TABLE IF NOT EXISTS forecast_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金）',
    run_date DATE NOT NULL COMMENT '预测快照日期（按交易日保留每日一份）',
    run_type VARCHAR(12) NOT NULL DEFAULT 'live' COMMENT '预测类型（live实盘留档/backtest历史回测）',
    generated_at DATETIME NOT NULL COMMENT '预测生成时间',
    base_date DATE NOT NULL COMMENT '预测基准交易日',
    base_price DECIMAL(14, 4) NOT NULL COMMENT '预测基准价格',
    horizon TINYINT UNSIGNED NOT NULL COMMENT '预测交易日数量',
    algorithm_version_id BIGINT UNSIGNED DEFAULT NULL COMMENT '算法版本ID（algorithm_versions.id）',
    model VARCHAR(64) NOT NULL COMMENT '模型名称',
    model_version VARCHAR(32) NOT NULL COMMENT '模型版本号',
    confidence DECIMAL(5, 2) NOT NULL DEFAULT 80.00 COMMENT '置信度（%）',
    parameters TEXT COMMENT '生成预测时的算法参数（JSON）',
    features TEXT COMMENT '生成预测时的特征快照（JSON）',
    summary TEXT COMMENT '本次预测摘要',
    created_at DATETIME NOT NULL COMMENT '首次留档时间',
    updated_at DATETIME NOT NULL COMMENT '最近更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_forecast_run_date (symbol, run_date, run_type),
    KEY idx_forecast_run_generated (generated_at),
    KEY idx_forecast_run_type (run_type)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI 预测批次（每日留档，可追溯）';

CREATE TABLE IF NOT EXISTS gold_forecasts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    run_id BIGINT UNSIGNED DEFAULT NULL COMMENT '所属预测批次ID（forecast_runs.id）',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金）',
    model VARCHAR(64) NOT NULL COMMENT '预测模型名称及版本',
    generated_at DATETIME NOT NULL COMMENT '预测生成时间',
    target_date DATE NOT NULL COMMENT '预测目标交易日',
    day_index TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '未来第N个交易日',
    predicted_price DECIMAL(14, 4) NOT NULL COMMENT '预测中枢价格',
    lower_bound DECIMAL(14, 4) NOT NULL COMMENT '80%置信区间下界',
    upper_bound DECIMAL(14, 4) NOT NULL COMMENT '80%置信区间上界',
    confidence DECIMAL(5, 2) NOT NULL DEFAULT 80.00 COMMENT '置信度（%）',
    currency VARCHAR(8) NOT NULL COMMENT '计价币种',
    unit VARCHAR(24) NOT NULL COMMENT '计价单位',
    PRIMARY KEY (id),
    KEY idx_forecast_symbol_time (symbol, generated_at),
    KEY idx_forecast_target (target_date),
    KEY idx_forecast_run (run_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI 预测点（按批次留存，可追溯）';

CREATE TABLE IF NOT EXISTS forecast_evaluations (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    run_id BIGINT UNSIGNED NOT NULL COMMENT '预测批次ID（forecast_runs.id）',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码',
    target_date DATE NOT NULL COMMENT '预测目标交易日',
    actual_date DATE DEFAULT NULL COMMENT '实际验证交易日（遇节假日顺延）',
    day_index TINYINT UNSIGNED NOT NULL COMMENT '未来第N个交易日',
    base_price DECIMAL(14, 4) NOT NULL COMMENT '预测时基准价',
    predicted_price DECIMAL(14, 4) NOT NULL COMMENT '预测中枢价',
    actual_price DECIMAL(14, 4) NOT NULL COMMENT '实际收盘价',
    lower_bound DECIMAL(14, 4) NOT NULL COMMENT '预测区间下界',
    upper_bound DECIMAL(14, 4) NOT NULL COMMENT '预测区间上界',
    error_amount DECIMAL(14, 4) NOT NULL COMMENT '实际值减预测值',
    error_pct DECIMAL(10, 4) NOT NULL COMMENT '预测误差百分比（%）',
    abs_error DECIMAL(14, 4) NOT NULL COMMENT '绝对误差',
    within_interval TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '实际值是否落在预测区间（1是/0否）',
    direction_correct TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '涨跌方向是否正确（1是/0否）',
    error_reason VARCHAR(255) DEFAULT NULL COMMENT '预测异常原因归类',
    diagnostics TEXT COMMENT '误差诊断明细（JSON）',
    evaluated_at DATETIME NOT NULL COMMENT '验证计算时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_eval_run_target (run_id, target_date),
    KEY idx_eval_target (target_date),
    KEY idx_eval_symbol (symbol)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '预测准确度验证与异常归因';

CREATE TABLE IF NOT EXISTS algorithm_versions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    version VARCHAR(32) NOT NULL COMMENT '算法版本号（如 v1.3.1）',
    created_at DATETIME NOT NULL COMMENT '版本创建时间',
    source VARCHAR(16) NOT NULL COMMENT '版本来源（initial初始/manual手工/learned自学习/portfolio组合复盘/ai对话）',
    params TEXT NOT NULL COMMENT '算法参数（JSON）',
    metrics TEXT COMMENT '生成或升级时的验证指标（JSON）',
    change_reason TEXT COMMENT '参数变更原因与误差归因',
    is_active TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '是否当前启用（1是/0否）',
    PRIMARY KEY (id),
    UNIQUE KEY uk_algorithm_version (version),
    KEY idx_algorithm_active (is_active)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '本地预测算法版本与参数留存';

CREATE TABLE IF NOT EXISTS gold_analysis (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    symbol VARCHAR(16) NOT NULL COMMENT '品种代码（AU9999 沪金）',
    generated_at DATETIME NOT NULL COMMENT '研判生成时间',
    price DECIMAL(14, 4) NOT NULL COMMENT '研判时最新价格',
    technical_score DECIMAL(6, 2) NOT NULL COMMENT '技术面评分（-100 ～ +100）',
    news_score DECIMAL(6, 2) NOT NULL COMMENT '消息面情绪评分（-100 ～ +100）',
    composite_score DECIMAL(6, 2) NOT NULL COMMENT '综合评分（-100 ～ +100）',
    stance VARCHAR(16) NOT NULL COMMENT '研判结论（如偏多/中性/偏空）',
    summary TEXT NOT NULL COMMENT '研判摘要',
    recommendation TEXT NOT NULL COMMENT '研究建议',
    highlights TEXT COMMENT '关键观察（JSON数组文本）',
    risks TEXT COMMENT '风险提示（JSON数组文本）',
    model VARCHAR(64) NOT NULL COMMENT '研判模型名称及版本',
    PRIMARY KEY (id),
    KEY idx_analysis_symbol_time (symbol, generated_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI 综合研判报告';

CREATE TABLE IF NOT EXISTS task_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    task_type VARCHAR(32) NOT NULL COMMENT '任务类型（prices行情/news资讯/analysis研判/maintenance维护）',
    started_at DATETIME NOT NULL COMMENT '任务开始时间',
    finished_at DATETIME DEFAULT NULL COMMENT '任务结束时间',
    status VARCHAR(16) NOT NULL COMMENT '执行状态（running执行中/success成功/error失败/interrupted中断）',
    item_count INT NOT NULL DEFAULT 0 COMMENT '本次处理或入库的数据条数',
    message VARCHAR(1000) DEFAULT NULL COMMENT '执行结果说明或错误信息',
    PRIMARY KEY (id),
    KEY idx_task_started (started_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '采集任务运行记录';

CREATE TABLE IF NOT EXISTS app_meta (
    meta_key VARCHAR(64) NOT NULL COMMENT '元数据键名',
    meta_value TEXT COMMENT '元数据值',
    updated_at DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (meta_key)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '应用运行元数据';

CREATE TABLE IF NOT EXISTS sim_users (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    name VARCHAR(64) NOT NULL COMMENT '模拟用户名称',
    initial_cash DECIMAL(18, 2) NOT NULL COMMENT '初始模拟资金（元）',
    cash DECIMAL(18, 2) NOT NULL COMMENT '当前可用现金（元）',
    gold_grams DECIMAL(18, 4) NOT NULL DEFAULT 0 COMMENT '当前持有黄金克数',
    avg_cost DECIMAL(14, 4) NOT NULL DEFAULT 0 COMMENT '黄金持仓平均成本（元/克）',
    initial_gold_price DECIMAL(14, 4) NOT NULL COMMENT '创建时黄金基准价（元/克）',
    investment_days INT NOT NULL COMMENT '投资周期（自然日）',
    start_date DATE NOT NULL COMMENT '投资开始日期',
    end_date DATE NOT NULL COMMENT '投资结束日期',
    status VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT '账户状态（active进行中/completed已结算）',
    realized_pnl DECIMAL(18, 2) NOT NULL DEFAULT 0 COMMENT '已实现盈亏（元）',
    total_fees DECIMAL(18, 2) NOT NULL DEFAULT 0 COMMENT '累计交易手续费（元）',
    last_trade_date DATE DEFAULT NULL COMMENT '最近一次交易日期',
    last_decision VARCHAR(16) DEFAULT NULL COMMENT '最近决策（buy买入/sell卖出/hold持有/finalize结算）',
    last_decision_reason VARCHAR(500) DEFAULT NULL COMMENT '最近一次AI决策说明',
    algorithm_version VARCHAR(32) DEFAULT NULL COMMENT '执行AI决策时的算法版本',
    last_run_at DATETIME DEFAULT NULL COMMENT '最近一次AI交易执行时间',
    created_at DATETIME NOT NULL COMMENT '创建时间',
    updated_at DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_sim_user_name (name),
    KEY idx_sim_user_status (status),
    KEY idx_sim_user_end (end_date)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '模拟黄金交易用户账户';

CREATE TABLE IF NOT EXISTS sim_trades (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    user_id BIGINT UNSIGNED NOT NULL COMMENT '模拟用户ID（sim_users.id）',
    trade_date DATE NOT NULL COMMENT '交易日期',
    trade_time DATETIME NOT NULL COMMENT '交易时间',
    side VARCHAR(8) NOT NULL COMMENT '方向（buy买入/sell卖出）',
    price DECIMAL(14, 4) NOT NULL COMMENT '成交价格（元/克）',
    grams DECIMAL(18, 4) NOT NULL COMMENT '成交克数',
    amount DECIMAL(18, 2) NOT NULL COMMENT '成交金额（元）',
    fee DECIMAL(18, 2) NOT NULL COMMENT '手续费（元）',
    realized_pnl DECIMAL(18, 2) NOT NULL DEFAULT 0 COMMENT '本笔卖出实现的盈亏（元）',
    cash_after DECIMAL(18, 2) NOT NULL COMMENT '交易后现金',
    grams_after DECIMAL(18, 4) NOT NULL COMMENT '交易后持有克数',
    position_pct DECIMAL(8, 2) NOT NULL COMMENT '交易后黄金市值占总资产比例（%）',
    reason VARCHAR(500) NOT NULL COMMENT 'AI交易理由',
    forecast_run_id BIGINT UNSIGNED DEFAULT NULL COMMENT '决策依据的预测批次ID',
    algorithm_version VARCHAR(32) DEFAULT NULL COMMENT '决策时的算法版本',
    created_at DATETIME NOT NULL COMMENT '记录创建时间',
    PRIMARY KEY (id),
    KEY idx_sim_trade_time (trade_date),
    KEY idx_sim_trade_user (user_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '模拟黄金交易成交记录';

CREATE TABLE IF NOT EXISTS sim_snapshots (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    user_id BIGINT UNSIGNED NOT NULL COMMENT '模拟用户ID（sim_users.id）',
    snapshot_date DATE NOT NULL COMMENT '快照日期',
    gold_price DECIMAL(14, 4) NOT NULL COMMENT '当日黄金价格（元/克）',
    cash DECIMAL(18, 2) NOT NULL COMMENT '现金',
    gold_grams DECIMAL(18, 4) NOT NULL COMMENT '持有黄金克数',
    total_assets DECIMAL(18, 2) NOT NULL COMMENT '总资产（元）',
    pnl DECIMAL(18, 2) NOT NULL COMMENT '累计盈亏（元）',
    pnl_pct DECIMAL(10, 4) NOT NULL COMMENT '累计收益率（%）',
    position_pct DECIMAL(8, 2) NOT NULL COMMENT '黄金仓位比例（%）',
    benchmark_pct DECIMAL(10, 4) NOT NULL COMMENT '同期黄金买入持有收益率（%）',
    decision VARCHAR(16) NOT NULL COMMENT '当日AI决策（buy/sell/hold/finalize）',
    decision_reason VARCHAR(500) DEFAULT NULL COMMENT '当日AI决策说明',
    created_at DATETIME NOT NULL COMMENT '记录创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_sim_snapshot_day (user_id, snapshot_date),
    KEY idx_sim_snapshot_date (snapshot_date)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '模拟账户每日资产快照与AI决策';

CREATE TABLE IF NOT EXISTS sim_reports (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    user_id BIGINT UNSIGNED NOT NULL COMMENT '模拟用户ID（sim_users.id）',
    generated_at DATETIME NOT NULL COMMENT '报告生成时间',
    start_date DATE NOT NULL COMMENT '投资开始日期',
    end_date DATE NOT NULL COMMENT '投资结束日期',
    initial_cash DECIMAL(18, 2) NOT NULL COMMENT '初始资金',
    final_assets DECIMAL(18, 2) NOT NULL COMMENT '期末总资产',
    return_pct DECIMAL(10, 4) NOT NULL COMMENT '账户收益率（%）',
    benchmark_return_pct DECIMAL(10, 4) NOT NULL COMMENT '同期黄金买入持有收益率（%）',
    alpha_pct DECIMAL(10, 4) NOT NULL COMMENT '相对黄金基准超额收益（%）',
    realized_pnl DECIMAL(18, 2) NOT NULL COMMENT '已实现盈亏',
    total_fees DECIMAL(18, 2) NOT NULL COMMENT '累计手续费',
    trade_count INT NOT NULL COMMENT '交易次数',
    buy_count INT NOT NULL COMMENT '买入次数',
    sell_count INT NOT NULL COMMENT '卖出次数',
    win_rate_pct DECIMAL(8, 2) NOT NULL COMMENT '盈利卖出占比（%）',
    max_drawdown_pct DECIMAL(10, 4) NOT NULL COMMENT '最大回撤（%）',
    summary TEXT NOT NULL COMMENT '投资周期总结',
    ai_review TEXT COMMENT 'AI复盘与经验总结',
    parameter_adjustment TEXT COMMENT '据此报告产生的算法参数调整说明',
    algorithm_version_before VARCHAR(32) DEFAULT NULL COMMENT '结算前算法版本',
    algorithm_version_after VARCHAR(32) DEFAULT NULL COMMENT '复盘调参后算法版本',
    report_json TEXT COMMENT '完整复盘报告（JSON）',
    created_at DATETIME NOT NULL COMMENT '记录创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_sim_report_user (user_id),
    KEY idx_sim_report_date (end_date)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '模拟投资周期总结与算法复盘';

CREATE TABLE IF NOT EXISTS ai_settings (
    id TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '固定配置ID（始终为1）',
    provider VARCHAR(32) NOT NULL DEFAULT 'qianfan' COMMENT 'AI服务商（qianfan百度千帆）',
    auth_mode VARCHAR(16) NOT NULL DEFAULT 'api_key' COMMENT '鉴权方式（token_plan Token Plan个人版/api_key标准APIKey/ak_sk传统AKSK）',
    base_url VARCHAR(255) NOT NULL COMMENT 'API服务地址',
    api_key TEXT COMMENT 'API Key（本地保存，不对前端回显）',
    secret_key TEXT COMMENT 'Secret Key（AK/SK模式使用，不对前端回显）',
    model VARCHAR(128) NOT NULL COMMENT '模型或服务端点名称',
    temperature DECIMAL(3, 2) NOT NULL DEFAULT 0.30 COMMENT '生成温度（0-1）',
    enabled TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '是否已启用（1是/0否）',
    created_at DATETIME NOT NULL COMMENT '创建时间',
    updated_at DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI能力接入配置（百度千帆）';

CREATE TABLE IF NOT EXISTS ai_conversations (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    title VARCHAR(120) NOT NULL COMMENT '会话标题',
    provider VARCHAR(32) NOT NULL DEFAULT 'qianfan' COMMENT 'AI服务商',
    model VARCHAR(128) DEFAULT NULL COMMENT '会话使用的模型',
    created_at DATETIME NOT NULL COMMENT '创建时间',
    updated_at DATETIME NOT NULL COMMENT '更新时间',
    last_message_at DATETIME DEFAULT NULL COMMENT '最后一条消息时间',
    message_count INT NOT NULL DEFAULT 0 COMMENT '消息数量',
    PRIMARY KEY (id),
    KEY idx_ai_conversation_last (last_message_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI对话会话（保留30天）';

CREATE TABLE IF NOT EXISTS ai_messages (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    conversation_id BIGINT UNSIGNED NOT NULL COMMENT '会话ID（ai_conversations.id）',
    role VARCHAR(16) NOT NULL COMMENT '角色（user用户/assistant AI）',
    content MEDIUMTEXT NOT NULL COMMENT '消息正文',
    suggestions MEDIUMTEXT COMMENT 'AI提出的参数调整建议（JSON）',
    suggestion_status VARCHAR(16) NOT NULL DEFAULT 'none' COMMENT '建议状态（none/pending/applied/dismissed）',
    provider VARCHAR(32) DEFAULT NULL COMMENT 'AI服务商',
    model VARCHAR(128) DEFAULT NULL COMMENT '模型名称',
    created_at DATETIME NOT NULL COMMENT '消息时间',
    PRIMARY KEY (id),
    KEY idx_ai_message_conversation (conversation_id, created_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI对话消息（保留30天）';

CREATE TABLE IF NOT EXISTS operation_logs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    occurred_at DATETIME NOT NULL COMMENT '操作发生时间',
    category VARCHAR(16) NOT NULL COMMENT '操作类别（启动/行情/资讯/研判/维护/模拟/AI/配置/系统）',
    action VARCHAR(64) NOT NULL COMMENT '操作名称（如行情抓取、预测与研判）',
    trigger_type VARCHAR(16) NOT NULL DEFAULT 'auto' COMMENT '触发方式（auto自动/manual手动/startup启动）',
    status VARCHAR(16) NOT NULL DEFAULT 'success' COMMENT '执行结果（success成功/failed失败/skipped跳过）',
    duration_ms INT UNSIGNED DEFAULT NULL COMMENT '本次操作耗时（毫秒）',
    detail VARCHAR(1000) DEFAULT NULL COMMENT '结果说明、条数或错误信息',
    result_json TEXT COMMENT '结构化结果（JSON），便于导出分析',
    PRIMARY KEY (id),
    KEY idx_operation_time (occurred_at),
    KEY idx_operation_category (category),
    KEY idx_operation_status (status)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '软件使用日志（自动/手动操作留痕）';

CREATE TABLE IF NOT EXISTS error_logs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    fingerprint CHAR(40) NOT NULL COMMENT '错误指纹（相同异常合并计数，避免重复刷屏）',
    first_seen_at DATETIME NOT NULL COMMENT '首次出现时间',
    last_seen_at DATETIME NOT NULL COMMENT '最近出现时间',
    occurrences INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '累计出现次数',
    level VARCHAR(12) NOT NULL COMMENT '严重程度（warning警告/error错误/critical严重）',
    category VARCHAR(16) NOT NULL COMMENT '错误归类（网络/数据库/AI/算法/数据/前端/系统）',
    source VARCHAR(96) NOT NULL COMMENT '来源（Python模块、日志器或浏览器）',
    message VARCHAR(1000) NOT NULL COMMENT '错误摘要',
    exception_type VARCHAR(128) DEFAULT NULL COMMENT '异常类型（如 ConnectionError）',
    traceback MEDIUMTEXT COMMENT '异常堆栈',
    context TEXT COMMENT '运行上下文（JSON：请求路径、线程、软件版本等）',
    status VARCHAR(16) NOT NULL DEFAULT 'open' COMMENT '处理状态（open未处理/fixed已修复/ignored已忽略）',
    note VARCHAR(500) DEFAULT NULL COMMENT '修复说明或备注',
    app_version VARCHAR(32) DEFAULT NULL COMMENT '记录时的软件版本',
    PRIMARY KEY (id),
    UNIQUE KEY uk_error_fingerprint (fingerprint),
    KEY idx_error_last_seen (last_seen_at),
    KEY idx_error_level (level),
    KEY idx_error_status (status)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '软件异常与Bug档案（可筛选导出，便于升级优化）';