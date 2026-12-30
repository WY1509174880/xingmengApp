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

const dialog = ref<HTMLDialogElement>()
watch(() => props.show, open => {
  if (open) dialog.value?.showModal()
  else dialog.value?.close()
}, {flush:'post', immediate:true})

const theme = ref<'night' | 'paper' | 'poster'>('night')
const title = ref('')
const epigraph = ref('')
const selectedIds = ref<string[]>([])
const publishing = ref(false)
const bookError = ref('')

watch(
  () => props.show,
  (open) => {
    if (!open) return
    const name = props.card?.title || '星梦'
    const story = props.session?.title || '典藏版'
    title.value = story.startsWith(name) ? story : name + ' · ' + story
    epigraph.value = `与 ${props.card?.title || '角色'} 的故事摘录`
    bookError.value = ''
    selectedIds.value = []
  },
)

function plain(t: any): string {
  return String(t.raw_content || t.narrative_text || t.content || '')
    .replace(/<(style|script|think)\b[^>]*>[\s\S]*?<\/\1>/gi, '')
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

const pickedTurns = computed(() => props.turns.filter((t) => !t.st?.is_hidden && selectedIds.value.includes(t.id)))

function escapeText(s:string){const el=document.createElement('span');el.textContent=s;return el.innerHTML}
function exportHtml() {
  if(!pickedTurns.value.length)return showToast('请先选择书摘')
  const quotes = pickedTurns.value
    .map(
      (t) =>
        `<div class="bp-quote"><small>第 ${t.turn_index} 幕 · ${escapeText(t.role === 'user' ? '玩家' : props.card?.title || '角色')}</small><div>${escapeText(plain(t))}</div></div>`,
    )
    .join('')
  const bg = theme.value === 'paper' ? '#f7f1e6;color:#2c241d' : '#101933;color:#e6eefc'
  const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${escapeText(title.value)}</title><style>body{margin:0;padding:40px 20px;background:#090e1d;font-family:"Microsoft YaHei",sans-serif}.wrap{max-width:720px;margin:auto;border-radius:18px;padding:34px;background:${bg}}.bp-quote{margin:14px 0;padding:12px 16px;border-radius:10px;background:rgba(128,128,128,.12);line-height:1.8}</style><div class="wrap"><h2>${escapeText(title.value)}</h2><p>${escapeText(epigraph.value)}</p>${quotes}</div></html>`
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }))
  a.download = `${title.value || '星梦成书'}.html`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 600)
  showToast('已导出精美成书 HTML 网页')
}

const preview=ref<any>(null)
const selection=computed(()=>JSON.stringify([props.session?.id,props.session?.active_branch_id,title.value,epigraph.value,theme.value,pickedTurns.value.map(t=>[t.id,t.revision])]))
watch([selection,()=>props.show],()=>{ preview.value=null })
async function publishBook() {
  if (publishing.value || !props.session || !pickedTurns.value.length) return showToast('请至少勾选 1 条内容')
  const before=selection.value
  bookError.value=''
  publishing.value=true
  try {
    if(!preview.value){
      const draft=await api.previewBook({session_id:props.session.id,branch_id:props.session.active_branch_id,
        turn_ids:pickedTurns.value.map(t=>t.id),title:title.value.trim()||'星梦成书',subtitle:epigraph.value,
        theme_style:theme.value==='paper'?'paper':theme.value==='poster'?'theater_poster':'starlight'})
      if(before===selection.value && props.show)preview.value=draft
      return
    }
    if(!preview.value.can_publish)return
    await api.publishBook(preview.value.id)
    emit('close')
    showToast('所选书摘已发布到社区')
    router.push('/community')
  }catch(e:any){bookError.value=e.message||'暂未确认成功，请重试'}
  finally{publishing.value=false}
}
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="book-dialog" aria-label="星梦成书" @cancel.prevent="!publishing && emit('close')" @click.self="!publishing && emit('close')">
    <template v-if="show">
    <section v-if="preview" class="xm-modal-box excerpt">
      <header><span>✦　私人预览　/　{{preview.chapter_count}} 条书摘</span>
        <button class="circle" aria-label="关闭预览" :disabled="publishing" @click="emit('close')">✕</button>
      </header>
      <div class="excerpt-scroll" tabindex="0">
        <h2>{{preview.title}}</h2>
        <p v-if="epigraph">{{epigraph}}</p>
        <blockquote v-for="ch in preview.chapters" :key="ch.turn_id">
          <small>{{ch.role==='user'?'玩家':card?.title || '角色'}}</small>{{ch.text}}
        </blockquote>
      </div>
      <footer>
        <p role="alert" v-if="bookError">{{bookError}}</p>
        <p>{{preview.can_publish?'公开后，其他人可以阅读并导出以上文字。附件不会公开。':'当前仅自己可见，可返回选摘并导出本地网页。'}}</p>
        <div class="flex" style="gap:12px;flex-wrap:wrap;justify-content:flex-end">
          <button class="soft" :disabled="publishing" @click="preview=null">返回选摘</button>
          <button v-if="preview.can_publish" class="cta" :disabled="publishing" @click="publishBook">{{publishing?'正在发布…':'确认公开这 '+preview.chapter_count+' 条'}}</button>
        </div>
      </footer>
    </section>
    <div v-else class="xm-modal-box wide-dlg" style="width: min(980px, 94vw)">
      <div class="flex dialoghead">
        <h2>星梦成书 · 排版与精选发布</h2>
        <button class="circle push" aria-label="关闭成书" @click="emit('close')">✕</button>
      </div>

      <div class="flex" style="margin-bottom: 12px; gap: 10px; flex-wrap: wrap">
        <div class="seg-tabs" style="margin: 0">
          <button :class="theme === 'night' ? 'on' : ''" @click="theme = 'night'">星夜典藏</button>
          <button :class="theme === 'paper' ? 'on' : ''" @click="theme = 'paper'">纸质书卷</button>
          <button :class="theme === 'poster' ? 'on' : ''" @click="theme = 'poster'">剧场画报</button>
        </div>
        <div class="push flex" style="gap: 8px">
          <button class="soft" :disabled="!pickedTurns.length" @click="exportHtml">导出成书网页</button>
          <button class="cta" :disabled="publishing || !pickedTurns.length || pickedTurns.length>200" @click="publishBook">
            {{ publishing ? '处理中…' : '生成私人预览' }}
          </button>
        </div>
      </div>

      <p role="alert" v-if="bookError">{{bookError}}</p>
      <div class="book-grid">
        <div>
          <label class="field">书册标题<input v-model="title" /></label>
          <label class="field">扉页题记<input v-model="epigraph" /></label>
          <div style="font-size: 13px; margin: 10px 0 8px">
            已选 {{ pickedTurns.length }} 条 · 云端预览最多 200 条
          </div>
          <div class="book-turns">
            <label v-for="t in turns.filter(t=>!t.st?.is_hidden).reverse()" :key="t.id" class="book-turn-item">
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
            <small>第 {{ t.turn_index }} 条 · {{ t.role === 'user' ? '玩家' : card?.title || '角色' }}</small>
            <div>{{ plain(t).slice(0, 240) }}</div>
          </div>
          <p v-if="!pickedTurns.length" style="opacity: 0.6">请在左侧勾选至少一条消息以排版成书。</p>
          <div style="margin-top: 18px; font-size: 12px; opacity: 0.65; text-align: right">
            由 {{ appStore.user?.nickname || '星梦旅人' }} 编排于星梦 · 共 {{ pickedTurns.length }} 条
          </div>
        </div>
        </div>
      </div>
    </template>
    </dialog>
  </Teleport>
