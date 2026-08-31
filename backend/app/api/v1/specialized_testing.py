"""专项测试 API：SSE 流式压测 / 离线 ASR 压测 / E2EE 端到端加解密。

压测核心逻辑（Runner/E2EE/签名）移植自 api-test/ 工程，见
app/services/specialized_testing/ 下的 sse_runner.py / asr_runner.py / e2ee.py /
signing.py，逻辑原样保留。本文件只是 FastAPI 胶水层：

- 用 BackgroundTasks 跑压测（本身就是 async，不需要另起线程/事件循环）
- 进度通过写数据库 + 前端轮询 GET /runs/{run_id} 获取（不用 WebSocket 广播）。
  最初用的是 execution.py 那套 WebSocket ConnectionManager，但那是进程内存状态，
  gunicorn -w 4 起了 4 个独立 worker 进程：POST /run 落在哪个 worker 由它把压测跑起来，
  随后浏览器另开的 WebSocket 连接却可能被转发到别的 worker，两边内存不共享，
  广播的消息压根送不到实际连接上——实测出现"进度一直 0/0，永远卡在压测中"。
  数据库是所有 worker 共享的，轮询天然没有这个问题，代码也更简单，就不再用 WS。
- 复用 app.services.ai 的 OpenAILLM 生成 AI 性能建议（不移植 api-test 的 ai_engine.py）
- 结果汇总写入 SpecializedTestRun 表

注意：`token` 参数是被压测目标接口（AI 网关）的鉴权 token，
与调用本组 API 所需的 AI-TestOps 登录态（JWT，由 get_current_active_user 校验）是两回事。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import async_session_factory, get_async_session
from app.core.executor.context import ExecutionContext
from app.models.environment import Environment, EnvironmentCertificate
from app.models.specialized_test import SpecializedTestRun
from app.models.user import User
from app.services.ai.generator import OpenAILLM
from app.services.specialized_testing import oss_uploader
from app.services.specialized_testing.asr_runner import (
    AsrStressRunner,
    build_asr_report,
    build_asr_stepped_report,
    compute_asr_stats,
    parse_steps as parse_asr_steps,
)
from app.services.specialized_testing.signing import load_spec
from app.services.specialized_testing.sse_runner import (
    DEFAULT_CONTENT,
    SseStressRunner,
    build_sse_report,
    build_sse_stepped_report,
    compute_sse_stats,
    parse_steps as parse_sse_steps,
)

router = APIRouter(tags=["Specialized Testing"])


# ============== 环境变量凭证解析（复用「接口测试」模块的环境变量体系） ==============
#
# 专项测试不再自带 env(test/prod)+区域 的硬编码密钥表，改成要求用户从「接口测试」
# 已经配置好的环境变量里选一个环境，并指定"哪个变量对应 base_url / app_key / secret_key"
# （不同项目变量命名不一样，不能靠固定名字硬猜，所以要求前端传映射关系）。
# Token 支持 {{变量名}} 引用，复用 execution.py 同款的 ExecutionContext.substitute()。

async def _resolve_env_vars(environment_id: str) -> tuple[str, Dict[str, str]]:
    """全局环境变量 + 指定环境变量合并（指定环境优先），跟 environments.py 的
    generate-token 端点用的是同一套合并规则，保持行为一致。返回 (环境名, 合并后的变量字典)。"""
    async with async_session_factory() as db:
        stmt = (
            select(Environment)
            .where(Environment.id == uuid.UUID(environment_id), Environment.is_deleted == False)
            .options(selectinload(Environment.variables))
        )
        env = (await db.execute(stmt)).scalar_one_or_none()
        if not env:
            raise HTTPException(404, "环境不存在")

        merged: Dict[str, str] = {}
        global_stmt = (
            select(Environment)
            .options(selectinload(Environment.variables))
            .where(Environment.is_global == True, Environment.is_deleted == False)  # noqa: E712
        )
        global_env = (await db.execute(global_stmt)).scalars().first()
        if global_env and global_env.id != env.id:
            merged.update({v.key: v.value for v in global_env.variables if v.key})
        merged.update({v.key: v.value for v in env.variables if v.key})
        return env.name, merged


def _pick_credentials(all_vars: Dict[str, str], base_url_var: str,
                       app_key_var: str, secret_key_var: str) -> Dict[str, str]:
    missing = [name for name, key in
               [("base_url", base_url_var), ("app_key", app_key_var), ("secret_key", secret_key_var)]
               if key not in all_vars]
    if missing:
        raise HTTPException(400, f"选中的环境变量里找不到映射的变量: {missing}，请检查变量映射设置")
    return {
        "base_url": all_vars[base_url_var],
        "app_key": all_vars[app_key_var],
        "secret_key": all_vars[secret_key_var],
    }


def _resolve_token(raw: str, all_vars: Dict[str, str]) -> str:
    """支持字面量直填，或 {{变量名}} 引用环境变量（跟接口测试的变量替换语法一致）。"""
    return ExecutionContext(global_vars=all_vars).substitute(raw)


async def _resolve_env_cert(environment_id: str, variable_key: Optional[str],
                             cert_id: Optional[str] = None) -> bytes:
    """E2EE 证书现在挂在「接口测试 → 环境变量」页面为该环境配置的证书变量下。
    传了 cert_id 就精确用那一份（同一个证书变量下可能挂了多份证书，压测面板允许
    手动挑选非默认的那份）；不传则用该证书变量分组内的默认证书。不像 base_url/
    app_key/secret_key 那样有旧的全局默认证书兜底——没配就是没配，直接报错让
    用户去配，不允许静默用别的证书。"""
    if not variable_key:
        raise HTTPException(400, "请选择该环境下使用哪个证书变量")
    async with async_session_factory() as db:
        if cert_id:
            stmt = select(EnvironmentCertificate).where(
                EnvironmentCertificate.id == uuid.UUID(cert_id),
                EnvironmentCertificate.environment_id == uuid.UUID(environment_id),
                EnvironmentCertificate.variable_key == variable_key,
                EnvironmentCertificate.is_deleted == False,
            )
        else:
            stmt = select(EnvironmentCertificate).where(
                EnvironmentCertificate.environment_id == uuid.UUID(environment_id),
                EnvironmentCertificate.variable_key == variable_key,
                EnvironmentCertificate.is_default == True,  # noqa: E712
                EnvironmentCertificate.is_deleted == False,
            )
        cert = (await db.execute(stmt)).scalar_one_or_none()
        if not cert:
            raise HTTPException(
                400,
                f"证书变量「{variable_key}」下没有找到对应证书，请先去「接口测试 → 环境变量」为这个环境上传证书",
            )
        return cert.content.encode("utf-8")


# ============== Pydantic 模型 ==============

class SseRunRequest(BaseModel):
    environment_id: str = Field(..., description="从「接口测试」环境变量里选的环境 id")
    base_url_var: str = Field(..., description="该环境下哪个变量对应 base_url")
    app_key_var: str = Field(..., description="该环境下哪个变量对应签名 app_key")
    secret_key_var: str = Field(..., description="该环境下哪个变量对应签名 secret_key")
    token: str = Field(..., description="被压测目标接口的 Bearer Token；字面量或 {{变量名}} 引用环境变量")
    content: Optional[str] = Field(None, description="会议原文，留空用内置短文案冒烟")
    thinking: Optional[str] = Field(None, description="auto | enabled | disabled")
    custom_prompt: Optional[str] = None
    stream: bool = Field(True, description="true 走 SSE 流式返回；压测固定 true")
    input_language: Optional[str] = Field(None, description="输入语言，auto 或 13 个 canonical localeCode 之一")
    output_language: Optional[str] = Field(None, description="输出语言，auto 或 13 个 canonical localeCode 之一")
    provider: Optional[str] = Field(None, description="公开 Provider 名称，如 doubao/gemini/azure_openai；省略=自动选择")
    model: Optional[str] = Field(None, description="公开模型名；省略=自动选择")
    meeting_date: Optional[str] = Field(None, description="会议基准日 YYYY-MM-DD")
    concurrency: int = Field(1, ge=1, le=200, description="单档模式：并发数")
    count: int = Field(1, ge=1, le=2000, description="单档模式：总请求数")
    concurrency_mode: str = Field("single", description="single（单档）| stepped（阶梯扫容量曲线）")
    concurrency_steps: Optional[str] = Field(None, description="阶梯模式并发档位，逗号分隔，如 25,50,100,200")
    waves: int = Field(1, ge=1, le=20, description="阶梯模式每档波数：每档流数=并发×波数")
    duration: Optional[int] = None
    idle_timeout: float = Field(90.0, description="单条流多久没有新事件判定超时(秒)")
    max_stream_s: float = Field(300.0, description="单条流总时长硬上限(秒)，防服务端排队心跳导致的无限挂起")
    e2ee: bool = Field(True, description="正式网关强制 E2EE，默认开启")
    cert_variable_key: Optional[str] = Field(None, description="该环境下使用哪个证书变量，E2EE=true 时必填")
    cert_id: Optional[str] = Field(None, description="该证书变量下选用哪个具体证书；不传则用其默认证书")
    ai_advice: bool = Field(True, description="是否生成 AI 性能建议")
    ai_model_id: Optional[str] = Field(None, description="AI性能建议用哪个模型（AIModelConfig id），留空用全局默认")
    ai_prompt_id: Optional[str] = Field(None, description="AI性能建议用哪个分析提示词，留空用系统默认模板")


class AsrRunRequest(BaseModel):
    environment_id: str = Field(..., description="从「接口测试」环境变量里选的环境 id")
    base_url_var: str = Field(..., description="该环境下哪个变量对应 base_url")
    app_key_var: str = Field(..., description="该环境下哪个变量对应签名 app_key")
    secret_key_var: str = Field(..., description="该环境下哪个变量对应签名 secret_key")
    token: str = Field(..., description="被压测目标接口的 Bearer Token；字面量或 {{变量名}} 引用环境变量")
    mode: str = Field(..., description="file（本地文件 multipart 直传）| url（JSON audioUrl 提交）")
    audio_url: Optional[str] = None
    audio_format: str = "ogg"
    chunk_start_ms: int = 0
    chunk_end_ms: int = 30000
    is_final: bool = Field(False, description="是否 FINAL（结束当前 audioId）；false 为 CONTINUE（继续当前录音）；workload_kind=GAP_Q 时服务端语义要求恒为 FINAL，压测器会自动纠正")
    workload_kind: str = Field("CHUNK_Q", description="CHUNK_Q（连续分片同步执行）| GAP_Q（整段音频异步提交为一个 gapId Job，断网补传场景必须用这个才支持整段长音频，且 chunkBoundary 会被自动置为 FINAL）")
    asr_language: Optional[str] = Field(None, description="X-ASR-Language 选模覆盖 header；缺省=auto，由 Catalog/默认语言路由决定")
    asr_provider: Optional[str] = Field(None, description="X-ASR-Provider 选模覆盖 header；缺省=auto，才有资格进入 A/B，显式值是客户端覆盖")
    asr_model: Optional[str] = Field(None, description="X-ASR-Model 选模覆盖 header；缺省=auto，使用语言路由，显式值必须属于 allowed")
    gap_poll_interval: float = Field(5.0, description="GAP_Q 轮询兜底间隔(秒)；服务端 202 响应带 Retry-After 头时优先用那个值")
    gap_poll_timeout: float = Field(300.0, description="GAP_Q 从首次提交起的整体轮询预算(秒)，超过仍未 FINISHED 判定超时失败")
    concurrency: int = Field(1, ge=1, le=50, description="单档模式：并发数")
    count: int = Field(1, ge=1, le=500, description="单档模式：总请求数")
    concurrency_mode: str = Field("single", description="single（单档）| stepped（阶梯扫容量曲线）")
    concurrency_steps: Optional[str] = Field(None, description="阶梯模式并发档位，逗号分隔，如 5,10,20,50")
    waves: int = Field(1, ge=1, le=20, description="阶梯模式每档波数：每档请求数=并发×波数")
    duration: Optional[int] = None
    timeout: float = Field(600.0, description="单次请求总超时秒，ASR 慢默认 600")
    e2ee: bool = Field(True, description="正式网关强制 E2EE，默认开启")
    cert_variable_key: Optional[str] = Field(None, description="该环境下使用哪个证书变量，E2EE=true 时必填")
    cert_id: Optional[str] = Field(None, description="该证书变量下选用哪个具体证书；不传则用其默认证书")
    ai_advice: bool = Field(True, description="是否生成 AI 性能建议")
    ai_model_id: Optional[str] = Field(None, description="AI性能建议用哪个模型（AIModelConfig id），留空用全局默认")
    ai_prompt_id: Optional[str] = Field(None, description="AI性能建议用哪个分析提示词，留空用系统默认模板")


class RunResponse(BaseModel):
    run_id: str
    status: str


# ============== AI 建议 ==============
#
# 这里的"提示词"跟 SseRunRequest.custom_prompt 是两回事：custom_prompt 是发给
# 被压测接口本身的业务参数（AI 怎么生成会议摘要）；这里是压测跑完之后，我们自己
# 调一次大模型分析 TTFB/成功率等统计数据、给优化建议用的提示词，跟被测接口无关。
# 提示词模板（type=specialized_sse_advice / specialized_asr_advice，见 init_db.py
# 种子数据）只放"怎么分析、输出什么格式"的指令，具体压测数据在这里拼接在模板后面，
# 不做通用占位符替换（数据结构固定、代码里格式化更可靠，不用为此引入模板引擎）。

async def _resolve_llm(model_id: Optional[str]):
    """按 model_id 查 AIModelConfig 构造对应 LLM 实例；未命中则回落全局默认(is_default_global)，
    再退回裸 OpenAILLM。"""
    from app.api.v1.settings_api import get_ai_model, get_default_global_ai_model
    from app.services.ai.generator import CcrProxyLLM, GeminiLLM

    cfg = None
    if model_id:
        cfg = await get_ai_model(model_id)
    if cfg is None:
        cfg = await get_default_global_ai_model()

    if cfg:
        provider = (cfg.get("provider") or "").lower()
        if provider == "gemini":
            return GeminiLLM(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg.get("base_url"))
        if provider == "ccr-proxy":
            return CcrProxyLLM(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg.get("base_url"))
        return OpenAILLM(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg.get("base_url"))
    return OpenAILLM()


async def _resolve_advice_prompt(prompt_id: Optional[str], advice_type: str, fallback: str) -> str:
    """按 prompt_id 查提示词；不传则查该类型的系统默认模板；都没有就用兜底文案。"""
    from app.api.v1.settings_api import get_default_prompt_by_type, get_prompt
    if prompt_id:
        p = await get_prompt(prompt_id)
        if p:
            return p["content"]
    p = await get_default_prompt_by_type(advice_type)
    return p["content"] if p else fallback


_SSE_ADVICE_FALLBACK = "你是一位后端性能优化专家，请分析以下 SSE 流式接口的压测数据，给出评级、瓶颈定位和优化建议（中文，400字以内）。"
_ASR_ADVICE_FALLBACK = "你是一位后端性能优化专家，请分析以下离线 ASR 转写接口的压测数据，给出评级、瓶颈定位和优化建议（中文，400字以内）。"


def _rejection_line(rejection_ms: Dict, unit_divisor: float = 1.0) -> str:
    """429 拒绝耗时提示行，拼进 AI prompt。unit_divisor=1000 时按秒展示。"""
    if not rejection_ms:
        return ""
    by = "，".join(f"{k} {d['count']}个(均{d['mean']/unit_divisor:.1f}{'s' if unit_divisor != 1 else 'ms'})"
                   for k, d in rejection_ms.get("by_reason", {}).items())
    unit = "s" if unit_divisor != 1 else "ms"
    return (f"\n- 429 拒绝耗时: 均值{rejection_ms['mean']/unit_divisor:.1f}{unit} "
            f"最大{rejection_ms['max']/unit_divisor:.1f}{unit}（{by}）"
            f"——原因为服务端 429 响应体的 code 字段原样值，耗时短的通常是秒级拒绝，"
            f"耗时接近服务端排队超时阈值的通常是排队等满后才拒绝")


def _gap_polling_line(gap_polling: Optional[Dict]) -> str:
    """GAP_Q 提交确认耗时（submit_ms，相当于「首字」）与轮询次数提示行，拼进 AI prompt；
    CHUNK_Q 场景 gap_polling 为 None，返回空串，不影响现有 prompt。"""
    if not gap_polling:
        return ""
    sm = gap_polling["submit_ms"]
    pc = gap_polling["poll_count"]
    return (f"\n- GAP_Q 提交确认耗时(submit_ms，即拿到首次 202/200 响应的时间): "
            f"P50={sm['p50']:.0f}ms P95={sm['p95']:.0f}ms，平均轮询{pc['mean']}次/最大{pc['max']}次"
            f"——转写延迟是轮询到 FINISHED 的端到端耗时，提交确认耗时才是真正的「首字」")


async def _sse_ai_advice(stats: Dict, concurrency: int, model_id: Optional[str] = None,
                          prompt_id: Optional[str] = None) -> str:
    t = stats["ttfb_ms"]
    d = stats["total_ms"]
    rj_line = _rejection_line(stats.get("rejection_ms") or {})
    instruction = await _resolve_advice_prompt(prompt_id, "specialized_sse_advice", _SSE_ADVICE_FALLBACK)
    prompt = f"""{instruction}

