<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, saveTokens } from '../api/client'
import { resetIdentity, appStore, refreshAll, showToast } from '../stores/app'

const props = withDefaults(
  defineProps<{
    initialTab?: 'login' | 'register'
    showClose?: boolean
  }>(),
  {
    initialTab: 'login',
    showClose: false,
  },
)

const emit = defineEmits<{
  (e: 'success'): void
  (e: 'close'): void
}>()

const mode = ref<'login' | 'register'>(props.initialTab)
const username = ref('')
const nickname = ref('')
const password = ref('')
const showPass = ref(false)
const agreed = ref(false)
const busy = ref(false)
const errMsg = ref('')

watch(
  () => props.initialTab,
  (val) => {
    mode.value = val
    errMsg.value = ''
  },
)

const canSubmit = computed(() => username.value.trim().length >= 2 && password.value.length >= 6 && agreed.value)

function focusInput(event: MouseEvent) {
  (event.currentTarget as HTMLElement).querySelector('input')?.focus()
}

async function submit() {
  errMsg.value = ''
  if (!username.value.trim()) {
    errMsg.value = '请输入你的账号或用户名'
    return
  }
  if (password.value.length < 6) {
    errMsg.value = '密码长度至少为 6 位'
    return
  }
  if (!agreed.value) {
    errMsg.value = '请先勾选同意用户协议与隐私政策'
    return
  }
  busy.value = true
  try {
    const res =
      mode.value === 'login'
        ? await api.login(username.value.trim(), password.value)
        : await api.register(
            username.value.trim(),
            password.value,
            nickname.value.trim() || username.value.trim(),
          )
    resetIdentity()
    saveTokens(res.access_token, res.refresh_token)
    await refreshAll()
    if(!appStore.user) throw new Error('登录成功，资料加载失败，请重试')
    localStorage.setItem('xm_terms_'+appStore.user.id,JSON.stringify({version:'test-1',time:new Date().toISOString()}))
    showToast(mode.value === 'login' ? `欢迎回来，${appStore.user?.nickname || username.value}` : '注册成功，已为你发放新用户星尘礼')
    emit('success')
  } catch (e: any) {
    errMsg.value = e?.message || '账号或密码不正确，请重试'
  } finally {
    busy.value = false
  }
}

</script>

