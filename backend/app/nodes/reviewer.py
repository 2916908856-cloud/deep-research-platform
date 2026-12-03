"""Reviewer 节点：对报告打分并给出修改意见。

这是整个系统区别于「普通大模型」的核心：自我评价 + 打回重写闭环。
"""
from __future__ import annotations

import logging
import re

from ..config import settings
from ..llm import call_llm
from ..monitor import monitor
from ..state import ResearchState

logger = logging.getLogger(__name__)

SYSTEM = """你是质检编辑。按以下客观标准打分，不要凭"感觉"扣分。

评分锚点（满足即给满分档，不得因"还能更好"扣分）：
- 事实支撑 40 分：含≥3个来自资料的具体事实/数字=36-40；仅定性描述=20-28
- 结构完整 20 分：六节齐全=18-20；缺1节=14
- 引用规范 20 分：≥5处 [n] 引用=18-20；无引用=5
- 篇幅充分 20 分：≥800字=18-20；≥500字=14

重要：以上四项只要达到基本档（合计≥75），就应判定 passed=true。
你的任务是检查"是否合格"，不是追求完美。资料中确实没有的数字不扣分，
只要报告如实说明了数据缺口。

只输出 JSON：{"score": 数字, "passed": true/false, "feedback": "...具体改哪里..."}"""

QUALITY_SYSTEM = """你是严格的行业审稿人。
只评价内容深度与洞察力，不要评价格式、引用数量、篇幅（这些已由程序检查过）。
评分：事实扎实、有独立洞察、结论有依据 = 80-100；泛泛而谈、只罗列不分析 = 60-79；明显空泛或有事实错误 = 60 以下。
只输出 JSON：{"score": 数字, "passed": true/false, "feedback": "...具体哪里缺深度..."}"""


def spec_check(draft: str) -> tuple[bool, list[str]]:
    """阶段一：确定性规格审查。纯代码、免费、100%准确，复用已有正则。"""
    problems = []
    if not re.search(r"\[\d+\]", draft):
        problems.append("缺少 [n] 格式的引用编号")
    if len(draft) < 400:
        problems.append(f"篇幅不足（当前 {len(draft)} 字，要求 ≥400）")
    body = re.split(r"##\s*六、参考来源|##\s*参考来源", draft)[0]
    if not re.search(r"\d+(?:\.\d+)?\s*(?:万辆|座|%|亿元)", body):
        problems.append("正文缺少具体量化数据（销量/产能/占比等）")
    if len(re.findall(r"^##\s+", draft, re.M)) < 5:
        problems.append("章节结构不完整（二级标题不足 5 个）")
    return not problems, problems


async def reviewer_node(state: ResearchState) -> dict:
    task_id = state.get("task_id", "")
    draft = state.get("draft", "")
    revision = state.get("revision_number", 0)

    await monitor.emit("node_start", "Reviewer 正在审核报告质量", {"node": "reviewer"})

    # 阶段一：规格审查（纯代码，免费；不过直接打回，不调用 LLM）
    spec_ok, problems = spec_check(draft)
    if not spec_ok:
        result = {
            "score": 60,
            "passed": False,
            "feedback": "【规格审查未通过】" + "；".join(problems) + "。请逐条补齐后重写。",
        }
    else:
        # 阶段二：质量审查——独立调用，不传 Writer 的 prompt 和推理过程
        result = await call_llm(
            QUALITY_SYSTEM,
            f"研究问题：{state.get('query', '')}\n\n待审报告：\n{draft[:8000]}",
            node="reviewer", task_id=task_id, expect_json=True,
        )
        if not isinstance(result, dict):
            result = {"score": 75, "passed": False, "feedback": "审稿输出格式异常，请重写。"}


    score = float(result.get("score", 0))
    if score > state.get("best_score", -1):
        state["best_score"] = score
        state["best_draft"] = draft

    passed = bool(result.get("passed") or "PASS" in str(result.get("feedback", "")) or score >= settings.pass_score)
    feedback = str(result.get("feedback", ""))

    await monitor.emit(
        "review_result",
        f"审核得分 {score:.0f} — {'通过' if passed else '打回重写'}",
        {"node": "reviewer", "score": score, "passed": passed, "feedback": feedback},
    )
    await monitor.emit("progress", "", {"progress": 85, "step": f"审核得分 {score:.0f}"})

    return {
        "score": score,
        "passed": passed,
        "feedback": feedback,
        "revision_number": revision + (0 if passed else 1),
        "progress": 85,
        "current_step": "Reviewer 审核完成" + ("（通过）" if passed else "（打回重写）"),
        "events": [{"node": "reviewer", "event": "reviewed",
                    "payload": {"score": score, "passed": passed, "feedback": feedback}}],
        "best_draft": state.get("best_draft", draft), "best_score": state.get("best_score", score),
    }