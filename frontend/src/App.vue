<script setup>
import { useRoute, useRouter } from 'vue-router'
import { auth, logout } from './auth'
import ParticleField from './ParticleField.vue'

const route = useRoute()
const router = useRouter()

async function out() {
  await logout()
  router.push('/login')
}
</script>

<template>
  <ParticleField />
  <router-view v-if="route.meta.bare" />
  <template v-else>
    <header class="top">
      <b class="brand">ExamGuard</b>
      <template v-if="auth.user">
        <router-link class="pill" to="/lobby">Exams</router-link>
        <router-link v-if="auth.user.role === 'admin'" class="pill" to="/admin">Monitor</router-link>
        <router-link class="pill" to="/profile">Profile</router-link>
        <span class="who">{{ auth.user.full_name }}</span>
        <button class="pill" @click="out">Log out</button>
      </template>
    </header>
    <main class="page" :class="{ wide: route.path === '/admin' }">
      <div :key="route.path" class="view"><router-view /></div>
    </main>
  </template>
</template>
