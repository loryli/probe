import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import InterviewWorkspace from './views/InterviewWorkspace.vue'
import QuestionBankView from './views/QuestionBankView.vue'
import MaterialsView from './views/MaterialsView.vue'
import PlannerView from './views/PlannerView.vue'
import TrainingView from './views/TrainingView.vue'
import QuestionReviewView from './views/QuestionReviewView.vue'
import HistoryView from './views/HistoryView.vue'
import './styles/base.css'
import './styles/workspace.css'
import './styles/voice-interview.css'
import './styles/question-bank.css'
import './styles/materials.css'
import './styles/planner.css'
import './styles/training.css'
import './styles/review.css'

const productionBase = import.meta.env.PROD ? '/app/' : '/'
const router = createRouter({
  history: createWebHistory(productionBase),
  routes: [
    { path: '/', component: TrainingView, meta: { section: 'training' } },
    { path: '/questions', component: QuestionBankView, meta: { section: 'questions' } },
    { path: '/review', component: QuestionReviewView, meta: { section: 'questions', focus: true } },
    { path: '/materials', component: MaterialsView, meta: { section: 'materials' } },
    { path: '/prepare', component: PlannerView, meta: { section: 'training', title: '准备面试', workspaceKey: 'prepare' } },
    { path: '/planner', component: PlannerView, meta: { section: 'training', title: '已有计划', workspaceKey: 'plans' } },
    { path: '/history', component: HistoryView, meta: { section: 'history' } },
    { path: '/history/:sessionId', name: 'session-review', component: InterviewWorkspace,
      props: { review: true }, meta: { section: 'history', title: '面试复盘', workspaceKey: 'report' } },
    { path: '/interviews/:sessionId?', name: 'text-interview', component: InterviewWorkspace,
      props: { experience: 'text' }, meta: { section: 'training', focus: true, workspaceKey: 'text' } },
    { path: '/voice-interviews/:sessionId?', name: 'voice-interview', component: InterviewWorkspace,
      props: { experience: 'voice' }, meta: { section: 'training', focus: true, workspaceKey: 'voice' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

createApp(App).use(router).mount('#app')
