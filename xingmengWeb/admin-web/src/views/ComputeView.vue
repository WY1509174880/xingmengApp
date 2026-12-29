<script setup lang="ts">
import { h, onMounted, ref, watch } from 'vue'
import {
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

const props = defineProps<{ refreshTick: number }>()
const msg = useMessage()
const loading = ref(false)

const llmProviders = ref<any[]>([])
const llmModels = ref<any[]>([])
const imgProviders = ref<any[]>([])
const imgWorkflows = ref<any[]>([])

// Modals
const editLlm = ref<any>(null)
const editModel = ref<any>(null)
const editImg = ref<any>(null)
const addLlmOpen = ref(false)
const addModelOpen = ref(false)
const addLlmForm = ref({ code: '', name: '', provider_type: 'openai_compat', base_url: 'https://api.deepseek.com', api_key: '' })
const addModelForm = ref({ provider_id: '', model_key: '', upstream_model: '', display_name: '', purpose: 'chat', context_window: 131072, price_input_per_1k: 0.1, price_cached_input_per_1k: 0.025, price_output_per_1k: 0.3, is_pro_only: false })

const llmCols: DataTableColumns<any> = [
  { title: '通道代码', key: 'code', width: 195, render: (r) => h('b', { style: 'white-space:nowrap' }, r.code) },
  { title: '名称', key: 'name', ellipsis: { tooltip: true } },
  { title: '协议', key: 'provider_type', width: 135, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.provider_type }) },
  { title: '地址', key: 'base_url', ellipsis: { tooltip: true } },
  { title: '并发', key: 'max_concurrency', width: 65 },
  {
    title: '状态',
    key: 'is_enabled',
    width: 85,
    render: (r) => h(NTag, { type: r.is_enabled ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? '已启用' : '待填 Key') }),
  },
  {
    title: '操作',
    key: 'op',
    width: 150,
    render: (r) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(NButton, { size: 'tiny', secondary: true, onClick: () => (editLlm.value = { ...r, api_key: '', reason: '在线配置中转地址与 Key' }) }, { default: () => '配置' }),
          h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => ping('llm', r.id, r.code) }, { default: () => '测通' }),
        ],
      }),
  },
]

const modelCols: DataTableColumns<any> = [
  { title: '模型键', key: 'model_key', render: (r) => h('b', r.model_key) },
  { title: '显示名', key: 'display_name', ellipsis: { tooltip: true } },
  { title: '用途', key: 'purpose', width: 120, render: (r) => h(NTag, { bordered: false, size: 'small' }, { default: () => r.purpose }) },
  { title: '上下文', key: 'context_window', width: 85, render: (r) => `${Math.round((r.context_window || 0) / 1024)}K` },
  {
    title: '输入 / 缓存 / 输出 (星尘/1K)',
    key: 'price',
    width: 210,
    render: (r) =>
      h('span', { class: 'num' }, [
        h('span', { style: 'color:#e8b366;font-weight:600' }, Number(r.price_input_per_1k).toFixed(4)),
        ' / ',
        h('span', { style: 'color:#3ecf8e;font-weight:600' }, Number(r.price_cached_input_per_1k).toFixed(4)),
        ' / ',
        Number(r.price_output_per_1k).toFixed(4),
      ]),
  },
  {
    title: '状态',
    key: 'is_enabled',
    width: 75,
    render: (r) => h(NTag, { type: r.is_enabled ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? '启用' : '停用') }),
  },
  {
    title: '操作',
    key: 'op',
    width: 110,
    render: (r) =>
      h(NButton, { size: 'tiny', secondary: true, onClick: () => (editModel.value = { ...r, reason: '调整模型星尘倍率' }) }, { default: () => '调倍率/启停' }),
  },
]

