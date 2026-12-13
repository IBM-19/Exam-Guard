<script setup>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { auth } from '../auth'

const f = ref({ old_password: '', new_password: '', again: '' })
const touched = ref(false)
const err = ref('')
const done = ref('')
const busy = ref(false)
const who = ref(null)
const whoErr = ref('')

const bad = computed(() => {
  const o = {}
  if (f.value.old_password.length < 6) o.old_password = 'Enter your current password.'
  if (f.value.new_password.length < 6) o.new_password = 'New password must be at least 6 characters.'
  if (f.value.again !== f.value.new_password) o.again = 'Passwords do not match.'
  return o
})

async function save() {
  touched.value = true
  err.value = ''
  done.value = ''
  if (Object.keys(bad.value).length) return
  busy.value = true
  try {
    await api.post('/api/v1/auth/change-password', { old_password: f.value.old_password, new_password: f.value.new_password })
    done.value = 'Password changed.'
    f.value = { old_password: '', new_password: '', again: '' }
    touched.value = false
  } catch (e) {
    err.value = e.message
  }
  busy.value = false
}

async function check() {
  whoErr.value = ''
  try {
    who.value = await api.get('/api/v1/whoami')
  } catch (e) {
    whoErr.value = e.message
  }
}

onMounted(check)
</script>

<template>
  <h1>Profile</h1>
  <p class="sub">{{ auth.user.full_name }} &middot; {{ auth.user.email }} &middot; {{ auth.user.role }}</p>
  <div class="grid">
    <section class="card">
      <h2>Change password</h2>
      <div v-if="err" class="err" role="alert">{{ err }}</div>
      <div v-if="done" class="okmsg" role="status">{{ done }}</div>
      <form @submit.prevent="save" novalidate>
        <div class="f" :class="{ bad: touched && bad.old_password }">
          <label for="o">Current password</label>
          <input id="o" type="password" v-model="f.old_password" autocomplete="current-password" />
          <div v-if="touched && bad.old_password" class="hint">{{ bad.old_password }}</div>
        </div>
        <div class="f" :class="{ bad: touched && bad.new_password }">
          <label for="np">New password</label>
          <input id="np" type="password" v-model="f.new_password" autocomplete="new-password" />
          <div v-if="touched && bad.new_password" class="hint">{{ bad.new_password }}</div>
        </div>
        <div class="f" :class="{ bad: touched && bad.again }">
          <label for="ag">Repeat new password</label>
          <input id="ag" type="password" v-model="f.again" autocomplete="new-password" />
          <div v-if="touched && bad.again" class="hint">{{ bad.again }}</div>
        </div>
        <button class="btn primary" :disabled="busy">{{ busy ? 'Saving' : 'Save password' }}</button>
      </form>
    </section>
    <section class="card">
      <h2>Connection</h2>
      <p class="muted">The address the server sees for this browser. Exams are locked to it.</p>
      <div v-if="whoErr" class="err" role="alert">{{ whoErr }}</div>
      <table v-if="who">
        <tbody>
          <tr><th>Your IP</th><td class="mono">{{ who.client_ip }}</td></tr>
          <tr><th>Server IP</th><td class="mono">{{ who.server_ip }}</td></tr>
          <tr><th>Location</th><td><span class="badge" :class="who.location === 'local' ? 'ok' : 'warn'">{{ who.location }}</span></td></tr>
        </tbody>
      </table>
      <div v-else-if="!whoErr" class="skel"></div>
      <p style="margin-top: 12px"><button class="btn sm" @click="check">Check again</button></p>
    </section>
  </div>
</template>
