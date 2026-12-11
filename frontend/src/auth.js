import { reactive } from 'vue'
import { api } from './api'

export const auth = reactive({ user: null, loaded: false })

export async function loadUser() {
  try {
    auth.user = await api.get('/api/v1/auth/me')
  } catch (e) {
    auth.user = null
  }
  auth.loaded = true
}

export async function logout() {
  try {
    await api.post('/api/v1/auth/logout')
  } catch (e) {
    auth.user = null
  }
  auth.user = null
}
