<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { fx } from '../fx'

const route = useRoute()
const router = useRouter()
const id = route.params.id
const exam = ref(null)
const aid = ref(null)
const state = ref('loading')
const err = ref('')
const answers = ref([])
const left = ref(0)
const rtt = ref(null)
const cur = ref(0)
const hist = ref([])
const ask = ref(false)
const msg = ref('')
let tick = null
let beat = null
let armed = false
const cam = ref(null)
const camErr = ref('')
const consent = ref(false)
const paused = ref(false)
const review = ref(false)
const info = ref('')
const adminMsg = ref('')
const tech = ref('')
const timeKnown = ref(false)
const needFs = ref(false)
const maxStrikes = ref(3)
let wsWanted = false
let infoT = null
const strikes = ref(0)
const warn = ref('')
let warnT = null

function note(t, secs) {
  warn.value = t
  clearTimeout(warnT)
  if (secs) warnT = setTimeout(() => { warn.value = '' }, secs * 1000)
}

function syncStatus(s, m) {
  review.value = s === 'NEEDS_REVIEW'
  if (s === 'PAUSED_BY_ADMIN') doPause()
  else if (s && s.startsWith('LOCKED')) {
    if (state.value !== 'locked') lock(m || 'Your exam is locked. If your examiner unlocks it, it reopens here.')
  } else if (s === 'IN_PROGRESS' || s === 'NEEDS_REVIEW') {
    if (paused.value) doResume()
    else if (state.value === 'locked') reopen()
  } else if (s === 'SUBMITTED') {
    stop()
    router.replace('/scorecard/' + aid.value)
  }
}

function onProctor(ev) {
  let d = null
  try {
    d = JSON.parse(ev.data)
  } catch (e) {
    return
  }
  const t = d.type || d.event
  const m = d.message || d.warning || ''
  if (typeof d.strikes === 'number') strikes.value = d.strikes
  if (typeof d.max_strikes === 'number') maxStrikes.value = d.max_strikes
  if (typeof d.remaining_seconds === 'number') {
    left.value = d.remaining_seconds
    timeKnown.value = true
  }
  if (t === 'advisory') {
    info.value = m
    clearTimeout(infoT)
    infoT = setTimeout(() => { info.value = '' }, 8000)
  } else if (t === 'warning') note(m || 'A proctor warning was recorded.', 8)
  else if (t === 'needs_review') review.value = true
  else if (t === 'admin_message') adminMsg.value = m
  else if (t === 'paused') doPause()
  else if (t === 'resumed') doResume()
  else if (t === 'locked') lock(m || 'Your exam is locked. If your examiner unlocks it, it reopens here.')
  else if (t === 'unlocked') reopen()
  else if (t === 'technical_error') tech.value = m || 'A proctor technical problem was reported.'
  else if (t === 'state_sync') {
    tech.value = ''
    syncStatus(d.status, m)
  }
}

async function refreshStatus() {
  try {
    const d = await api.get('/api/v1/exams/attempts/' + aid.value)
    strikes.value = d.violation_count || 0
    syncStatus(d.status)
  } catch (e) {
    return
  }
}

function doPause() {
  paused.value = true
  needFs.value = false
  armed = false
  stopFrames()
}

function doResume() {
  paused.value = false
  armed = !!document.fullscreenElement
  needFs.value = !armed
  if (state.value === 'live') startFrames()
}

async function backFs() {
  try {
    await document.documentElement.requestFullscreen()
    armed = true
    needFs.value = false
  } catch (e) {
    err.value = 'Your browser refused fullscreen. Allow it and try again.'
  }
}

async function reopen() {
  if (state.value !== 'locked') return
  state.value = 'gate'
  fx.shape = 'ring'
  fx.boost = true
  await heartbeat()
  if (state.value !== 'locked') startTimers()
}

async function retryCam() {
  await allowCam()
  if (cam.value) {
    camLost.value = false
    cam.value.getVideoTracks()[0].onended = () => { camLost.value = true }
  }
}

function startTimers() {
  clearInterval(tick)
  clearInterval(beat)
  tick = setInterval(() => {
    if (paused.value || !timeKnown.value) return
    if (left.value > 0) left.value--
    else submit()
    fx.frac = left.value / (exam.value.duration_minutes * 60)
  }, 1000)
  beat = setInterval(() => {
    if (!paused.value) heartbeat()
  }, 10000)
}
let ws = null
let retry = 0
let retryT = null
const pstate = ref('')
const camLost = ref(false)
let sender = null
const frame = document.createElement('canvas')
frame.width = 320
frame.height = 240

function sendFrame() {
  try {
    doSend()
  } catch (e) {
    return
  }
}

