<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import TopBar from './components/TopBar.vue'
import GlobalModals from './components/GlobalModals.vue'
import ThemeAmbientCanvas from './components/ThemeAmbientCanvas.vue'
import { appStore, refreshAll } from './stores/app'

const route = useRoute()
const isImmersive = computed(
  () => route.name === 'ai-studio' || route.name === 'chat' || route.name === 'card' || route.name === 'stage' || route.name === 'summer' || route.name === 'auth',
)

window.addEventListener('storage', event=>{
  if(event.key==='xm_active_account' && event.newValue!==(appStore.user?.id||null)){
    location.reload()
  }
})
onMounted(() => {
  refreshAll()
})
</script>

<template>
  <ThemeAmbientCanvas v-if="route.name!=='chat' && route.name!=='summer'" />
  <TopBar v-if="!isImmersive" />
  <div
    v-if="appStore.maintenance?.enabled && !isImmersive"
    class="xm-maint-bar"
  >
    系统维护通知：{{ appStore.maintenance.message || '系统维护中' }}
  </div>
  <section id="app">
    <div v-if="!appStore.ready" style="padding:12vh;text-align:center">星梦加载中…</div>
    <div v-else-if="!appStore.online" style="padding:12vh;text-align:center">连接失败，数据尚未同步 <button class="cta" @click="refreshAll">重试</button> <button class="soft" @click="$router.push('/auth');appStore.online=true">重新登录</button></div>
    <RouterView v-else :key="route.name==='auth'?'auth':String(appStore.user?.id || 'guest')+route.fullPath" />
  </section>
  <GlobalModals />
</template>
