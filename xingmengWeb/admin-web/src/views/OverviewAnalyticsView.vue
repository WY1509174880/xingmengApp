<script setup lang="ts">
import { h, onMounted, ref, watch } from 'vue'
import {
  NButton,
  NCard,
  NDataTable,
  NForm,
  NFormItem,
  NInput,
  NModal,
  NSpace,
  NStatistic,
  NTag,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { api, jsonApi } from '../api'

const props = defineProps<{ mode: 'overview' | 'analytics'; refreshTick: number }>()
const msg = useMessage()
const loading = ref(false)

// Overview state
const metrics = ref<any>({})
const audits = ref<any[]>([])
const openHolds = ref<any[]>([])
const failedJobs = ref<any[]>([])
const showBroadcast = ref(false)
const broadcastForm = ref({ title: '', body_preview: '' })
const inspectItem = ref<any>(null)

// Analytics state
const analytics = ref<any>(null)
const trendRows = ref<any[]>([])

const rowLabels: [string, string][] = [
  ['users', '用户总表 (users)'],
  ['story_sessions', '会话存档 (story_sessions)'],
  ['story_turns_total', '对话回合 (story_turns)'],
  ['story_turns_soft_deleted', '软删待归档回合'],
  ['memory_facts_active', '活跃 L2 记忆事实'],
  ['memory_facts_retracted_or_superseded', '失效/被取代事实'],
  ['memory_threads_open', '开放 L3 故事线索'],
  ['wallet_ledger_entries', '不可变星尘流水'],
  ['user_sessions_expired_or_revoked', '过期/已吊销登录态'],
]

function formatSummary(a: any): string {
  const after = a.after || {}
  if (a.action === 'wallet.adjust') {
    const s = Number(after.delta_stardust || 0) >= 0 ? '+' : ''
    return `星尘 ${s}${Number(after.delta_stardust || 0).toFixed(2)} · 余额 ${Number(after.balance_after || 0).toFixed(2)}`
  }
  if (a.action === 'card.review') return `状态→${after.visibility || '-'} · 权重 ${after.recommend_weight ?? '-'}`
  if (a.action === 'system.maintenance') return after.enabled ? '开启全站维护' : '恢复正常运行'
  if (a.action?.startsWith('app_release')) return `${after.platform || ''} ${after.version_name || ''} · ${after.rollout_mode || after.status || ''}`.trim()
  const keys = Object.keys(after)
  return keys.length ? keys.slice(0, 3).map((k) => `${k}:${after[k]}`).join(' · ') : '查看快照'
}

const auditCols: DataTableColumns<any> = [
  { title: '时间', key: 'created_at', width: 185, render: (r) => h('span', { style: 'white-space:nowrap' }, r.created_at?.slice(0, 19).replace('T', ' ')) },
  { title: '动作', key: 'action', width: 165, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.action }) },
  { title: '目标类型', key: 'target_type', width: 120 },
  { title: '原因', key: 'reason', ellipsis: { tooltip: true } },
  {
    title: '变更摘要',
    key: 'after',
    width: 240,
    render: (r) =>
      h(NButton, { size: 'tiny', secondary: true, onClick: () => (inspectItem.value = r) }, { default: () => formatSummary(r) }),
  },
]

const holdCols: DataTableColumns<any> = [
  { title: '冻结单 ID', key: 'id', render: (r) => `${r.id.slice(0, 12)}…` },
  { title: '金额', key: 'amount', render: (r) => h('span', { style: 'color:#e8b366;font-weight:600' }, r.amount.toFixed(2)) },
  { title: '原因', key: 'reason' },
  { title: '创建时间', key: 'created_at', render: (r) => r.created_at?.slice(0, 19).replace('T', ' ') },
  {
    title: '操作',
    key: 'op',
    render: (r) => h(NButton, { size: 'tiny', type: 'warning', secondary: true, onClick: () => releaseHold(r.id) }, { default: () => '释放退回' }),
  },
]

const failedJobCols: DataTableColumns<any> = [
  { title: '任务 ID', key: 'id', render: (r) => `${r.id.slice(0, 12)}…` },
  { title: '类型', key: 'job_kind' },
  { title: '错误码', key: 'error_code', render: (r) => h(NTag, { type: 'error', bordered: false, size: 'small' }, { default: () => r.error_code || 'ERR' }) },
  { title: '错误信息', key: 'error_message', ellipsis: { tooltip: true } },
  {
    title: '操作',
    key: 'op',
    render: (r) => h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => retryJob(r.id) }, { default: () => '重跑' }),
  },
]

