<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import * as echarts from 'echarts'
import { getJSON } from '../api'

const overview = ref<Record<string, any>>({})
const nodes = ref<any[]>([])
const trends = ref<any[]>([])
const tasks = ref<any[]>([])
const loading = ref(true)

const nodeChart = ref<HTMLElement | null>(null)
const trendChart = ref<HTMLElement | null>(null)
const donutChart = ref<HTMLElement | null>(null)
const costChart = ref<HTMLElement | null>(null)
const charts: echarts.ECharts[] = []

const successRate = computed(() => {
  const total = overview.value.total_tasks || 0
  return total ? Math.round(((overview.value.success_tasks || 0) / total) * 100) : 0
})
const fmt = (n: number) => n >= 10000 ? (n / 10000).toFixed(1) + 'w' : String(n)
const sec = (ms: number) => ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : ms + 'ms'

const AXIS_COLOR = 'rgba(139,151,179,0.45)'
const SPLIT_COLOR = 'rgba(139,151,179,0.1)'
const TEXT_COLOR = '#8b97b3'
const GRAD_BLUE = new echarts.graphic.LinearGradient(0, 0, 0, 1, [
  { offset: 0, color: '#5b8cff' }, { offset: 1, color: 'rgba(91,140,255,0.15)' },
])
const GRAD_PURPLE = new echarts.graphic.LinearGradient(0, 0, 0, 1, [
  { offset: 0, color: '#a06bff' }, { offset: 1, color: 'rgba(160,107,255,0.15)' },
])

