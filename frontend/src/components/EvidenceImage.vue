<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'
import { getBlobUrl } from '../proctorApi'

const props = defineProps({ src: String, alt: String })
const url = ref('')
const bad = ref(false)
let current = ''

function release() {
  if (current) URL.revokeObjectURL(current)
  current = ''
  url.value = ''
}

async function load() {
  bad.value = false
  release()
  try {
    current = await getBlobUrl(props.src)
    url.value = current
  } catch (e) {
    bad.value = true
  }
}

watch(() => props.src, load, { immediate: true })
onBeforeUnmount(release)
</script>

<template>
  <img v-if="url" :src="url" :alt="alt" class="evimg" />
  <span v-else-if="bad" class="muted">Evidence unavailable</span>
  <span v-else class="skel evsk"></span>
</template>

<style scoped>
.evimg { display: block; width: 100%; height: auto; border-radius: 10px; }
.evsk { display: block; height: 90px; }
</style>