<script setup lang="ts">
import { h, onMounted, ref, watch } from 'vue'
import {
  NButton,
  NCard,
  NDataTable,
  NDrawer,
  NDrawerContent,
  NForm,
  NFormItem,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSpace,
  NTag,
  useMessage,
  type DataTableColumns,
} from 'naive-ui'
import { api, jsonApi } from '../api'

const props = defineProps<{ mode: 'cards' | 'users'; refreshTick: number }>()
const msg = useMessage()
const loading = ref(false)

// Cards state
const cards = ref<any[]>([])
const cf = ref({ q: '', visibility: 'all', card_mode: 'all' })
const reviewModal = ref<any>(null)

// Users state
const users = ref<any[]>([])
const uf = ref({ q: '', status: 'all', pro_tier: 'all' })
const adjustModal = ref<any>(null)
const editUserModal = ref<any>(null)
const userDetail = ref<any>(null)
const userDetailName = ref('')

const cardCols: DataTableColumns<any> = [
  { title: '标题', key: 'title', render: (r) => h('b', r.title) },
  {
    title: '形态',
    key: 'card_mode',
    width: 105,
    render: (r) => h(NTag, { type: r.card_mode === 'native_theater' ? 'info' : 'default', bordered: false, size: 'small' }, { default: () => (r.card_mode === 'native_theater' ? '原生剧场' : '经典长篇') }),
  },
  { title: '记忆策略', key: 'memory_policy', width: 150 },
  {
    title: '自定义开局页',
    key: 'has_opening_html',
    width: 120,
    render: (r) => (r.has_opening_html ? h(NTag, { type: 'success', bordered: false, size: 'small' }, { default: () => '零阉割 HTML' }) : h('span', { style: 'opacity:.6' }, '标准')),
  },
  { title: '权重', key: 'recommend_weight', width: 70, render: (r) => h('b', r.recommend_weight) },
  { title: '游玩/点赞', key: 'stats', width: 95, render: (r) => `${r.stats_plays} / ${r.stats_likes}` },
  {
    title: '状态',
    key: 'visibility',
    width: 90,
    render: (r) => h(NTag, { type: r.visibility === 'public' ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.visibility === 'public' ? '已上架' : r.visibility) }),
  },
  {
    title: '操作',
    key: 'op',
    width: 170,
    render: (r) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(NButton, { size: 'tiny', secondary: true, onClick: () => quickShelf(r) }, { default: () => (r.visibility === 'public' ? '下架' : '上架') }),
          h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => (reviewModal.value = { ...r, reason: '运营人工审核与调权' }) }, { default: () => '调权/策略' }),
        ],
      }),
  },
]

const userCols: DataTableColumns<any> = [
  { title: '用户名', key: 'username', render: (r) => h('b', r.username) },
  { title: '昵称', key: 'nickname' },
  { title: '角色', key: 'role', width: 115, render: (r) => h(NTag, { type: r.role === 'super_admin' ? 'info' : 'default', bordered: false, size: 'small' }, { default: () => r.role }) },
  {
    title: '状态 / 会员',
    key: 'status',
    width: 110,
    render: (r) => h(NTag, { type: r.status === 'active' ? 'success' : 'error', bordered: false, size: 'small' }, { default: () => (r.status === 'active' ? r.pro_tier : '已封禁') }),
  },
  { title: '可用星尘', key: 'available_stardust', width: 110, render: (r) => h('span', { class: 'num', style: 'color:#e8b366;font-weight:600' }, Number(r.available_stardust).toFixed(2)) },
  { title: '冻结星尘', key: 'frozen_stardust', width: 95, render: (r) => h('span', { class: 'num', style: 'opacity:.65' }, Number(r.frozen_stardust).toFixed(2)) },
  {
    title: '操作',
    key: 'op',
    width: 225,
    render: (r) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(NButton, { size: 'tiny', secondary: true, onClick: () => openDetail(r) }, { default: () => '详情' }),
          h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => (adjustModal.value = { id: r.id, username: r.username, delta: 100, reason: '内测体验星尘补贴' }) }, { default: () => '星尘调账' }),
          h(NButton, { size: 'tiny', secondary: true, onClick: () => (editUserModal.value = { id: r.id, username: r.username, status: r.status, pro_tier: r.pro_tier, reason: '运营调整状态' }) }, { default: () => '封禁/Pro' }),
        ],
      }),
  },
]

const ledgerCols: DataTableColumns<any> = [
  { title: '类型', key: 'entry_type' },
  {
    title: '星尘变动',
    key: 'delta',
    render: (r) => h('span', { class: 'num', style: `color:${r.delta >= 0 ? '#3ecf8e' : '#e8b366'};font-weight:600` }, `${r.delta >= 0 ? '+' : ''}${Number(r.delta).toFixed(2)}`),
  },
  { title: '余额', key: 'balance_after', render: (r) => Number(r.balance_after).toFixed(2) },
  { title: '时间', key: 'created_at', render: (r) => r.created_at?.slice(0, 19).replace('T', ' ') },
]

