<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { marked } from 'marked'
import {
  approveResearch, cancelResearch, connectWS, getJSON, getTask, startResearch, type WsEvent,
} from '../api'

const query = ref('帮我调研 2026 年国内新能源车企的出海战略，重点看比亚迪和蔚来')
const running = ref(false)
const taskId = ref('')
const threadId = ref('')
const progress = ref(0)
const step = ref('')
const report = ref('')
const events = ref<WsEvent[]>([])
const activeNodes = ref<string[]>([])
const currentNode = ref('')
const taskStatus = ref('')
const score = ref<number | null>(null)
const revisionCount = ref(0)
const waitingApproval = ref(false)
const approvalComment = ref('')
const cancelling = ref(false)
const fromCache = ref(false)
const forceRun = ref(false)
const restored = ref(false)
let ws: WebSocket | null = null
let pollTimer: number | undefined

const STORAGE_KEY = 'dr_research_session'

const NODES = [
  { key: 'planner', label: 'planner' },
  { key: 'searcher', label: 'searcher' },
  { key: 'writer', label: 'writer' },
  { key: 'reviewer', label: 'reviewer' },
  { key: 'human_gate', label: 'human_gate' },
  { key: 'finalize', label: 'finalize' },
]
const EXAMPLES = [
  '比亚迪2025年出海战略与海外销量数据，要量化数据支撑',
  '2026年国内大模型应用落地现状与商业化路径',
  '新能源汽车出海的欧盟关税影响与应对策略',
]

const reportHtml = computed(() => marked.parse(report.value || '') as string)

function saveSession() {
  if (!taskId.value) return
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
    task_id: taskId.value, thread_id: threadId.value, query: query.value,
  }))
}

function nodeClass(key: string) {
  if (activeNodes.value.includes(key)) {
    if (running.value && currentNode.value === key) return 'node-chip active'
    if (['failed', 'cancelled'].includes(taskStatus.value) && currentNode.value === key) return 'node-chip failed'
    return 'node-chip done'
  }
  return 'node-chip'
}

function applyEvent(e: WsEvent) {
  if (e.event === 'node_start' && e.data?.node) {
    const n = e.data.node
    currentNode.value = n
    if (!activeNodes.value.includes(n)) activeNodes.value.push(n)
    if (n === 'human_gate') {
      waitingApproval.value = true
      score.value = e.data.score ?? score.value
    }
  }
  if (e.event === 'progress' && e.data?.progress != null) {
    progress.value = e.data.progress
    step.value = e.data.step || ''
  }
  if (e.event === 'review_result' && e.data?.score != null) score.value = e.data.score
  if (e.event === 'human_decision') waitingApproval.value = false
  if (e.event === 'task_result') waitingApproval.value = false
  if (e.event === 'task_cancelled') {
    taskStatus.value = 'cancelled'
    running.value = false
    waitingApproval.value = false
    step.value = '任务已被中止'
    cancelling.value = false
  }
}

function handleEvent(e: WsEvent) {
  if (e.type === 'connected') return
  events.value.push(e)
  applyEvent(e)
}

async function pollResult() {
  if (!taskId.value || !running.value) return
  try {
    const t = await getTask(taskId.value)
    taskStatus.value = t.status
    score.value = t.score ?? score.value
    revisionCount.value = t.revision_count ?? 0
    if (t.status === 'waiting_approval') {
      waitingApproval.value = true
      report.value = t.report || report.value
      step.value = '等待人工审批'
      progress.value = 90
    } else if (t.status === 'success') {
      report.value = t.report || ''
      progress.value = 100
      step.value = '研究完成'
      running.value = false
      ws?.close()
      ws = null
    } else if (t.status === 'failed') {
      step.value = `失败: ${t.error || '未知错误'}`
      running.value = false
      ws?.close()
      ws = null
    } else if (t.status === 'cancelled') {
      taskStatus.value = 'cancelled'
      waitingApproval.value = false
      step.value = '任务已中止'
      running.value = false
      cancelling.value = false
      ws?.close()
      ws = null
    }
  } catch { /* 轮询瞬断忽略 */ }
}

