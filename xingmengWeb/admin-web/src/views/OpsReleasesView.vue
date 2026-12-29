<script setup lang="ts">
import { h, onMounted, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NForm,
  NFormItem,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSpace,
  NSwitch,
  NTag,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { api, jsonApi } from '../api'

const props = defineProps<{ mode: 'taxonomy' | 'moderation' | 'releases'; refreshTick: number }>()
const msg = useMessage()
const loading = ref(false)

// Taxonomy + Banner + Economy
const taxonomies = ref<any[]>([])
const banners = ref<any[]>([])
const eco = ref<any>({})
const addTaxOpen = ref(false)
const addTaxForm = ref({ kind: 'tag', name: '', slug: '', is_featured: true })
const addBannerOpen = ref(false)
const addBannerForm = ref({ title: '', subtitle: '', platform: 'all', target_value: 'before-last-train' })
const ecoOpen = ref(false)
const ecoForm = ref<any>({})

// Moderation + Plans + Orders + MODs
const reports = ref<any[]>([])
const words = ref<any[]>([])
const plans = ref<any[]>([])
const orders = ref<any[]>([])
const mods = ref<any[]>([])
const addWordOpen = ref(false)
const addWordForm = ref({ word: '', level: 'block', category: 'general' })

// Releases + Maintenance
const maint = ref<any>({ enabled: false })
const releases = ref<any[]>([])
const relPlat = ref('all')
const maintOpen = ref(false)
const maintForm = ref<any>({})
const newRelOpen = ref(false)
const newRelForm = ref({ platform: 'android', version_name: '1.2.0', version_code: 10200, min_supported_version_code: 10000, rollout_mode: 'gray', gray_percent: 10, gray_whitelist: '', download_url: '', release_notes: '', is_force_update: false })
const editRel = ref<any>(null)

const kindMap: Record<string, string> = { genre: '主分类', tag: '热门标签', theater_mood: '剧场心情' }
const stMap: Record<string, string> = { published: '已发布', draft: '草稿', rolled_back: '已回滚' }

const taxCols: DataTableColumns<any> = [
  { title: '类型', key: 'kind', width: 100, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => kindMap[r.kind] || r.kind }) },
  { title: '名称', key: 'name', render: (r) => h('b', r.name) },
  { title: 'Slug', key: 'slug' },
  { title: '排序', key: 'sort_order', width: 70 },
  { title: '精选', key: 'is_featured', width: 80, render: (r) => (r.is_featured ? h(NTag, { type: 'success', bordered: false, size: 'small' }, { default: () => '精选' }) : '普通') },
  { title: '状态', key: 'is_enabled', width: 80, render: (r) => h(NTag, { type: r.is_enabled ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? '启用' : '停用') }) },
  {
    title: '操作',
    key: 'op',
    width: 140,
    render: (r) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(NButton, { size: 'tiny', secondary: true, onClick: () => toggleTax(r) }, { default: () => (r.is_enabled ? '停用' : '启用') }),
          h(NButton, { size: 'tiny', type: 'error', secondary: true, onClick: () => delTax(r.id) }, { default: () => '删除' }),
        ],
      }),
  },
]

const bannerCols: DataTableColumns<any> = [
  { title: '标题', key: 'title', render: (r) => h('div', [h('b', r.title), h('div', { style: 'font-size:12px;opacity:.65' }, r.subtitle)]) },
  { title: '平台', key: 'platform', width: 90 },
  { title: '跳转目标', key: 'target_value', render: (r) => `${r.target_type}:${r.target_value}` },
  { title: '状态', key: 'is_enabled', width: 90, render: (r) => h(NTag, { type: r.is_enabled ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? '上线中' : '已下线') }) },
  {
    title: '操作',
    key: 'op',
    width: 90,
    render: (r) => h(NButton, { size: 'tiny', secondary: true, onClick: () => toggleBanner(r) }, { default: () => (r.is_enabled ? '下线' : '上线') }),
  },
]

