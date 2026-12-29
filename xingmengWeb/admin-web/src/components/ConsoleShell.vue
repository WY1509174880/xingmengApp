<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import {
  NButton,
  NCard,
  NForm,
  NFormItem,
  NInput,
  NLayout,
  NLayoutContent,
  NLayoutHeader,
  NLayoutSider,
  NMenu,
  NSpace,
  NTag,
  useMessage,
  type MenuOption,
} from 'naive-ui'
import { authState, clearAuth, setAuth, toggleTheme } from '../api'
import OverviewAnalyticsView from '../views/OverviewAnalyticsView.vue'
import ComputeView from '../views/ComputeView.vue'
import CardsUsersView from '../views/CardsUsersView.vue'
import OpsReleasesView from '../views/OpsReleasesView.vue'

const msg = useMessage()
const activeTab = ref('overview')
const collapsed = ref(false)
const refreshTick = ref(0)
const infraText = ref('检测基础设施…')
const infraOk = ref(true)

// Login form
const loginBase = ref(authState.base)
const loginUser = ref('admin')
const loginPass = ref('')
const loginLoading = ref(false)

const svgIcon = (d: string) => () =>
  h('svg', { width: 16, height: 16, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, [h('path', { d })])

const menuOptions: MenuOption[] = [
  { label: '总览与审计', key: 'overview', icon: svgIcon('M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z') },
  { label: '数据统计与运维', key: 'analytics', icon: svgIcon('M3 3v18h18M7 15l4-4 3 3 6-6') },
  { type: 'divider', key: 'd1' },
  { label: '算力与模型路由', key: 'compute', icon: svgIcon('M4 4h16v16H4zM9 9h6v6H9z') },
  { label: '角色卡审核与推荐', key: 'cards', icon: svgIcon('M3 5h18v14H3zM7 9h10M7 13h6') },
  { label: '用户与星尘调账', key: 'users', icon: svgIcon('M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z') },
  { type: 'divider', key: 'd2' },
  { label: '标签与运营位', key: 'taxonomy', icon: svgIcon('M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8z') },
  { label: '风控与订单', key: 'moderation', icon: svgIcon('M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z') },
  { label: 'APP 发布与维护', key: 'releases', icon: svgIcon('M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12') },
]

const metaMap: Record<string, [string, string]> = {
  overview: ['总览与审计', '实时监控 Token 缓存命中率、队列健康与不可变操作审计'],
  analytics: ['数据统计与运维', '模型调用/星尘收入分布、热门卡片排行、近 7 日趋势与 PostgreSQL 体检'],
  compute: ['算力与模型路由', '管理中转网关、5 大原生直连、DeepSeek V4.1 Flash 小模型与本地生图降级'],
  cards: ['角色卡审核与推荐', '按关键词/状态筛选经典 ST 卡与原生剧场卡，支持一键上下架与调权'],
  users: ['用户与星尘调账', '按关键词/状态筛选用户，执行星尘调账、账号封禁、Pro 会员与全景详情'],
  taxonomy: ['标签与运营位', '统一管理官方分类/热门标签、分端首页 Banner 运营位与全站动态经济参数'],
  moderation: ['风控与订单', '处理用户举报审核、维护敏感词库、管理充值套餐、订单退款与 MOD 审核'],
  releases: ['APP 发布与维护', '管理 Android / iOS / Web 全量与灰度发布、最低强更版本及停服维护开关'],
}

const currentMeta = computed(() => metaMap[activeTab.value] || metaMap.overview)

async function checkInfra() {
  try {
    const r = await fetch(`${authState.base}/ready`).then((x) => x.json())
    infraOk.value = r.status === 'ready'
    infraText.value = r.status === 'ready' ? 'PG16 + Redis7 正常' : '部分组件降级'
  } catch {
    infraOk.value = false
    infraText.value = '后端离线'
  }
}

async function doLogin() {
  loginLoading.value = true
  try {
    const base = loginBase.value.trim().replace(/\/$/, '')
    const res = await fetch(`${base}/api/v1/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: loginUser.value.trim(), password: loginPass.value }),
    })
    const data = await res.json()
    if (!res.ok) throw new Error(data?.error?.message || '登录失败')
    if (!['operator', 'super_admin', 'moderator'].includes(data.role)) throw new Error('无管理员权限')
    setAuth(base, data)
    msg.success(`欢迎回来，${data.username}`)
    checkInfra()
  } catch (e: any) {
    msg.error(e.message)
  } finally {
    loginLoading.value = false
  }
}

onMounted(() => { if (authState.token) checkInfra() })
</script>

<template>
  <div v-if="!authState.token" class="login-shell">
    <NCard style="width:min(410px,100%);border-radius:14px">
      <NSpace vertical :size="18">
        <div style="display:flex;align-items:center;gap:12px">
          <div class="brand-badge">✦</div>
          <div>
            <div style="font-size:18px;font-weight:600;letter-spacing:-0.02em">星梦运营控制台</div>
            <div style="font-size:12.5px;opacity:.65">Vue 3 + Naive UI · 独立 RBAC 鉴权中枢</div>
          </div>
        </div>
        <NForm label-placement="top" :show-feedback="false">
          <NSpace vertical :size="14">
            <NFormItem label="后端服务地址"><NInput v-model:value="loginBase" /></NFormItem>
            <NFormItem label="管理员账号"><NInput v-model:value="loginUser" /></NFormItem>
            <NFormItem label="密码"><NInput v-model:value="loginPass" type="password" placeholder="请输入管理员密码" @keyup.enter="doLogin" /></NFormItem>
          </NSpace>
        </NForm>
        <NButton type="primary" block :loading="loginLoading" @click="doLogin">登录运营后台</NButton>
      </NSpace>
    </NCard>
  </div>

  <NLayout v-else has-sider style="min-height:100vh">
    <NLayoutSider
      bordered
      collapse-mode="width"
      :collapsed-width="64"
      :width="238"
      :collapsed="collapsed"
      show-trigger
      style="position:sticky;top:0;height:100vh"
      @collapse="collapsed = true"
      @expand="collapsed = false"
    >
      <div style="height:100%;display:flex;flex-direction:column;padding:16px 10px">
        <div style="display:flex;align-items:center;gap:10px;padding:2px 8px 16px;overflow:hidden">
          <div class="brand-badge">✦</div>
          <div v-if="!collapsed" style="white-space:nowrap">
            <div style="font-weight:600;font-size:15px;letter-spacing:-0.02em">星梦控制台</div>
            <div style="font-size:11.5px;opacity:.6">Vue 3 · Naive UI</div>
          </div>
        </div>

        <NMenu v-model:value="activeTab" :collapsed="collapsed" :collapsed-width="64" :collapsed-icon-size="18" :options="menuOptions" />

        <div style="margin-top:auto;padding-top:12px;display:grid;gap:8px" v-if="!collapsed">
          <NTag :type="infraOk ? 'success' : 'error'" :bordered="false" style="justify-content:center;padding:6px 0">
            ● {{ infraText }}
          </NTag>
          <NSpace :size="8" justify="space-between">
            <NButton size="small" secondary style="flex:1" @click="toggleTheme">{{ authState.theme === 'dark' ? '切换浅色' : '切换深色' }}</NButton>
            <NButton size="small" secondary @click="clearAuth">退出</NButton>
          </NSpace>
        </div>
      </div>
    </NLayoutSider>

    <NLayout>
      <NLayoutHeader bordered style="padding:14px 28px;display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:20">
        <div>
          <div style="font-size:19px;font-weight:600;letter-spacing:-0.02em">{{ currentMeta[0] }}</div>
          <div style="font-size:12.5px;opacity:.65">{{ currentMeta[1] }}</div>
        </div>
        <NSpace align="center" :size="10">
          <NButton size="small" secondary @click="refreshTick++; checkInfra()">刷新数据</NButton>
          <NTag :bordered="false">{{ authState.user?.username }} · {{ authState.user?.role }}</NTag>
        </NSpace>
      </NLayoutHeader>

      <NLayoutContent content-style="padding:24px 28px 48px;max-width:1460px">
        <OverviewAnalyticsView v-if="activeTab === 'overview' || activeTab === 'analytics'" :mode="activeTab" :refresh-tick="refreshTick" />
        <ComputeView v-else-if="activeTab === 'compute'" :refresh-tick="refreshTick" />
        <CardsUsersView v-else-if="activeTab === 'cards' || activeTab === 'users'" :mode="activeTab" :refresh-tick="refreshTick" />
        <OpsReleasesView v-else :mode="(activeTab as any)" :refresh-tick="refreshTick" />
      </NLayoutContent>
    </NLayout>
  </NLayout>
</template>