const imgCols: DataTableColumns<any> = [
  { title: '优先级', key: 'priority', width: 75, render: (r) => h('b', `P${r.priority}`) },
  { title: '通道代码', key: 'code', width: 195, render: (r) => h('b', { style: 'white-space:nowrap' }, r.code) },
  { title: '协议', key: 'protocol', width: 165, render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.protocol }) },
  { title: '端点', key: 'endpoint', ellipsis: { tooltip: true } },
  { title: '并发', key: 'max_concurrency', width: 65 },
  {
    title: '状态',
    key: 'is_enabled',
    width: 90,
    render: (r) => h(NTag, { type: r.is_enabled && r.health_status === 'healthy' ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? r.health_status : '未启用') }),
  },
  {
    title: '操作',
    key: 'op',
    width: 150,
    render: (r) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(NButton, { size: 'tiny', secondary: true, onClick: () => (editImg.value = { ...r, api_token: '', reason: '更新生图通道配置' }) }, { default: () => '配置' }),
          h(NButton, { size: 'tiny', type: 'primary', secondary: true, onClick: () => ping('images', r.id, r.code) }, { default: () => '测通' }),
        ],
      }),
  },
]

const wfCols: DataTableColumns<any> = [
  { title: 'Workflow Key', key: 'workflow_key', render: (r) => h('b', r.workflow_key) },
  { title: '上游模型', key: 'upstream_model' },
  { title: '操作类型', key: 'operation', render: (r) => h(NTag, { type: 'info', bordered: false, size: 'small' }, { default: () => r.operation }) },
  { title: '尺寸', key: 'size' },
  { title: '状态', key: 'is_enabled', render: (r) => h(NTag, { type: r.is_enabled ? 'success' : 'warning', bordered: false, size: 'small' }, { default: () => (r.is_enabled ? '启用' : '停用') }) },
  {
    title: '操作',
    key: 'op',
    render: (r) => h(NButton, { size: 'tiny', secondary: true, onClick: () => toggleWorkflow(r.id, !r.is_enabled) }, { default: () => (r.is_enabled ? '停用' : '启用') }),
  },
]

async function load() {
  loading.value = true
  try {
    const [llm, img] = await Promise.all([api('/api/admin/v1/llm/providers'), api('/api/admin/v1/images/providers')])
    llmProviders.value = llm.providers || []
    llmModels.value = llm.models || []
    imgProviders.value = img.providers || []
    imgWorkflows.value = img.workflows || []
    if (!addModelForm.value.provider_id && llmProviders.value.length) addModelForm.value.provider_id = llmProviders.value[0].id
  } catch (e: any) {
    msg.error(e.message)
  } finally {
    loading.value = false
  }
}

async function ping(kind: 'llm' | 'images', id: string, code: string) {
  try {
    msg.info(`正在探测 ${code} 连通性…`)
    const res = await jsonApi(`/api/admin/v1/${kind}/providers/${id}/health-check`, 'POST')
    res.ok ? msg.success(`${code} 连通正常：${res.detail}`) : msg.warning(`${code} 未连通：${res.detail}`)
    if (kind === 'images') await load()
  } catch (e: any) {
    msg.error(e.message || '探测失败')
  }
}

async function saveEditLlm() {
  try {
    const p = editLlm.value
    await jsonApi(`/api/admin/v1/llm/providers/${p.id}`, 'PATCH', {
      name: p.name, base_url: p.base_url, api_key: p.api_key || null, max_concurrency: p.max_concurrency, is_enabled: p.is_enabled, reason: p.reason,
    })
    editLlm.value = null
    msg.success('LLM 通道已更新并写入审计日志')
    await load()
  } catch (e: any) {
    msg.error(e.message || '保存失败')
  }
}

async function saveAddLlm() {
  try {
    await jsonApi('/api/admin/v1/llm/providers', 'POST', addLlmForm.value)
    addLlmOpen.value = false
    msg.success('已新增 LLM 通道')
    await load()
  } catch (e: any) {
    msg.error(e.message || '新增失败')
  }
}

async function saveAddModel() {
  try {
    await jsonApi('/api/admin/v1/llm/models', 'POST', addModelForm.value)
    addModelOpen.value = false
    msg.success('已新增模型')
    await load()
  } catch (e: any) {
    msg.error(e.message || '新增模型失败')
  }
}

