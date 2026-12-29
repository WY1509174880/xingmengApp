<script setup lang="ts">
import {unreadCount,refreshUnread} from "../stores/app"
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, clearTokens, getRefreshToken } from '../api/client'
import { hasMembership, resetIdentity, appStore, openAuthModal, setAppTheme, showToast, type ThemeName } from '../stores/app'

const route = useRoute()
const router = useRouter()

const bellOpen = ref(false)
const themeMenuOpen = ref(false)
const accountMenuOpen = ref(false)
const bellFilter = ref<'all' | 'like_fav' | 'comment_reply' | 'creator_system'>('all')

const navItems = [
  { path: '/', name: 'home', label: '探索' },
  { path: '/theater', name: 'theater', label: '剧场' },
  { path: '/stories', name: 'stories', label: '故事' },
  { path: '/community', name: 'community', label: '社区' },
  { path: '/studio', name: 'studio', label: '制作' },
  { path: '/mods', name: 'mods', label: 'MOD' },
  { path: '/me', name: 'me', label: '我的' },
]

const themeOptions: { id: ThemeName; label: string; desc: string; swatch: string }[] = [
  { id: 'dark', label: '星夜深色', desc: '沉浸夜幕 · 星尘流星微动', swatch: 'linear-gradient(135deg,#0d152a,#243b6b)' },
  { id: 'light', label: '晨光浅色', desc: '晴朗晨雾 · 暖阳光斑浮尘', swatch: 'linear-gradient(135deg,#ffffff,#dce9f9)' },
  { id: 'sakura', label: '樱梦动态', desc: '绯樱粉雾 · 全站花瓣飘落', swatch: 'linear-gradient(135deg,#ffd3e3,#ee6b9c)' },
]

const currentThemeLabel = computed(() => {
  if (appStore.theme === 'sakura') return '樱梦'
  if (appStore.theme === 'light') return '晨光'
  return '星夜'
})

const stardust = computed(() => Math.round(Number(appStore.user?.wallet?.available_stardust ?? 0)))
const isPro = computed(() => hasMembership(appStore.user))
const hasUnread = computed(() => unreadCount()>0)


const popList = computed(() =>
  appStore.notifications
    .filter((n) => bellFilter.value === 'all' || n.category === bellFilter.value)
    .slice(0, 4),
)

function onSearchEnter() {
  if (route.path !== '/') router.push('/')
}

function toggleBell(e: Event) {
  e.stopPropagation()
  themeMenuOpen.value = false
  accountMenuOpen.value = false
  if (window.innerWidth <= 760) {
    bellOpen.value = false
    router.push('/messages')
    return
  }
  bellOpen.value = !bellOpen.value
}

function toggleThemeMenu(e: Event) {
  e.stopPropagation()
  bellOpen.value = false
  accountMenuOpen.value = false
  themeMenuOpen.value = !themeMenuOpen.value
}

function toggleAccountMenu(e: Event) {
  e.stopPropagation()
  bellOpen.value = false
  themeMenuOpen.value = false
  if (!appStore.user) {
    openAuthModal('login')
    return
  }
  accountMenuOpen.value = !accountMenuOpen.value
}

function pickTheme(t: ThemeName) {
  themeMenuOpen.value = false
  setAppTheme(t)
}

async function doLogout() {
  accountMenuOpen.value = false
  try {
    if (getRefreshToken()) await api.logout(getRefreshToken())
  } catch {
    // ignore
  }
  clearTokens()
  resetIdentity()
  location.replace(location.pathname+"#/")
  location.reload()
  showToast('已安全退出登录')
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
  bellOpen.value = false
  if (!n.is_read) {
    try{await api.markNotificationsRead([n.id]);n.is_read=true;void refreshUnread()}catch{showToast('未能同步已读状态')}
  }
  if (n.target_type === 'card' && n.target_id) router.push(`/card/${n.target_id}`)
  else if (n.target_type === 'post') router.push({path:'/community',query:{post:n.target_id}})
  else router.push('/messages')
}

function onDocClick() {
  bellOpen.value = false
  themeMenuOpen.value = false
  accountMenuOpen.value = false
}

