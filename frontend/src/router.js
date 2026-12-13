import { createRouter, createWebHistory } from 'vue-router'
import { auth, loadUser } from './auth'
import { setDefaults } from './fx'
import LoginView from './views/LoginView.vue'
import ProfileView from './views/ProfileView.vue'
import LobbyView from './views/LobbyView.vue'
import ExamRoomView from './views/ExamRoomView.vue'
import ScorecardView from './views/ScorecardView.vue'
import AdminView from './views/AdminView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/lobby' },
    { path: '/login', component: LoginView },
    { path: '/profile', component: ProfileView, meta: { auth: true } },
    { path: '/lobby', component: LobbyView, meta: { auth: true } },
    { path: '/exam/:id', component: ExamRoomView, meta: { auth: true, bare: true } },
    { path: '/scorecard/:attemptId', component: ScorecardView, meta: { auth: true } },
    { path: '/admin', component: AdminView, meta: { auth: true, admin: true } },
    { path: '/:pathMatch(.*)*', redirect: '/lobby' }
  ]
})

router.beforeEach(async (to) => {
  if (!auth.loaded) await loadUser()
  if (to.meta.auth && !auth.user) return '/login'
  if (to.path === '/login' && auth.user) return auth.user.role === 'admin' ? '/admin' : '/lobby'
  if (to.meta.admin && auth.user && auth.user.role !== 'admin') return '/lobby'
})

router.afterEach((to) => setDefaults(to.path))

export default router
