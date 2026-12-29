<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import AuthPanel from '../components/AuthPanel.vue'
import { appStore, setAppTheme, type ThemeName } from '../stores/app'

const route = useRoute()
const router = useRouter()

const initTab = route.query.mode === 'register' ? 'register' : 'login'
const themes: { id: ThemeName; label: string }[] = [
  { id: 'dark', label: '星夜' },
  { id: 'light', label: '晨光' },
  { id: 'sakura', label: '樱梦' },
]

function onSuccess() {
  const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
  router.replace(redirect)
}
</script>

<template>
  <div class="auth-page">
    <header class="auth-page-top">
      <button class="auth-back-btn" @click="router.push('/')">
        <span>‹</span> 返回探索广场
      </button>
      <div class="auth-theme-seg">
        <button
          v-for="t in themes"
          :key="t.id"
          :class="{ on: appStore.theme === t.id }"
          @click="setAppTheme(t.id)"
        >
          {{ t.label }}
        </button>
      </div>
    </header>

    <main class="auth-page-main">
      <AuthPanel :initial-tab="initTab" @success="onSuccess" />
    </main>
  </div>
</template>