async function saveEditModel() {
  try {
    const m = editModel.value
    await jsonApi(`/api/admin/v1/llm/models/${m.id}`, 'PATCH', {
      display_name: m.display_name,
      context_window: m.context_window,
      price_input_per_1k: m.price_input_per_1k,
      price_cached_input_per_1k: m.price_cached_input_per_1k,
      price_output_per_1k: m.price_output_per_1k,
      is_pro_only: m.is_pro_only,
      is_enabled: m.is_enabled,
      reason: m.reason,
    })
    editModel.value = null
    msg.success('模型倍率与状态已生效')
    await load()
  } catch (e: any) {
    msg.error(e.message || '保存失败')
  }
}

async function saveEditImg() {
  try {
    const p = editImg.value
    await jsonApi(`/api/admin/v1/images/providers/${p.id}`, 'PATCH', {
      endpoint: p.endpoint, api_token: p.api_token || null, priority: p.priority, max_concurrency: p.max_concurrency, is_enabled: p.is_enabled, reason: p.reason,
    })
    editImg.value = null
    msg.success('生图通道已更新')
    await load()
  } catch (e: any) {
    msg.error(e.message || '保存失败')
  }
}

async function toggleWorkflow(id: string, is_enabled: boolean) {
  try {
    await jsonApi(`/api/admin/v1/images/workflows/${id}`, 'PATCH', { is_enabled })
    msg.success('工作流状态已更新')
    await load()
  } catch (e: any) {
    msg.error(e.message || '更新失败')
  }
}

onMounted(load)
watch(() => props.refreshTick, load)
</script>

