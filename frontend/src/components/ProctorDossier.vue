<script setup>
import { ref, onMounted } from 'vue'
import { ts } from '../api'

const props = defineProps({ row: Object })
const emit = defineEmits(['close', 'changed'])
const box = ref(null)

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
  </div>
</template>

<style scoped>
.dlg.wide { max-width: 680px; max-height: 88vh; overflow-y: auto; }
.tl { list-style: none; padding: 0; margin: 0 0 16px; display: grid; gap: 8px; }
.tl li { display: flex; flex-direction: column; padding: 10px 12px; border: 1px solid var(--line); border-radius: 12px; }
h3 { font-size: 0.95rem; margin: 16px 0 8px; }
</style>