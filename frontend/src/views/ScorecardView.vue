<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fx } from '../fx'
import { auth } from '../auth'

const route = useRoute()
const d = ref(null)
const err = ref('')
const loading = ref(true)
const today = new Date().toLocaleDateString()

function print() {
  window.print()
}

const pct = computed(() => (d.value && d.value.total ? Math.round((d.value.score / d.value.total) * 100) : 0))
const STATUS = {
  IN_PROGRESS: { title: 'In progress', text: 'This exam has not been submitted yet. Your result appears after you submit.' },
  NEEDS_REVIEW: { title: 'Under review', text: 'An examiner is reviewing your session. You can keep working, and nothing has been decided.' },
  PAUSED_BY_ADMIN: { title: 'Paused', text: 'Your examiner paused the exam. Your timer is stopped and no result has been recorded.' },
  LOCKED_CHEATING: { title: 'Locked', text: 'This attempt was locked, so no marks were awarded. Contact your examiner.' },
  LOCKED_IP_MISMATCH: { title: 'Network lock', text: 'Your network address changed during the exam, so the attempt was locked. Contact your examiner.' }
}
const temp = computed(() => d.value && ['IN_PROGRESS', 'NEEDS_REVIEW', 'PAUSED_BY_ADMIN'].includes(d.value.status))
const tone = computed(() => (d.value.status === 'SUBMITTED' ? 'ok' : temp.value ? 'warn' : 'bad'))

onMounted(async () => {
  try {
    d.value = await api.get('/api/v1/exams/attempts/' + route.params.attemptId)
    if (d.value.status.startsWith('LOCKED')) fx.shape = 'lock'
    else if (d.value.status === 'SUBMITTED' && d.value.score !== null && d.value.total) {
      fx.text = pct.value + '%'
      fx.shape = 'score'
    }
  } catch (e) {
    err.value = e.message
  }
  loading.value = false
})
</script>

<template>
  <div v-if="loading" class="skel"></div>
  <div v-else-if="err" class="card">
    <div class="err" role="alert">{{ err }}</div>
    <router-link to="/lobby">Back to exams</router-link>
  </div>
  <template v-else>
    <div class="printhead">ExamGuard scorecard &middot; {{ auth.user.full_name }} &middot; attempt {{ d.attempt_id }} &middot; {{ today }}</div>
    <h1>{{ d.exam_title }}</h1>
    <p class="sub">
      <span class="badge" :class="tone">{{ d.status.replace(/_/g, ' ').toLowerCase() }}</span>
      <span v-if="d.violation_count"> &middot; {{ d.violation_count }} violation{{ d.violation_count > 1 ? 's' : '' }} recorded</span>
    </p>
    <section class="pane row" style="gap: 28px">
      <div v-if="d.status === 'SUBMITTED'">
        <div class="score">{{ d.score === null ? 'Not graded' : d.score + ' / ' + d.total }}</div>
        <div v-if="d.score !== null" class="muted">marks awarded</div>
      </div>
      <div v-else class="score">{{ (STATUS[d.status] || { title: 'Status unavailable' }).title }}</div>
      <p v-if="d.status !== 'SUBMITTED'" class="muted" style="margin: 0">{{ (STATUS[d.status] || { text: 'The final status has not been confirmed yet.' }).text }}</p>
      <p v-else-if="d.score === null" class="muted" style="margin: 0">Your submission arrived after the deadline, so it was not graded.</p>
    </section>
    <section v-if="d.breakdown && d.status === 'SUBMITTED'" class="pane" style="margin-top: 16px">
      <h2>Question breakdown</h2>
      <div class="tw">
        <table>
          <thead><tr><th>#</th><th>Type</th><th>Result</th><th>Marks</th></tr></thead>
          <tbody>
            <template v-for="b in d.breakdown" :key="b.question_index">
              <tr>
                <td>{{ b.question_index }}</td>
                <td>{{ b.type === 'mcq' ? 'Multiple choice' : 'Written' }}</td>
                <td>
                  <span v-if="b.type === 'mcq'" class="badge" :class="b.correct ? 'ok' : 'bad'">{{ b.correct ? 'correct' : 'incorrect' }}</span>
                  <span v-else class="badge" :class="b.match_percent >= b.threshold_percent ? 'ok' : 'warn'">{{ b.match_percent }}% match (needs {{ b.threshold_percent }}%)</span>
                </td>
                <td>{{ b.awarded_marks }} / {{ b.max_marks }}</td>
              </tr>
              <tr v-if="b.type === 'subjective'">
                <td></td>
                <td colspan="3" class="muted" style="white-space: normal">Your answer: {{ b.student_answer || 'No answer' }}</td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </section>
    <p class="noprint row" style="margin-top: 16px"><router-link v-if="temp" class="btn primary" :to="'/exam/' + d.exam_id">Return to exam</router-link><button v-if="d.status === 'SUBMITTED'" class="btn" @click="print">Download PDF</button><router-link to="/lobby">Back to exams</router-link></p>
  </template>
</template>