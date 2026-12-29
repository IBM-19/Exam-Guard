<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { ts } from '../api'
import { getBlobUrl } from '../proctorApi'
import EvidenceImage from './EvidenceImage.vue'

const props = defineProps({ row: Object })
const emit = defineEmits(['close', 'changed'])
const box = ref(null)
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
.thumb { width: 160px; margin-top: 8px; padding: 0; border: 1px solid var(--line); border-radius: 10px; background: none; cursor: pointer; overflow: hidden; }
.clipv { width: 100%; margin-top: 10px; border-radius: 10px; }
.tl li { display: flex; flex-direction: column; padding: 10px 12px; border: 1px solid var(--line); border-radius: 12px; }
h3 { font-size: 0.95rem; margin: 16px 0 8px; }
</style>