async function submit() {
  if (running.value || !query.value.trim()) return
  running.value = true
  restored.value = false
  waitingApproval.value = false
  events.value = []
  activeNodes.value = []
  currentNode.value = ''
  taskStatus.value = ''
  progress.value = 0
  step.value = '初始化'
  report.value = ''
  score.value = null
  revisionCount.value = 0
  approvalComment.value = ''
  cancelling.value = false
  fromCache.value = false
  try {
    const res = await startResearch(query.value, undefined, forceRun.value)
    fromCache.value = res.from_cache
    taskId.value = res.task_id
    threadId.value = res.thread_id
    saveSession()
    ws = connectWS(res.thread_id, handleEvent)
  } catch (err) {
    step.value = String(err)
    running.value = false
  }
}

async function decide(approved: boolean) {
  if (!taskId.value) return
  try {
    await approveResearch(taskId.value, approved, approvalComment.value)
    waitingApproval.value = false
    step.value = approved ? '已批准，正在生成报告…' : '已打回，Agent 正在补搜重写…'
  } catch (err) {
    step.value = String(err)
  }
}

/** 用户主动中止：取消后端 asyncio.Task，并立即更新本地状态 */
async function abort() {
  if (!taskId.value || cancelling.value) return
  if (!window.confirm('确定要中止当前调研任务吗？已消耗的 Token 不会退回。')) return
  cancelling.value = true
  try {
    await cancelResearch(taskId.value)
    taskStatus.value = 'cancelled'
    running.value = false
    waitingApproval.value = false
    step.value = '任务已由你中止'
    ws?.close()
    ws = null
  } catch (err) {
    step.value = String(err)
  } finally {
    cancelling.value = false
  }
}

/** 从后端恢复上次任务（刷新页面 / 关闭标签后仍能继续跟踪） */
async function restore() {
  let saved: { task_id: string; thread_id: string; query: string } | null = null
  try {
    saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || 'null')
  } catch { /* ignore */ }

  // 支持从数据中台点击「去审批」跳转过来：?task=<id>&thread=<id>
  const params = new URLSearchParams(location.search)
  const fromLink = params.get('task')
  if (fromLink) {
    saved = { task_id: fromLink, thread_id: params.get('thread') || '', query: params.get('q') || '' }
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(saved))
  }
  if (!saved?.task_id) return

  taskId.value = saved.task_id
  threadId.value = saved.thread_id
  query.value = saved.query || query.value
  restored.value = true

  try {
    const t = await getTask(taskId.value)
    taskStatus.value = t.status
    score.value = t.score ?? null
    revisionCount.value = t.revision_count ?? 0
    report.value = t.report || ''
    progress.value = t.progress || 0
    step.value = t.current_step || ''
    running.value = ['running', 'waiting_approval'].includes(t.status)
    waitingApproval.value = t.status === 'waiting_approval'

    const { events: hist } = await getJSON<{ events: WsEvent[] }>(`/api/events/${taskId.value}`)
    events.value = hist || []
    hist?.forEach(applyEvent)

    if (running.value && threadId.value) ws = connectWS(threadId.value, handleEvent)
  } catch {
    restored.value = false
  }
}

onMounted(() => {
  pollTimer = window.setInterval(pollResult, 2500)
  restore()
})
// KeepAlive 切回时立刻同步一次后端最新状态
onActivated(() => { if (taskId.value) pollResult() })
onDeactivated(() => { /* WS 保持连接，事件不中断 */ })
onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer)
  ws?.close()
  ws = null
})
</script>

