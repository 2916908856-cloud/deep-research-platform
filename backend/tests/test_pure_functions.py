"""单元测试：纯函数，零成本、毫秒级、100% 确定性。

面试讲法：
「核心逻辑我做了单元测试，比如 LLM 输出容错——大模型偶尔会返回带解释文字、
带 markdown 围栏、甚至单引号的伪 JSON，我用 14 个用例覆盖了这些抖动，
保证一次偶发格式错误不会让整个任务失败。这正是之前真实跑时踩过的坑。」
"""
from __future__ import annotations

import pytest

from app.llm import _extract_json
from app.nodes.reviewer import spec_check
from app.tools.cache import SimpleCache
from app.tools.report_cache import similarity, query_hash
from app import db


# ---------------- LLM JSON 容错 ----------------
class TestExtractJson:
    @pytest.mark.parametrize("text, expect", [
        ('{"score": 85, "passed": true}', {"score": 85, "passed": True}),
        ('```json\n{"score": 85}\n```', {"score": 85}),
        ('分析如下：\n{"score": 78, "passed": false}\n以上。', {"score": 78, "passed": False}),
        ("{'score': 90, 'passed': true}", {"score": 90, "passed": True}),
        ('[{"task": "a"}, {"task": "b"}]', [{"task": "a"}, {"task": "b"}]),
        ('```\n[1, 2, 3]\n```', [1, 2, 3]),
        ('前置说明 {"a":1,"b":{"c":2}} 后置说明', {"a": 1, "b": {"c": 2}}),
        ('```JSON\n{"x": "}"}\n```', {"x": "}"}),
    ])
    def test_valid_variants(self, text, expect):
        assert _extract_json(text) == expect

    @pytest.mark.parametrize("text", ["", "   ", "完全没有 JSON，只是一段话", "```json\n不完整", "{broken}"])
    def test_invalid_raises(self, text):
        with pytest.raises(ValueError, match="JSON"):
            _extract_json(text)


# ---------------- 规格审查判据 ----------------
GOOD_REPORT = """## 一、背景与研究范围
本报告聚焦比亚迪2025年出海战略，覆盖欧洲、南美与东南亚三大区域。
比亚迪2025年海外销量达1049601辆，同比增长145% [1]，增速显著高于行业平均。
研究口径以公开年报与第三方销量统计为准，时间范围为2025年1月至12月，
所有数据均标注来源，缺失项在正文如实说明，不做无依据推算。

## 二、海外市场布局
欧洲市场占比约30% [2]，匈牙利工厂规划产能15万辆，本地化生产逐步落地。
巴西市场采取整车出口与本地建厂并行策略，投资总额已公开披露。
东南亚则以泰国、印尼为支点，依托右舵车型切入，渠道建设仍处于早期阶段。
三个区域的政策环境与竞争格局差异明显，需分别评估而非统一外推。

## 三、竞争格局对比
与特斯拉对比，比亚迪海外业务毛利率18.6% [3]，成本结构具备垂直整合优势。
特斯拉在品牌溢价与充电网络方面领先，但产品迭代节奏相对保守。
两家企业在欧洲市场的直接竞争将从价格转向服务与本地化深度。
本报告仅基于公开数据对比，未披露的财务细项已在下文标注为数据缺口。

## 四、风险与不确定性
关税政策变化可能影响出海节奏 [4]，欧盟反补贴税率仍存在调整空间。
汇率波动与海运成本同样会侵蚀海外利润率，需纳入敏感性分析。
上述风险因素的具体影响幅度缺乏公开披露，本报告不做精确预测，
仅建立可监控的指标体系供后续跟踪验证。

## 五、结论与建议
建议加速本地化，2026年目标海外销量150万辆 [5]，并优先布局匈牙利与巴西产能。
同时建立关税与汇率的月度监控机制，按季度校准海外业务盈利模型。
对数据缺口部分，建议通过供应链调研与经销商访谈补充一手信息。

## 六、参考来源
[1] 比亚迪2025年年报 [2] 第三方销量统计 [3] 行业对比研究
[4] 欧盟贸易政策公告 [5] 公司战略规划披露
"""