async function load() {
  loading.value = true
  try {
    if (props.mode === 'cards') {
      const qs = new URLSearchParams({ limit: '50' })
      if (cf.value.q) qs.set('q', cf.value.q)
      if (cf.value.visibility !== 'all') qs.set('visibility', cf.value.visibility)
      if (cf.value.card_mode !== 'all') qs.set('card_mode', cf.value.card_mode)
      const res = await api(`/api/admin/v1/cards?${qs}`)
      cards.value = res.items || []
    } else {
      const qs = new URLSearchParams({ limit: '50' })
      if (uf.value.q) qs.set('q', uf.value.q)
      if (uf.value.status !== 'all') qs.set('status', uf.value.status)
      if (uf.value.pro_tier !== 'all') qs.set('pro_tier', uf.value.pro_tier)
      const res = await api(`/api/admin/v1/users?${qs}`)
      users.value = res.items || []
    }
  } catch (e: any) {
    msg.error(e.message)
  } finally {
    loading.value = false
  }
}

async function quickShelf(c: any) {
  try {
    const next = c.visibility === 'public' ? 'unlisted' : 'public'
    await jsonApi(`/api/admin/v1/cards/${c.id}/review`, 'POST', { visibility: next, recommend_weight: c.recommend_weight, reason: `运营一键${next === 'public' ? '上架' : '下架'}` })
    msg.success(`已${next === 'public' ? '上架' : '下架'}《${c.title}》`)
    await load()
  } catch (e: any) {
    msg.error(e.message || '操作失败')
  }
}

async function saveReview() {
  try {
    const r = reviewModal.value
    await jsonApi(`/api/admin/v1/cards/${r.id}/review`, 'POST', {
      visibility: r.visibility, recommend_weight: r.recommend_weight, memory_policy: r.memory_policy, reason: r.reason,
    })
    reviewModal.value = null
    msg.success('角色卡审核与策略已更新')
    await load()
  } catch (e: any) {
    msg.error(e.message || '保存失败')
  }
}

async function saveAdjust() {
  try {
    const a = adjustModal.value
    const res = await jsonApi(`/api/admin/v1/users/${a.id}/wallet-adjust`, 'POST', { delta_stardust: a.delta, reason: a.reason })
    adjustModal.value = null
    msg.success(`调账完成，当前余额 ${res.balance_after} 星尘`)
    await load()
  } catch (e: any) {
    msg.error(e.message || '调账失败')
  }
}

async function saveUserEdit() {
  try {
    const u = editUserModal.value
    await jsonApi(`/api/admin/v1/users/${u.id}`, 'PATCH', { status: u.status, pro_tier: u.pro_tier, reason: u.reason })
    editUserModal.value = null
    msg.success(`用户 ${u.username} 状态已更新`)
    await load()
  } catch (e: any) {
    msg.error(e.message || '更新失败')
  }
}

async function openDetail(u: any) {
  try {
    userDetailName.value = u.username
    userDetail.value = await api(`/api/admin/v1/users/${u.id}/detail`)
  } catch (e: any) {
    msg.error(e.message || '加载用户详情失败')
  }
}

onMounted(load)
watch(() => [props.mode, props.refreshTick], load)
</script>