<template>
  <NSpace vertical :size="18">
    <NCard title="LLM 通道路由（中转 / 5 大原生直连 / DeepSeek V4.1 Flash 小模型 / 本地 vLLM）">
      <template #header-extra><NButton type="primary" size="small" @click="addLlmOpen = true">新增 LLM 通道</NButton></template>
      <NDataTable :columns="llmCols" :data="llmProviders" :loading="loading" :bordered="false" />
    </NCard>

    <NCard title="模型列表与星尘倍率管理">
      <template #header-extra><NButton type="primary" size="small" @click="addModelOpen = true">新增模型</NButton></template>
      <NDataTable :columns="modelCols" :data="llmModels" :loading="loading" :bordered="false" />
    </NCard>

    <NCard title="本地生图算力与自动降级链路（Qwen-Image2 → ComfyUI）">
      <NDataTable :columns="imgCols" :data="imgProviders" :loading="loading" :bordered="false" />
    </NCard>

    <NCard title="生图工作流模板">
      <NDataTable :columns="wfCols" :data="imgWorkflows" :bordered="false" />
    </NCard>

    <NModal :show="!!editLlm" preset="card" :title="`配置 LLM 通道 · ${editLlm?.code}`" style="width:480px" @update:show="editLlm = null">
      <NForm v-if="editLlm" label-placement="top">
        <NFormItem label="显示名称"><NInput v-model:value="editLlm.name" /></NFormItem>
        <NFormItem label="Base URL"><NInput v-model:value="editLlm.base_url" /></NFormItem>
        <NFormItem label="API Key（留空不变，加密存储）"><NInput v-model:value="editLlm.api_key" type="password" placeholder="sk-..." /></NFormItem>
        <NFormItem label="最大并发"><NInputNumber v-model:value="editLlm.max_concurrency" :min="1" style="width:100%" /></NFormItem>
        <NFormItem label="启用通道"><NSwitch v-model:value="editLlm.is_enabled" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="editLlm = null">取消</NButton><NButton type="primary" @click="saveEditLlm">保存生效</NButton></NSpace></template>
    </NModal>

    <NModal v-model:show="addLlmOpen" preset="card" title="新增 LLM 通道" style="width:480px">
      <NForm label-placement="top">
        <NFormItem label="通道代码"><NInput v-model:value="addLlmForm.code" placeholder="如 deepseek-direct" /></NFormItem>
        <NFormItem label="名称"><NInput v-model:value="addLlmForm.name" /></NFormItem>
        <NFormItem label="协议"><NSelect v-model:value="addLlmForm.provider_type" :options="['openai_compat','deepseek_native','gemini_native','anthropic_native','local_openai'].map(v=>({label:v,value:v}))" /></NFormItem>
        <NFormItem label="Base URL"><NInput v-model:value="addLlmForm.base_url" /></NFormItem>
        <NFormItem label="API Key"><NInput v-model:value="addLlmForm.api_key" type="password" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="addLlmOpen = false">取消</NButton><NButton type="primary" @click="saveAddLlm">确认新增</NButton></NSpace></template>
    </NModal>

    <NModal v-model:show="addModelOpen" preset="card" title="新增模型与星尘单价" style="width:480px">
      <NForm label-placement="top">
        <NFormItem label="所属通道"><NSelect v-model:value="addModelForm.provider_id" :options="llmProviders.map(p=>({label:p.name,value:p.id}))" /></NFormItem>
        <NFormItem label="模型键 (model_key)"><NInput v-model:value="addModelForm.model_key" placeholder="如 claude-sonnet-4" /></NFormItem>
        <NFormItem label="上游模型名"><NInput v-model:value="addModelForm.upstream_model" /></NFormItem>
        <NFormItem label="显示名称"><NInput v-model:value="addModelForm.display_name" /></NFormItem>
        <NFormItem label="用途"><NSelect v-model:value="addModelForm.purpose" :options="['chat','memory_extract','preflight'].map(v=>({label:v,value:v}))" /></NFormItem>
        <NFormItem label="仅 Pro 可用"><NSwitch v-model:value="addModelForm.is_pro_only" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="addModelOpen = false">取消</NButton><NButton type="primary" @click="saveAddModel">确认新增</NButton></NSpace></template>
    </NModal>

    <NModal :show="!!editModel" preset="card" :title="`调整模型 · ${editModel?.model_key}`" style="width:480px" @update:show="editModel = null">
      <NForm v-if="editModel" label-placement="top">
        <NFormItem label="显示名称"><NInput v-model:value="editModel.display_name" /></NFormItem>
        <NFormItem label="输入单价 (星尘/1K)"><NInputNumber v-model:value="editModel.price_input_per_1k" :step="0.01" style="width:100%" /></NFormItem>
        <NFormItem label="缓存命中单价 (星尘/1K)"><NInputNumber v-model:value="editModel.price_cached_input_per_1k" :step="0.005" style="width:100%" /></NFormItem>
        <NFormItem label="输出单价 (星尘/1K)"><NInputNumber v-model:value="editModel.price_output_per_1k" :step="0.01" style="width:100%" /></NFormItem>
        <NFormItem label="仅 Pro 会员可用"><NSwitch v-model:value="editModel.is_pro_only" /></NFormItem>
        <NFormItem label="启用模型"><NSwitch v-model:value="editModel.is_enabled" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="editModel = null">取消</NButton><NButton type="primary" @click="saveEditModel">保存</NButton></NSpace></template>
    </NModal>

    <NModal :show="!!editImg" preset="card" :title="`配置生图通道 · ${editImg?.code}`" style="width:480px" @update:show="editImg = null">
      <NForm v-if="editImg" label-placement="top">
        <NFormItem label="端点地址"><NInput v-model:value="editImg.endpoint" /></NFormItem>
        <NFormItem label="X-API-Token（留空不变）"><NInput v-model:value="editImg.api_token" type="password" /></NFormItem>
        <NFormItem label="优先级"><NInputNumber v-model:value="editImg.priority" :min="1" style="width:100%" /></NFormItem>
        <NFormItem label="启用生图通道"><NSwitch v-model:value="editImg.is_enabled" /></NFormItem>
      </NForm>
      <template #footer><NSpace justify="end"><NButton @click="editImg = null">取消</NButton><NButton type="primary" @click="saveEditImg">保存</NButton></NSpace></template>
    </NModal>
  </NSpace>
</template>