const modelUsageCols: DataTableColumns<any> = [
  { title: '模型键', key: 'model_key', render: (r) => h('b', r.model_key) },
  { title: '调用轮次', key: 'calls' },
  { title: '总输入 Token', key: 'input_tokens' },
  { title: '缓存命中 Token', key: 'cached_input_tokens', render: (r) => h('span', { style: 'color:#3ecf8e;font-weight:600' }, r.cached_input_tokens) },
  { title: '输出 Token', key: 'output_tokens' },
  { title: '星尘收入', key: 'stardust_revenue', render: (r) => h('span', { style: 'color:#e8b366;font-weight:600' }, Number(r.stardust_revenue || 0).toFixed(4)) },
  { title: '平均延迟', key: 'avg_latency_ms', render: (r) => `${r.avg_latency_ms} ms` },
]

const topCardCols: DataTableColumns<any> = [
  { title: '角色卡标题', key: 'title', render: (r) => h('b', r.title) },
  {
    title: '形态',
    key: 'card_mode',
    render: (r) => h(NTag, { type: r.card_mode === 'native_theater' ? 'info' : 'default', bordered: false, size: 'small' }, { default: () => (r.card_mode === 'native_theater' ? '原生剧场' : '经典长篇') }),
  },
  { title: '记忆策略', key: 'memory_policy' },
  { title: '游玩次数', key: 'plays', render: (r) => h('b', r.plays) },
  { title: '点赞数', key: 'likes', render: (r) => h('span', { style: 'color:#e8b366' }, r.likes) },
]

const trendCols: DataTableColumns<any> = [
  { title: '日期', key: 'date', render: (r) => h('b', r.date) },
  { title: '新增用户', key: 'new_users' },
  { title: '对话回合数', key: 'turns' },
  { title: '对话星尘收入', key: 'stardust_revenue', render: (r) => h('span', { style: 'color:#e8b366;font-weight:600' }, Number(r.stardust_revenue || 0).toFixed(4)) },
]

async function load() {
  loading.value = true
  try {
    if (props.mode === 'overview') {
      const [m, a, ops] = await Promise.all([
        api('/api/admin/v1/metrics/overview'),
        api('/api/admin/v1/audit-logs?limit=30'),
        api('/api/admin/v1/jobs/ops'),
      ])
      metrics.value = m
      audits.value = a.items || []
      openHolds.value = ops.open_holds || []
      failedJobs.value = ops.failed_image_jobs || []
    } else {
      const [ana, ts] = await Promise.all([
        api('/api/admin/v1/analytics/summary'),
        api('/api/admin/v1/analytics/timeseries?days=7').catch(() => ({ series: [] })),
      ])
      analytics.value = ana
      trendRows.value = (ts.series || []).slice().reverse()
    }
  } catch (e: any) {
    msg.error(e.message)
  } finally {
    loading.value = false
  }
}

async function releaseHold(id: string) {
  try {
    await jsonApi(`/api/admin/v1/holds/${id}/release?reason=admin_console_release`, 'POST')
    msg.success('冻结单已释放并退回用户星尘')
    await load()
  } catch (e: any) {
    msg.error(e.message || '释放失败')
  }
}

async function retryJob(id: string) {
  try {
    await jsonApi(`/api/admin/v1/images/jobs/${id}/retry`, 'POST')
    msg.success('已触发重跑生图任务')
    await load()
  } catch (e: any) {
    msg.error(e.message || '重跑失败')
  }
}

async function sendBroadcast() {
  if (!broadcastForm.value.title.trim()) return msg.warning('请输入公告标题')
  try {
    const res = await jsonApi('/api/admin/v1/announcements/broadcast', 'POST', broadcastForm.value)
    showBroadcast.value = false
    broadcastForm.value = { title: '', body_preview: '' }
    msg.success(`全站公告已推送给 ${res.recipients} 位活跃用户`)
    await load()
  } catch (e: any) {
    msg.error(e.message || '群发失败')
  }
}

async function cleanupSessions() {
  try {
    const res = await jsonApi('/api/admin/v1/ops/cleanup-expired-sessions', 'POST')
    msg.success(`已清理 ${res.purged_sessions} 条过期登录态`)
    await load()
  } catch (e: any) {
    msg.error(e.message || '清理失败')
  }
}