const reportCols: DataTableColumns<any> = [
  { title: '目标类型', key: 'target_type', width: 95, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.target_type }) },
  { title: '目标 ID', key: 'target_id', render: (r) => `${r.target_id.slice(0, 12)}…` },
  { title: '原因', key: 'reason_code' },
  { title: '详情', key: 'detail', ellipsis: { tooltip: true } },
  { title: '状态', key: 'status', width: 90, render: (r) => h(NTag, { type: r.status === 'open' ? 'warning' : 'success', bordered: false, size: 'small' }, { default: () => (r.status === 'open' ? '待处理' : '已结案') }) },
  {
    title: '操作',
    key: 'op',
    width: 170,
    render: (r) =>
      r.status === 'open'
        ? h(NSpace, { size: 6 }, {
            default: () => [
              h(NButton, { size: 'tiny', type: 'error', secondary: true, onClick: () => handleReport(r.id, true) }, { default: () => '下架结案' }),
              h(NButton, { size: 'tiny', secondary: true, onClick: () => handleReport(r.id, false) }, { default: () => '驳回' }),
            ],
          })
        : '—',
  },
]

const wordCols: DataTableColumns<any> = [
  { title: '敏感词', key: 'word', render: (r) => h('b', r.word) },
  { title: '级别', key: 'level', render: (r) => h(NTag, { type: r.level === 'block' ? 'error' : 'warning', bordered: false, size: 'small' }, { default: () => (r.level === 'block' ? '直接拦截' : '自动脱敏') }) },
  { title: '分类', key: 'category' },
  { title: '操作', key: 'op', width: 90, render: (r) => h(NButton, { size: 'tiny', type: 'error', secondary: true, onClick: () => delWord(r.id) }, { default: () => '移除' }) },
]

const orderCols: DataTableColumns<any> = [
  { title: '订单号', key: 'order_no', render: (r) => h('b', r.order_no) },
  { title: '渠道', key: 'channel', render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.channel }) },
  { title: '金额 (¥)', key: 'amount_cny', render: (r) => h('span', { style: 'color:#e8b366;font-weight:600' }, `¥${Number(r.amount_cny).toFixed(2)}`) },
  { title: '发放星尘', key: 'stardust_granted' },
  { title: '会员', key: 'pro_tier_granted', render: (r) => r.pro_tier_granted || '—' },
  { title: '状态', key: 'status', render: (r) => h(NTag, { type: r.status === 'paid' ? 'success' : r.status === 'refunded' ? 'error' : 'warning', bordered: false, size: 'small' }, { default: () => r.status }) },
  {
    title: '操作',
    key: 'op',
    render: (r) => (r.status === 'paid' ? h(NButton, { size: 'tiny', type: 'warning', secondary: true, onClick: () => refundOrder(r.id) }, { default: () => '退款回收' }) : '—'),
  },
]

const modCols: DataTableColumns<any> = [
  { title: '名称', key: 'name', render: (r) => h('b', r.name) },
  { title: '类型', key: 'mod_type', render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.mod_type }) },
  { title: '来源', key: 'is_official', render: (r) => (r.is_official ? h(NTag, { type: 'success', bordered: false, size: 'small' }, { default: () => '官方' }) : '创作者') },
  { title: '默认启用', key: 'is_default_enabled', render: (r) => (r.is_default_enabled ? '是' : '否') },
  { title: '操作', key: 'op', width: 90, render: (r) => h(NButton, { size: 'tiny', type: 'error', secondary: true, onClick: () => delMod(r.id) }, { default: () => '下架' }) },
]

const relCols: DataTableColumns<any> = [
  { title: '平台', key: 'platform', width: 95, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.platform.toUpperCase() }) },
  { title: '版本号', key: 'version_name', width: 155, render: (r) => h('span', [h('b', r.version_name), h('span', { style: 'opacity:.6;margin-left:4px' }, `(${r.version_code})`)]) },
  { title: '最低兼容', key: 'min_supported_version_code', width: 95 },
  {
    title: '发布模式',
    key: 'rollout_mode',
    width: 110,
    render: (r) => h(NTag, { type: r.rollout_mode === 'full' ? 'success' : r.rollout_mode === 'gray' ? 'warning' : 'default', bordered: false, size: 'small' }, { default: () => (r.rollout_mode === 'full' ? '全量 100%' : r.rollout_mode === 'gray' ? `灰度 ${r.gray_percent}%` : '已暂停') }),
  },
  { title: '强更', key: 'is_force_update', width: 70, render: (r) => (r.is_force_update ? h(NTag, { type: 'error', bordered: false, size: 'small' }, { default: () => '强制' }) : '可选') },
  { title: '状态', key: 'status', width: 85, render: (r) => h(NTag, { type: r.status === 'published' ? 'success' : 'error', bordered: false, size: 'small' }, { default: () => stMap[r.status] || r.status }) },
  { title: '更新说明', key: 'release_notes', ellipsis: { tooltip: true } },
  {
    title: '操作',
    key: 'op',
    width: 145,
    render: (r) => h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => (editRel.value = { ...r, reason: '调整灰度/全量/回滚' }) }, { default: () => '调灰度/全量/回滚' }),
  },
]

