<script setup lang="ts">
import {unreadCount,refreshUnread} from "../stores/app"
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { appStore, showToast } from '../stores/app'

const router = useRouter()
const filter = ref<'all' | 'like_fav' | 'comment_reply' | 'creator_system'>('all')

const navCats = [
  { key: 'all' as const, label: '全部消息' },
  { key: 'like_fav' as const, label: '赞与收藏' },
  { key: 'comment_reply' as const, label: '评论与回复' },
  { key: 'creator_system' as const, label: '创作者与系统' },
]


const filtered = computed(() =>
  appStore.notifications.filter((n) => filter.value === 'all' || n.category === filter.value),
)

const groups = computed(() => {
  const todayStr = new Date().toISOString().slice(0, 10)
  const today: any[] = []
  const earlier: any[] = []
  filtered.value.forEach((n) => {
    const dt = String(n.created_at || '').slice(0, 10)
    if (!dt || dt === todayStr) today.push(n)
    else earlier.push(n)
  })
  const out: { title: string; items: any[] }[] = []
  if (today.length) out.push({ title: '今天', items: today })
  if (earlier.length) out.push({ title: '更早', items: earlier })
  return out
})

function catIcon(c?: string) {
  if (c === 'like_fav') return '♥'
  if (c === 'comment_reply') return '💬'
  return '✦'
}

async function markAllRead() {
  try {
    await api.markNotificationsRead()
    appStore.notifications.forEach((n) => (n.is_read = true))
    void refreshUnread()
    showToast('已全部标为已读')
  } catch (e: any) {
    showToast('操作失败：' + e.message)
  }
}

async function openNotif(n: any) {
  if (!n.is_read) {
    try{await api.markNotificationsRead([n.id]);n.is_read=true;void refreshUnread()}catch{showToast('已读同步失败')}
  }
  if (n.target_type === 'card' && n.target_id) router.push(`/card/${n.target_id}`)
  else if (n.target_type === 'post') router.push({path:'/community',query:{post:n.target_id}})
  else router.push('/')
}
const busy=ref(false)
const more=ref(appStore.notifications.length>0&&appStore.notifications.length%40===0)
async function nextPage(){
 if(busy.value)return
 busy.value=true
 try{
    const owner=appStore.user?.id
    const r=await api.listNotifications(appStore.notifications.length)
    if(owner!==appStore.user?.id)return
    const ids=new Set(appStore.notifications.map(n=>n.id))
    appStore.notifications.push(...r.items.filter(n=>!ids.has(n.id)))
    more.value=r.items.length===40
 }catch{showToast('消息加载失败，请重试')}finally{busy.value=false}
}
</script>

<template>
  <main class="msg-page">
    <div class="msg-page-head">
      <h1>消息中心</h1>
      <div class="flex">
        <button v-if="unreadCount()" class="soft" @click="markAllRead">全部标为已读</button>
        <span v-else style="font-size: 13px; color: #8295b8">已全部读完</span>
      </div>
    </div>

    <!-- 1:1 Web5 Two-Column Commercial Message Center (.msg-layout) -->
    <div class="msg-layout">
      <nav class="msg-nav-panel">
        <button
          v-for="c in navCats"
          :key="c.key"
          :class="['msg-nav-btn', filter === c.key ? 'on' : '']"
          @click="filter = c.key"
        >
          <span>{{ c.label }}</span>
          <span v-if="unreadCount(c.key)" class="cnt">{{ unreadCount(c.key) }}</span>
        </button>
      </nav>

      <section class="msg-stream-panel">
        <template v-if="groups.length">
          <div v-for="gr in groups" :key="gr.title">
            <div class="msg-group-title">{{ gr.title }}</div>
            <button
              v-for="n in gr.items"
              :key="n.id"
              :class="['msg-row', !n.is_read ? 'unread' : '']"
              @click="openNotif(n)"
            >
              <div class="msg-row-av sys">{{ catIcon(n.category) }}</div>
              <div class="msg-row-body">
                <div class="msg-row-top">
                  <b>{{ n.title || '星梦系统通知' }}</b>
                  <span class="msg-row-time">{{ (n.created_at || '').slice(0, 16).replace('T', ' ') }}</span>
                </div>
                <p>{{ n.body_preview || n.title }}</p>
              </div>
              <i v-if="!n.is_read" class="msg-unread-dot"></i>
            </button>
          </div>
        </template>
        <div v-else class="xm-empty"><div class="xm-letter" aria-hidden="true">✧</div><b>{{more?'当前页没有这类消息':'暂时没有新消息'}}</b><p>收到的互动和系统通知会出现在这里。</p><button class="soft" @click="router.push('/community')">去社区看看 →</button></div>
        <button v-if="more" class="soft" :disabled="busy" @click="nextPage">{{busy?'加载中…':'加载更多消息'}}</button>
      </section>
    </div>
  </main>
</template>
