<script setup lang="ts">
import { RouterLink, RouterView, useRoute } from 'vue-router'
import { ref, onMounted } from 'vue'
const route = useRoute()
const llm = ref('deepseek-chat')
const tavilyOk = ref(false)
onMounted(async () => {
  try {
    const r = await fetch('/api/health').then(r => r.json())
    llm.value = r.llm || 'unknown'
    tavilyOk.value = !!r.tavily
  } catch { /* 离线时忽略 */ }
})
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="logo">
        <span class="logo-mark">
          <svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1"/>
          </svg>
        </span>
        Deep<span>Research</span>Ops
      </div>
      <nav class="nav">
        <RouterLink to="/" :class="{ active: route.path === '/' }">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/></svg>
          调研工作台
        </RouterLink>
        <RouterLink to="/dashboard" :class="{ active: route.path === '/dashboard' }">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><path d="M7 16l4-5 3 3 5-7"/></svg>
          数据中台
        </RouterLink>
      </nav>
      <div class="topbar-right">
        <span class="status-pill"><span class="status-dot"></span>系统在线</span>
        <span class="badge">LLM {{ llm }} · Search {{ tavilyOk ? 'Tavily' : '未配置' }}</span>
      </div>
    </header>
    <main class="main">
      <RouterView v-slot="{ Component }">
        <KeepAlive>
          <component :is="Component" />
        </KeepAlive>
      </RouterView>
    </main>
  </div>
</template>