async function load() {
  loading.value = true
  try {
    if (props.mode === 'taxonomy') {
      const [t, b, e] = await Promise.all([api('/api/admin/v1/taxonomies'), api('/api/admin/v1/banners'), api('/api/admin/v1/system/economy-config')])
      taxonomies.value = t.items || []
      banners.value = b.items || []
      eco.value = e
    } else if (props.mode === 'moderation') {
      const [r, w, p, o, m] = await Promise.all([
        api('/api/admin/v1/reports'),
        api('/api/admin/v1/sensitive-words'),
        api('/api/admin/v1/billing/plans'),
        api('/api/admin/v1/billing/orders'),
        api('/api/admin/v1/mods'),
      ])
      reports.value = r.items || []
      words.value = w.items || []
      plans.value = p.items || []
      orders.value = o.items || []
      mods.value = m.items || []
    } else {
      const qs = relPlat.value !== 'all' ? `?platform=${relPlat.value}` : ''
      const [m, r] = await Promise.all([api('/api/admin/v1/system/maintenance'), api(`/api/admin/v1/app/releases${qs}`)])
      maint.value = m
      releases.value = r.items || []
    }
  } catch (e: any) {
    msg.error(e.message)
  } finally {
    loading.value = false
  }
}

async function runAction(fn: () => Promise<void>, okText: string) {
  try {
    await fn()
    msg.success(okText)
    await load()
  } catch (e: any) {
    msg.error(e.message || '操作失败')
  }
}

async function addTax() { await runAction(async () => { await jsonApi('/api/admin/v1/taxonomies', 'POST', addTaxForm.value); addTaxOpen.value = false }, '已新增标签') }
async function toggleTax(r: any) { await runAction(() => jsonApi(`/api/admin/v1/taxonomies/${r.id}`, 'PATCH', { is_enabled: !r.is_enabled }), '状态已更新') }
async function delTax(id: string) { await runAction(() => jsonApi(`/api/admin/v1/taxonomies/${id}`, 'DELETE'), '已删除') }
async function addBanner() { await runAction(async () => { await jsonApi('/api/admin/v1/banners', 'POST', addBannerForm.value); addBannerOpen.value = false }, '已新增 Banner') }
async function toggleBanner(r: any) { await runAction(() => jsonApi(`/api/admin/v1/banners/${r.id}`, 'PATCH', { is_enabled: !r.is_enabled }), 'Banner 状态已更新') }
async function saveEco() { await runAction(async () => { await jsonApi('/api/admin/v1/system/economy-config', 'PUT', ecoForm.value); ecoOpen.value = false }, '全部 6 项经济参数已热更新') }

async function addWord() { await runAction(async () => { await jsonApi('/api/admin/v1/sensitive-words', 'POST', addWordForm.value); addWordOpen.value = false }, '已新增敏感词') }
async function delWord(id: string) { await runAction(() => jsonApi(`/api/admin/v1/sensitive-words/${id}`, 'DELETE'), '已移除') }
async function handleReport(id: string, hide: boolean) { await runAction(() => jsonApi(`/api/admin/v1/reports/${id}`, 'PATCH', { status: hide ? 'resolved' : 'dismissed', hide_target: hide, resolution_note: hide ? '确认违规并处置' : '核查驳回' }), '举报已处理') }
async function refundOrder(id: string) { await runAction(() => jsonApi(`/api/admin/v1/billing/orders/${id}/refund`, 'POST'), '已退款并回收星尘与会员权益') }
async function delMod(id: string) { await runAction(() => jsonApi(`/api/admin/v1/mods/${id}`, 'DELETE'), '已下架 MOD') }

