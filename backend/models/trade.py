"""交易纪律流水、预检计划、密封策略、后验收益、复盘与周月报表。"""
from datetime import datetime
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Index,
    Integer, Numeric, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import base


class TradeLog(base):
    """交易流水：每笔交易连同「当时的」纪律评分与审计链一起冻结。"""

    __tablename__ = "trade_logs"
    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_log_side"),
        Index("ix_trade_logs_user_ts", "user_id", "ts"),
        Index("ux_trade_logs_user_audit_seq", "user_id", "audit_seq", unique=True),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    name = Column(String(50), nullable=False)
    side = Column(String(4), nullable=False, comment="buy/sell")
    price = Column(Numeric(10, 2), nullable=False, comment="成交价")
    qty = Column(Integer, nullable=False, comment="成交数量（股）")
    ts = Column(DateTime, nullable=False, comment="成交时间（本地时间 Asia/Shanghai，不带时区）")
    reason = Column(Text, nullable=True, comment="用户原话，不润色")

    day_change = Column(Numeric(6, 2), nullable=True, comment="当日涨跌幅 %")
    ma20_dev = Column(Numeric(6, 2), nullable=True, comment="距 MA20 偏离 %")
    ma250_dev = Column(Numeric(6, 2), nullable=True, comment="距年线偏离 %")
    day_high = Column(Numeric(10, 2), nullable=True)
    day_low = Column(Numeric(10, 2), nullable=True)
    position_pct_after = Column(
        Numeric(6, 2), nullable=True, comment="该票成交后占总仓位 %：历史分位要用"
    )

    score = Column(Integer, nullable=True)
    verdict = Column(String(12), nullable=True, comment="ok/risky/violation")
    hits = Column(JSONB, nullable=True, comment="规则命中明细，周报按 rule 字段聚合违规分布")
    ruleset_version = Column(String(16), nullable=True)
    thresholds = Column(JSONB, nullable=True, comment="本次生效的阈值：事后能解释『当时为什么是这个分』")
    rule_audit = Column(
        JSONB,
        nullable=True,
        comment="全部规则的命中/通过留痕：命中项带 actual/limit，用于『离违规多近』分析",
    )

    audit_seq = Column(BigInteger, nullable=True, comment="用户内链序号，从 1 开始")
    prev_hash = Column(String(64), nullable=True, comment="上一条的 record_hash；第一条为 64 个 0")
    record_hash = Column(String(64), nullable=True, comment="SHA256(prev_hash + SHA256(payload))")

    policy_version = Column(Integer, nullable=True, comment="生效的用户策略版本，0 为默认策略")
    policy_hash = Column(String(64), nullable=True, comment="策略指纹：SHA256(规则集版本 + 阈值快照)")

    pnl_pct = Column(Numeric(6, 2), nullable=True, comment="相对持仓成本价的盈亏 %")
    hold_days = Column(Integer, nullable=True, comment="持有天数：由同代码最早买入流水推算，无流水时为 NULL")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "side": self.side,
            "price": float(self.price),
            "qty": self.qty,
            "ts": self.ts.strftime("%Y-%m-%d %H:%M:%S") if self.ts else None,
            "reason": self.reason,
            "day_change": float(self.day_change) if self.day_change is not None else None,
            "ma20_dev": float(self.ma20_dev) if self.ma20_dev is not None else None,
            "ma250_dev": float(self.ma250_dev) if self.ma250_dev is not None else None,
            "day_high": float(self.day_high) if self.day_high is not None else None,
            "day_low": float(self.day_low) if self.day_low is not None else None,
            "position_pct_after": (
                float(self.position_pct_after) if self.position_pct_after is not None else None
            ),
            "score": self.score,
            "verdict": self.verdict,
            "hits": self.hits,
            "ruleset_version": self.ruleset_version,
            "thresholds": self.thresholds,
            "rule_audit": self.rule_audit,
            "policy_version": self.policy_version,
            "policy_hash": self.policy_hash,
            "pnl_pct": float(self.pnl_pct) if self.pnl_pct is not None else None,
            "hold_days": self.hold_days,
            "created_at": self.created_at,
        }