## 压测配置
- 并发（同时打开的流数）: {concurrency}
- 总请求数: {stats['total']}（其中被 429 限流 {stats.get('rate_limited', 0)} 个、真实失败 {stats.get('failed', 0)} 个）

## 关键指标
- 接纳完成率（剔除429后被接纳流的 done 完成率）: {stats.get('accepted_success_rate', stats['success_rate'])}%
- 被限流率(429): {stats.get('rate_limited_rate', 0)}%
- 半完成率（收到 final 未收到 done，AI 完成但落表未完成）: {stats['final_only_rate']}%
- 首包时延 TTFB【仅接纳流，已剔除429】: P50={t['p50']}ms P95={t['p95']}ms P99={t['p99']}ms{rj_line}
- 端到端流时长（到 done）: P50={d['p50']/1000:.1f}s P95={d['p95']/1000:.1f}s P99={d['p99']/1000:.1f}s
- 错误样本: {list(stats.get('error_msgs', {}).keys())[:3]}"""
    try:
        llm = await _resolve_llm(model_id)
        resp = await llm.generate([{"role": "user", "content": prompt}])
        return resp.content
    except Exception as e:
        return f"AI 分析失败：{e}"


async def _sse_ai_advice_stepped(per_level, model_id: Optional[str] = None,
                                  prompt_id: Optional[str] = None) -> str:
    """阶梯并发的 AI 分析：喂入**整条容量曲线**（所有档位），让 AI 定位拐点，
    而不是只看最高档单点（单点会把"TTFB已暴涨/开始失败"误判成"容量充裕"）。"""
    rows = []
    for c, s in per_level:
        t = s["ttfb_ms"]
        d = s["total_ms"]
        na = s.get("accepted", 1) == 0
        ttfb_str = ("无接纳样本(全被429)" if na else
                    f"P50={t['p50']}ms P95={t['p95']}ms P99={t['p99']}ms")
        dur = f"流时长P95={d['p95']/1000:.1f}s" if s["success"] else "无成功样本"
        rows.append(f"- 并发{c}（{s['total']}流）: 接纳完成率{s.get('accepted_success_rate', 0)}% "
                    f"429率{s.get('rate_limited_rate', 0)}% 真实失败{s.get('failed', 0)}个 "
                    f"半完成{s.get('final_only_rate', 0)}% TTFB {ttfb_str} {dur}")
    curve = "\n".join(rows)
    instruction = await _resolve_advice_prompt(prompt_id, "specialized_sse_advice", _SSE_ADVICE_FALLBACK)
    prompt = f"""{instruction}