function doSend() {
  if (!ws || ws.readyState !== 1 || ws.bufferedAmount > 200000 || !vidEl || vidEl.readyState < 2) return
  frame.getContext('2d').drawImage(vidEl, 0, 0, 320, 240)
  frame.toBlob((b) => {
    if (b && ws && ws.readyState === 1) ws.send(b)
  }, 'image/jpeg', 0.6)
}

function stopFrames() {
  clearInterval(sender)
  sender = null
}

function startFrames() {
  stopFrames()
  sender = setInterval(sendFrame, 400)
}

function startProctor() {
  wsWanted = true
  if (!ws) openSocket()
  if (!paused.value) startFrames()
}

function openSocket() {
  const proto = location.protocol === 'https:' ? 'wss://' : 'ws://'
  ws = new WebSocket(proto + location.host + '/ws/proctor/' + aid.value)
  ws.binaryType = 'arraybuffer'
  ws.onmessage = onProctor
  ws.onopen = () => {
    const again = retry > 0
    retry = 0
    pstate.value = ''
    if (again) refreshStatus()
  }
  ws.onclose = () => {
    if (!wsWanted) return
    pstate.value = 'Proctor connection lost, retrying'
    retryT = setTimeout(openSocket, Math.min(8000, 1000 * 2 ** retry))
    retry++
  }
}

function stopProctor() {
  wsWanted = false
  stopFrames()
  clearTimeout(retryT)
  if (ws) {
    ws.onclose = null
    ws.close()
    ws = null
  }
}
let vidEl = null

function setVid(el) {
  vidEl = el
  if (el && cam.value && el.srcObject !== cam.value) el.srcObject = cam.value
}

function stopCam() {
  if (cam.value) {
    cam.value.getTracks().forEach((t) => t.stop())
    cam.value = null
  }
}

async function allowCam() {
  camErr.value = ''
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    camErr.value = 'The camera needs a secure connection (HTTPS or localhost).'
    return
  }
  try {
    cam.value = await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240 }, audio: false })
  } catch (e) {
    if (e.name === 'NotAllowedError') camErr.value = 'Camera permission was denied. Allow it in the address bar and try again.'
    else if (e.name === 'NotFoundError') camErr.value = 'No camera was found on this device.'
    else camErr.value = 'The camera could not be started.'
  }
}

const q = computed(() => exam.value.questions[cur.value])
const done = computed(() => answers.value.filter((a, i) => (exam.value.questions[i].type === 'mcq' ? a >= 0 : String(a).trim() !== '')).length)
const pctLeft = computed(() => Math.min(100, (left.value / (exam.value.duration_minutes * 60)) * 100))
const spark = computed(() => {
  const h = hist.value
  const mx = Math.max(60, ...h)
  return h.map((v, i) => Math.round((i * 96) / Math.max(1, h.length - 1)) + ',' + Math.round(22 - (v / mx) * 20)).join(' ')
})
const clock = computed(() => {
  if (!timeKnown.value) return '--:--'
  const m = Math.floor(left.value / 60)
  const s = left.value % 60
  return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0')
})

function halt() {
  clearInterval(tick)
  clearInterval(beat)
  armed = false
  stopFrames()
  stopCam()
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
}

function stop() {
  halt()
  stopProctor()
}

function lock(m) {
  halt()
  fx.shape = 'lock'
  fx.calm = false
  msg.value = m
  state.value = 'locked'
}

async function heartbeat() {
  const t = performance.now()
  try {
    const d = await api.post('/api/v1/exams/' + id + '/heartbeat', { sent_at: Date.now() })
    rtt.value = Math.round(performance.now() - t)
    hist.value = [...hist.value, rtt.value].slice(-24)
    left.value = d.remaining_seconds
    timeKnown.value = true
    fx.bump++
  } catch (e) {
    if (e.status === 403) lock(e.message)
    else if (e.status === 400) {
      stop()
      router.replace('/scorecard/' + aid.value)
    } else rtt.value = null
  }
}

async function violate(reason) {
  if (!armed || state.value !== 'live') return
  armed = false
  try {
    await api.post('/api/v1/exams/' + id + '/violation', { reason: reason })
  } catch (e) {
    msg.value = e.message
  }
  lock('Your exam was locked and scored 0: ' + reason + '.')
}

function onFs() {
  if (!document.fullscreenElement) violate('You left fullscreen')
}
function onVis() {
  if (document.hidden) violate('You switched tabs')
}
function onBlur() {
  violate('The exam window lost focus')
}

async function enter() {
  err.value = ''
  try {
    await document.documentElement.requestFullscreen()
    armed = true
    fx.boost = false
    state.value = 'live'
    startProctor()
    cam.value.getVideoTracks()[0].onended = () => { camLost.value = true }
  } catch (e) {
    err.value = 'Fullscreen is required and your browser refused it. Allow fullscreen and try again.'
  }
}

