<script setup>
import { ref, computed, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { auth } from '../auth'

const router = useRouter()
const mode = ref('login')
const f = ref({ full_name: '', email: '', password: '', role: 'user' })
const touched = ref({})
const err = ref('')
const busy = ref(false)
const wait = ref(0)
let timer = null

function startWait(n) {
  clearInterval(timer)
  wait.value = n
  timer = setInterval(() => {
    wait.value--
    if (wait.value <= 0) {
      clearInterval(timer)
      wait.value = 0
    }
  }, 1000)
}

onBeforeUnmount(() => clearInterval(timer))

const bad = computed(() => {
  const o = {}
  if (mode.value === 'register' && f.value.full_name.trim().length < 2) o.full_name = 'Enter your full name (2+ characters).'
  if (!/^\S+@\S+\.\S+$/.test(f.value.email)) o.email = 'Enter a valid email address.'
  if (f.value.password.length < 6) o.password = 'Password must be at least 6 characters.'
  return o
})

function show(k) {
  return touched.value[k] && bad.value[k]
}

async function go() {
  touched.value = { full_name: true, email: true, password: true }
  err.value = ''
  if (Object.keys(bad.value).length) return
  busy.value = true
  try {
    if (mode.value === 'register') {
      await api.post('/api/v1/auth/register', { ...f.value })
    }
    auth.user = await api.post('/api/v1/auth/login', { email: f.value.email, password: f.value.password })
    router.push(auth.user.role === 'admin' ? '/admin' : '/lobby')
  } catch (e) {
    if (e.status === 429) startWait(e.retryAfter)
    else err.value = e.message
  }
  busy.value = false
}
</script>

<template>
  <h1>{{ mode === 'login' ? 'Nothing gets past the guard.' : 'Join the exam hall.' }}</h1>
  <p class="muted">Proctored exams, locked to your network.</p>
  <div v-if="wait > 0" class="err" role="alert" style="margin-top: 20px">Too many attempts. Try again in {{ wait }} seconds.</div>
  <div v-if="err" class="err" role="alert" style="margin-top: 20px">{{ err }}</div>
  <form class="pane" style="margin-top: 20px" novalidate @submit.prevent="go">
    <div v-if="mode === 'register'" class="f" :class="{ bad: show('full_name') }">
      <label for="n">Full name</label>
      <input id="n" v-model="f.full_name" autocomplete="name" @blur="touched.full_name = true" />
      <div v-if="show('full_name')" class="hint">{{ bad.full_name }}</div>
    </div>
    <div class="f" :class="{ bad: show('email') }">
      <label for="e">Email</label>
      <input id="e" type="email" v-model="f.email" autocomplete="email" @blur="touched.email = true" />
      <div v-if="show('email')" class="hint">{{ bad.email }}</div>
    </div>
    <div class="f" :class="{ bad: show('password') }">
      <label for="p">Password</label>
      <input id="p" type="password" v-model="f.password" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" @blur="touched.password = true" />
      <div v-if="show('password')" class="hint">{{ bad.password }}</div>
    </div>
    <div v-if="mode === 'register'" class="f">
      <label for="r">Account type</label>
      <select id="r" v-model="f.role"><option value="user">Candidate</option><option value="admin">Examiner</option></select>
    </div>
    <button class="btn primary" style="width: 100%" :disabled="busy || wait > 0">{{ wait > 0 ? 'Wait ' + wait + 's' : busy ? 'Please wait' : mode === 'login' ? 'Enter secure session' : 'Create account' }}</button>
  </form>
  <p class="muted" style="margin-top: 18px">
    {{ mode === 'login' ? 'New here?' : 'Already registered?' }}
    <a href="#" @click.prevent="mode = mode === 'login' ? 'register' : 'login'; err = ''">{{ mode === 'login' ? 'Create an account' : 'Log in' }}</a>
  </p>
</template>