class TestSpecCheck:
    def test_good_report_passes(self):
        ok, problems = spec_check(GOOD_REPORT)
        assert ok and problems == []

    def test_missing_citations_fails(self):
        draft = GOOD_REPORT.replace("[1]", "").replace("[2]", "").replace("[3]", "").replace("[4]", "").replace("[5]", "")
        ok, problems = spec_check(draft)
        assert not ok
        assert any("引用编号" in p for p in problems)

    def test_too_short_fails(self):
        ok, problems = spec_check("## 一、背景\n只有一句话 [1]。")
        assert not ok
        assert any("篇幅不足" in p for p in problems)

    def test_no_quantitative_data_fails(self):
        draft = GOOD_REPORT.replace("1049601辆", "很多辆").replace("145%", "大幅").replace("30%", "较高").replace("15万辆", "若干").replace("18.6%", "可观").replace("150万辆", "更多")
        ok, problems = spec_check(draft)
        assert not ok
        assert any("量化数据" in p for p in problems)


# ---------------- 相似度阈值 ----------------
class TestSimilarity:
    def test_identical_is_one(self):
        assert similarity("比亚迪出海战略", "比亚迪出海战略") == 1.0

    @pytest.mark.parametrize("a,b", [
        ("比亚迪2025年出海战略与海外销量", "比亚迪出海战略2025海外销量"),  # 0.688
        ("比亚迪2025年出海战略", "比亚迪2025年财报分析"),                    # 0.667
        ("比亚迪出海战略", "特斯拉出海战略"),                                # 0.571
        ("比亚迪出海战略", "Python排序算法教程"),                            # 0.0
    ])
    def test_dangerous_pairs_below_threshold(self, a, b):
        """危险区必须低于 0.70，否则用户搜特斯拉会拿到比亚迪的报告。"""
        assert similarity(a, b) < 0.70

    @pytest.mark.parametrize("a,b", [
        ("新能源汽车出海战略研究", "新能源车出海战略"),          # 0.842
        ("帮我调研一下比亚迪出海战略", "比亚迪出海战略"),          # 0.700
    ])
    def test_good_paraphrases_above_threshold(self, a, b):
        assert similarity(a, b) >= 0.70

    def test_query_hash_normalizes_punctuation(self):
        assert query_hash("比亚迪，2025年出海战略。") == query_hash("比亚迪2025年出海战略")


# ---------------- 缓存 LRU / TTL ----------------
class TestSimpleCache:
    def test_set_get(self):
        c = SimpleCache(ttl=60)
        c.set("k", {"v": 1})
        assert c.get("k") == {"v": 1}

    def test_ttl_expiry(self, monkeypatch):
        import time as time_module
        original_time = time_module.time          # patch 前保存原始函数，避免 lambda 递归调用自己
        c = SimpleCache(ttl=1)
        c.set("k", "old")
        monkeypatch.setattr("app.tools.cache.time.time", lambda: original_time() + 10)
        assert c.get("k") is None

    def test_lru_eviction(self):
        c = SimpleCache(ttl=60, max_size=2)
        c.set("a", 1)
        c.set("b", 2)
        c.get("a")          # a 变最近使用
        c.set("c", 3)       # 应淘汰 b
        assert c.get("b") is None
        assert c.get("a") == 1 and c.get("c") == 3

    def test_disabled_cache_is_noop(self, monkeypatch):
        from app.config import settings
        monkeypatch.setattr(settings, "cache_enabled", False)
        c = SimpleCache(ttl=60)
        c.set("k", 1)
        assert c.get("k") is None


# ---------------- 偏好记忆 ----------------
class TestPreferenceMemory:
    def test_requires_two_hits(self):
        db.observe_preference("u1", "s1", "style", "要量化数据")
        assert db.get_memories("u1", "s1") == {}      # 第一次不落库
        db.observe_preference("u1", "s1", "style", "要量化数据")
        assert db.get_memories("u1", "s1")["style"] == "要量化数据"

    def test_isolated_by_session(self):
        # 每个 session 各自命中 2 次才落库，会话之间不串扰
        db.observe_preference("u1", "s1", "style", "简短")
        db.observe_preference("u1", "s1", "style", "简短")
        db.observe_preference("u1", "s2", "style", "详细")
        assert db.get_memories("u1", "s1")["style"] == "简短"
        assert db.get_memories("u1", "s2") == {}      # s2 只有一次，不落库
        db.observe_preference("u1", "s2", "style", "详细")
        assert db.get_memories("u1", "s2")["style"] == "详细"
