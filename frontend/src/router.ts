import { createRouter, createWebHistory } from 'vue-router'
import ResearchView from './views/ResearchView.vue'
import DashboardView from './views/DashboardView.vue'

export default createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'research', component: ResearchView },
    { path: '/dashboard', name: 'dashboard', component: DashboardView },
  ],
})