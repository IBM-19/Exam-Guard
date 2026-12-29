<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { ts } from '../api'
import { getBlobUrl, act, peek } from '../proctorApi'
import EvidenceImage from './EvidenceImage.vue'

const props = defineProps({ row: Object })
const emit = defineEmits(['close', 'changed'])
const box = ref(null)
const busy = ref(false)
const aerr = ref('')
const ask = ref('')
const text = ref('')
const wm = ref(null)
const okbtn = ref(null)
const peekUrl = ref('')
const peekOn = ref(false)
let peekT = null

const LIVE = ['IN_PROGRESS', 'NEEDS_REVIEW']
const ACTIONS = {
  dismiss: { label: 'Dismiss Flag', api: 'dismiss', confirm: 'Remove one strike from this candidate?' },
  warn: { label: 'Send Warning', api: 'warn', message: true },
  pause: { label: 'Pause Exam', api: 'pause', confirm: 'Pause the exam? The timer stops and the candidate cannot answer.' },
  resume: { label: 'Resume Exam', api: 'resume', confirm: 'Resume the exam for this candidate?' },
  cheat: { label: 'Confirm Cheating', api: 'confirm-cheating', confirm: 'Lock this exam as cheating? The candidate is locked out.', danger: true },
  unlock: { label: 'Unlock Exam', api: 'unlock', confirm: 'Unlock the exam and let the candidate continue?' }
}
const can = computed(() => {
  const s = props.row.status
  return {
    peek: LIVE.includes(s) || s === 'PAUSED_BY_ADMIN',
    dismiss: props.row.strikes > 0 || props.row.pending_reviews > 0,
    warn: LIVE.includes(s),
    pause: LIVE.includes(s),
    resume: s === 'PAUSED_BY_ADMIN',
    cheat: LIVE.includes(s) || s === 'PAUSED_BY_ADMIN',
    unlock: s.startsWith('LOCKED')
  }
})

function begin(k) {
  ask.value = k
  text.value = ''
  aerr.value = ''
}

async function run() {
  const a = ACTIONS[ask.value]
  if (a.message && !text.value.trim()) {
    aerr.value = 'Write the message first.'
    return
  }
  busy.value = true
  try {
    await act(props.row.attempt_id, a.api, a.message ? text.value.trim() : '')
    ask.value = ''
    emit('changed')
  } catch (e) {
    aerr.value = e.message
  }
  busy.value = false
}

async function pull() {
  try {
    const u = await peek(props.row.attempt_id)
    if (peekUrl.value) URL.revokeObjectURL(peekUrl.value)
    peekUrl.value = u
  } catch (e) {
    aerr.value = e.message
  }
}

function stopPeek() {
  clearInterval(peekT)
  peekOn.value = false
  if (peekUrl.value) URL.revokeObjectURL(peekUrl.value)
  peekUrl.value = ''
}

function togglePeek() {
  if (peekOn.value) return stopPeek()
  peekOn.value = true
  pull()
  peekT = setInterval(() => {
    if (!document.hidden) pull()
  }, 1500)
}

function openFirst() {
  if (evs.value.length) viewer.value = 0
  else aerr.value = 'No evidence is recorded for this candidate.'
}

watch(ask, async (v) => {
  if (!v) return
  await nextTick()
  const el = wm.value || okbtn.value
  if (el) el.focus()
})
onBeforeUnmount(stopPeek)
const vbox = ref(null)
const viewer = ref(null)
const clip = ref('')
const evs = computed(() => props.row.events.filter((e) => e.evidence_url))
const shownEv = computed(() => (viewer.value === null ? null : evs.value[viewer.value]))

function dropClip() {
  if (clip.value) URL.revokeObjectURL(clip.value)
  clip.value = ''
}

function openEv(ev) {
  viewer.value = evs.value.indexOf(ev)
}

function step(n) {
  if (viewer.value === null) return
  viewer.value = (viewer.value + n + evs.value.length) % evs.value.length
}

watch(viewer, async (v) => {
  dropClip()
  if (v === null) return
  await nextTick()
  if (vbox.value) vbox.value.focus()
  const ev = evs.value[v]
  if (ev && ev.clip_url) {
    try {
      clip.value = await getBlobUrl(ev.clip_url)
    } catch (e) {
      clip.value = ''
    }
  }
})

onBeforeUnmount(dropClip)

const LABEL = { IN_PROGRESS: 'in progress', NEEDS_REVIEW: 'needs review', PAUSED_BY_ADMIN: 'paused', LOCKED_CHEATING: 'locked: cheating', LOCKED_IP_MISMATCH: 'locked: network', SUBMITTED: 'submitted' }

function at(t) {
  return t ? ts(t).toLocaleTimeString() : '-'
}

onMounted(() => box.value && box.value.focus())
</script>