class TradePlan(base):
    """盘前预检计划：成交前先预演一遍规则，确认后才转为真正的流水。"""

    __tablename__ = "trade_plans"
    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_plan_side"),
        CheckConstraint(
            "status IN ('planned', 'executed', 'cancelled')", name="ck_trade_plan_status"
        ),
        Index("ix_trade_plans_user_created", "user_id", "created_at"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    name = Column(String(50), nullable=False)
    side = Column(String(4), nullable=False, comment="buy/sell")
    price = Column(Numeric(10, 2), nullable=False)
    qty = Column(Integer, nullable=False)
    ts = Column(DateTime, nullable=False, comment="计划成交时间（本地时间 Asia/Shanghai）")
    reason = Column(Text, nullable=True)
    position_pct_after = Column(Numeric(6, 2), nullable=True)
    position_auto = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="仓位是否由持仓表估算；估算值成交时不固定",
    )

    snapshot_date = Column(String(10), nullable=True)
    snapshot_stale = Column(Boolean, nullable=False, default=False, server_default="false")
    day_change = Column(Numeric(6, 2), nullable=True)
    ma20_dev = Column(Numeric(6, 2), nullable=True)
    ma250_dev = Column(Numeric(6, 2), nullable=True)
    day_high = Column(Numeric(10, 2), nullable=True)
    day_low = Column(Numeric(10, 2), nullable=True)
    score = Column(Integer, nullable=True)
    verdict = Column(String(12), nullable=True)
    hits = Column(JSONB, nullable=True)
    rule_audit = Column(JSONB, nullable=True)
    near_misses = Column(JSONB, nullable=True)
    notes = Column(JSONB, nullable=True)
    ruleset_version = Column(String(16), nullable=True)
    thresholds = Column(JSONB, nullable=True)
    policy_version = Column(Integer, nullable=True)
    policy_hash = Column(String(64), nullable=True)

    status = Column(String(12), nullable=False, default="planned", server_default="planned")
    pending_action_id = Column(
        Integer,
        ForeignKey("pending_actions.id", ondelete="SET NULL"),
        nullable=True,
        comment="转为待确认交易时的 pending_actions.id",
    )
    trade_log_id = Column(
        Integer,
        ForeignKey("trade_logs.id", ondelete="SET NULL"),
        nullable=True,
        comment="成交后关联的真实流水 id",
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    executed_at = Column(DateTime, nullable=True)


class UserPolicy(base):
    """密封策略：每个用户一条不可变的阈值版本链。"""

    __tablename__ = "user_policies"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_user_policy_version"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False, comment="从 1 开始；0 保留给默认策略")
    ruleset_version = Column(
        String(16),
        nullable=False,
        default="v1",
        server_default="v1",
        comment="策略绑定的规则集版本（v1 / v2）",
    )
    thresholds = Column(
        JSONB,
        nullable=False,
        comment="完整生效阈值，与 Review.thresholds 同口径（含 budget_* 扁平键）",
    )
    policy_hash = Column(
        String(64), nullable=False, comment="SHA256(canonical_json({ruleset_version, thresholds}))"
    )
    note = Column(String(200), nullable=True, comment="为什么改，例如『追高线从 5 调到 6』")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "version": self.version,
            "ruleset_version": self.ruleset_version,
            "policy_hash": self.policy_hash,
            "thresholds": self.thresholds,
            "note": self.note,
            "created_at": self.created_at,
        }


class TradeOutcome(base):
    """后验收益：一笔交易之后的走势，与冻结的评分流水分离存储。"""

    __tablename__ = "trade_outcomes"
    __table_args__ = (
        UniqueConstraint("trade_log_id", name="uq_trade_outcome_log"),
        Index("ix_trade_outcomes_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_log_id = Column(
        Integer,
        ForeignKey("trade_logs.id", ondelete="CASCADE"),
        nullable=False,
        comment="一笔流水一行；重算时原地覆盖",
    )
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="冗余一份用户 id：周报按用户扫，省一次 join",
    )

    bars_after = Column(Integer, nullable=False, default=0, comment="成交日之后还有多少根日K（决定哪些窗口可算）")
    ret_t1 = Column(Numeric(6, 2), nullable=True, comment="成交价 → T+1 收盘 %")
    ret_t3 = Column(Numeric(6, 2), nullable=True)
    ret_t5 = Column(Numeric(6, 2), nullable=True)
    ret_t20 = Column(Numeric(6, 2), nullable=True)
    max_dd_5 = Column(Numeric(6, 2), nullable=True, comment="前 5 个交易日最低价相对成交价的最差表现 %")
    bench_ret_t5 = Column(Numeric(6, 2), nullable=True, comment="同期沪深300 涨跌 %")
    excess_t5 = Column(Numeric(6, 2), nullable=True, comment="ret_t5 - bench_ret_t5")
    window_complete = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="是否已满 20 个交易日：为 false 时周报不应拿它做对比",
    )
    last_bar_date = Column(String(10), nullable=True, comment="已算到哪一天（YYYY-MM-DD）")
    computed_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        def _f(v):
            return float(v) if v is not None else None

        return {
            "trade_log_id": self.trade_log_id,
            "bars_after": self.bars_after,
            "ret_t1": _f(self.ret_t1),
            "ret_t3": _f(self.ret_t3),
            "ret_t5": _f(self.ret_t5),
            "ret_t20": _f(self.ret_t20),
            "max_dd_5": _f(self.max_dd_5),
            "bench_ret_t5": _f(self.bench_ret_t5),
            "excess_t5": _f(self.excess_t5),
            "window_complete": self.window_complete,
            "last_bar_date": self.last_bar_date,
            "computed_at": self.computed_at,
        }


