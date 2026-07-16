"""专项测试模型：SSE 流式压测 / 离线 ASR 压测的执行结果汇总。

每次压测跑完写一行汇总记录，供「专项测试」历史列表查看。完整的逐请求明细/
失败样本走 report_summary（JSONB），不再单独建明细表——压测结果只用于人工
排查性能问题，不需要像接口测试执行记录那样支持逐步骤下钻。
"""
from datetime import datetime

from sqlalchemy import Float, Integer, String, Boolean, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class SpecializedTestRun(BaseModel):
    """专项测试（SSE/ASR 压测）执行记录"""

    __tablename__ = "specialized_test_runs"

    test_type: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="压测类型: sse | asr"
    )
    api_name: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="被压测接口名称"
    )
    env: Mapped[str] = mapped_column(String(20), nullable=False, comment="环境: test | prod")
    region: Mapped[str] = mapped_column(String(10), nullable=False, comment="区域: CN/US/DE/SG")
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False, comment="并发数")
    count: Mapped[int] = mapped_column(Integer, nullable=False, comment="总请求数")
    e2ee: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, comment="是否启用 E2EE")

    status: Mapped[str] = mapped_column(
        String(20), default="running", nullable=False,
        comment="running / success / failed / stopped",
    )

    total_requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="实际完成请求数")
    success_rate: Mapped[float | None] = mapped_column(Float, nullable=True, comment="成功率(%)")
    rate_limited_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="被429限流数")

    # SSE 用 ttfb/total_ms，ASR 用 latency_ms；统一存进这三个分位字段，含义随 test_type 变化
    p50_ms: Mapped[float | None] = mapped_column(Float, nullable=True, comment="延迟 P50 (ms)")
    p95_ms: Mapped[float | None] = mapped_column(Float, nullable=True, comment="延迟 P95 (ms)")
    p99_ms: Mapped[float | None] = mapped_column(Float, nullable=True, comment="延迟 P99 (ms)")

    # report_summary 结构示例：
    # {
    #   "stats": {...compute_sse_stats/compute_asr_stats 原始输出...},
    #   "ai_advice": "……",
    #   "report_md": "……"   # 完整 markdown 报告文本，供前端下载
    # }
    report_summary: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True, default=dict, comment="完整统计/AI建议/报告文本"
    )

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="开始时间")
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="结束时间"
    )
