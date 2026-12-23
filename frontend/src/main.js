import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { auth } from './auth'
import { setUnauthorizedHandler } from './api'
import './style.css'

setUnauthorizedHandler(() => {
  auth.user = null
  router.push('/login')
})

createApp(App).use(router).mount('#app')