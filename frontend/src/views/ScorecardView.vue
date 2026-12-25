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
const locked = computed(() => d.value && d.value.status.startsWith('LOCKED'))

onMounted(async () => {
  try {
    d.value = await api.get('/api/v1/exams/attempts/' + route.params.attemptId)
    if (d.value.status.startsWith('LOCKED')) fx.shape = 'lock'
    else if (d.value.score !== null && d.value.total) {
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
      <span class="badge" :class="d.status === 'SUBMITTED' ? 'ok' : d.status === 'IN_PROGRESS' ? 'warn' : 'bad'">{{ d.status.replace(/_/g, ' ').toLowerCase() }}</span>
      <span v-if="d.violation_count"> &middot; {{ d.violation_count }} violation{{ d.violation_count > 1 ? 's' : '' }} recorded</span>
    </p>
    <section class="pane row" style="gap: 28px">
      <div>
        <div class="score">{{ d.score === null ? 'Not graded' : d.score + ' / ' + d.total }}</div>
        <div v-if="d.score !== null" class="muted">marks awarded</div>
      </div>
      <p v-if="locked" class="muted" style="margin: 0">This attempt was locked, so no marks were awarded.</p>
      <p v-else-if="d.score === null" class="muted" style="margin: 0">Your submission arrived after the deadline, so it was not graded.</p>
    </section>
    <section v-if="d.breakdown" class="pane" style="margin-top: 16px">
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
    <p class="noprint row" style="margin-top: 16px"><button class="btn" @click="print">Download PDF</button><router-link to="/lobby">Back to exams</router-link></p>
  </template>
</template>