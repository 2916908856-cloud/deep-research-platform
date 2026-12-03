/** 前端 API 封装：WebSocket 协议对齐后端 monitor 事件 */

export interface WsEvent {
  type: string
  event: string
  message: string
  data: Record<string, any>
  timestamp: string
  thread_id?: string
  task_id?: string
}

export interface TaskStatus {
  task_id: string
  thread_id: string
  query: string
  status: string
  progress: number
  current_step: string
  revision_count: number
  score?: number | null
  duration_ms?: number | null
  report?: string | null
  error?: string | null
}

export async function startResearch(query: string, threadId?: string, force = false) {
  const res = await fetch('/api/research', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, thread_id: threadId || null, force }),
  })
  if (!res.ok) throw new Error(`启动失败: ${res.status}`)
  return res.json() as Promise<{ task_id: string; thread_id: string; status: string; from_cache: boolean }>
}

export async function getTask(taskId: string) {
  const res = await fetch(`/api/research/${taskId}`)
  if (!res.ok) throw new Error('查询失败')
  return res.json() as Promise<TaskStatus>
}

/** 人在回路：批准或打回等待审批的任务 */
export async function approveResearch(taskId: string, approved: boolean, comment: string) {
  const res = await fetch(`/api/research/${taskId}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, comment }),
  })
  if (!res.ok) {
    const detail = await res.text().catch(() => '')
    throw new Error(`审批失败: ${res.status} ${detail}`)
  }
  return res.json()
}

/** 中止任务：运行中直接取消，待审批则放弃该任务 */
export async function cancelResearch(taskId: string) {
  const res = await fetch(`/api/research/${taskId}/cancel`, { method: 'POST' })
  if (!res.ok) {
    const detail = await res.text().catch(() => '')
    throw new Error(`中止失败: ${res.status} ${detail}`)
  }
  return res.json()
}

export function connectWS(threadId: string, onEvent: (e: WsEvent) => void): WebSocket {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const base = import.meta.env.DEV ? `${protocol}//127.0.0.1:8000` : `${protocol}//${location.host}`
  const ws = new WebSocket(`${base}/api/ws/${threadId}`)
  ws.onmessage = (msg) => {
    try { onEvent(JSON.parse(msg.data)) } catch { /* ignore */ }
  }
  return ws
}

export async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(path)
  if (!res.ok) throw new Error(`请求 ${path} 失败`)
  return res.json()
}
