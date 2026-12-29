<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { api, ts } from '../api'
import { fx } from '../fx'
import ProctorWall from '../components/ProctorWall.vue'
import WireFeed from '../components/WireFeed.vue'

const tab = ref('live')
const exams = ref([])
const sel = ref(null)
const rows = ref([])
const err = ref('')
const msg = ref('')
const loading = ref(true)
const now = ref(Date.now())
let poll = null

const stat = computed(() => {
  const c = { active: 0, dropped: 0, locked: 0 }
  rows.value.forEach((r) => {
    const k = conn(r)[0]
    if (k === 'active') c.active++
    else if (k === 'dropped') c.dropped++
    else if (k !== 'submitted') c.locked++
  })
  const v = rows.value.filter((r) => r.last_rtt_ms !== null)
  c.avg = v.length ? Math.round(v.reduce((a, r) => a + r.last_rtt_ms, 0) / v.length) : null
  return c
})

const blank = () => ({ type: 'mcq', q: '', image_url: '', options: ['', ''], correct: 0, ref: '', strictness: 'normal', marks: 1 })
const f = ref({ title: '', description: '', duration_minutes: 30, access_pin: '', questions: [blank()] })
const touched = ref(false)
const busy = ref(false)

const bad = computed(() => {
  const o = {}
  if (!f.value.title.trim()) o.title = 'Give the exam a title.'
  if (!(f.value.duration_minutes > 0)) o.duration_minutes = 'Duration must be at least 1 minute.'
  if (f.value.access_pin.length < 4) o.access_pin = 'PIN must be 4 to 20 characters.'
  f.value.questions.forEach((x, i) => {
    if (!x.q.trim()) o['q' + i] = 'Write the question.'
    if (x.type === 'mcq' && x.options.filter((t) => t.trim()).length < 2) o['o' + i] = 'Add at least two options.'
    if (x.type === 'mcq' && !x.options[x.correct].trim()) o['c' + i] = 'The correct option cannot be empty.'
    if (x.type === 'subjective' && !x.ref.trim()) o['r' + i] = 'Add the reference answer used for grading.'
    if (!(x.marks > 0)) o['m' + i] = 'Marks must be above 0.'
  })
  return o
})

async function loadExams() {
  try {
    exams.value = await api.get('/api/v1/exams')
    if (!sel.value && exams.value.length) sel.value = exams.value[0].id
  } catch (e) {
    err.value = e.message
  }
  loading.value = false
}

async function loadRows() {
  if (!sel.value) return
  try {
    rows.value = await api.get('/api/v1/exams/' + sel.value + '/attempts')
    now.value = Date.now()
  } catch (e) {
    err.value = e.message
  }
}

function conn(r) {
  if (r.status === 'SUBMITTED') return ['submitted', 'ok']
  if (r.status === 'LOCKED_IP_MISMATCH') return ['ip mismatch', 'bad']
  if (r.status === 'LOCKED_CHEATING') return ['violation', 'bad']
  const t = ts(r.last_seen)
  if (!t || now.value - t.getTime() > 25000) return ['dropped', 'warn']
  return ['active', 'ok']
}

async function remove(e) {
  if (!confirm('Delete "' + e.title + '" and all its attempts?')) return
  try {
    await api.del('/api/v1/exams/' + e.id)
    if (sel.value === e.id) sel.value = null
    await loadExams()
    rows.value = []
  } catch (x) {
    err.value = x.message
  }
}

async function pickImage(x, ev) {
  const file = ev.target.files[0]
  if (!file) return
  try {
    const r = await api.upload('/api/v1/exams/upload-image', file)
    x.image_url = r.image_url
  } catch (e) {
    err.value = e.message
  }
}

async function create() {
  touched.value = true
  err.value = ''
  msg.value = ''
  if (Object.keys(bad.value).length) return
  const qs = []
  const key = []
  f.value.questions.forEach((x) => {
    const base = { type: x.type, q: x.q.trim(), image_url: x.image_url || null, marks: Number(x.marks), strictness: x.strictness }
    if (x.type === 'mcq') {
      qs.push({ ...base, options: x.options.filter((t) => t.trim()) })
      key.push(x.options.slice(0, x.correct).filter((t) => t.trim()).length)
    } else {
      qs.push({ ...base, options: [] })
      key.push(x.ref.trim())
    }
  })
  busy.value = true
  try {
    await api.post('/api/v1/exams', { title: f.value.title.trim(), description: f.value.description, duration_minutes: Number(f.value.duration_minutes), access_pin: f.value.access_pin, questions: qs, answer_key: key })
    msg.value = 'Exam created.'
    f.value = { title: '', description: '', duration_minutes: 30, access_pin: '', questions: [blank()] }
    touched.value = false
    await loadExams()
    tab.value = 'live'
  } catch (e) {
    err.value = e.message
  }
  busy.value = false
}