class TradePostmortem(base):
    """事后评价：LLM 叙事结果，永不回写 score / verdict。"""

    __tablename__ = "trade_postmortems"
    __table_args__ = (
        UniqueConstraint("trade_log_id", name="uq_trade_postmortem_log"),
        Index("ix_trade_postmortems_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_log_id = Column(
        Integer,
        ForeignKey("trade_logs.id", ondelete="CASCADE"),
        nullable=False,
        comment="一笔流水最多一条评价；重跑时原地覆盖",
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    evaluation = Column(JSONB, nullable=False, comment="固定六字段：discipline/attribution/...")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="prompt 的 sha256：输入变没变一眼可见")
    data_as_of = Column(
        DateTime, nullable=True, comment="当时视角的数据截止点（成交时间）；事后数据另行标注"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "trade_log_id": self.trade_log_id,
            "evaluation": self.evaluation,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "data_as_of": self.data_as_of.strftime("%Y-%m-%d %H:%M:%S") if self.data_as_of else None,
            "created_at": self.created_at,
        }


class WeeklyReport(base):
    """AI 周报叙事缓存（统计数据仍由纯函数现算）。"""

    __tablename__ = "weekly_reports"
    __table_args__ = (
        UniqueConstraint("user_id", "week_start", name="uq_weekly_report_user_week"),
        Index("ix_weekly_reports_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    week_start = Column(Date, nullable=False, comment="周一；按自然周唯一")
    min_sample = Column(Integer, nullable=False, default=5, comment="生成时的最小样本口径")
    narrative = Column(JSONB, nullable=False, comment="固定 11 字段的周报叙事")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="sha256(prompt)：输入变没变一目了然")
    fallback = Column(Boolean, nullable=False, default=False, comment="True=模型失败，存的是确定性文案")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "week_start": self.week_start.isoformat() if self.week_start else None,
            "min_sample": self.min_sample,
            "narrative": self.narrative,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "fallback": self.fallback,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M:%S") if self.updated_at else None,
        }


class MonthlyReport(base):
    """AI 月报叙事缓存（统计数据仍由纯函数现算）。"""

    __tablename__ = "monthly_reports"
    __table_args__ = (
        UniqueConstraint("user_id", "month_start", name="uq_monthly_report_user_month"),
        Index("ix_monthly_reports_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    month_start = Column(Date, nullable=False, comment="当月 1 号；按自然月唯一")
    min_sample = Column(Integer, nullable=False, default=5, comment="生成时的最小样本口径")
    narrative = Column(JSONB, nullable=False, comment="固定 12 字段的月报叙事")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="sha256(prompt)：输入变没变一目了然")
    fallback = Column(Boolean, nullable=False, default=False, comment="True=模型失败，存的是确定性文案")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "month_start": self.month_start.isoformat() if self.month_start else None,
            "min_sample": self.min_sample,
            "narrative": self.narrative,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "fallback": self.fallback,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M:%S") if self.updated_at else None,
        }


class SectorHeatDaily(base):
    """板块热度：按「代码 + 交易日」落库，作为外部接口失败时的备用数据。"""

    __tablename__ = "sector_heat_daily"
    __table_args__ = (
        UniqueConstraint("code", "as_of", name="uq_sector_heat_code_date"),
        Index("ix_sector_heat_daily_asof", "as_of"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(6), nullable=False, comment="6 位股票代码")
    as_of = Column(Date, nullable=False, comment="该板块数据对应的交易日")
    sector = Column(String(50), nullable=False, comment="东财行业板块名称")
    source = Column(String(30), nullable=False, comment="eastmoney/akshare 等")
    metrics = Column(JSONB, nullable=False, comment="指标数组，含分位")
    note = Column(Text, nullable=True, comment="口径说明，原样喂给模型")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "code": self.code,
            "as_of": self.as_of.isoformat() if self.as_of else None,
            "sector": self.sector,
            "source": self.source,
            "metrics": self.metrics,
            "note": self.note,
        }
