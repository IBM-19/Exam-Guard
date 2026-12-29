<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'

const router = useRouter()
const exams = ref([])
const mine = ref([])
const loading = ref(true)
const err = ref('')
const pick = ref(null)
const pin = ref('')
const perr = ref('')
const busy = ref(false)
const pinbox = ref(null)

const by = computed(() => {
  const m = {}
  mine.value.forEach((a) => { if (!m[a.exam_id]) m[a.exam_id] = a })
  return m
})

async function load() {
  loading.value = true
  err.value = ''
  try {
    const r = await Promise.all([api.get('/api/v1/exams'), api.get('/api/v1/exams/my-attempts')])
    exams.value = r[0]
    mine.value = r[1]
  } catch (e) {
    err.value = e.message
  }
  loading.value = false
}

function open(e) {
  pick.value = e
  pin.value = ''
  perr.value = ''
  nextTick(() => pinbox.value && pinbox.value.focus())
}

async function start() {
  if (!pin.value.trim()) {
    perr.value = 'Enter the access PIN from your examiner.'
    return
  }
  busy.value = true
  perr.value = ''
  try {
    await api.post('/api/v1/exams/' + pick.value.id + '/start', { pin: pin.value.trim() })
    router.push('/exam/' + pick.value.id)
  } catch (e) {
    perr.value = e.message
  }
  busy.value = false
}

const LABEL = { IN_PROGRESS: 'in progress', NEEDS_REVIEW: 'under review', PAUSED_BY_ADMIN: 'paused by examiner', LOCKED_CHEATING: 'locked', LOCKED_IP_MISMATCH: 'network lock', SUBMITTED: 'submitted' }
const OPEN = ['IN_PROGRESS', 'NEEDS_REVIEW', 'PAUSED_BY_ADMIN']

function tone(s) {
  if (s === 'SUBMITTED') return 'ok'
  if (OPEN.includes(s)) return 'warn'
  return 'bad'
}

onMounted(load)
</script>

<template>
  <h1>Exams</h1>
  <p class="sub">Pick an exam and enter the PIN from your examiner. The timer starts when you unlock it.</p>
  <div v-if="err" class="err" role="alert">{{ err }} <button class="btn sm" @click="load">Retry</button></div>
  <div v-if="loading" class="grid"><div class="skel"></div><div class="skel"></div></div>
  <div v-else-if="!exams.length && !err" class="pane empty">No exams are published yet. Check back when your examiner creates one.</div>
  <div v-else class="grid">
    <article v-for="e in exams" :key="e.id" class="pane lrow" :class="by[e.id] ? tone(by[e.id].status) : ''">
      <div>
        <h2>{{ e.title }} <span v-if="by[e.id]" class="badge" :class="tone(by[e.id].status)" style="margin-left: 6px; vertical-align: 2px">{{ LABEL[by[e.id].status] || by[e.id].status }}</span></h2>
        <p class="muted" style="margin-bottom: 6px">{{ e.description || 'No description.' }}</p>
        <div class="meta"><span>{{ e.duration_minutes }} min</span><span>{{ e.questions.length }} questions</span><span>{{ e.total_marks }} marks</span></div>
      </div>
      <button v-if="!by[e.id]" class="btn primary" @click="open(e)">Unlock and start</button>
      <router-link v-else-if="OPEN.includes(by[e.id].status)" class="btn primary" :to="'/exam/' + e.id">{{ by[e.id].status === 'PAUSED_BY_ADMIN' ? 'View paused exam' : 'Resume exam' }}</router-link>
      <router-link v-else-if="by[e.id].status === 'SUBMITTED'" class="btn" :to="'/scorecard/' + by[e.id].attempt_id">View scorecard</router-link>
      <router-link v-else class="btn" :to="'/scorecard/' + by[e.id].attempt_id">{{ by[e.id].status === 'LOCKED_IP_MISMATCH' ? 'Network security lock' : 'View lock status' }}</router-link>
    </article>
  </div>
  <div v-if="pick" class="veil" @keydown.esc="pick = null">
    <form class="dlg rise" role="dialog" aria-modal="true" aria-labelledby="pt" @submit.prevent="start">
      <h2 id="pt">{{ pick.title }}</h2>
      <p class="muted">Starting binds this attempt to your current IP address. Do not switch networks, tabs or leave fullscreen during the exam.</p>
      <div v-if="perr" class="err" role="alert">{{ perr }}</div>
      <div class="f"><label for="pin">Access PIN</label><input id="pin" ref="pinbox" v-model="pin" autocomplete="off" /></div>
      <div class="row" style="justify-content: flex-end">
        <button type="button" class="btn" @click="pick = null">Cancel</button>
        <button class="btn primary" :disabled="busy">{{ busy ? 'Unlocking' : 'Start exam' }}</button>
      </div>
    </form>
  </div>
</template>