async function saveMaint() { await runAction(async () => { await jsonApi('/api/admin/v1/system/maintenance', 'PUT', maintForm.value); maintOpen.value = false }, '维护开关已生效') }
async function saveNewRel() {
  await runAction(async () => {
    const f = newRelForm.value
    await jsonApi('/api/admin/v1/app/releases', 'POST', { ...f, gray_whitelist: f.gray_whitelist.split(',').map((s) => s.trim()).filter(Boolean) })
    newRelOpen.value = false
  }, '新版本已发布')
}
async function saveEditRel() {
  await runAction(async () => {
    const r = editRel.value
    await jsonApi(`/api/admin/v1/app/releases/${r.id}`, 'PATCH', { rollout_mode: r.rollout_mode, gray_percent: r.gray_percent, status: r.status, is_force_update: r.is_force_update, reason: r.reason })
    editRel.value = null
  }, '发版策略已更新')
}

onMounted(load)
watch(() => [props.mode, props.refreshTick], load)
</script>

<template>
  <NSpace v-if="mode === 'taxonomy'" vertical :size="18">
    <NCard :title="`官方分类与标签字典管理（共 ${taxonomies.length} 项）`">
      <template #header-extra><NButton type="primary" size="small" @click="addTaxOpen = true">新增分类 / 标签</NButton></template>
      <NDataTable :columns="taxCols" :data="taxonomies" :loading="loading" :bordered="false" :pagination="{ pageSize: 10 }" />
    </NCard>

    <NCard title="分端首页 Banner 运营位管理">
      <template #header-extra><NButton type="primary" size="small" @click="addBannerOpen = true">新增运营位 Banner</NButton></template>
      <NDataTable :columns="bannerCols" :data="banners" :bordered="false" />
    </NCard>

    <NCard title="全站动态经济参数（免重启热更新）">
      <template #header-extra><NButton type="primary" size="small" @click="ecoForm = { ...eco, reason: '运营热更新经济参数' }; ecoOpen = true">编辑 6 项经济参数</NButton></template>
      <div style="opacity:.8;font-size:13.5px">
        注册赠 {{ eco.welcome_bonus_stardust }} 星尘 · 签到赠 {{ eco.checkin_reward_stardust }} 星尘 · 定格 CG {{ eco.freeze_cg_stardust_cost }} 星尘 · 12 素材包 {{ eco.studio_pack_stardust_cost }} 星尘 · 返还门槛 {{ eco.creator_rebate_min_plays }} 次 · Pro 折扣 {{ eco.pro_discount_rate }}
      </div>
    </NCard>

    <NModal v-model:show="addTaxOpen" preset="card" title="新增分类 / 标签" style="width:440px">
      <NForm label-placement="top">
        <NFormItem label="类型"><NSelect v-model:value="addTaxForm.kind" :options="[{label:'热门标签',value:'tag'},{label:'主分类',value:'genre'},{label:'剧场心情',value:'theater_mood'}]" /></NFormItem>
        <NFormItem label="名称"><NInput v-model:value="addTaxForm.name" /></NFormItem>
        <NFormItem label="Slug"><NInput v-model:value="addTaxForm.slug" /></NFormItem>
        <NFormItem label="设为精选"><NSwitch v-model:value="addTaxForm.is_featured" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="addTaxOpen = false">取消</NButton><NButton type="primary" @click="addTax">确认</NButton></NSpace></template>
    </NModal>

    <NModal v-model:show="addBannerOpen" preset="card" title="新增运营位 Banner" style="width:440px">
      <NForm label-placement="top">
        <NFormItem label="主标题"><NInput v-model:value="addBannerForm.title" /></NFormItem>
        <NFormItem label="副标题"><NInput v-model:value="addBannerForm.subtitle" /></NFormItem>
        <NFormItem label="平台"><NSelect v-model:value="addBannerForm.platform" :options="['all','web','android','ios'].map(v=>({label:v,value:v}))" /></NFormItem>
        <NFormItem label="跳转目标"><NInput v-model:value="addBannerForm.target_value" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="addBannerOpen = false">取消</NButton><NButton type="primary" @click="addBanner">确认</NButton></NSpace></template>
    </NModal>

    <NModal v-model:show="ecoOpen" preset="card" title="编辑全站经济参数（全部 6 项）" style="width:480px">
      <NForm label-placement="top">
        <NFormItem label="新用户赠送星尘"><NInputNumber v-model:value="ecoForm.welcome_bonus_stardust" style="width:100%" /></NFormItem>
        <NFormItem label="每日签到奖励"><NInputNumber v-model:value="ecoForm.checkin_reward_stardust" style="width:100%" /></NFormItem>
        <NFormItem label="定格 CG 单价"><NInputNumber v-model:value="ecoForm.freeze_cg_stardust_cost" style="width:100%" /></NFormItem>
        <NFormItem label="12 素材包单价"><NInputNumber v-model:value="ecoForm.studio_pack_stardust_cost" style="width:100%" /></NFormItem>
        <NFormItem label="返还最低游玩数"><NInputNumber v-model:value="ecoForm.creator_rebate_min_plays" :min="1" style="width:100%" /></NFormItem>
        <NFormItem label="Pro 折扣率 (0.8 = 八折)"><NInputNumber v-model:value="ecoForm.pro_discount_rate" :step="0.05" :min="0.1" :max="1" style="width:100%" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="ecoOpen = false">取消</NButton><NButton type="primary" @click="saveEco">保存生效</NButton></NSpace></template>
    </NModal>
  </NSpace>

  <NSpace v-else-if="mode === 'moderation'" vertical :size="18">
    <NCard title="用户举报与内容风控队列"><NDataTable :columns="reportCols" :data="reports" :loading="loading" :bordered="false" /></NCard>
    <NCard title="合规敏感词库管理">
      <template #header-extra><NButton type="primary" size="small" @click="addWordOpen = true">新增敏感词</NButton></template>
      <NDataTable :columns="wordCols" :data="words" :bordered="false" />
    </NCard>
    <NCard :title="`商业化充值套餐与支付订单（${plans.length} 个套餐 · ${orders.length} 笔订单）`">
      <div class="plan-grid">
        <NCard v-for="p in plans" :key="p.id" size="small" embedded>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px">
            <div><b>{{ p.name }}</b><div style="font-size:12px;opacity:.65">{{ p.code }} · {{ p.iap_product_id || 'Web' }}</div></div>
            <b class="num" style="color:#e8b366;font-size:16px;white-space:nowrap">¥{{ Number(p.price_cny).toFixed(2) }}</b>
          </div>
        </NCard>
      </div>
      <NDataTable :columns="orderCols" :data="orders" :bordered="false" />
    </NCard>
    <NCard :title="`MOD 广场与卡级 MOD 审核管理（共 ${mods.length} 个）`">
      <NDataTable :columns="modCols" :data="mods" :bordered="false" />
    </NCard>

    <NModal v-model:show="addWordOpen" preset="card" title="新增敏感词" style="width:420px">
      <NForm label-placement="top">
        <NFormItem label="敏感词"><NInput v-model:value="addWordForm.word" /></NFormItem>
        <NFormItem label="处置级别"><NSelect v-model:value="addWordForm.level" :options="[{label:'直接拦截 (block)',value:'block'},{label:'自动脱敏 (mask)',value:'mask'}]" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="addWordOpen = false">取消</NButton><NButton type="primary" @click="addWord">确认</NButton></NSpace></template>
    </NModal>
  </NSpace>

  <NSpace v-else vertical :size="18">
    <NCard title="全站停服维护开关（同时控制 Web 与 Android / iOS APP）">
      <template #header-extra>
        <NSpace align="center">
          <NTag :type="maint.enabled ? 'error' : 'success'" :bordered="false">{{ maint.enabled ? '维护中' : '运行中' }}</NTag>
          <NButton type="primary" size="small" @click="maintForm = { ...maint, reason: '运营调整维护开关' }; maintOpen = true">配置维护开关</NButton>
        </NSpace>
      </template>
      <NAlert :type="maint.enabled ? 'error' : 'success'" :bordered="false">
        {{ maint.enabled ? `维护模式已开启：${maint.message}` : '服务正常运行中，所有 Web 与 APP 客户端正常放行。' }}
      </NAlert>
    </NCard>

    <NCard title="APP 升级与发布管理（全量 / 灰度 / 强更 / 一键回滚）">
      <template #header-extra>
        <NSpace :size="8">
          <NSelect v-model:value="relPlat" size="small" style="width:115px" :options="[{label:'全部平台',value:'all'},{label:'Android',value:'android'},{label:'iOS',value:'ios'},{label:'Web',value:'web'}]" @update:value="load" />
          <NButton type="primary" size="small" @click="newRelOpen = true">发布新版本</NButton>
        </NSpace>
      </template>
      <NDataTable :columns="relCols" :data="releases" :loading="loading" :bordered="false" />
    </NCard>

    <NModal v-model:show="maintOpen" preset="card" title="配置全站停服维护开关" style="width:460px">
      <NForm label-placement="top">
        <NFormItem label="开启维护模式（网关 503 拦截普通请求）"><NSwitch v-model:value="maintForm.enabled" /></NFormItem>
        <NFormItem label="公告标题"><NInput v-model:value="maintForm.title" /></NFormItem>
        <NFormItem label="公告正文"><NInput v-model:value="maintForm.message" type="textarea" :rows="2" /></NFormItem>
        <NFormItem label="预计恢复时间"><NInput v-model:value="maintForm.eta" placeholder="如 03:00" /></NFormItem>
        <NFormItem label="允许管理员放行"><NSwitch v-model:value="maintForm.allow_admin_bypass" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="maintOpen = false">取消</NButton><NButton type="primary" @click="saveMaint">保存生效</NButton></NSpace></template>
    </NModal>

    <NModal v-model:show="newRelOpen" preset="card" title="发布 APP 新版本" style="width:480px">
      <NForm label-placement="top">
        <NFormItem label="平台"><NSelect v-model:value="newRelForm.platform" :options="['android','ios','web'].map(v=>({label:v.toUpperCase(),value:v}))" /></NFormItem>
        <NFormItem label="版本号"><NInput v-model:value="newRelForm.version_name" /></NFormItem>
        <NFormItem label="Version Code"><NInputNumber v-model:value="newRelForm.version_code" style="width:100%" /></NFormItem>
        <NFormItem label="发布模式"><NSelect v-model:value="newRelForm.rollout_mode" :options="[{label:'灰度发布',value:'gray'},{label:'全量发布',value:'full'},{label:'暂停分发',value:'paused'}]" /></NFormItem>
        <NFormItem label="灰度比例 (%)"><NInputNumber v-model:value="newRelForm.gray_percent" :min="0" :max="100" style="width:100%" /></NFormItem>
        <NFormItem label="更新说明"><NInput v-model:value="newRelForm.release_notes" type="textarea" :rows="2" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="newRelOpen = false">取消</NButton><NButton type="primary" @click="saveNewRel">确认发布</NButton></NSpace></template>
    </NModal>

    <NModal :show="!!editRel" preset="card" :title="`调整发版策略 · ${editRel?.version_name}`" style="width:460px" @update:show="editRel = null">
      <NForm v-if="editRel" label-placement="top">
        <NFormItem label="发布模式"><NSelect v-model:value="editRel.rollout_mode" :options="[{label:'灰度发布',value:'gray'},{label:'全量放开',value:'full'},{label:'暂停分发',value:'paused'}]" /></NFormItem>
        <NFormItem label="灰度比例 (%)"><NInputNumber v-model:value="editRel.gray_percent" :min="0" :max="100" style="width:100%" /></NFormItem>
        <NFormItem label="发布状态"><NSelect v-model:value="editRel.status" :options="[{label:'已发布',value:'published'},{label:'已回滚',value:'rolled_back'}]" /></NFormItem>
        <NFormItem label="强制更新"><NSwitch v-model:value="editRel.is_force_update" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="editRel = null">取消</NButton><NButton type="primary" @click="saveEditRel">确认保存</NButton></NSpace></template>
    </NModal>
  </NSpace>
</template>
