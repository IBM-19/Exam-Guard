<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { getSocketLogs } from '../proctorApi'
import { ts } from '../api'

const lines = ref([])
const err = ref('')
let poll = null

async function load() {
  try {
    const r = await getSocketLogs()
    lines.value = r.slice().sort((a, b) => ts(b.at) - ts(a.at)).slice(0, 200)
    err.value = ''
  } catch (e) {
    err.value = e.message
  }
}

onMounted(() => {
  load()
  poll = setInterval(() => {
    if (!document.hidden) load()
  }, 3000)
})
onBeforeUnmount(() => clearInterval(poll))
</script>

<template>
  <section class="pane" style="margin-top: 16px">
    <h2>Port 9000 wire feed</h2>
    <p class="muted">Alerts from the TCP alert daemon, newest first. Updates every 3 seconds.</p>
    <div v-if="err" class="err" role="alert">{{ err }}</div>
    <p v-if="!lines.length && !err" class="empty">No alerts yet.</p>
    <ol v-else class="wire" aria-live="polite">
      <li v-for="(l, i) in lines" :key="i"><time>{{ ts(l.at).toLocaleTimeString() }}</time><span :class="l.level">{{ l.type }}</span>{{ l.message }}</li>
    </ol>
  </section>
</template>

<style scoped>
.wire { list-style: none; padding: 0; margin: 0; max-height: 300px; overflow-y: auto; font: 0.86rem ui-monospace, Consolas, monospace; }
.wire li { padding: 6px 0; border-bottom: 1px solid var(--line); display: flex; gap: 12px; flex-wrap: wrap; }
.wire time { color: var(--mute); }
.wire span { font-weight: 600; }
.wire .warn { color: var(--warn); }
.wire .alert { color: var(--bad); }
.wire .info { color: var(--c); }
</style>