function initCharts() {
  // 1. 节点 Token 消耗（渐变柱状）
  if (nodeChart.value) {
    const c = echarts.init(nodeChart.value)
    charts.push(c)
    c.setOption({
      tooltip: { trigger: 'axis', backgroundColor: '#131b30', borderColor: 'rgba(139,151,179,.25)', textStyle: { color: '#eaf0fb' },
        formatter: (p: any) => `${p[0].name}<br/>Token <b>${p[0].value.toLocaleString()}</b>` },
      grid: { left: 68, right: 24, top: 24, bottom: 28 },
      xAxis: { type: 'category', data: nodes.value.map(n => n.node), axisLabel: { color: TEXT_COLOR, fontFamily: 'JetBrains Mono' }, axisLine: { lineStyle: { color: 'rgba(139,151,179,.2)' } }, axisTick: { show: false } },
      yAxis: { type: 'value', name: 'Tokens', nameTextStyle: { color: TEXT_COLOR }, axisLabel: { color: TEXT_COLOR, formatter: (v: number) => fmt(v) }, splitLine: { lineStyle: { color: SPLIT_COLOR } } },
      series: [{ type: 'bar', barWidth: '46%', data: nodes.value.map(n => n.total_tokens), itemStyle: { color: GRAD_BLUE, borderRadius: [6, 6, 0, 0] }, emphasis: { itemStyle: { color: '#7aa0ff' } } }],
    })
  }

  // 2. 任务量与平均耗时趋势（双轴折线）
  if (trendChart.value) {
    const c = echarts.init(trendChart.value)
    charts.push(c)
    c.setOption({
      tooltip: { trigger: 'axis', backgroundColor: '#131b30', borderColor: 'rgba(139,151,179,.25)', textStyle: { color: '#eaf0fb' } },
      legend: { bottom: 0, textStyle: { color: TEXT_COLOR }, data: ['任务数', '平均耗时'] },
      grid: { left: 52, right: 58, top: 24, bottom: 46 },
      xAxis: { type: 'category', data: trends.value.map(t => t.day), axisLabel: { color: TEXT_COLOR, fontSize: 11 }, axisLine: { lineStyle: { color: 'rgba(139,151,179,.2)' } }, axisTick: { show: false } },
      yAxis: [
        { type: 'value', name: '任务', nameTextStyle: { color: TEXT_COLOR }, axisLabel: { color: TEXT_COLOR }, splitLine: { lineStyle: { color: SPLIT_COLOR } } },
        { type: 'value', name: '耗时(s)', nameTextStyle: { color: TEXT_COLOR }, axisLabel: { color: TEXT_COLOR, formatter: (v: number) => (v / 1000).toFixed(0) }, splitLine: { show: false } },
      ],
      series: [
        { name: '任务数', type: 'line', smooth: true, symbolSize: 7, data: trends.value.map(t => t.tasks),
          lineStyle: { color: '#5b8cff', width: 3 }, itemStyle: { color: '#5b8cff' },
          areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(91,140,255,.32)' }, { offset: 1, color: 'rgba(91,140,255,0)' }]) } },
        { name: '平均耗时', type: 'line', yAxisIndex: 1, smooth: true, symbolSize: 7, data: trends.value.map(t => t.avg_ms || 0),
          lineStyle: { color: '#38e1d0', width: 2.5 }, itemStyle: { color: '#38e1d0' } },
      ],
    })
  }

  // 3. 节点调用次数环形
  if (donutChart.value) {
    const c = echarts.init(donutChart.value)
    charts.push(c)
    const palette = ['#5b8cff', '#a06bff', '#38e1d0', '#ffb547', '#ff6b8a', '#3ddc97']
    c.setOption({
      tooltip: { trigger: 'item', backgroundColor: '#131b30', borderColor: 'rgba(139,151,179,.25)', textStyle: { color: '#eaf0fb' }, formatter: '{b}: {c} 次 ({d}%)' },
      legend: { orient: 'vertical', right: 6, top: 'center', textStyle: { color: TEXT_COLOR, fontSize: 11 } },
      series: [{
        type: 'pie', radius: ['52%', '76%'], center: ['38%', '50%'], avoidLabelOverlap: true,
        itemStyle: { borderColor: '#0d1222', borderWidth: 3, borderRadius: 5 },
        label: { show: false }, labelLine: { show: false },
        data: nodes.value.map((n, i) => ({ name: n.node, value: n.calls, itemStyle: { color: palette[i % palette.length] } })),
      }],
      graphic: [{ type: 'text', left: '33%', top: '44%', style: { text: String(nodes.value.reduce((s, n) => s + (n.calls || 0), 0)), fill: '#eaf0fb', fontSize: 24, fontWeight: 800, fontFamily: 'JetBrains Mono' } },
        { type: 'text', left: '35%', top: '58%', style: { text: '总调用', fill: TEXT_COLOR, fontSize: 11 } }],
    })
  }

  // 4. 节点成本估算
  if (costChart.value) {
    const c = echarts.init(costChart.value)
    charts.push(c)
    c.setOption({
      tooltip: { trigger: 'axis', backgroundColor: '#131b30', borderColor: 'rgba(139,151,179,.25)', textStyle: { color: '#eaf0fb' }, formatter: (p: any) => `${p[0].name}<br/>约 ¥${p[0].value}` },
      grid: { left: 64, right: 24, top: 24, bottom: 28 },
      xAxis: { type: 'category', data: nodes.value.map(n => n.node), axisLabel: { color: TEXT_COLOR, fontFamily: 'JetBrains Mono' }, axisLine: { lineStyle: { color: 'rgba(139,151,179,.2)' } }, axisTick: { show: false } },
      yAxis: { type: 'value', name: '¥', nameTextStyle: { color: TEXT_COLOR }, axisLabel: { color: TEXT_COLOR }, splitLine: { lineStyle: { color: SPLIT_COLOR } } },
      series: [{ type: 'bar', barWidth: '46%', data: nodes.value.map(n => n.total_cost_estimate), itemStyle: { color: GRAD_PURPLE, borderRadius: [6, 6, 0, 0] } }],
    })
  }
}

function onResize() { charts.forEach(c => c.resize()) }

onMounted(async () => {
  loading.value = true
  try {
    const [ov, nc, tr, tk] = await Promise.all([
      getJSON<Record<string, any>>('/api/stats/overview'),
      getJSON<{ nodes: any[] }>('/api/stats/nodes'),
      getJSON<{ trend: any[] }>('/api/stats/trend'),
      getJSON<{ tasks: any[] }>('/api/tasks?limit=12'),
    ])
    overview.value = ov
    nodes.value = nc.nodes || []
    trends.value = [...(tr.trend || [])].reverse()
    tasks.value = tk.tasks || []
    initCharts()
  } finally {
    loading.value = false
  }
  window.addEventListener('resize', onResize)
})
onBeforeUnmount(() => { window.removeEventListener('resize', onResize); charts.forEach(c => c.dispose()) })

function statusClass(s: string) {
  if (s === 'success') return 'badge-status ok'
  if (s === 'failed' || s === 'cancelled') return 'badge-status danger'
  if (s === 'waiting_approval') return 'badge-status warn'
  return 'badge-status info'
}
function statusLabel(s: string) {
  return ({ success: '成功', failed: '失败', cancelled: '已中止', waiting_approval: '待审批', running: '运行中' } as Record<string, string>)[s] || s
}
function goApprove(t: any) {
  const q = encodeURIComponent(t.query || '')
  location.href = `/?task=${t.task_id}&thread=${encodeURIComponent(t.thread_id || '')}&q=${q}`
}
</script>

<template>
  <div>
    <div class="page-head">
      <h1>数据<span class="accent">中台</span></h1>
      <p>基于 SQLite 埋点的可观测性仪表盘 · Token / 延迟 / 成本 / 缓存命中全景透视</p>
    </div>

    <div class="stat-grid">
      <div class="stat">
        <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/></svg></div>
        <div class="v">{{ overview.total_tasks ?? 0 }}</div><div class="k">累计调研任务</div>
      </div>
      <div class="stat">
        <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 11-5.93-9.14"/><path d="M22 4L12 14.01l-3-3"/></svg></div>
        <div class="v">{{ successRate }}%</div><div class="k">任务成功率 · {{ overview.success_tasks ?? 0 }} 成功</div>
      </div>
      <div class="stat">
        <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2v20M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/></svg></div>
        <div class="v">{{ fmt(overview.total_tokens ?? 0) }}</div><div class="k">Token 消耗总量</div>
      </div>
      <div class="stat">
        <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 11-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg></div>
        <div class="v">{{ ((overview.cache_hit_rate ?? 0) * 100).toFixed(1) }}%</div><div class="k">搜索缓存命中率</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><rect x="7" y="10" width="3" height="8"/><rect x="12" y="6" width="3" height="12"/><rect x="17" y="13" width="3" height="5"/></svg>节点 Token 消耗</h2>
        <p class="card-sub">识别成本热点 · Writer 与 Reviewer 通常占主要消耗</p>
        <div ref="nodeChart" class="chart"></div>
      </div>
      <div class="card">
        <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="M7 16l4-5 3 3 5-7"/></svg>任务量与耗时趋势</h2>
        <p class="card-sub">按日聚合 · 观察任务吞吐与平均耗时变化</p>
        <div ref="trendChart" class="chart"></div>
      </div>
    </div>

    <div class="grid-2 mt-20">
      <div class="card">
        <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21.21 15.89A10 10 0 118 2.83"/><path d="M22 12A10 10 0 0012 2v10z"/></svg>节点调用分布</h2>
        <p class="card-sub">Searcher 高频调用 · 缓存优化的直接依据</p>
        <div ref="donutChart" class="chart"></div>
      </div>
      <div class="card">
        <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2v20M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/></svg>节点成本估算（¥）</h2>
        <p class="card-sub">按 Token 用量粗估 · 用于演示成本归因</p>
        <div ref="costChart" class="chart"></div>
      </div>
    </div>

    <div class="card mt-20">
      <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3h18v18H3z"/><path d="M3 9h18M9 9v12"/></svg>节点运行明细</h2>
      <p class="card-sub">来自 llm_calls / search_calls 埋点表</p>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>节点</th><th>调用次数</th><th>平均延迟</th><th>Token 总量</th><th>成本估算</th></tr></thead>
          <tbody>
            <tr v-for="n in nodes" :key="n.node">
              <td><span class="mono" style="color:var(--brand); font-weight:600">{{ n.node }}</span></td>
              <td class="mono">{{ n.calls }}</td>
              <td class="mono">{{ sec(n.avg_latency_ms || 0) }}</td>
              <td class="mono">{{ (n.total_tokens || 0).toLocaleString() }}</td>
              <td class="mono" style="color:var(--warn)">¥{{ n.total_cost_estimate }}</td>
            </tr>
            <tr v-if="!nodes.length"><td colspan="5" class="faint">暂无数据，先去工作台跑一个任务</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card mt-20">
      <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6"/></svg>最近任务</h2>
      <p class="card-sub">每个任务的评分、修订次数与耗时一目了然</p>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>任务 ID</th><th>研究问题</th><th>状态</th><th>评分</th><th>修订</th><th>耗时</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="t in tasks" :key="t.task_id">
              <td class="mono faint">{{ String(t.task_id).slice(0, 16) }}…</td>
              <td>{{ String(t.query || '').slice(0, 34) }}{{ String(t.query || '').length > 34 ? '…' : '' }}</td>
              <td><span :class="statusClass(t.status)"><span class="dot"></span>{{ statusLabel(t.status) }}</span></td>
              <td class="mono">{{ t.score ?? '—' }}</td>
              <td class="mono">{{ t.revision_count ?? 0 }}</td>
              <td class="mono">{{ sec(t.duration_ms || 0) }}</td>
              <td>
                <button v-if="t.status === 'waiting_approval'" class="btn sm" @click="goApprove(t)">去审批</button>
                <span v-else class="faint">—</span>
              </td>
            </tr>
            <tr v-if="!tasks.length"><td colspan="7" class="faint">暂无任务记录</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card mt-20">
      <h2><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>看板解读</h2>
      <ul class="insight-list">
        <li><span class="bullet">1</span><span>所有指标来自 SQLite 埋点表 <b class="mono">llm_calls / search_calls / events / tasks</b>，不是硬编码假数据——面试时可直接打开数据库核对。</span></li>
        <li><span class="bullet">2</span><span><b>节点 Token 消耗</b>揭示成本热点：Writer 与 Reviewer 反复迭代，是 Reflection 机制的代价；用 <b>best_draft</b> 保留最优版本避免越改越差。</span></li>
        <li><span class="bullet">3</span><span><b>缓存命中率</b>体现 Tool Use 优化：相同关键词的重复搜索直接命中缓存，Searcher 高频调用但 Token 消耗为 0。</span></li>
        <li><span class="bullet">4</span><span><b>修订次数</b>记录反思闭环触发强度，用于评估 Reviewer 严格度；配合人工审批节点，避免"三次打回强行交卷"。</span></li>
      </ul>
    </div>
  </div>
</template>