async function submit() {
  if (state.value !== 'live' || paused.value) return
  state.value = 'sending'
  stop()
  try {
    await api.post('/api/v1/exams/' + id + '/submit', { answers: answers.value })
  } catch (e) {
    if (e.status === 403) return lock(e.message)
    if (e.message !== 'Time is up' && e.status !== 400) {
      err.value = e.message
      state.value = 'error'
      return
    }
  }
  router.replace('/scorecard/' + aid.value)
}

onMounted(async () => {
  try {
    exam.value = await api.get('/api/v1/exams/' + id)
    const mine = await api.get('/api/v1/exams/my-attempts')
    const a = mine.find((x) => String(x.exam_id) === String(id))
    if (!a) return router.replace('/lobby')
    aid.value = a.attempt_id
    if (a.status === 'SUBMITTED') return router.replace('/scorecard/' + a.attempt_id)
    review.value = a.status === 'NEEDS_REVIEW'
    paused.value = a.status === 'PAUSED_BY_ADMIN'
    answers.value = exam.value.questions.map((x) => (x.type === 'mcq' ? -1 : ''))
    wsWanted = true
    openSocket()
    if (a.status.startsWith('LOCKED')) return lock('Your exam is locked. If your examiner unlocks it, it reopens here.')
    if (!paused.value) await heartbeat()
    if (state.value === 'locked') return
    state.value = 'gate'
    fx.boost = true
    fx.shape = 'ring'
    fx.calm = false
    fx.frac = left.value / (exam.value.duration_minutes * 60)
    startTimers()
    document.addEventListener('fullscreenchange', onFs)
    document.addEventListener('visibilitychange', onVis)
    window.addEventListener('blur', onBlur)
  } catch (e) {
    err.value = e.message
    state.value = 'error'
  }
})

onBeforeUnmount(() => {
  stop()
  document.removeEventListener('fullscreenchange', onFs)
  document.removeEventListener('visibilitychange', onVis)
  window.removeEventListener('blur', onBlur)
})
</script>