onMounted(() => document.addEventListener('click', onDocClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocClick))
</script>

<template>
  <header id="topbar">
    <button class="logo" @click="router.push('/')">
      <svg viewBox="0 0 40 40">
        <path class="logo-star" fill="#77ddff" d="M20 1L24 14L38 18L24 23L20 37L15 23L2 18L15 14Z" />
        <ellipse cx="20" cy="20" rx="21" ry="6" transform="rotate(-34 20 20)" stroke="white" stroke-width="2" />
      </svg>
      星梦
    </button>

    <nav>
      <button
        v-for="item in navItems"
        :key="item.name"
        :class="route.name === item.name ? 'on' : ''"
        @click="router.push(item.path)"
      >
        {{ item.label }}
      </button>
    </nav>

    <div class="push"></div>

    <label class="flex search">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
        <path d="M17 10A7.5 7.5 0 1 1 2 10A7.5 7.5 0 1 1 17 10M15 16L21 22" />
      </svg>
      <input
        v-model="appStore.searchQuery"
        placeholder="搜索角色、故事或题材"
        aria-label="搜索"
        @keydown.enter="onSearchEnter"
      />
    </label>

    <!-- 3-Theme Commercial Switcher (星夜 / 晨光 / 樱梦动态) -->
    <div class="top-pop-anchor">
      <button class="theme-toggle" :class="{ 'is-sakura': appStore.theme === 'sakura' }" title="切换视觉主题" @click="toggleThemeMenu">
        <svg v-if="appStore.theme === 'sakura'" viewBox="0 0 24 24" fill="currentColor" width="15" height="15">
          <path d="M12 2.5c1.8 2.4 2.3 5 1 7.2 2.4-1 5-.4 7 1.6-2.5 1.7-5.1 2-7.2.6.9 2.5.1 5.1-2 7-1.4-2.6-1.5-5.2-.1-7.2-2.4.8-5 0-6.8-2.2 2.6-1.5 5.2-1.5 7.1-.1-.7-2.5.2-5.1 1-6.9z" />
        </svg>
        <svg v-else-if="appStore.theme === 'light'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
        <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
          <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
        </svg>
        <span>{{ currentThemeLabel }}</span>
      </button>

      <div v-if="themeMenuOpen" class="top-popover theme-popover" @click.stop>
        <div class="tp-title">视觉主题</div>
        <button
          v-for="opt in themeOptions"
          :key="opt.id"
          :class="['tp-theme-row', appStore.theme === opt.id ? 'on' : '']"
          @click="pickTheme(opt.id)"
        >
          <span class="tp-swatch" :style="{ background: opt.swatch }"></span>
          <span class="tp-theme-copy">
            <b>{{ opt.label }}</b>
            <small>{{ opt.desc }}</small>
          </span>
          <span v-if="appStore.theme === opt.id" class="tp-check">✓</span>
        </button>
      </div>
    </div>

    <button v-if="appStore.user" class="stardust-pill" @click="appStore.proModalOpen = true">
      ✦ <b>{{ stardust }}</b> 星尘
      <span class="pro-tag">{{ isPro ? 'PRO' : '会员' }}</span>
    </button>

    <button v-if="appStore.user" class="bell" aria-label="通知" @click="toggleBell">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
        <path d="M4 17h16l-2-4V9a6 6 0 00-12 0v4zM10 20q2 3 4 0" />
      </svg>
      <i v-if="hasUnread"></i>
    </button>

    <!-- Logged-in Account Menu vs Logged-out Commercial Login Button -->
    <div v-if="appStore.user" class="top-pop-anchor">
      <button
        class="top-avatar-btn"
        title="账号菜单"
        @click="toggleAccountMenu"
      >
        <div class="avatar photo" style="background-image: url('/sky.png')"></div>
      </button>

      <div v-if="accountMenuOpen" class="top-popover acct-popover" @click.stop>
        <div class="acct-pop-head">
          <div class="avatar photo" style="width: 44px; height: 44px; background-image: url('/sky.png')"></div>
          <div class="acct-pop-meta">
            <div class="acct-pop-name">
              <b>{{ appStore.user.nickname || appStore.user.username }}</b>
              <span v-if="isPro" class="acct-pro-pill">PRO</span>
            </div>
            <small>@{{ appStore.user.username }} · {{ stardust }} 星尘</small>
          </div>
        </div>

        <div class="acct-pop-list">
          <button @click="accountMenuOpen = false; router.push('/me')">
            <span>进入个人空间</span>
            <small>资产与偏好</small>
          </button>
          <button @click="accountMenuOpen = false; appStore.proModalOpen = true">
            <span>会员订阅与星尘签到</span>
            <small>{{ stardust }} 星尘</small>
          </button>
          <button @click="accountMenuOpen = false; appStore.ledgerModalOpen = true">
            <span>星尘流水</span>
            <small>收支明细</small>
          </button>
          <button @click="accountMenuOpen = false; appStore.stImportModalOpen = true">
            <span>导入 ST 角色卡</span>
            <small>.png / .json</small>
          </button>
        </div>

        <div class="acct-pop-foot">
          <button @click="accountMenuOpen = false; router.push('/auth')">切换账号</button>
          <button class="danger" @click="doLogout">退出登录</button>
        </div>
      </div>
    </div>

    <button v-else class="top-login-btn" @click="router.push('/auth')">登录 / 注册</button>
  </header>

  <!-- 1:1 Web5 Bell Notification Floating Popover (.bell-popover) -->
  <Teleport to="body">
    <div v-if="bellOpen" class="bell-popover" @click.stop>
      <div class="bp-head">
        <h3>消息通知</h3>
        <div class="bp-head-act">
          <button v-if="unreadCount()" class="bp-link" @click="markAllRead">全部已读</button>
          <button class="bp-link" @click="bellOpen = false">✕</button>
        </div>
      </div>

      <div class="msg-tiles">
        <button
          :class="['msg-tile', bellFilter === 'like_fav' ? 'on' : '']"
          @click="bellFilter = bellFilter === 'like_fav' ? 'all' : 'like_fav'"
        >
          <span v-if="unreadCount('like_fav')" class="msg-badge">{{ unreadCount('like_fav') }}</span>
          <span class="msg-tile-ic like">♥</span>
          <span>赞与收藏</span>
        </button>
        <button
          :class="['msg-tile', bellFilter === 'comment_reply' ? 'on' : '']"
          @click="bellFilter = bellFilter === 'comment_reply' ? 'all' : 'comment_reply'"
        >
          <span v-if="unreadCount('comment_reply')" class="msg-badge">{{ unreadCount('comment_reply') }}</span>
          <span class="msg-tile-ic reply">✎</span>
          <span>评论回复</span>
        </button>
        <button
          :class="['msg-tile', bellFilter === 'creator_system' ? 'on' : '']"
          @click="bellFilter = bellFilter === 'creator_system' ? 'all' : 'creator_system'"
        >
          <span v-if="unreadCount('creator_system')" class="msg-badge">{{ unreadCount('creator_system') }}</span>
          <span class="msg-tile-ic reward">✦</span>
          <span>创作者与系统</span>
        </button>
      </div>

      <div v-if="popList.length">
        <button
          v-for="n in popList"
          :key="n.id"
          :class="['msg-row', !n.is_read ? 'unread' : '']"
          @click="openNotif(n)"
        >
          <div class="msg-av-wrap">
            <div class="msg-av sys">✦</div>
            <i v-if="!n.is_read" class="msg-unread-dot"></i>
          </div>
          <div class="msg-main">
            <div class="msg-top">
              <b>{{ n.title || '星梦系统通知' }}</b>
              <time>{{ (n.created_at || '').slice(11, 16) || '刚刚' }}</time>
            </div>
            <p class="msg-sub">{{ n.body_preview || n.title }}</p>
          </div>
        </button>
      </div>
      <p v-else class="dim" style="padding: 24px; text-align: center; font-size: 13px; margin: 0">暂无该分类消息</p>

      <div class="bp-foot">
        <button @click="bellOpen = false; router.push('/messages')">进入完整消息中心 →</button>
      </div>
    </div>
  </Teleport>
</template>