function exportJson() {
  if (!analytics.value) return
  const blob = new Blob([JSON.stringify(analytics.value, null, 2)], { type: 'application/json' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `xingmeng-analytics-${new Date().toISOString().slice(0, 10)}.json`
  a.click()
  URL.revokeObjectURL(a.href)
  msg.success('运营报表 JSON 已导出')
}

onMounted(load)
watch(() => [props.mode, props.refreshTick], load)
</script>

<template>
  <NSpace v-if="mode === 'overview'" vertical :size="18">
    <div class="kpi-grid">
      <NCard><NStatistic label="注册用户总数" :value="metrics.total_users ?? 0" /><div style="font-size:12px;opacity:.6;margin-top:4px">真实 PostgreSQL 16 账号</div></NCard>
      <NCard><NStatistic label="已入库角色卡" :value="metrics.total_cards ?? 0" /><div style="font-size:12px;opacity:.6;margin-top:4px">经典 ST 卡 + 原生剧场卡</div></NCard>
      <NCard>
        <NStatistic label="Prefix Cache 命中率" :value="((metrics.prefix_cache_hit_ratio || 0) * 100).toFixed(1) + '%'" />
        <div style="font-size:12px;opacity:.6;margin-top:4px">缓存 {{ metrics.total_cached_input_tokens ?? 0 }} / 总输入 {{ metrics.total_input_tokens ?? 0 }}</div>
      </NCard>
      <NCard>
        <NStatistic label="生图失败 / 开放冻结单" :value="`${metrics.failed_image_jobs ?? 0} / ${metrics.open_wallet_holds ?? 0}`" />
        <div style="font-size:12px;opacity:.6;margin-top:4px">失败任务自动解冻退回</div>
      </NCard>
    </div>

    <NCard v-if="failedJobs.length" :title="`近期失败生图任务 (${failedJobs.length})`">
      <NDataTable :columns="failedJobCols" :data="failedJobs" :bordered="false" size="small" />
    </NCard>

    <NCard v-if="openHolds.length" :title="`异常未释放星尘冻结单 (${openHolds.length})`">
      <NDataTable :columns="holdCols" :data="openHolds" :bordered="false" size="small" />
    </NCard>

    <NCard title="不可变管理员操作审计日志">
      <template #header-extra>
        <NButton type="primary" size="small" @click="showBroadcast = true">发送全站公告 (Web + APP)</NButton>
      </template>
      <NDataTable :columns="auditCols" :data="audits" :loading="loading" :bordered="false" :pagination="{ pageSize: 10 }" />
    </NCard>

    <NModal v-model:show="showBroadcast" preset="card" title="发送全站公告（Web + Android / iOS）" style="width:480px">
      <NForm label-placement="top">
        <NFormItem label="公告标题"><NInput v-model:value="broadcastForm.title" placeholder="如：星梦算力引擎升级通知" /></NFormItem>
        <NFormItem label="公告正文"><NInput v-model:value="broadcastForm.body_preview" type="textarea" :rows="3" /></NFormItem>
      </NForm>
      <template #footer>
        <NSpace justify="end">
          <NButton @click="showBroadcast = false">取消</NButton>
          <NButton type="primary" @click="sendBroadcast">确认群发</NButton>
        </NSpace>
      </template>
    </NModal>

    <NModal :show="!!inspectItem" preset="card" :title="`审计快照 · ${inspectItem?.action || ''}`" style="width:520px" @update:show="inspectItem = null">
      <NForm label-placement="top" v-if="inspectItem">
        <NFormItem label="变更前 (Before)"><NInput type="textarea" readonly :rows="4" :value="JSON.stringify(inspectItem.before || {}, null, 2)" /></NFormItem>
        <NFormItem label="变更后 (After)"><NInput type="textarea" readonly :rows="5" :value="JSON.stringify(inspectItem.after || {}, null, 2)" /></NFormItem>
      </NForm>
    </NModal>
  </NSpace>

  <NSpace v-else vertical :size="18">
    <div class="kpi-grid" v-if="analytics">
      <NCard><NStatistic label="用户 / Pro 会员" :value="`${analytics.kpis.total_users} / ${analytics.kpis.pro_users}`" /></NCard>
      <NCard><NStatistic label="累计故事会话" :value="analytics.kpis.total_sessions" /></NCard>
      <NCard><NStatistic label="累计对话回合" :value="analytics.kpis.total_turns" /></NCard>
      <NCard><NStatistic label="累计对话星尘收入" :value="Number(analytics.kpis.total_stardust_revenue || 0).toFixed(2)" /></NCard>
    </div>

    <NCard title="按模型调用量、缓存命中与星尘收入分布">
      <template #header-extra><NButton size="small" secondary @click="exportJson">导出运营报表 JSON</NButton></template>
      <NDataTable :columns="modelUsageCols" :data="analytics?.by_model || []" :loading="loading" :bordered="false" />
    </NCard>

    <NCard title="热门角色卡排行 Top 8">
      <NDataTable :columns="topCardCols" :data="analytics?.top_cards || []" :bordered="false" />
    </NCard>

    <NCard title="PostgreSQL 16 数据运维健康体检" v-if="analytics">
      <template #header-extra><NButton type="primary" size="small" @click="cleanupSessions">一键清理过期登录态</NButton></template>
      <div class="ops-grid">
        <NCard v-for="[k, lbl] in rowLabels" :key="k" size="small" embedded>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span style="opacity:.75;font-size:13px">{{ lbl }}</span>
            <b class="num" style="font-size:16px">{{ analytics.data_ops.table_rows[k] ?? 0 }}</b>
          </div>
        </NCard>
      </div>
    </NCard>

    <NCard title="近 7 日业务增长趋势">
      <NDataTable :columns="trendCols" :data="trendRows" :bordered="false" />
    </NCard>
  </NSpace>
</template>