<template>
  <div class="xwrap">
    <div v-if="state === 'gate' || state === 'live' || state === 'sending'" class="ringclock" :class="{ low: left < 60 }" role="timer" aria-label="Time left">{{ clock }}</div>
    <div v-if="state === 'loading'" class="skel" style="max-width: 700px; margin: 80px auto"></div>
    <div v-else-if="state === 'error'" class="pane narrow">
      <div class="err" role="alert">{{ err }}</div>
      <router-link class="btn" to="/lobby">Back to exams</router-link>
    </div>
    <div v-else-if="state === 'locked'" class="pane narrow" role="alert">
      <h1>Exam locked</h1>
      <p>{{ msg }}</p>
      <p class="muted">Contact your examiner if you think this is a mistake. If your examiner unlocks the exam, it reopens on this page.</p>
      <router-link class="btn primary" :to="'/scorecard/' + aid">View result</router-link>
    </div>
    <div v-else-if="state === 'gate'" class="pane narrow">
      <h1>{{ exam.title }}</h1>
      <p class="muted">{{ exam.questions.length }} questions &middot; {{ exam.total_marks }} marks &middot; {{ clock }} left</p>
      <div v-if="err" class="err" role="alert">{{ err }}</div>
      <p>The exam needs your camera and runs in fullscreen. If you leave fullscreen, switch tabs or click away from this window, the exam locks immediately and scores 0.</p>
      <div v-if="!cam" class="notice">
        <p><b>Camera recording and evidence.</b> Your camera stays on during the exam. Frames are analysed to detect rule breaks, and images or clips may be saved as evidence. Only examiners can see them.</p>
        <label class="opt"><input type="checkbox" v-model="consent" /><span>I understand and agree</span></label>
      </div>
      <div v-if="camErr" class="err" role="alert">{{ camErr }}</div>
      <button v-if="!cam" class="btn primary" :disabled="!consent" @click="allowCam">Allow camera</button>
      <button v-else class="btn primary" @click="enter">Enter fullscreen and begin</button>
    </div>
    <template v-else>
      <header class="xbar">
        <span class="xt">{{ exam.title }}</span>
        <span class="sig" :class="{ off: rtt === null }" title="Round trip to the server">
          <svg width="96" height="24" viewBox="0 0 96 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><polyline :points="spark" /></svg>
          {{ rtt === null ? 'Connection lost' : rtt + ' ms' }}
        </span>
        <span v-if="review" class="badge warn">Under review</span>
        <span v-if="tech" class="lost">{{ tech }}</span>
        <span v-if="camLost" class="lost">Camera disconnected</span>
        <button v-if="camLost" class="btn sm" @click="retryCam">Reconnect camera</button>
        <span v-if="pstate" class="lost">{{ pstate }}</span>
        <span class="strikes" :aria-label="strikes + ' of ' + maxStrikes + ' proctor strikes'"><i v-for="n in maxStrikes" :key="n" :class="{ on: n <= strikes }"></i>{{ strikes }}/{{ maxStrikes }}</span>
        <span class="clock" :class="{ low: left < 60 }" role="timer" aria-label="Time left">{{ clock }}</span>
      </header>
      <div class="prog" :class="{ low: left < 60 }"><i :style="{ width: pctLeft + '%' }"></i></div>
      <video v-if="cam" :ref="setVid" class="campv" autoplay muted playsinline aria-label="Your camera preview"></video>
      <div class="xbody">
        <div v-if="warn" class="err" role="alert">{{ warn }}</div>
        <div v-if="info" class="okmsg" role="status">{{ info }}</div>
        <div v-if="camErr" class="err" role="alert">{{ camErr }}</div>
        <div v-if="adminMsg" class="okmsg" role="status">Message from your examiner: {{ adminMsg }} <button class="btn sm" @click="adminMsg = ''">Dismiss</button></div>
        <div v-if="needFs" class="okmsg" role="status">The exam resumed. Return to fullscreen to continue. <button class="btn sm" @click="backFs">Return to fullscreen</button></div>
        <div v-if="paused" class="pane" role="status" style="margin-bottom: 16px"><h2>Exam paused by your examiner</h2><p class="muted" style="margin: 0">Your timer is stopped and your answers stay on this page. Keep this tab open.</p></div>
        <section class="pane">
          <p class="muted">Question {{ cur + 1 }} of {{ exam.questions.length }} &middot; {{ q.marks }} {{ q.marks === 1 ? 'mark' : 'marks' }}</p>
          <h2 style="font-size: 1.3rem">{{ q.q }}</h2>
          <img v-if="q.image_url" class="qimg" :src="q.image_url" alt="Question diagram" />
          <fieldset v-if="q.type === 'mcq'" style="border: 0; padding: 0; margin: 12px 0 0">
            <legend class="muted" style="margin-bottom: 10px">Choose one answer</legend>
            <label v-for="(o, i) in q.options" :key="i" class="opt"><input type="radio" :name="'q' + cur" :value="i" :disabled="paused" v-model="answers[cur]" /><span>{{ o }}</span></label>
          </fieldset>
          <div v-else style="margin-top: 12px"><label for="ans">Your answer</label><textarea id="ans" :disabled="paused" v-model="answers[cur]"></textarea></div>
          <div class="row" style="justify-content: space-between; margin-top: 18px">
            <button class="btn" :disabled="cur === 0" @click="cur--">Previous</button>
            <button class="btn" :disabled="cur === exam.questions.length - 1" @click="cur++">Next</button>
          </div>
        </section>
        <aside class="pane rail" style="margin-top: 16px">
          <h2 style="margin: 0">{{ done }} of {{ exam.questions.length }} answered</h2>
          <div class="qnav" role="group" aria-label="Questions">
            <button v-for="(x, i) in exam.questions" :key="i" :class="{ cur: i === cur, done: (x.type === 'mcq' ? answers[i] >= 0 : String(answers[i]).trim() !== '') }" :aria-current="i === cur" @click="cur = i">{{ i + 1 }}</button>
          </div>
          <button v-if="!ask" class="btn primary" style="width: 100%" :disabled="paused" @click="ask = true">Submit exam</button>
          <div v-else>
            <p class="muted">Submit now? You cannot change answers afterwards.</p>
            <div class="row"><button class="btn" @click="ask = false">Keep working</button><button class="btn primary" :disabled="state === 'sending' || paused" @click="submit">{{ state === 'sending' ? 'Submitting' : 'Yes, submit' }}</button></div>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.campv { position: fixed; right: 16px; bottom: 16px; width: 160px; height: 120px; border-radius: 14px; object-fit: cover; transform: scaleX(-1); border: 1px solid var(--line); background: #000; z-index: 6; }
.strikes { display: inline-flex; align-items: center; gap: 6px; font-size: 0.85rem; color: var(--mute); }
.strikes i { width: 12px; height: 12px; border-radius: 50%; background: #ffffff1f; }
.strikes i.on { background: var(--bad); box-shadow: 0 0 10px var(--bad); }
.lost { color: var(--warn); font-size: 0.85rem; }
.notice { margin: 14px 0; }
.notice input { width: auto; height: auto; }
</style>