watch(sel, loadRows)
watch([rows, tab], () => {
  const n = rows.value.slice(0, 8).map((r) => conn(r)[1])
  while (n.length < 3) n.push('idle')
  fx.nodes = n
  fx.shape = 'net'
  fx.calm = tab.value !== 'live'
}, { immediate: true })
onMounted(async () => {
  await loadExams()
  await loadRows()
  poll = setInterval(loadRows, 5000)
})
onBeforeUnmount(() => clearInterval(poll))
</script>

<template>
  <h1>Admin</h1>
  <p class="sub">Create exams and watch candidate sessions as they happen.</p>
  <div v-if="err" class="err" role="alert">{{ err }}</div>
  <div v-if="msg" class="okmsg" role="status">{{ msg }}</div>
  <div class="tabs" role="tablist">
    <button role="tab" :aria-selected="tab === 'live'" @click="tab = 'live'">Exams and live sessions</button>
    <button role="tab" :aria-selected="tab === 'proctor'" @click="tab = 'proctor'">Live proctoring</button>
    <button role="tab" :aria-selected="tab === 'new'" @click="tab = 'new'">New exam</button>
  </div>

  <div v-if="tab === 'live'">
    <div v-if="loading" class="skel"></div>
    <div v-else-if="!exams.length" class="card empty">No exams yet. Create the first one in the New exam tab.</div>
    <template v-else>
      <section class="card">
        <h2>Exams</h2>
        <div class="tw">
          <table>
            <thead><tr><th>Title</th><th>Duration</th><th>Questions</th><th>Marks</th><th></th></tr></thead>
            <tbody>
              <tr v-for="e in exams" :key="e.id">
                <td>{{ e.title }}</td><td>{{ e.duration_minutes }} min</td><td>{{ e.questions.length }}</td><td>{{ e.total_marks }}</td>
                <td><button class="btn sm danger" @click="remove(e)">Delete</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="card">
        <div class="row" style="justify-content: space-between; margin-bottom: 8px">
          <h2 style="margin: 0">Live telemetry</h2>
          <div class="row">
            <label for="se" style="margin: 0">Exam</label>
            <select id="se" v-model="sel" style="width: auto">
              <option v-for="e in exams" :key="e.id" :value="e.id">{{ e.title }}</option>
            </select>
            <button class="btn sm" @click="loadRows">Refresh</button>
          </div>
        </div>
        <p class="muted">Updates every 5 seconds. A session shows as dropped after 25 seconds without a heartbeat.</p>
        <div v-if="rows.length" class="strip">
          <span><i class="dot ok"></i>{{ stat.active }} active</span>
          <span><i class="dot warn"></i>{{ stat.dropped }} dropped</span>
          <span><i class="dot bad"></i>{{ stat.locked }} locked</span>
          <span>{{ stat.avg === null ? 'No RTT yet' : 'Average RTT ' + stat.avg + ' ms' }}</span>
        </div>
        <div v-if="!rows.length" class="empty">No candidates have started this exam yet.</div>
        <div v-else class="tw">
          <table>
            <thead><tr><th>Candidate</th><th>IP address</th><th>Subnet</th><th>RTT</th><th>Connection</th><th>Violations</th><th>Score</th><th>Started</th></tr></thead>
            <tbody>
              <tr v-for="r in rows" :key="r.attempt_id">
                <td>{{ r.student_name }}<div class="muted" style="font-size: 0.82rem">{{ r.student_email }}</div></td>
                <td class="mono">{{ r.bound_ip }}</td>
                <td class="mono">{{ r.bound_subnet }}</td>
                <td>{{ r.last_rtt_ms === null ? '-' : Math.round(r.last_rtt_ms) + ' ms' }}</td>
                <td><span class="badge" :class="conn(r)[1]">{{ conn(r)[0] }}</span></td>
                <td>{{ r.violation_count }}</td>
                <td>{{ r.score === null ? '-' : r.score }}</td>
                <td>{{ ts(r.started_at).toLocaleTimeString() }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>

  <div v-else-if="tab === 'proctor'"><ProctorWall /><WireFeed /></div>

  <form v-else class="card" novalidate @submit.prevent="create">
    <div class="cols">
      <div class="f" :class="{ bad: touched && bad.title }">
        <label for="t">Title</label><input id="t" v-model="f.title" />
        <div v-if="touched && bad.title" class="hint">{{ bad.title }}</div>
      </div>
      <div class="cols">
        <div class="f" :class="{ bad: touched && bad.duration_minutes }">
          <label for="d">Minutes</label><input id="d" type="number" min="1" v-model.number="f.duration_minutes" />
          <div v-if="touched && bad.duration_minutes" class="hint">{{ bad.duration_minutes }}</div>
        </div>
        <div class="f" :class="{ bad: touched && bad.access_pin }">
          <label for="pn">Access PIN</label><input id="pn" v-model="f.access_pin" autocomplete="off" />
          <div v-if="touched && bad.access_pin" class="hint">{{ bad.access_pin }}</div>
        </div>
      </div>
    </div>
    <div class="f"><label for="ds">Description</label><input id="ds" v-model="f.description" /></div>
    <h2>Questions</h2>
    <fieldset v-for="(x, i) in f.questions" :key="i" class="card" style="margin-bottom: 14px">
      <legend>Question {{ i + 1 }}</legend>
      <div class="cols">
        <div class="f"><label :for="'ty' + i">Type</label>
          <select :id="'ty' + i" v-model="x.type"><option value="mcq">Multiple choice</option><option value="subjective">Written answer</option></select>
        </div>
        <div class="f" :class="{ bad: touched && bad['m' + i] }"><label :for="'mk' + i">Marks</label><input :id="'mk' + i" type="number" min="0.5" step="0.5" v-model.number="x.marks" /></div>
      </div>
      <div class="f" :class="{ bad: touched && bad['q' + i] }">
        <label :for="'qq' + i">Question</label><textarea :id="'qq' + i" v-model="x.q" style="min-height: 70px"></textarea>
        <div v-if="touched && bad['q' + i]" class="hint">{{ bad['q' + i] }}</div>
      </div>
      <div class="f">
        <label :for="'im' + i">Diagram (optional)</label>
        <input :id="'im' + i" type="file" accept="image/png,image/jpeg,image/webp,image/gif" @change="pickImage(x, $event)" />
        <img v-if="x.image_url" class="qimg" :src="x.image_url" alt="Uploaded diagram" />
      </div>
      <div v-if="x.type === 'mcq'" :class="{ bad: touched && (bad['o' + i] || bad['c' + i]) }">
        <label>Options (select the correct one)</label>
        <div v-for="(o, j) in x.options" :key="j" class="row" style="margin-bottom: 6px; flex-wrap: nowrap">
          <input type="radio" :name="'cr' + i" :value="j" v-model="x.correct" style="width: auto" :aria-label="'Option ' + (j + 1) + ' is correct'" />
          <input v-model="x.options[j]" :aria-label="'Option ' + (j + 1)" />
          <button v-if="x.options.length > 2" type="button" class="btn sm" @click="x.options.splice(j, 1); if (x.correct >= x.options.length) x.correct = 0">Remove</button>
        </div>
        <button v-if="x.options.length < 6" type="button" class="btn sm" @click="x.options.push('')">Add option</button>
        <div v-if="touched && (bad['o' + i] || bad['c' + i])" class="hint">{{ bad['o' + i] || bad['c' + i] }}</div>
      </div>
      <div v-else class="cols">
        <div class="f" :class="{ bad: touched && bad['r' + i] }">
          <label :for="'rf' + i">Reference answer</label><textarea :id="'rf' + i" v-model="x.ref" style="min-height: 80px"></textarea>
          <div v-if="touched && bad['r' + i]" class="hint">{{ bad['r' + i] }}</div>
        </div>
        <div class="f"><label :for="'st' + i">Grading strictness</label>
          <select :id="'st' + i" v-model="x.strictness"><option value="easy">Easy (40% match)</option><option value="normal">Normal (70% match)</option><option value="hard">Hard (90% match)</option></select>
        </div>
      </div>
      <button v-if="f.questions.length > 1" type="button" class="btn sm danger" @click="f.questions.splice(i, 1)">Remove question</button>
    </fieldset>
    <div class="row">
      <button type="button" class="btn" @click="f.questions.push(blank())">Add question</button>
      <button class="btn primary" :disabled="busy">{{ busy ? 'Creating' : 'Create exam' }}</button>
    </div>
  </form>
</template>