<template>
  <NCard v-if="mode === 'cards'" :title="`角色卡审核、记忆策略与推荐位管理（匹配 ${cards.length} 张）`">
    <template #header-extra>
      <NSpace :size="8" align="center">
        <NInput v-model:value="cf.q" size="small" placeholder="搜索标题 / slug…" style="width:180px" clearable @keyup.enter="load" />
        <NSelect v-model:value="cf.visibility" size="small" style="width:110px" :options="[{label:'全部状态',value:'all'},{label:'已上架',value:'public'},{label:'已下架',value:'unlisted'},{label:'已驳回',value:'rejected'},{label:'草稿',value:'draft'}]" @update:value="load" />
        <NSelect v-model:value="cf.card_mode" size="small" style="width:110px" :options="[{label:'全部形态',value:'all'},{label:'原生剧场',value:'native_theater'},{label:'经典长篇',value:'classic_rp'}]" @update:value="load" />
        <NButton size="small" type="primary" @click="load">筛选</NButton>
        <NButton v-if="cf.q || cf.visibility !== 'all' || cf.card_mode !== 'all'" size="small" secondary @click="cf = { q: '', visibility: 'all', card_mode: 'all' }; load()">重置</NButton>
      </NSpace>
    </template>
    <NDataTable :columns="cardCols" :data="cards" :loading="loading" :bordered="false" :pagination="{ pageSize: 12 }" />

    <NModal :show="!!reviewModal" preset="card" :title="`审核与策略 · ${reviewModal?.title}`" style="width:480px" @update:show="reviewModal = null">
      <NForm v-if="reviewModal" label-placement="top">
        <NFormItem label="上下架状态"><NSelect v-model:value="reviewModal.visibility" :options="[{label:'public（已上架）',value:'public'},{label:'unlisted（已下架）',value:'unlisted'},{label:'rejected（已驳回）',value:'rejected'},{label:'draft（草稿）',value:'draft'}]" /></NFormItem>
        <NFormItem label="记忆剥离策略"><NSelect v-model:value="reviewModal.memory_policy" :options="[{label:'native_card_first（成熟 ST 卡）',value:'native_card_first'},{label:'hybrid_augment（普通 ST 卡）',value:'hybrid_augment'},{label:'xingmeng_native（原生剧场卡）',value:'xingmeng_native'}]" /></NFormItem>
        <NFormItem label="推荐权重"><NInputNumber v-model:value="reviewModal.recommend_weight" style="width:100%" /></NFormItem>
        <NFormItem label="审核理由"><NInput v-model:value="reviewModal.reason" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="reviewModal = null">取消</NButton><NButton type="primary" @click="saveReview">确认保存</NButton></NSpace></template>
    </NModal>
  </NCard>

  <NCard v-else :title="`用户资产与星尘人工调账（匹配 ${users.length} 位）`">
    <template #header-extra>
      <NSpace :size="8" align="center">
        <NInput v-model:value="uf.q" size="small" placeholder="搜索用户名 / 昵称…" style="width:180px" clearable @keyup.enter="load" />
        <NSelect v-model:value="uf.status" size="small" style="width:105px" :options="[{label:'全部状态',value:'all'},{label:'正常',value:'active'},{label:'已封禁',value:'suspended'}]" @update:value="load" />
        <NSelect v-model:value="uf.pro_tier" size="small" style="width:110px" :options="[{label:'全部会员',value:'all'},{label:'free',value:'free'},{label:'pro',value:'pro'},{label:'pro_max',value:'pro_max'}]" @update:value="load" />
        <NButton size="small" type="primary" @click="load">筛选</NButton>
        <NButton v-if="uf.q || uf.status !== 'all' || uf.pro_tier !== 'all'" size="small" secondary @click="uf = { q: '', status: 'all', pro_tier: 'all' }; load()">重置</NButton>
      </NSpace>
    </template>
    <NDataTable :columns="userCols" :data="users" :loading="loading" :bordered="false" :pagination="{ pageSize: 12 }" />

    <NModal :show="!!adjustModal" preset="card" :title="`星尘人工调账 · ${adjustModal?.username}`" style="width:440px" @update:show="adjustModal = null">
      <NForm v-if="adjustModal" label-placement="top">
        <NFormItem label="星尘变动值（正数发放，负数扣减）"><NInputNumber v-model:value="adjustModal.delta" style="width:100%" /></NFormItem>
        <NFormItem label="调账理由（必填）"><NInput v-model:value="adjustModal.reason" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="adjustModal = null">取消</NButton><NButton type="primary" @click="saveAdjust">确认入账</NButton></NSpace></template>
    </NModal>

    <NModal :show="!!editUserModal" preset="card" :title="`账号风控与会员 · ${editUserModal?.username}`" style="width:440px" @update:show="editUserModal = null">
      <NForm v-if="editUserModal" label-placement="top">
        <NFormItem label="账号状态"><NSelect v-model:value="editUserModal.status" :options="[{label:'active（正常）',value:'active'},{label:'suspended（封禁并踢下线）',value:'suspended'}]" /></NFormItem>
        <NFormItem label="会员等级"><NSelect v-model:value="editUserModal.pro_tier" :options="['free','pro','pro_max'].map(v=>({label:v,value:v}))" /></NFormItem>
        <NFormItem label="变更理由"><NInput v-model:value="editUserModal.reason" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="editUserModal = null">取消</NButton><NButton type="primary" @click="saveUserEdit">确认更新</NButton></NSpace></template>
    </NModal>

    <NDrawer :show="!!userDetail" :width="560" @update:show="userDetail = null">
      <NDrawerContent :title="`用户全景详情 · ${userDetailName}`" closable v-if="userDetail">
        <NSpace vertical :size="14">
          <div style="opacity:.75;font-size:13px">
            活跃设备：{{ userDetail.active_devices?.length || 0 }} · 开放冻结单：{{ userDetail.open_holds?.length || 0 }} · 近期生图：{{ userDetail.recent_image_jobs?.length || 0 }}
          </div>
          <NDataTable :columns="ledgerCols" :data="userDetail.recent_ledger || []" size="small" :bordered="false" />
        </NSpace>
      </NDrawerContent>
    </NDrawer>
  </NCard>
</template>