<template>
  <div>
    <div class="page-head">
      <h1>调研<span class="accent">工作台</span></h1>
      <p>多 Agent 协同 · Planner → Searcher → Writer → Reviewer → 人工审批 → 交付</p>
    </div>

    <div class="grid">
      <section class="stack">
        <!-- 任务输入 -->
        <div class="card">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>
            发起调研任务
          </h2>
          <p class="card-sub">输入研究问题，Agent 团队将自动规划、检索、写作与自我审阅</p>
          <textarea v-model="query" class="query-input" placeholder="输入你想调研的问题…" :disabled="running" />
          <label class="force-toggle">
            <input type="checkbox" v-model="forceRun" :disabled="running" />
            <span>跳过缓存，强制重新调研</span>
          </label>
          <div class="row">
            <button class="btn" :disabled="running || !query.trim()" @click="submit">
              <svg v-if="!running" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
              <span v-else class="faint">执行中…</span>
              {{ running ? '' : '启动多 Agent 调研' }}
            </button>
            <button v-if="running" class="btn danger sm" :disabled="cancelling" @click="abort">
              <svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>
              {{ cancelling ? '中止中…' : '中止任务' }}
            </button>
            <span class="muted mono" v-if="taskId">任务 ID：{{ taskId }}</span>
            <span class="badge-status ok" v-if="fromCache"><span class="dot"></span>缓存命中 · 秒级交付</span>
            <span class="badge-status danger" v-if="taskStatus === 'cancelled'"><span class="dot"></span>已中止</span>
            <span class="badge-status info" v-if="restored"><span class="dot"></span>已恢复上次任务</span>
            <span class="muted" v-if="score != null">当前评分：<b :style="{ color: score >= 80 ? 'var(--ok)' : 'var(--warn)' }">{{ score }}</b></span>
            <span class="muted" v-if="revisionCount">修订 {{ revisionCount }} 次</span>
          </div>

          <div class="progress-wrap"><div class="progress-bar" :style="{ width: progress + '%' }" /></div>
          <div class="row" style="margin-top:4px; justify-content:space-between">
            <span class="muted">{{ step || '等待任务' }}</span>
            <span class="mono" style="color:var(--brand); font-weight:600">{{ progress }}%</span>
          </div>

          <div class="pipeline">
            <template v-for="(n, i) in NODES" :key="n.key">
              <span v-if="i > 0" class="pipeline-arrow">→</span>
              <span :class="nodeClass(n.key)" class="node-chip">
                <span class="num">{{ i + 1 }}</span>{{ n.label }}
              </span>
            </template>
          </div>

          <div v-if="!running && !taskId" class="row" style="margin-top:16px">
            <span class="faint" style="font-size:12px">试试：</span>
            <button v-for="ex in EXAMPLES" :key="ex" class="btn ghost sm" @click="query = ex">{{ ex.slice(0, 14) }}…</button>
          </div>
        </div>

        <!-- 人工审批面板 -->
        <div v-if="waitingApproval" class="approval-panel">
          <h2 style="color:#d9c2ff">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/></svg>
            人工审批 · 报告已就绪
          </h2>
          <p class="card-sub">自动审查得分 <span class="score-badge">★ {{ score ?? '—' }} 分</span> · 请先阅读报告，再批准交付或打回补搜</p>
          <div class="review-document">
            <div v-if="report" class="markdown" v-html="reportHtml" />
            <div v-else class="faint" style="padding:20px">报告草稿加载中…</div>
          </div>
          <textarea v-model="approvalComment" class="comment-input" placeholder="可选：填写你的意见（打回时会作为反馈传给 Searcher / Writer）" />
          <div class="row">
            <button class="btn ok" @click="decide(true)">✓ 批准交付</button>
            <button class="btn danger" @click="decide(false)">↺ 打回重写</button>
            <button class="btn ghost sm" :disabled="cancelling" @click="abort">放弃任务</button>
          </div>
        </div>

        <!-- 报告 -->
        <div class="card">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/></svg>
            研究报告
          </h2>
          <div v-if="report" class="markdown" v-html="reportHtml" />
          <div v-else class="empty"><span class="empty-icon">📄</span>任务完成后，报告将在此处展示（带引用来源）</div>
        </div>
      </section>

      <!-- 事件流 -->
      <aside class="card">
        <h2>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
          Agent 实时事件流
        </h2>
        <p class="card-sub">WebSocket 推送 · 与 w-221/DeepResearchBot 协议一致</p>
        <div class="timeline">
          <div v-for="(e, i) in events" :key="i" class="event"
               :class="{ result: e.event === 'task_result', review: e.event === 'review_result', human: e.event === 'human_gate' || e.event === 'human_decision' }">
            <span class="t">{{ e.timestamp?.slice(11, 19) }}</span>
            <span class="ev-name">{{ e.event }}</span>
            <span>{{ e.message }}</span>
          </div>
          <div v-if="!events.length" class="empty"><span class="empty-icon">⌁</span>暂无事件，启动任务后实时显示</div>
        </div>
      </aside>
    </div>
  </div>
</template>