<template>
  <div class="veil" @keydown.esc="emit('close')" @click.self="emit('close')">
    <section ref="box" tabindex="-1" class="dlg wide" role="dialog" aria-modal="true" aria-labelledby="dtitle">
      <div class="row" style="justify-content: space-between">
        <h2 id="dtitle" style="margin: 0">{{ row.student_name }} &middot; {{ row.exam_title }}</h2>
        <button class="btn sm" @click="emit('close')">Close</button>
      </div>
      <p class="muted">{{ LABEL[row.status] || row.status }} &middot; strikes {{ row.strikes }} of {{ row.max_strikes }} &middot; camera {{ row.camera }} &middot; last frame {{ at(row.last_frame_at) }} &middot; {{ row.pending_reviews }} pending review</p>
      <div class="row" role="group" aria-label="Examiner actions" style="margin-bottom: 12px">
        <button class="btn sm" :disabled="!can.peek" @click="togglePeek">{{ peekOn ? 'Stop Peek' : 'Live Peek' }}</button>
        <button class="btn sm" @click="openFirst">View Evidence</button>
        <button class="btn sm" :disabled="!can.dismiss" @click="begin('dismiss')">Dismiss Flag</button>
        <button class="btn sm" :disabled="!can.warn" @click="begin('warn')">Send Warning</button>
        <button class="btn sm" :disabled="!can.pause" @click="begin('pause')">Pause Exam</button>
        <button class="btn sm" :disabled="!can.resume" @click="begin('resume')">Resume Exam</button>
        <button class="btn sm danger" :disabled="!can.cheat" @click="begin('cheat')">Confirm Cheating</button>
        <button class="btn sm" :disabled="!can.unlock" @click="begin('unlock')">Unlock Exam</button>
      </div>
      <div v-if="aerr && !ask" class="err" role="alert">{{ aerr }}</div>
      <div v-if="peekOn" class="peek">
        <img v-if="peekUrl" :src="peekUrl" alt="Live camera view" />
        <p class="muted" style="margin: 6px 0 0">Live view, refreshed every 1.5 seconds. It closes when you leave this page.</p>
      </div>
      <h3>Detections</h3>
      <p v-if="!row.events.length" class="muted">No detections recorded.</p>
      <ul v-else class="tl">
        <li v-for="ev in row.events" :key="ev.id">
          <b>{{ ev.reason }}</b>
          <span class="muted">{{ at(ev.at) }} &middot; {{ Math.round(ev.confidence * 100) }}% confidence &middot; {{ ev.duration_s }} s</span>
          <button v-if="ev.evidence_url" class="thumb" :aria-label="'Open evidence: ' + ev.reason" @click="openEv(ev)"><EvidenceImage :src="ev.evidence_url" :alt="ev.reason + ' evidence'" /></button>
        </li>
      </ul>
      <h3>Examiner actions</h3>
      <p v-if="!row.actions.length" class="muted">No actions yet.</p>
      <ul v-else class="tl">
        <li v-for="(a, i) in row.actions" :key="i">
          <b>{{ a.action }}</b>
          <span class="muted">{{ a.by }} &middot; {{ at(a.at) }}<template v-if="a.note"> &middot; {{ a.note }}</template></span>
        </li>
      </ul>
    </section>
    <div v-if="ask" class="veil" style="z-index: 40" @keydown.esc.stop="ask = ''">
      <form class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="ct" @submit.prevent="run">
        <h2 id="ct">{{ ACTIONS[ask].label }}</h2>
        <p v-if="ACTIONS[ask].confirm" class="muted">{{ ACTIONS[ask].confirm }}</p>
        <div v-if="aerr" class="err" role="alert">{{ aerr }}</div>
        <div v-if="ACTIONS[ask].message" class="f"><label for="wm">Message to the candidate</label><textarea id="wm" ref="wm" v-model="text"></textarea></div>
        <div class="row" style="justify-content: flex-end">
          <button type="button" class="btn" @click="ask = ''">Cancel</button>
          <button ref="okbtn" class="btn" :class="ACTIONS[ask].danger ? 'danger' : 'primary'" :disabled="busy">{{ busy ? 'Working' : ACTIONS[ask].label }}</button>
        </div>
      </form>
    </div>
    <div v-if="shownEv" ref="vbox" class="veil" style="z-index: 30" tabindex="-1" @keydown.esc.stop="viewer = null" @keydown.left="step(-1)" @keydown.right="step(1)" @click.self="viewer = null">
      <div class="dlg wide" role="dialog" aria-modal="true" aria-label="Evidence viewer">
        <EvidenceImage :src="shownEv.evidence_url" :alt="shownEv.reason + ' at ' + at(shownEv.at)" />
        <video v-if="clip" :src="clip" controls class="clipv"></video>
        <p style="margin: 10px 0 0"><b>{{ shownEv.reason }}</b> <span class="muted">{{ at(shownEv.at) }} &middot; {{ Math.round(shownEv.confidence * 100) }}% confidence &middot; {{ shownEv.duration_s }} s</span></p>
        <div class="row" style="margin-top: 12px">
          <button class="btn sm" :disabled="evs.length < 2" @click="step(-1)">Previous</button>
          <button class="btn sm" :disabled="evs.length < 2" @click="step(1)">Next</button>
          <button class="btn sm" style="margin-left: auto" @click="viewer = null">Close viewer</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dlg.wide { max-width: 680px; max-height: 88vh; overflow-y: auto; }
.tl { list-style: none; padding: 0; margin: 0 0 16px; display: grid; gap: 8px; }
.peek { margin-bottom: 12px; }
.peek img { display: block; width: 100%; max-width: 320px; border-radius: 10px; }
.thumb { width: 160px; margin-top: 8px; padding: 0; border: 1px solid var(--line); border-radius: 10px; background: none; cursor: pointer; overflow: hidden; }
.clipv { width: 100%; margin-top: 10px; border-radius: 10px; }
.tl li { display: flex; flex-direction: column; padding: 10px 12px; border: 1px solid var(--line); border-radius: 12px; }
h3 { font-size: 0.95rem; margin: 16px 0 8px; }
</style>