以下是**阶梯并发压测**结果，每档并发（同时打开的流数）递增。请基于**整条容量曲线的趋势**
分析，不要只看某一档单点。

## 各并发档位（按并发递增）
{curve}

判读要点（重要，避免误判）：
- **无 429 ≠ 容量充裕**：队列没满就不会 429，但超过处理槽后流会排队，排队期间无事件，
  表现为 **TTFB 随并发爬升**。TTFB 明显上涨就说明进入排队区。
- **真实失败/超时才是硬瓶颈**：TTFB/流时长出现接近客户端超时的值 = 排队太久卡死；
  真实失败率上升 = 该并发已处理不过来。
- 判断容量要综合「TTFB 拐点 + 失败何时出现」，不能只因 429=0 就说容量充裕。

请输出（中文，400字以内）：
1. **容量拐点定位**：TTFB 从哪一档开始明显爬升？真实失败从哪一档开始出现？
2. **推荐生产并发上限**（接纳完成率≈100% 且 TTFB 可接受）
3. **瓶颈判定**：排队（TTFB 爬升无 429）还是拒绝（429）主导？
4. **优化建议 + 监控阈值**"""
    try:
        llm = await _resolve_llm(model_id)
        resp = await llm.generate([{"role": "user", "content": prompt}])
        return resp.content
    except Exception as e:
        return f"AI 分析失败：{e}"


async def _asr_ai_advice(stats: Dict, concurrency: int, mode: str, model_id: Optional[str] = None,
                          prompt_id: Optional[str] = None) -> str:
    lat = stats["latency_ms"]
    rj_line = _rejection_line(stats.get("rejection_ms") or {}, unit_divisor=1000)
    gp_line = _gap_polling_line(stats.get("gap_polling"))
    instruction = await _resolve_advice_prompt(prompt_id, "specialized_asr_advice", _ASR_ADVICE_FALLBACK)
    prompt = f"""{instruction}

