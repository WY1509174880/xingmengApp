<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { appStore, resolveCover, showToast } from '../stores/app'

const router = useRouter()

const props = defineProps<{
  show: boolean
  session: any
  card: any
  turns: any[]
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const theme = ref<'night' | 'paper' | 'poster'>('night')
const title = ref('')
const epigraph = ref('')
const selectedIds = ref<string[]>([])
const publishing = ref(false)

watch(
  () => props.show,
  (open) => {
    if (!open) return
    title.value = `${props.card?.title || '星梦'} · ${props.session?.title || '典藏版'}`
    epigraph.value = `与 ${props.card?.title || '角色'} 共度的第 1 — ${props.turns.length} 幕摘录`
    selectedIds.value = props.turns.slice(-Math.min(4, props.turns.length)).map((t) => t.id)
  },
)

function plain(t: any): string {
  return String(t.raw_content || t.narrative_text || t.content || '')
    .replace(/<style[\s\S]*?<\/style>/g, '')
    .replace(/<details[\s\S]*?<\/details>/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function toggleTurn(id: string) {
  if (selectedIds.value.includes(id)) {
    selectedIds.value = selectedIds.value.filter((x) => x !== id)
  } else {
    selectedIds.value = [...selectedIds.value, id]
  }
}

const pickedTurns = computed(() => props.turns.filter((t) => selectedIds.value.includes(t.id)))

function exportHtml() {
  const quotes = pickedTurns.value
    .map(
      (t) =>
        `<div class="bp-quote"><small>第 ${t.turn_index} 幕 · ${t.role === 'user' ? '玩家' : props.card?.title || '角色'}</small><div>${plain(t)}</div></div>`,
    )
    .join('')
  const bg = theme.value === 'paper' ? '#f7f1e6;color:#2c241d' : '#101933;color:#e6eefc'
  const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${title.value}</title><style>body{margin:0;padding:40px 20px;background:#090e1d;font-family:"Microsoft YaHei",sans-serif}.wrap{max-width:720px;margin:auto;border-radius:18px;padding:34px;background:${bg}}.bp-quote{margin:14px 0;padding:12px 16px;border-radius:10px;background:rgba(128,128,128,.12);line-height:1.8}</style><div class="wrap"><h2>${title.value}</h2><p>${epigraph.value}</p>${quotes}</div></html>`
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }))
  a.download = `${title.value || '星梦成书'}.html`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 600)
  showToast('已导出精美成书 HTML 网页')
}

async function publishBook() {
  if (!props.session || !pickedTurns.value.length) return showToast('请至少勾选 1 条内容')
  publishing.value = true
  try {
    await api.publishBook(
      props.session.id,
      props.session.active_branch_id,
      title.value.trim() || '星梦成书',
      theme.value === 'paper' ? 'paper' : 'starlight',
    )
    await api
      .createCommunityPost({
        title: `【星梦成书】${title.value.trim()}`,
        topic: '星梦成书',
        body: `${epigraph.value}。共收录 ${pickedTurns.value.length} 幕高光对话。`,
        excerpt_quote: plain(pickedTurns.value[0]).slice(0, 96),
      })
      .catch(() => {})
    emit('close')
    showToast('星梦成书已发布到云端社区！')
    router.push('/community')
  } catch (e: any) {
    showToast('成书发布失败：' + e.message)
  } finally {
    publishing.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="xm-modal-mask" @click.self="emit('close')">
    <div class="xm-modal-box wide-dlg" style="width: min(980px, 94vw)">
      <div class="flex dialoghead">
        <h2>星梦成书 · 排版与精选发布</h2>
        <button class="circle push" @click="emit('close')">✕</button>
      </div>

      <div class="flex" style="margin-bottom: 12px; gap: 10px; flex-wrap: wrap">
        <div class="seg-tabs" style="margin: 0">
          <button :class="theme === 'night' ? 'on' : ''" @click="theme = 'night'">星夜典藏</button>
          <button :class="theme === 'paper' ? 'on' : ''" @click="theme = 'paper'">纸质书卷</button>
          <button :class="theme === 'poster' ? 'on' : ''" @click="theme = 'poster'">剧场画报</button>
        </div>
        <div class="push flex" style="gap: 8px">
          <button class="soft" @click="exportHtml">导出成书网页</button>
          <button class="cta" :disabled="publishing" @click="publishBook">
            {{ publishing ? '发布中…' : '发布书摘到社区' }}
          </button>
        </div>
      </div>

      <div class="book-grid">
        <div>
          <label class="field">书册标题<input v-model="title" /></label>
          <label class="field">扉页题记<input v-model="epigraph" /></label>
          <div style="font-size: 12.5px; color: #9eb1d2; margin: 10px 0 8px">
            勾选收入书册的对话消息（已选 {{ pickedTurns.length }} / {{ turns.length }}）
          </div>
          <div class="book-turns">
            <label v-for="t in turns.slice(-12).reverse()" :key="t.id" class="book-turn-item">
              <input type="checkbox" :checked="selectedIds.includes(t.id)" @change="toggleTurn(t.id)" />
              <div>
                <b>第 {{ t.turn_index }} 条 · {{ t.role === 'user' ? '玩家' : card?.title || '角色' }}</b>
                <small>{{ plain(t).slice(0, 56) }}</small>
              </div>
            </label>
          </div>
        </div>

        <div :class="['book-preview', `theme-${theme}`]">
          <div style="font-size: 11.5px; letter-spacing: 2px; opacity: 0.7">XINGMENG EDITION · 星梦成书</div>
          <h2>{{ title }}</h2>
          <div class="bp-sub">{{ epigraph }}</div>
          <img class="bp-cg" :src="resolveCover(card)" alt="精选插画" />
          <div v-for="t in pickedTurns" :key="t.id" class="bp-quote">
            <small>第 {{ t.turn_index }} 幕 · {{ t.role === 'user' ? '玩家' : card?.title || '角色' }}</small>
            <div>{{ plain(t).slice(0, 240) }}</div>
          </div>
          <p v-if="!pickedTurns.length" style="opacity: 0.6">请在左侧勾选至少一条消息以排版成书。</p>
          <div style="margin-top: 18px; font-size: 12px; opacity: 0.65; text-align: right">
            由 {{ appStore.user?.nickname || '星梦旅人' }} 编排于星梦 · 共 {{ pickedTurns.length }} 幕
          </div>
        </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