<template>
  <div class="auth-card">
    <!-- Left Editorial Visual Showcase -->
    <div class="auth-visual">
      <div class="auth-visual-bg"></div>
      <div class="auth-visual-scrim"></div>
      <div class="auth-visual-inner">
        <div class="auth-brand">
          <svg viewBox="0 0 40 40" width="28" height="28">
            <path fill="#77ddff" d="M20 1L24 14L38 18L24 23L20 37L15 23L2 18L15 14Z" />
            <ellipse cx="20" cy="20" rx="21" ry="6" transform="rotate(-34 20 20)" stroke="white" stroke-width="2" fill="none" />
          </svg>
          <span>星梦</span>
        </div>

        <div class="auth-hero-copy">
          <h2>每一场相遇，都有平行宇宙</h2>
          <p>互动剧场、长篇记忆存档与创作者自定义世界，云端实时同步你的每一条命运星轨。</p>
        </div>

        <ul class="auth-highlights">
          <li>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" width="16" height="16">
              <path d="M12 3l2.6 5.4L20 9.3l-4 3.9.9 5.5L12 16.1l-4.9 2.6.9-5.5-4-3.9 5.4-.9z" />
            </svg>
            <span>故事记忆与阶段摘要，分支结局随时回溯</span>
          </li>
          <li>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" width="16" height="16">
              <rect x="3" y="4" width="18" height="14" rx="2.5" />
              <path d="M8 21h8M12 18v3" />
            </svg>
            <span>完整保留创作者开局页与互动立绘舞台</span>
          </li>
          <li>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" width="16" height="16">
              <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
              <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
            </svg>
            <span>一键将聊天记录排版成书，珍藏专属剧照</span>
          </li>
        </ul>
      </div>
    </div>

    <!-- Right Clean Commercial Form -->
    <div class="auth-form-pane">
      <button v-if="showClose" class="auth-close" type="button" aria-label="关闭" @click="emit('close')">✕</button>

      <div class="auth-form-head">
        <h1>{{ mode === 'login' ? '欢迎回到星梦' : '创建你的星梦账号' }}</h1>
        <p>{{ mode === 'login' ? '登录以同步云端故事存档、星尘算力与个人收藏' : '只需几秒，即刻开启沉浸式互动剧场与专属故事' }}</p>
      </div>

      <div class="auth-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          :aria-selected="mode === 'login'"
          :class="{ on: mode === 'login' }"
          @click="mode = 'login'; errMsg = ''"
        >
          账号登录
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="mode === 'register'"
          :class="{ on: mode === 'register' }"
          @click="mode = 'register'; errMsg = ''"
        >
          新用户注册
        </button>
      </div>

      <form class="auth-form" @submit.prevent="submit">
        <div class="auth-field">
          <label for="xm-account">账号名称</label>
          <div class="auth-input-wrap" @click.self="focusInput">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" width="17" height="17">
              <circle cx="12" cy="8" r="4" />
              <path d="M4 20c1.6-3.8 5-5.5 8-5.5s6.4 1.7 8 5.5" />
            </svg>
            <input
              id="xm-account" v-model="username"
              autocomplete="username"
              placeholder="输入用户名（字母、数字或下划线）"
            />
          </div>
        </div>

        <div v-if="mode === 'register'" class="auth-field">
          <label for="xm-nickname">展示昵称 <span class="auth-opt">选填</span></label>
          <div class="auth-input-wrap" @click.self="focusInput">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" width="17" height="17">
              <path d="M12 20h9" />
              <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
            </svg>
            <input id="xm-nickname" autocomplete="nickname" v-model="nickname" placeholder="在社区与故事中显示的称呼" />
          </div>
        </div>

        <div class="auth-field">
          <label for="xm-password">{{ mode === 'login' ? '登录密码' : '设置密码' }}</label>
          <div class="auth-input-wrap" @click.self="focusInput">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" width="17" height="17">
              <rect x="4" y="11" width="16" height="10" rx="2.5" />
              <path d="M8 11V7a4 4 0 0 1 8 0v4" />
            </svg>
            <input
              id="xm-password" v-model="password"
              :type="showPass ? 'text' : 'password'"
              :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              placeholder="请输入至少 6 位密码"
            />
            <button
              type="button"
              class="auth-eye"
              :aria-label="showPass ? '隐藏密码' : '显示密码'"
              @click="showPass = !showPass"
            >
              <svg v-if="!showPass" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" width="17" height="17">
                <path d="M2 12s3.8-6.5 10-6.5S22 12 22 12s-3.8 6.5-10 6.5S2 12 2 12Z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
              <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" width="17" height="17">
                <path d="M3 3l18 18" />
                <path d="M10.6 10.6a2 2 0 0 0 2.8 2.8" />
                <path d="M9.9 5.2A10.7 10.7 0 0 1 12 5c6.2 0 10 7 10 7a18 18 0 0 1-4.1 4.7" />
                <path d="M6.4 6.4A17.8 17.8 0 0 0 2 12s3.8 7 10 7a10.4 10.4 0 0 0 5.6-1.6" />
              </svg>
            </button>
          </div>
        </div>

        <div v-if="errMsg" class="auth-err">{{ errMsg }}</div>

        <label class="auth-agree">
          <input v-model="agreed" type="checkbox" />
          <span>我已阅读并同意<a href="/terms.html" target="_blank">《星梦用户服务协议》</a>与<a href="/terms.html#privacy" target="_blank">《隐私保护指引》</a></span>
        </label>

        <button class="auth-submit" type="submit" :disabled="busy">
          {{ busy ? '正在连接星梦…' : mode === 'login' ? '立即登录' : '完成注册并进入星梦' }}
        </button>
      </form>

    </div>
  </div>
</template>