## 压测配置
- 输入模式: {'本地文件 multipart 直传' if mode == 'file' else 'OSS audioUrl'}
- 并发: {concurrency}
- 总请求数: {stats['total']}（其中被 429 限流 {stats.get('rate_limited', 0)} 个、真实失败 {stats.get('failed', 0)} 个）

## 关键指标
- 接纳成功率（剔除429后被接纳请求的业务成功率）: {stats.get('accepted_success_rate', stats['success_rate'])}%
- 被限流率(429): {stats.get('rate_limited_rate', 0)}%
- Provider 分布: {stats.get('provider_dist', {})}
- 端到端延迟【仅接纳请求，已剔除429】: P50={lat['p50']/1000:.1f}s P95={lat['p95']/1000:.1f}s P99={lat['p99']/1000:.1f}s{rj_line}{gp_line}
- 平均已处理时长 processedMs: {stats.get('processed_ms', {}).get('mean', 0)}
- 错误样本: {list(stats.get('error_msgs', {}).keys())[:3]}"""
    try:
        llm = await _resolve_llm(model_id)
        resp = await llm.generate([{"role": "user", "content": prompt}])
        return resp.content
    except Exception as e:
        return f"AI 分析失败：{e}"


async def _asr_ai_advice_stepped(per_level, mode: str, model_id: Optional[str] = None,
                                  prompt_id: Optional[str] = None) -> str:
    """阶梯并发的 AI 分析：喂入**整条容量曲线**（所有档位），让 AI 定位拐点，
    而不是只看最高档单点（单点会把"延迟已暴涨/开始失败"误判成"容量充裕"）。"""
    rows = []
    for c, s in per_level:
        lat = s["latency_ms"]
        na = s.get("accepted", 1) == 0
        lat_str = ("无接纳样本(全被429)" if na else
                   f"P50={lat['p50']/1000:.1f}s P95={lat['p95']/1000:.1f}s P99={lat['p99']/1000:.1f}s")
        gp = s.get("gap_polling")
        gp_str = (f" GAP_Q提交确认P50={gp['submit_ms']['p50']:.0f}ms 平均轮询{gp['poll_count']['mean']}次"
                  if gp else "")
        rows.append(f"- 并发{c}（{s['total']}请求）: 接纳成功率{s.get('accepted_success_rate', 0)}% "
                    f"429率{s.get('rate_limited_rate', 0)}% 真实失败{s.get('failed', 0)}个 "
                    f"延迟{lat_str}{gp_str}")
    curve = "\n".join(rows)
    instruction = await _resolve_advice_prompt(prompt_id, "specialized_asr_advice", _ASR_ADVICE_FALLBACK)
    prompt = f"""{instruction}

以下是{'本地文件直传' if mode == 'file' else 'OSS audioUrl'}模式的**阶梯并发压测**结果，
每档并发递增。请基于**整条容量曲线的趋势**分析，不要只看某一档单点。

## 各并发档位（按并发递增）
{curve}

判读要点（重要，避免误判）：
- **无 429 ≠ 容量充裕**：只要队列没满就不会 429，但超过处理槽后请求会排队，表现为
  **延迟随并发单调爬升**。延迟明显上涨就说明已进入排队区。
- **真实失败/超时才是硬瓶颈信号**：延迟 P99 出现接近客户端超时的值 = 请求排队太久卡到
  超时；真实失败率上升 = 该并发已处理不过来。
- 判断容量要综合看「延迟拐点 + 失败何时出现」，不能只因 429=0 就说容量充裕。

