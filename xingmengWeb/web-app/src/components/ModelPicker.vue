<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { appStore, availableModels, hasMembership, showToast } from '../stores/app'

const props = defineProps<{ modelValue: string; disabled?: boolean; saving?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [key: string] }>()
const button = ref<HTMLButtonElement>()
const panel = ref<HTMLDialogElement>()
const search = ref<HTMLInputElement>()
const query = ref('')
const opened = ref(false)
const models = computed(availableModels)
const current = computed(() => models.value.find(m => m.model_key === props.modelValue))
const canUsePro = computed(() => hasMembership(appStore.user) || ['operator', 'super_admin'].includes(appStore.user?.role))
function provider(m: any) {
  if (m.model_key === 'byok-custom') return '自带 API'
  return String(m.provider_name || '星梦').split(/[（(]/)[0].trim()
}
function label(m: any) {
  return /^gemini-[a-z0-9.-]+$/i.test(m.display_name)
    ? m.display_name.replaceAll('-', ' ').replace(/\b[a-z]/g, (c: string) => c.toUpperCase())
    : m.display_name
}
const title = computed(() => current.value ? label(current.value) : props.modelValue || '系统默认模型')
const groups = computed(() => {
  const words = query.value.trim().toLowerCase().split(/\s+/)
  const rows = new Map<string, any[]>()
  for (const m of models.value) {
    const name = provider(m)
    const target = [label(m), m.model_key, m.provider_name, name].join(' ').toLowerCase()
    if (!words.every(word => target.includes(word))) continue
    if (!rows.has(name)) rows.set(name, [])
    rows.get(name)!.push(m)
  }
  const first = current.value && provider(current.value)
  return [...rows].sort(([a, la], [b, lb]) =>
    Number(b === first) - Number(a === first) || lb.length - la.length || a.localeCompare(b, 'en'))
})
function place() {
  const el = panel.value
  if (!el?.open || !button.value) return
  const box = button.value.getBoundingClientRect()
  const vp = window.visualViewport
  const vw = vp?.width ?? innerWidth
  const top = vp?.offsetTop ?? 0
  const bottom = top + (vp?.height ?? innerHeight)
  const width = Math.min(374, vw - 24)
  const edge = Math.min(bottom - 12, box.top - 10)
  const y = edge - top > 250 ? edge : bottom - 12
  Object.assign(el.style, {
    width: width + 'px', left: Math.max(12, Math.min(box.left, vw - width - 12)) + 'px',
    top: y + 'px', maxHeight: Math.min(506, y - top - 12) + 'px'
  })
}
function events(active: boolean) {
  const method = active ? 'addEventListener' : 'removeEventListener'
  window[method]('resize', place)
  window.visualViewport?.[method]('resize', place)
  window.visualViewport?.[method]('scroll', place)
}
async function open() {
  if (!panel.value || props.disabled || props.saving) return
  query.value = ''
  opened.value = true
  await nextTick()
  if (!panel.value) return
  panel.value.showModal()
  place()
  events(true)
  const list = panel.value.querySelector('.mp-list')
  if (list) list.scrollTop = 0
  panel.value.querySelector<HTMLElement>('[aria-pressed=true]')?.scrollIntoView({block:'nearest'})
  if (matchMedia('(pointer:fine)').matches) search.value?.focus({preventScroll:true})
}
function closed() {
  opened.value = false
  events(false)
}
onBeforeUnmount(() => events(false))
watch(() => props.disabled, value => { if (value) panel.value?.close() })
watch(query, async () => {
  await nextTick()
  panel.value?.querySelector('.mp-list')?.scrollTo(0, 0)
})
function choose(m: any) {
  if (props.disabled || props.saving) return
  panel.value?.close()
  if (props.modelValue === m.model_key) return
  if (m.is_pro_only && !canUsePro.value) {
    showToast('该模型需要星梦 Pro 会员')
    return
  }
  emit('update:modelValue', m.model_key)
}
function keys(event: KeyboardEvent) {
  if (event.isComposing || !panel.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    panel.value.close()
    return
  }
  const options = Array.from(panel.value.querySelectorAll<HTMLButtonElement>('.mp-option'))
  if (!options.length) return
  if (event.target === search.value && event.key === 'Enter') {
    event.preventDefault()
    options[0].click()
    return
  }
  if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return
  event.preventDefault()
  const idx = options.indexOf(document.activeElement as HTMLButtonElement)
  const next = event.key === 'ArrowDown' ? idx + 1 : idx - 1
  if (next === -1 || next === options.length) search.value?.focus()
  else (options[next] ?? options.at(-1))?.focus()
}
</script>

<template>
  <button ref="button" type="button" class="dock-chip model-chip mp-trigger" aria-haspopup="dialog"
    :aria-expanded="opened" :disabled="disabled || saving" :aria-busy="saving"
    :title="current ? title + ' · ' + provider(current) : title"
    :aria-label="'选择主扮演模型，当前为' + title + (current ? '，' + provider(current) : '')" @click="open">
    <i aria-hidden="true"></i><span>{{ saving ? '切换中…' : title }}</span>
    <small v-if="current && !saving && current.model_key !== 'byok-custom'">{{ provider(current) }}</small>
    <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="m2 4 4 4 4-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
  </button>
  <Teleport to="body">
    <dialog ref="panel" aria-label="主扮演模型" class="mp-panel" @close="closed" @keydown="keys"
      @click.self="panel?.close()">
      <div class="mp-content">
        <div class="mp-title">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M11 1c1 8 3 10 10 11-7 1-9 3-10 11C10 15 8 13 1 12 8 11 10 9 11 1m9 0 1 3 3 1-3 1-1 3-1-3-3-1 3-1z"/></svg>
          <strong>主扮演模型</strong><span>共 {{ models.length }} 个</span>
          <button type="button" autofocus aria-label="关闭模型列表" @click="panel?.close()">×</button>
        </div>
        <label class="mp-filter">
          <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="8" cy="8" r="5.8"/><path d="m13 13 5 5"/></svg>
          <input ref="search" v-model="query" type="search" autocomplete="off" placeholder="搜索模型或通道" aria-label="搜索模型或通道"/>
        </label>
        <div class="mp-list">
          <section v-for="[name, rows] in groups" :key="name" :aria-label="name">
            <h3>{{ name }}</h3>
            <button v-for="m in rows" :key="m.model_key" type="button" class="mp-option"
              :aria-label="label(m) + ' · ' + name + (m.is_pro_only ? ' · Pro' : '')"
              :aria-pressed="m.model_key === modelValue" :title="m.model_key" @click="choose(m)">
              <span class="mp-row"><b>{{ label(m) }}</b><em v-if="m.is_pro_only">PRO</em></span>
              <span class="mp-meta">
                <template v-if="m.model_key === 'byok-custom'">由自带 API 结算</template>
                <template v-else>{{ Math.round((m.context_window || 65536) / 1024) }}K 上下文　输出 {{ m.price_output_per_1k }} 星尘 / 千 Token</template>
              </span>
              <svg v-if="m.model_key === modelValue" width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m4 10 4 4 8-9" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
          </section>
          <p v-if="!groups.length" role="status">{{ query ? '没有匹配的模型或通道' : '暂无可选模型' }}</p>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.mp-trigger{display:inline-flex;align-items:center;gap:6px;max-width:min(70vw,310px);white-space:nowrap;min-height:30px;vertical-align:middle;flex-shrink:0}
.mp-trigger span,.mp-trigger small{overflow:hidden;text-overflow:ellipsis}
.mp-trigger span{flex-shrink:1}.mp-trigger small{font-size:11px;opacity:.9;max-width:78px;flex-shrink:0}
.mp-trigger small{color:inherit!important}.mp-trigger i{width:6px;height:6px;border-radius:50%;background:currentColor;box-shadow:0 0 7px currentColor;flex:none}
.mp-trigger svg{flex:none}.mp-trigger[aria-expanded=true] svg{transform:rotate(180deg)}
.mp-panel{color-scheme:dark;--mp-panel:#121c33;--mp-ink:#f4f6ff;--mp-sub:#a8bad9;--mp-accent:#96d6ff;--mp-tint:#82bdff20;--mp-line:#a9c9ff26;--mp-field:#07112988;
  margin:0;position:fixed;inset:auto;transform:translateY(-100%);padding:0;border:1px solid var(--mp-line);border-radius:20px;
  background:radial-gradient(ellipse at 0 0,var(--mp-tint),transparent 62%),var(--mp-panel)!important;color:var(--mp-ink)!important;
  box-shadow:0 18px 64px #0311284d,0 3px 12px #03112820;overflow:hidden;box-sizing:border-box;max-width:calc(100vw - 24px);font:inherit;isolation:isolate}
.mp-panel[open]{display:flex;flex-direction:column}
.mp-panel::backdrop{background:#06112630}
body.light:not(.sakura) .mp-panel{color-scheme:light;--mp-panel:#fff;--mp-ink:#162b46;--mp-sub:#506786;--mp-accent:#1466ad;--mp-tint:#387fd514;--mp-field:#edf4fc;--mp-line:#327acf25}
body.sakura dialog.mp-panel{color-scheme:dark;--mp-panel:#2e203d;--mp-ink:#fff4fa;--mp-sub:#dfc6e1;--mp-accent:#ffc2df;--mp-field:#1c102b77;--mp-line:#ffbbda29;--mp-tint:#f797cd21}
.mp-content{display:flex;flex-direction:column;min-height:0}
.mp-title,.mp-filter,.mp-row{display:flex;align-items:center;gap:8px}
.mp-title{padding:11px 12px 9px 19px;font-size:16px}
.mp-title svg,.mp-option[aria-pressed=true],.mp-option svg{color:var(--mp-accent)}
.mp-title span{font-size:12px;color:var(--mp-sub)}
.mp-panel button{font-family:inherit;color:inherit;background:none;box-shadow:none;border:none;cursor:pointer;transition:background .15s}
.mp-title button{margin-left:auto;width:32px;height:32px;border-radius:50%;padding:0;font-size:22px;color:var(--mp-sub);line-height:1}
.mp-filter{margin:0 14px 5px;border:1px solid var(--mp-line);border-radius:11px;padding:0 12px;background:var(--mp-field);color:var(--mp-sub)}
.mp-filter input{border:0!important;padding:0!important;font:inherit;font-size:14px;outline:none!important;min-width:0;width:100%;height:37px;background:transparent!important;color:var(--mp-ink)!important;box-shadow:none!important}
.mp-panel .mp-filter input::placeholder{color:var(--mp-sub)!important;opacity:.94}
.mp-panel button:focus-visible,.mp-filter:focus-within{outline:2px solid var(--mp-accent);outline-offset:-2px}
.mp-list{overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:var(--mp-line) transparent;padding:0 9px 11px}
.mp-list h3{display:flex;align-items:center;gap:10px;color:var(--mp-sub);margin:12px 11px 6px;font-size:12px;font-weight:600;letter-spacing:.02em;overflow-wrap:anywhere}
.mp-list h3:after{content:"";height:1px;background:var(--mp-line);flex:1}
.mp-option{display:grid;grid-template-columns:minmax(0,1fr) 20px;gap:2px 5px;width:100%;padding:8px 12px;text-align:left;border-radius:12px;font-size:14px}
.mp-panel .mp-title strong,.mp-panel .mp-option b{color:var(--mp-ink)!important}
.mp-panel .mp-option[aria-pressed=true] b{color:var(--mp-accent)!important}
.mp-option b{font-weight:600;overflow-wrap:anywhere}.mp-option svg{grid-area:1/2/3/3;align-self:center}
.mp-option em{font-size:10px;font-weight:bold;font-style:normal;padding:2px 5px;color:#563615;background:#ffdc9e;border-radius:6px}
.mp-option[aria-pressed=true],.mp-panel button:hover{background:var(--mp-tint)}
.mp-meta{grid-column:1;grid-row:2}.mp-meta,.mp-list p{color:var(--mp-sub);font-size:12px}.mp-list p{text-align:center;padding:24px 0}
@media(max-width:540px){.mp-filter input{font-size:16px}.mp-trigger{max-width:min(80vw,308px);font-size:12px!important;gap:5px}.mp-trigger small{max-width:75px;font-size:10px}}
</style>
