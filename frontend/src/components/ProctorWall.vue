<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { getReport } from '../proctorApi'
import { ts } from '../api'
import ProctorDossier from './ProctorDossier.vue'

const rows = ref([])
const err = ref('')
const loading = ref(true)
const fExam = ref('')
const fStatus = ref('')
const now = ref(Date.now())
const sel = ref(null)
const current = computed(() => rows.value.find((r) => r.attempt_id === sel.value) || null)
let poll = null

const LABEL = { IN_PROGRESS: 'in progress', NEEDS_REVIEW: 'needs review', PAUSED_BY_ADMIN: 'paused', LOCKED_CHEATING: 'locked: cheating', LOCKED_IP_MISMATCH: 'locked: network', SUBMITTED: 'submitted' }
const exams = computed(() => [...new Set(rows.value.map((r) => r.exam_title))])
const shown = computed(() => rows.value.filter((r) => (!fExam.value || r.exam_title === fExam.value) && (!fStatus.value || r.status === fStatus.value)))
const pending = computed(() => rows.value.reduce((a, r) => a + (r.pending_reviews || 0), 0))

async function load() {
  try {
    rows.value = await getReport()
    now.value = Date.now()
    err.value = ''
  } catch (e) {
    err.value = e.message
  }
  loading.value = false
}

function since(t) {
  if (!t) return 'never'
  const s = Math.max(0, Math.round((now.value - ts(t).getTime()) / 1000))
  return s < 60 ? s + ' s ago' : Math.round(s / 60) + ' min ago'
}

function tone(s) {
  if (s === 'SUBMITTED') return 'ok'
  if (s === 'IN_PROGRESS') return 'ok'
  if (s === 'NEEDS_REVIEW' || s === 'PAUSED_BY_ADMIN') return 'warn'
  return 'bad'
}

onMounted(() => {
  load()
  poll = setInterval(() => {
    if (!document.hidden) load()
  }, 4000)
})
onBeforeUnmount(() => clearInterval(poll))
</script>

<template>
  <section class="pane">
    <div class="row" style="justify-content: space-between; margin-bottom: 8px">
      <h2 style="margin: 0">Live proctoring</h2>
      <div class="row">
        <label for="fe" style="margin: 0">Exam</label>
        <select id="fe" v-model="fExam" style="width: auto"><option value="">All exams</option><option v-for="x in exams" :key="x" :value="x">{{ x }}</option></select>
        <label for="fs" style="margin: 0">Status</label>
        <select id="fs" v-model="fStatus" style="width: auto"><option value="">All statuses</option><option v-for="(l, k) in LABEL" :key="k" :value="k">{{ l }}</option></select>
      </div>
    </div>
    <div class="strip"><span><i class="dot warn"></i>{{ pending }} pending review{{ pending === 1 ? '' : 's' }}</span><span>{{ shown.length }} of {{ rows.length }} sessions shown</span></div>
    <div v-if="err" class="err" role="alert">{{ err }} <button class="btn sm" @click="load">Retry</button></div>
    <div v-if="loading" class="skel"></div>
    <p v-else-if="!shown.length" class="empty">No candidates match. Sessions appear here once students start an exam.</p>
    <div v-else class="wgrid">
      <article v-for="r in shown" :key="r.attempt_id" class="pane wcard" tabindex="0" role="button" :aria-label="'Open details for ' + r.student_name" @click="sel = r.attempt_id" @keydown.enter="sel = r.attempt_id">
        <div class="row" style="justify-content: space-between">
          <b>{{ r.student_name }}</b>
          <span class="badge" :class="tone(r.status)">{{ LABEL[r.status] || r.status }}</span>
        </div>
        <p class="muted" style="margin: 2px 0 10px">{{ r.exam_title }}</p>
        <div class="strikes" :aria-label="r.strikes + ' of ' + r.max_strikes + ' strikes'"><i v-for="n in r.max_strikes" :key="n" :class="{ on: n <= r.strikes }"></i>{{ r.strikes }}/{{ r.max_strikes }} strikes</div>
        <p class="muted" style="margin: 8px 0 0">Camera {{ r.camera === 'connected' ? 'connected' : r.camera === 'lost' ? 'lost' : 'not started' }} &middot; last frame {{ since(r.last_frame_at) }}</p>
        <p v-if="r.pending_reviews" style="margin: 6px 0 0"><span class="badge warn">{{ r.pending_reviews }} pending review</span></p>
      </article>
    </div>
  </section>
  <ProctorDossier v-if="current" :row="current" @close="sel = null" @changed="load" />
</template>

<style scoped>
.wgrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(270px, 1fr)); gap: 14px; }
.wcard { padding: 18px; cursor: pointer; transition: border-color 0.3s; }
.wcard:hover { border-color: #8f7bff88; }
.strikes { display: inline-flex; align-items: center; gap: 6px; font-size: 0.85rem; color: var(--mute); }
.strikes i { width: 12px; height: 12px; border-radius: 50%; background: #ffffff1f; }
.strikes i.on { background: var(--bad); box-shadow: 0 0 10px var(--bad); }
</style>