请输出（中文，400字以内）：
1. **容量拐点定位**：延迟从哪一档开始明显爬升？真实失败/超时从哪一档开始出现？
2. **推荐生产并发上限**：在接纳成功率≈100% 且延迟可接受前提下，安全并发大约是多少？
3. **瓶颈判定**：是排队（延迟爬升但无 429）还是拒绝（429）主导？结合限流参数说明。
4. **优化建议 + 监控阈值**（接纳成功率、延迟 P95、429率告警线）"""
    try:
        llm = await _resolve_llm(model_id)
        resp = await llm.generate([{"role": "user", "content": prompt}])
        return resp.content
    except Exception as e:
        return f"AI 分析失败：{e}"


# ============== 进度落库 + 跨 worker 停止信号 ==============
#
# 早期版本用 WebSocket 广播进度，但 gunicorn -w 4 是 4 个独立 worker 进程：
# POST /run 落在哪个 worker 就在哪个 worker 内存里跑压测，浏览器另开的 WebSocket
# 连接却可能被转发到别的 worker，两边内存不共享，广播根本送不到——实测卡在 0/0。
# 数据库是所有 worker 共享的，改成"进度写库 + 前端轮询 GET /runs/{id}"没有这个问题，
# /stop 同理也不能只碰内存里的 threading.Event（那也是发起压测的那个 worker 独有的），
# 改成往数据库写 status='stop_requested'，跑压测的那个 worker 在这个轮询循环里
# 定期读库发现请求后，再对自己手上那个 threading.Event 调用 .set()。

async def _run_progress_loop(run_id: str, progress_state: Dict,
                              stop_event: threading.Event, stop_loop: asyncio.Event) -> None:
    run_uuid = uuid.UUID(run_id)
    while not stop_loop.is_set():
        await asyncio.sleep(1)
        async with async_session_factory() as db:
            run = await db.get(SpecializedTestRun, run_uuid)
            if not run:
                continue
            if progress_state:
                run.report_summary = {"progress": dict(progress_state)}
            if run.status == "stop_requested" and not stop_event.is_set():
                stop_event.set()
            await db.commit()


async def _persist_result(run_id: str, *, status: str, total_requests: int,
                           success_rate: Optional[float], rate_limited_count: int,
                           p50_ms: Optional[float], p95_ms: Optional[float],
                           p99_ms: Optional[float], report_summary: Dict,
                           finished_at: Optional[datetime] = None) -> None:
    async with async_session_factory() as db:
        run = await db.get(SpecializedTestRun, uuid.UUID(run_id))
        if not run:
            return
        run.status = status
        run.total_requests = total_requests
        run.success_rate = success_rate
        run.rate_limited_count = rate_limited_count
        run.p50_ms = p50_ms
        run.p95_ms = p95_ms
        run.p99_ms = p99_ms
        run.report_summary = report_summary
        # finished_at 由调用方传入时，跟报告 markdown 里"压测结束时间"用的是同一个时间戳，
        # 避免两处各自 datetime.now() 出现几毫秒到几百毫秒的不一致。
        run.finished_at = finished_at or datetime.now(timezone.utc)
        await db.commit()


# ============== SSE 压测 ==============

def _append_full_response_md(report_md: str, fr: Dict) -> str:
    """单请求（并发=1 请求数=1）时，把完整响应拼进 markdown 报告末尾，方便下载/分享时也能核对。"""
    lines = [report_md, "", "## 完整响应（单请求调试）", "",
             f"- HTTP 状态码：`{fr.get('status')}`"]
    headers = fr.get("headers") or {}
    if headers:
        lines.append("- 响应头：")
        lines.extend(f"  - `{k}`: `{v}`" for k, v in headers.items())
    if "raw_sse" in fr:  # SSE 流式
        lines += ["", "### 解析后事件（event → data）", ""]
        for ev in (fr.get("events") or []):
            data = ev.get("data")
            data_str = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
            lines.append(f"- **`{ev.get('event')}`**")
            lines.append("  ```")
            lines.append(f"  {data_str}")
            lines.append("  ```")
        lines += ["", "### 原始 SSE 流", "", "```", fr.get("raw_sse", ""), "```"]
    else:  # ASR 单次 JSON
        lines += ["", "### 响应体（解密后）", "", "```json"]
        payload = fr.get("payload")
        lines.append(json.dumps(payload, ensure_ascii=False, indent=2) if payload is not None else "（无 payload）")
        lines += ["```", "", "### 原始响应文本", "", "```", fr.get("raw", ""), "```"]
    return "\n".join(lines)


def _make_sse_runner(base: SseStressRunner, concurrency: int, count: int) -> SseStressRunner:
    """按新的并发/请求数复制一份 Runner 参数（阶梯模式每档都要一个新实例）。"""
    return SseStressRunner(
        target=base.target, base_url=base.base_url, app_key=base.app_key,
        secret_key=base.secret_key, token=base.token, content=base.content,
        thinking=base.thinking, custom_prompt=base.custom_prompt,
        stream=base.stream, input_language=base.input_language,
        output_language=base.output_language, provider=base.provider,
        model=base.model, meeting_date=base.meeting_date,
        concurrency=concurrency, count=count, duration=base.duration,
        idle_timeout=base.idle_timeout, max_stream_s=base.max_stream_s,
        progress_state=base.progress_state,
        stop_event=base.stop_event, e2ee=base.e2ee, cert_pem=base.cert_pem,
    )


async def _run_sse_stress_task(run_id: str, runner: SseStressRunner, req: SseRunRequest,
                                target, cred: Dict, env_name: str, steps: Optional[list] = None,
                                started_at: Optional[datetime] = None) -> None:
    stop_loop = asyncio.Event()
    progress_task = asyncio.create_task(
        _run_progress_loop(run_id, runner.progress_state, runner.stop_event, stop_loop))

    wall_t0 = time.monotonic()
    try:
        if steps:
            per_level = []
            for i, lvl in enumerate(steps):
                if runner.stop_event and runner.stop_event.is_set():
                    break
                runner.progress_state.update({"level_idx": i + 1, "level_total": len(steps),
                                               "current_level": lvl})
                res = await _make_sse_runner(runner, lvl, lvl * req.waves).run()
                per_level.append((lvl, compute_sse_stats(res)))
        else:
            results = await runner.run()
    finally:
        stop_loop.set()
        progress_task.cancel()
    wall_elapsed = time.monotonic() - wall_t0
    finished_at = datetime.now(timezone.utc)

    if steps:
        if not per_level:
            await _persist_result(run_id, status="stopped", total_requests=0, success_rate=0.0,
                                   rate_limited_count=0, p50_ms=None, p95_ms=None, p99_ms=None,
                                   report_summary={"error": "阶梯压测未跑完任何一档就被停止"},
                                   finished_at=finished_at)
            return
        _, last_stats = per_level[-1]
        ai_advice = (await _sse_ai_advice_stepped(per_level, req.ai_model_id, req.ai_prompt_id)
                     if req.ai_advice else "（已跳过 AI 分析）")
        report_md = build_sse_stepped_report(per_level, target, req.waves, env_name, ai_advice,
                                              base_url=cred["base_url"], region="", e2ee=req.e2ee,
                                              started_at=started_at, finished_at=finished_at)
        total_failed = sum(s.get("failed", 0) for _, s in per_level)
        status = "success" if total_failed == 0 else "failed"
        t = last_stats["ttfb_ms"]
        summary = {
            "stepped": True,
            "per_level": [{"concurrency": c, "stats": s} for c, s in per_level],
            "ai_advice": ai_advice, "report_md": report_md,
        }
        await _persist_result(
            run_id, status=status, total_requests=sum(s["total"] for _, s in per_level),
            success_rate=last_stats["accepted_success_rate"],
            rate_limited_count=sum(s["rate_limited"] for _, s in per_level),
            p50_ms=t["p50"], p95_ms=t["p95"], p99_ms=t["p99"], report_summary=summary,
            finished_at=finished_at,
        )
        return

    if not results:
        await _persist_result(run_id, status="failed", total_requests=0, success_rate=0.0,
                               rate_limited_count=0, p50_ms=None, p95_ms=None, p99_ms=None,
                               report_summary={"error": "未收到任何响应，请检查 token/网络"},
                               finished_at=finished_at)
        return

    stats = compute_sse_stats(results, wall_elapsed_s=wall_elapsed)
    ai_advice = (await _sse_ai_advice(stats, runner.concurrency, req.ai_model_id, req.ai_prompt_id)
                 if req.ai_advice else "（已跳过 AI 分析）")
    report_md = build_sse_report(stats, target, runner.concurrency, runner.count, env_name,
                                  ai_advice, base_url=cred["base_url"], region="", e2ee=req.e2ee,
                                  started_at=started_at, finished_at=finished_at)

    status = "success" if stats["failed"] == 0 else "failed"
    t = stats["ttfb_ms"]
    summary = {"stats": stats, "ai_advice": ai_advice, "report_md": report_md}
    full_response = results[0].full_response if (runner.capture_full and results) else None
    if full_response:
        summary["full_response"] = full_response
        summary["report_md"] = _append_full_response_md(report_md, full_response)
    await _persist_result(
        run_id, status=status, total_requests=stats["total"],
        success_rate=stats["accepted_success_rate"], rate_limited_count=stats["rate_limited"],
        p50_ms=t["p50"], p95_ms=t["p95"], p99_ms=t["p99"],
        report_summary=summary, finished_at=finished_at,
    )


@router.post("/sse/run", response_model=RunResponse)
async def run_sse_stress(
    req: SseRunRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    env_name, all_vars = await _resolve_env_vars(req.environment_id)
    cred = _pick_credentials(all_vars, req.base_url_var, req.app_key_var, req.secret_key_var)
    token_val = _resolve_token(req.token, all_vars)

    try:
        target = load_spec("会议纪要摘要")
    except ValueError as e:
        raise HTTPException(500, str(e))

    cert_pem = None
    if req.e2ee:
        cert_pem = await _resolve_env_cert(req.environment_id, req.cert_variable_key, req.cert_id)

    steps = parse_sse_steps(req.concurrency_steps or "") if req.concurrency_mode == "stepped" else []
    if req.concurrency_mode == "stepped" and not steps:
        raise HTTPException(400, "阶梯模式需要提供有效的并发档位，如 25,50,100,200")
    top_concurrency = steps[0] if steps else req.concurrency
    top_count = (steps[0] * req.waves) if steps else req.count

    run_id = uuid.uuid4()
    run_started_at = datetime.now(timezone.utc)
    run = SpecializedTestRun(
        id=run_id, test_type="sse", api_name=target.name, env=env_name, region="",
        concurrency=top_concurrency, count=top_count, e2ee=req.e2ee, status="running",
        started_at=run_started_at,
    )
    db.add(run)
    await db.commit()

    stop_event = threading.Event()
    runner = SseStressRunner(
        target=target, base_url=cred["base_url"], app_key=cred["app_key"],
        secret_key=cred["secret_key"], token=token_val,
        content=req.content or DEFAULT_CONTENT,
        thinking=req.thinking, custom_prompt=req.custom_prompt,
        stream=req.stream, input_language=req.input_language,
        output_language=req.output_language, provider=req.provider,
        model=req.model, meeting_date=req.meeting_date,
        concurrency=top_concurrency, count=top_count, duration=req.duration,
        idle_timeout=req.idle_timeout, max_stream_s=req.max_stream_s,
        progress_state={}, stop_event=stop_event,
        e2ee=req.e2ee, cert_pem=cert_pem,
    )
    background_tasks.add_task(_run_sse_stress_task, str(run_id), runner, req, target, cred, env_name, steps,
                               started_at=run_started_at)
    return RunResponse(run_id=str(run_id), status="running")


# ============== ASR 压测 ==============

def _make_asr_runner(base: AsrStressRunner, concurrency: int, count: int) -> AsrStressRunner:
    return AsrStressRunner(
        target=base.target, base_url=base.base_url, app_key=base.app_key,
        secret_key=base.secret_key, token=base.token, mode=base.mode,
        audio_url=base.audio_url, audio_bytes=base.audio_bytes, audio_format=base.audio_format,
        chunk_start_ms=base.chunk_start_ms, chunk_end_ms=base.chunk_end_ms,
        is_final=base.is_final, workload_kind=base.workload_kind,
        gap_poll_interval=base.gap_poll_interval, gap_poll_timeout_s=base.gap_poll_timeout_s,
        asr_language=base.asr_language, asr_provider=base.asr_provider, asr_model=base.asr_model,
        concurrency=concurrency, count=count, duration=base.duration, timeout=base.timeout,
        progress_state=base.progress_state, stop_event=base.stop_event,
        e2ee=base.e2ee, cert_pem=base.cert_pem,
    )


async def _run_asr_stress_task(run_id: str, runner: AsrStressRunner, req: AsrRunRequest,
                                target, cred: Dict, env_name: str, steps: Optional[list] = None,
                                started_at: Optional[datetime] = None) -> None:
    stop_loop = asyncio.Event()
    progress_task = asyncio.create_task(
        _run_progress_loop(run_id, runner.progress_state, runner.stop_event, stop_loop))

    wall_t0 = time.monotonic()
    try:
        if steps:
            per_level = []
            for i, lvl in enumerate(steps):
                if runner.stop_event and runner.stop_event.is_set():
                    break
                runner.progress_state.update({"level_idx": i + 1, "level_total": len(steps),
                                               "current_level": lvl})
                res = await _make_asr_runner(runner, lvl, lvl * req.waves).run()
                per_level.append((lvl, compute_asr_stats(res)))
        else:
            results = await runner.run()
    finally:
        stop_loop.set()
        progress_task.cancel()
    wall_elapsed = time.monotonic() - wall_t0
    finished_at = datetime.now(timezone.utc)

    if steps:
        if not per_level:
            await _persist_result(run_id, status="stopped", total_requests=0, success_rate=0.0,
                                   rate_limited_count=0, p50_ms=None, p95_ms=None, p99_ms=None,
                                   report_summary={"error": "阶梯压测未跑完任何一档就被停止"},
                                   finished_at=finished_at)
            return
        _, last_stats = per_level[-1]
        ai_advice = (await _asr_ai_advice_stepped(per_level, req.mode, req.ai_model_id, req.ai_prompt_id)
                     if req.ai_advice else "（已跳过 AI 分析）")
        report_md = build_asr_stepped_report(per_level, target, req.waves, env_name, req.mode,
                                              ai_advice, base_url=cred["base_url"],
                                              region="", e2ee=req.e2ee,
                                              started_at=started_at, finished_at=finished_at)
        total_failed = sum(s.get("failed", 0) for _, s in per_level)
        status = "success" if total_failed == 0 else "failed"
        lat = last_stats["latency_ms"]
        summary = {
            "stepped": True,
            "per_level": [{"concurrency": c, "stats": s} for c, s in per_level],
            "ai_advice": ai_advice, "report_md": report_md,
        }
        await _persist_result(
            run_id, status=status, total_requests=sum(s["total"] for _, s in per_level),
            success_rate=last_stats["accepted_success_rate"],
            rate_limited_count=sum(s["rate_limited"] for _, s in per_level),
            p50_ms=lat["p50"], p95_ms=lat["p95"], p99_ms=lat["p99"], report_summary=summary,
            finished_at=finished_at,
        )
        return

    if not results:
        await _persist_result(run_id, status="failed", total_requests=0, success_rate=0.0,
                               rate_limited_count=0, p50_ms=None, p95_ms=None, p99_ms=None,
                               report_summary={"error": "未收到任何响应，请检查 token/网络"},
                               finished_at=finished_at)
        return

    stats = compute_asr_stats(results, wall_elapsed_s=wall_elapsed)
    ai_advice = (await _asr_ai_advice(stats, runner.concurrency, req.mode, req.ai_model_id, req.ai_prompt_id)
                 if req.ai_advice else "（已跳过 AI 分析）")
    report_md = build_asr_report(stats, target, runner.concurrency, runner.count, env_name, req.mode,
                                  ai_advice, base_url=cred["base_url"], region="", e2ee=req.e2ee,
                                  started_at=started_at, finished_at=finished_at)

    status = "success" if stats["failed"] == 0 else "failed"
    lat = stats["latency_ms"]
    summary = {"stats": stats, "ai_advice": ai_advice, "report_md": report_md}
    full_response = results[0].full_response if (runner.capture_full and results) else None
    if full_response:
        summary["full_response"] = full_response
        summary["report_md"] = _append_full_response_md(report_md, full_response)
    await _persist_result(
        run_id, status=status, total_requests=stats["total"],
        success_rate=stats["accepted_success_rate"], rate_limited_count=stats["rate_limited"],
        p50_ms=lat["p50"], p95_ms=lat["p95"], p99_ms=lat["p99"],
        report_summary=summary, finished_at=finished_at,
    )


@router.post("/asr/upload-oss")
async def upload_asr_oss(
    environment_id: str = Form(...),
    base_url_var: str = Form(...),
    app_key_var: str = Form(...),
    secret_key_var: str = Form(...),
    token: str = Form(...),
    audio_file: UploadFile = File(...),
    user: User = Depends(get_current_active_user),
):
    """独立的"先传 OSS 拿 URL"动作，对应 api-test 原版 UI 里 FunASR(断网) 模式下的
    "上传到 OSS 并填入 URL"按钮——跟"开始压测"是两步交互，不是压测请求本身的一部分。
    上传成功后前端把返回的 URL 填进 audioUrl 输入框，供后续压测直接复用。"""
    _, all_vars = await _resolve_env_vars(environment_id)
    cred = _pick_credentials(all_vars, base_url_var, app_key_var, secret_key_var)
    token_val = _resolve_token(token, all_vars)
    content = await audio_file.read()
    if not content:
        raise HTTPException(400, "音频文件为空")
    try:
        # oss_uploader 内部用的是同步 httpx.post + oss2 SDK（oss2 没有异步客户端，没法绕开），
        # 这里必须 asyncio.to_thread 丢进线程池执行——否则这个同步阻塞调用会卡住整个
        # worker 的事件循环，同一 worker 上其他正在跑的压测（进度轮询、并发请求）全部跟着
        # 卡死。之前漏了这一步，实测导致同 worker 上一个正在跑的 ASR 压测卡在 0 进度不动。
        url = await asyncio.to_thread(
            oss_uploader.upload_local_audio,
            cred["base_url"], cred["app_key"], cred["secret_key"], token_val,
            content, filename=audio_file.filename or "audio.bin", log=None)
    except Exception as e:
        raise HTTPException(502, f"OSS 上传失败: {e}")
    return {"url": url}


@router.post("/asr/run", response_model=RunResponse)
async def run_asr_stress(
    background_tasks: BackgroundTasks,
    environment_id: str = Form(...),
    base_url_var: str = Form(...),
    app_key_var: str = Form(...),
    secret_key_var: str = Form(...),
    token: str = Form(...),
    mode: str = Form(...),
    audio_url: Optional[str] = Form(None),
    audio_format: str = Form("ogg"),
    chunk_start_ms: int = Form(0),
    chunk_end_ms: int = Form(30000),
    is_final: bool = Form(False),
    workload_kind: str = Form("CHUNK_Q"),
    gap_poll_interval: float = Form(5.0),
    gap_poll_timeout: float = Form(300.0),
    asr_language: Optional[str] = Form(None),
    asr_provider: Optional[str] = Form(None),
    asr_model: Optional[str] = Form(None),
    concurrency: int = Form(1),
    count: int = Form(1),
    concurrency_mode: str = Form("single"),
    concurrency_steps: Optional[str] = Form(None),
    waves: int = Form(1),
    duration: Optional[int] = Form(None),
    timeout: float = Form(600.0),
    e2ee: bool = Form(True),
    cert_variable_key: Optional[str] = Form(None),
    cert_id: Optional[str] = Form(None),
    ai_advice: bool = Form(True),
    ai_model_id: Optional[str] = Form(None),
    ai_prompt_id: Optional[str] = Form(None),
    upload_oss: bool = Form(False, description="mode=file 时，是否先传 OSS 拿 URL 再走 audioUrl 链路"),
    audio_file: Optional[UploadFile] = File(None),
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """multipart 表单：文件模式传 audio_file，URL 模式传 audio_url。"""
    req = AsrRunRequest(
        environment_id=environment_id, base_url_var=base_url_var, app_key_var=app_key_var,
        secret_key_var=secret_key_var, token=token, mode=mode, audio_url=audio_url,
        audio_format=audio_format,
        chunk_start_ms=chunk_start_ms, chunk_end_ms=chunk_end_ms, is_final=is_final,
        workload_kind=workload_kind,
        gap_poll_interval=gap_poll_interval, gap_poll_timeout=gap_poll_timeout,
        asr_language=asr_language, asr_provider=asr_provider, asr_model=asr_model,
        concurrency=concurrency, count=count,
        concurrency_mode=concurrency_mode, concurrency_steps=concurrency_steps, waves=waves,
        duration=duration, timeout=timeout, e2ee=e2ee, cert_variable_key=cert_variable_key,
        cert_id=cert_id, ai_advice=ai_advice, ai_model_id=ai_model_id, ai_prompt_id=ai_prompt_id,
    )
    if req.mode not in ("file", "url"):
        raise HTTPException(400, "mode 必须是 file 或 url")
    if req.workload_kind not in ("CHUNK_Q", "GAP_Q"):
        raise HTTPException(400, "workload_kind 必须是 CHUNK_Q 或 GAP_Q")
    if req.mode == "file" and audio_file is None:
        raise HTTPException(400, "mode=file 需要上传 audio_file")
    if req.mode == "url" and not req.audio_url:
        raise HTTPException(400, "mode=url 需要提供 audio_url")

    env_name, all_vars = await _resolve_env_vars(req.environment_id)
    cred = _pick_credentials(all_vars, req.base_url_var, req.app_key_var, req.secret_key_var)
    token_val = _resolve_token(req.token, all_vars)

    audio_bytes: Optional[bytes] = None
    audio_filename = ""
    audio_url_final = req.audio_url
    if req.mode == "file":
        assert audio_file is not None
        audio_bytes = await audio_file.read()
        audio_filename = audio_file.filename or "audio.bin"
        if not audio_bytes:
            raise HTTPException(400, "音频文件为空")

    # agent-os 已把联网直传 / OSS audioUrl 两条链路合并进同一个 Provider 中立入口，
    # 不再需要按 mode 选不同 spec —— 只有一个目标了。
    try:
        target = load_spec("统一ASR")
    except ValueError as e:
        raise HTTPException(500, str(e))

    cert_pem = None
    if req.e2ee:
        cert_pem = await _resolve_env_cert(req.environment_id, req.cert_variable_key, req.cert_id)

    # 断网补偿链路：先把本地文件传 OSS 拿签名 URL，再切到 url 模式（复刻真实链路）
    effective_mode = req.mode
    if req.mode == "file" and upload_oss:
        try:
            # 同步阻塞调用必须丢线程池，见 upload_asr_oss 端点里的详细说明
            audio_url_final = await asyncio.to_thread(
                oss_uploader.upload_local_audio,
                cred["base_url"], cred["app_key"], cred["secret_key"], token_val, audio_bytes,
                filename=audio_filename, log=None)
        except Exception as e:
            raise HTTPException(502, f"OSS 上传失败: {e}")
        audio_bytes = None
        effective_mode = "url"

    # OSS 补传（断网期间封口、恢复后整段补传）必须走 GAP_Q：服务端按 CHUNK_Q 连续分片
    # 处理时只认 chunkEndMs 时间窗内的短音频，长音频会被截断或拒绝。GAP_Q 的 chunkBoundary=
    # FINAL 由 AsrStressRunner._build_meta 强制，这里不用管。
    effective_workload_kind = req.workload_kind
    if upload_oss:
        effective_workload_kind = "GAP_Q"

    steps = parse_asr_steps(req.concurrency_steps or "") if req.concurrency_mode == "stepped" else []
    if req.concurrency_mode == "stepped" and not steps:
        raise HTTPException(400, "阶梯模式需要提供有效的并发档位，如 5,10,20,50")
    top_concurrency = steps[0] if steps else req.concurrency
    top_count = (steps[0] * req.waves) if steps else req.count

    run_id = uuid.uuid4()
    run_started_at = datetime.now(timezone.utc)
    run = SpecializedTestRun(
        id=run_id, test_type="asr", api_name=target.name, env=env_name, region="",
        concurrency=top_concurrency, count=top_count, e2ee=req.e2ee, status="running",
        started_at=run_started_at,
    )
    db.add(run)
    await db.commit()

    stop_event = threading.Event()
    runner = AsrStressRunner(
        target=target, base_url=cred["base_url"], app_key=cred["app_key"],
        secret_key=cred["secret_key"], token=token_val,
        mode=effective_mode,
        audio_url=audio_url_final, audio_bytes=audio_bytes,
        audio_format=req.audio_format, chunk_start_ms=req.chunk_start_ms,
        chunk_end_ms=req.chunk_end_ms, is_final=req.is_final,
        workload_kind=effective_workload_kind,
        gap_poll_interval=req.gap_poll_interval, gap_poll_timeout_s=req.gap_poll_timeout,
        asr_language=req.asr_language, asr_provider=req.asr_provider, asr_model=req.asr_model,
        concurrency=top_concurrency, count=top_count, duration=req.duration,
        timeout=req.timeout, progress_state={}, stop_event=stop_event,
        e2ee=req.e2ee, cert_pem=cert_pem,
    )
    background_tasks.add_task(_run_asr_stress_task, str(run_id), runner, req, target, cred, env_name, steps,
                               started_at=run_started_at)
    return RunResponse(run_id=str(run_id), status="running")


# ============== 停止 / 历史 ==============

@router.post("/{run_id}/stop")
async def stop_run(
    run_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """写 status='stop_requested' 到数据库（跨 worker 共享），跑压测的那个 worker
    在自己的进度轮询循环里读到这个状态后，再对本地的 threading.Event 调用 .set()。

    幂等：已经在 stop_requested 中途（比如用户手抖点了两下"停止"，或者前端还没
    来得及禁用按钮）直接算成功，不报错——重复喊"停"不该被当成错误操作。
    """
    run = await db.get(SpecializedTestRun, uuid.UUID(run_id))
    if not run:
        raise HTTPException(404, "记录不存在")
    if run.status == "stop_requested":
        return {"status": "stopping"}
    if run.status != "running":
        raise HTTPException(400, f"该压测已经结束（状态：{run.status}），无需停止")
    run.status = "stop_requested"
    await db.commit()
    return {"status": "stopping"}


@router.get("/runs")
async def list_runs(
    test_type: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    stmt = select(SpecializedTestRun).order_by(SpecializedTestRun.started_at.desc())
    if test_type:
        stmt = stmt.where(SpecializedTestRun.test_type == test_type)
    stmt = stmt.offset(offset).limit(limit)
    result = await db.execute(stmt)
    runs = result.scalars().all()
    return [r.to_dict() for r in runs]


@router.get("/runs/{run_id}")
async def get_run(
    run_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    run = await db.get(SpecializedTestRun, uuid.UUID(run_id))
    if not run:
        raise HTTPException(404, "记录不存在")
    return run.to_dict()


# ============== HTML 报告（公开分享链接，不需要登录） ==============
#
# 跟 report_md 内容同源（同一份 report_summary.report_md 转成 HTML），只是多一层
# 渲染，不是独立生成逻辑，避免两份报告内容不一致。特意不接 get_current_active_user——
# 这是给"分享链接"用的，收到链接的人不需要有 AI-TestOps 账号也能直接打开看。
# run_id 是 UUIDv4（122 位随机熵），不做鉴权也不可枚举猜测，等同于一个专属分享 token。

_TEST_TYPE_NAMES = {"sse": "SSE流式压测", "asr": "ASR压测"}


def _report_title(run: SpecializedTestRun) -> str:
    type_name = _TEST_TYPE_NAMES.get(run.test_type, run.test_type)
    when = run.started_at or run.created_at
    date_str = when.strftime("%Y-%m-%d") if when else ""
    return f"专项测试 · {type_name} · {date_str}"


def _render_report_html(run: SpecializedTestRun, md_text: str) -> str:
    import markdown as md_lib

    title = _report_title(run)
    body_html = md_lib.markdown(md_text, extensions=["tables", "fenced_code"])
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
          max-width: 900px; margin: 40px auto; padding: 0 24px 60px; color: #1f2329; line-height: 1.7; }}
  h1.report-title {{ font-size: 22px; border-bottom: 2px solid #1677ff; padding-bottom: 10px; }}
  .report-meta {{ color: #8a919e; font-size: 13px; margin-bottom: 24px; }}
  h1, h2, h3 {{ margin-top: 28px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 12px 0; }}
  th, td {{ border: 1px solid #e5e6eb; padding: 6px 12px; text-align: left; font-size: 14px; }}
  th {{ background: #f5f6f7; }}
  code {{ background: #f5f6f7; padding: 2px 4px; border-radius: 3px; font-size: 13px; }}
  pre {{ background: #f5f6f7; padding: 12px; border-radius: 6px; overflow-x: auto; }}
</style>
</head>
<body>
<h1 class="report-title">{title}</h1>
<p class="report-meta">记录 ID：{run.id}　·　状态：{run.status}</p>
{body_html}
</body>
</html>"""