</template>

<style scoped>
.book-dialog{border:none;padding:0;max-width:96vw;max-height:96dvh;background:transparent;color:inherit;border-radius:20px}
.book-dialog::backdrop{background:#070a19ae;backdrop-filter:blur(8px)}
.excerpt{width:min(620px,92vw);display:flex;flex-direction:column;gap:16px;overflow-wrap:anywhere;max-height:86dvh}
.excerpt header{display:flex;justify-content:space-between;align-items:center;font-size:13px;font-weight:600}
.excerpt-scroll{overflow:auto;padding:14px 6px;border-block:1px solid var(--line,#8894ab44);overscroll-behavior:contain}
.excerpt h2{font-size:22px;line-height:1.45;margin:0 0 6px}
.excerpt p{font-size:13px;line-height:1.7;opacity:.86;margin:0 0 12px;color:inherit}
.excerpt blockquote{line-height:1.88;margin:18px 0;padding-left:16px;border-left:2px solid #b38ad290;white-space:pre-wrap}
.excerpt small{display:block;font-size:12px;opacity:.8;font-weight:bold}
.book-dialog button:disabled{opacity:.54;cursor:not-allowed}
.book-dialog .book-turn-item input{flex:none;width:17px;height:17px;accent-color:var(--xm-shine)}
.book-dialog .book-turn-item :is(b,small){color:inherit;overflow-wrap:anywhere}
.book-dialog .book-turn-item small{opacity:.82}
.book-dialog .book-turn-item:has(:checked){border-color:#ab86cb;background:#a77ada18}
.book-dialog .book-turn-item:focus-within{outline:2px solid #ab86cb;outline-offset:-2px}
.book-grid>*{min-width:0}
.book-dialog .book-preview{overflow-wrap:anywhere}
.book-dialog .book-preview:is(.theme-night,.theme-poster){color:#f7f4ff!important}
.book-dialog .book-preview.theme-paper{color:#33241d!important}
.book-dialog .book-preview :is(h2,p,small,.bp-sub,.bp-quote){color:inherit!important}
.book-dialog .circle{color:inherit!important;background:#8894ab1a!important;border:1px solid #9097ab50}
.book-dialog [role=alert]{color:inherit;padding:10px 12px;border-left:3px solid #d7617d;background:#d7617d15}
@media(max-width:620px){
 .book-dialog .xm-modal-box{padding:16px}
 .book-dialog .flex{flex-wrap:wrap}
 .book-dialog .push.flex{margin:0}
 .book-turns{max-height:32dvh}
 .book-dialog .seg-tabs{max-width:100%;overflow:auto}
 .seg-tabs button{white-space:nowrap}
}
</style>