@router.get("/runs/{run_id}/report.html", response_class=HTMLResponse)
async def get_run_report_html(run_id: str, db: AsyncSession = Depends(get_async_session)):
    run = await db.get(SpecializedTestRun, uuid.UUID(run_id))
    if not run:
        raise HTTPException(404, "记录不存在")
    md_text = (run.report_summary or {}).get("report_md")
    if not md_text:
        raise HTTPException(404, "该记录还没有可用的报告内容（可能还在跑，或已跑失败未生成报告）")
    return HTMLResponse(_render_report_html(run, md_text))


class SpecUpdatePayload(BaseModel):
    filename: str
    content: str


@router.get("/specs")
async def list_or_get_specs(
    filename: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
):
    """获取专项测试接口配置 (specs) 列表或指定 JSON 内容。"""
    from app.services.specialized_testing.signing import _SPECS_DIR
    import json

    if not _SPECS_DIR.exists():
        _SPECS_DIR.mkdir(parents=True, exist_ok=True)

    if filename:
        target_path = (_SPECS_DIR / filename).resolve()
        if not target_path.is_relative_to(_SPECS_DIR) or not target_path.is_file() or not filename.endswith(".json"):
            raise HTTPException(status_code=400, detail="非法的配置文件名")
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                content_str = f.read()
            return {"filename": filename, "content": content_str}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"读取文件失败: {str(e)}")

    result = []
    for p in sorted(_SPECS_DIR.glob("*.json")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            name = data.get("name", p.stem)
        except Exception:
            name = p.stem
        result.append({
            "filename": p.name,
            "name": name,
            "stem": p.stem,
            "updated_at": datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat()
        })
    return result


@router.put("/specs")
async def update_spec(
    payload: SpecUpdatePayload,
    current_user: User = Depends(get_current_active_user),
):
    """更新专项测试接口 JSON 配置文件。"""
    from app.services.specialized_testing.signing import _SPECS_DIR
    import json

    if not payload.filename or not payload.filename.endswith(".json"):
        raise HTTPException(status_code=400, detail="文件名必须以 .json 结尾")

    target_path = (_SPECS_DIR / payload.filename).resolve()
    if not target_path.is_relative_to(_SPECS_DIR):
        raise HTTPException(status_code=400, detail="非法的目标路径")

    try:
        parsed_data = json.loads(payload.content)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"JSON 格式无效: {str(e)}")

    formatted_content = json.dumps(parsed_data, ensure_ascii=False, indent=2)

    try:
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(formatted_content)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存配置文件失败: {str(e)}")

    return {"message": "配置文件更新成功", "filename": payload.filename}
