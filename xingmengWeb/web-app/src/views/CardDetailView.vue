<script setup lang="ts">
import { sessionPath, availableModels } from "../stores/app"
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, SANDBOX_ORIGIN } from '../api/client'
import { cleanFences, useStDisplay } from '../stDisplay'
import {copyOpening} from '../cardStorage'
import ReplyFrame from '../components/ReplyFrame.vue'
import CardModDrawer from '../components/CardModDrawer.vue'
import { favorite, appStore, coverStyle, genreLabel, refreshSessions, resolveCover, resolveScene, showToast, toggleTheme } from '../stores/app'

const route = useRoute()
const router = useRouter()

const cardId = computed(() => String(route.params.id || ''))
const card = ref<any>(null)
const loading = ref(true)
const openingBook=ref<any[]>([])
const openingScope=computed(()=>appStore.user?.id && card.value?.id ? [appStore.user.id,'opening',card.value.id].join('_') : '')
const comments = ref<any[]>([])
const newComment = ref('')
const newRating = ref(5)
const selectedModel = ref('')
const quickMsg = ref('')
const starting = ref(false)
const commentDrawerOpen = ref(false)
const modDrawerOpen = ref(false)
const modelModalOpen = ref(false)

// Fallback opening form (when card has no custom opening_html)
const {rendered,pending,scripts}=useStDisplay(()=>card.value,()=>{
  const key='xm_card_mods_'+appStore.user?.id+'_'+card.value?.id
  try {return JSON.parse(localStorage.getItem(key)||'[]')} catch {return []}
},()=>card.value ? [{id:'opening',raw_content:card.value.first_message}] : [])
const stOpening=computed(()=>{
  if(card.value?.opening_html && card.value.opening_html!==card.value.first_message)return ''
  const body=cleanFences(rendered.value.opening || '')
  return /<(?:html|style|script|button|form|section|div)\b/i.test(body) ? body : ''
})
const customOpening=computed(()=>stOpening.value || card.value?.opening_html)
function sendOpening(text:string){
  if(starting.value)return
  quickMsg.value=text
  startSession(card.value.first_message)
}
const formRole = ref('旅人')
const formPlace = ref('')
const formExtra = ref('')
const formStory = ref('')

function makeHexChannel() {
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join('')
}
const sandboxCh = ref(makeHexChannel())
const sandboxFrame = ref<HTMLIFrameElement | null>(null)
const sandboxHeight = ref(500)
const sandboxSrc = computed(() => `${SANDBOX_ORIGIN}/frame.html#${sandboxCh.value}`)

const cardSessions = computed(() =>
  appStore.sessions.filter((s) => s.card_id === cardId.value && !s.is_archived),
)

const counts=ref<Record<string,number>>({})
const total=computed(()=>Object.values(counts.value).reduce((a,b)=>a+b,0))
const ratingNum=computed(()=>total.value?(Object.entries(counts.value).reduce((s,[k,n])=>s+Number(k)*n,0)/total.value).toFixed(1):'暂无评分')
const cleanSummary = computed(() => {
  const raw = String(card.value?.summary || card.value?.first_message || '').trim()
  const plain = raw.replace(/<(script|style)\b[^>]*>[\s\S]*?(?:<\/\1>|$)/gi, '')
    .replace(/<[^>]*>|[*]{2}|[\x60]{3}(?:html|text)?/gi,'').trim()
  if (stOpening.value && raw===card.value?.first_message?.trim() && !/\s/.test(plain) && plain.length<32)
    return '请在左侧完成开局设定，选择你的故事起点。'
  return plain
})
const stageHeaderTitle = computed(() => {
  const sub = String(card.value?.subtitle || '').trim()
  const title = String(card.value?.title || '').trim()
  return sub && sub !== title ? `${sub} · ${title}` : title
})
const ratingDist=computed(()=>total.value?[5,4,3,2,1].map(k=>Math.round((counts.value[k]||0)*100/total.value)):[])
const hotComments = computed(() => [...comments.value].slice(0, 2))
const chatModels = computed(availableModels)
const activeModelLabel = computed(() => {
  const m = chatModels.value.find((x) => x.model_key === selectedModel.value)
  return m?.display_name || selectedModel.value || 'gemini-3.8-flash-1'
})

async function loadCard() {
  if (!cardId.value) return
  loading.value = true
  try {
    const requested=cardId.value
    const [c, cm, wb] = await Promise.all([
      api.getCard(cardId.value),
      api.getComments(cardId.value).catch(() => ({ items: [] })),
      api.getWorldbook(cardId.value).catch(()=>({items:[]})),
    ])
    if(requested!==cardId.value)return
    openingBook.value=wb.items
    card.value = c
    comments.value = cm.items || []
    counts.value=cm.ratings || {}
    formPlace.value = c.subtitle || c.title || ''
    formStory.value = c.first_message || (c.card_mode==='native_theater'?'':c.summary) || ''
    if (!selectedModel.value && chatModels.value.length) {
      selectedModel.value = chatModels.value[0].model_key
    }
    sandboxCh.value = makeHexChannel()
  } catch (e: any) {
    showToast('加载角色卡失败：' + e.message)
  } finally {
    loading.value = false
  }
}

async function startSession(openingText: string, fields:Record<string,unknown>={}) {
  if(!appStore.user) return router.push({path:'/auth',query:{redirect:route.fullPath}})
  if (!card.value || starting.value) return
  starting.value = true
  try {
    const finalOpening = openingText.trim()
    const sess = await api.createSession({
      card_id: card.value.id,
      ...(route.query.core==='lite' ? {core_lite_trial:true} : route.query.core==='v2' ? {core_v2_trial:true} : {core_v3_trial:true}),
      preflight_level:localStorage.getItem('xm_card_mods_'+appStore.user.id+'_'+card.value.id+'_preflight')||undefined,
      title: `${card.value.title} · ${route.query.core==='lite'?'极简试演':route.query.core==='v2'?'V2 试演':'新开局'}`,
      enabled_mod_ids:JSON.parse(localStorage.getItem('xm_card_mods_'+appStore.user.id+'_'+card.value.id)||'[]'),
      opening_payload:{player_name:formRole.value,place:formPlace.value,extra:formExtra.value,...fields},
      opening_text: finalOpening || card.value.first_message || '故事开始。',
      model_key: selectedModel.value || undefined,
    })
    if(route.query.core==='lite' && !sess.core_lite_trial)throw new Error('后端未确认极简试演，请检查版本')
    if(route.query.core==='v2' && !sess.core_v2_trial)throw new Error('后端未确认 V2 试演，请检查版本')
    await refreshSessions()
    try{copyOpening(openingScope.value,[appStore.user.id,sess.id,sess.active_branch_id].join('_'))}
    catch{showToast('卡内存档未能迁移，请检查浏览器空间')}
    if(quickMsg.value.trim()) sessionStorage.setItem('xm_first_'+sess.id,quickMsg.value.trim())
    router.push(sessionPath(sess))
  } catch (e: any) {
    showToast('创建会话失败：' + e.message)
  } finally {
    starting.value = false
  }
}

function submitFallbackOpening() {
  const lines = [`玩家称呼：${formRole.value}`, `开场地点：${formPlace.value}`]
  if (formExtra.value.trim()) lines.push(`补充设定：${formExtra.value.trim()}`)
  const text = `【人物设定】\n${lines.join('\n')}\n\n【故事开场】\n${formStory.value}`
  startSession(card.value?.card_mode==='native_theater'?formStory.value:text)
}

async function submitComment() {
  if (!newComment.value.trim() || !card.value) return
  try {
    await api.postComment(card.value.id, newComment.value.trim(), newRating.value)
    newComment.value = ''
    const cm = await api.getComments(card.value.id)
    comments.value = cm.items || []
    counts.value=cm.ratings || {}
    showToast('评论已发布')
  } catch (e: any) {
    showToast('发布评论失败：' + e.message)
  }
}

async function toggleLike() {
  if (!card.value) return
  try {
    await favorite(card.value.id)
  } catch (e: any) {
    showToast('操作失败：' + e.message)
  }
}

function onSandboxMessage(e: MessageEvent) {
  if (e.source!==sandboxFrame.value?.contentWindow) return
  const d = e.data || {}
  if (d.xm !== 1 || d.channel !== sandboxCh.value) return
  if (d.type === 'xm:ready' && sandboxFrame.value?.contentWindow && card.value?.opening_html) {
    sandboxFrame.value.contentWindow.postMessage(
      {
        xm: 1,
        channel: sandboxCh.value,
        type: 'xm:mount',
        mode: 'opening',
        theme: appStore.theme,
        html: card.value.opening_html,
      },
      '*',
    )
  } else if (d.type === 'xm:resize') {
    sandboxHeight.value = Math.max(360, (Number(d.payload?.height) || 440) + 16)
  } else if (d.type === 'xm:start_story') {
    const opening = d.payload?.opening_text || JSON.stringify(d.payload?.structured_fields || {})
    startSession(opening,d.payload?.structured_fields || {})
  }
}

onMounted(() => {
  document.body.classList.add('inStage')
  window.addEventListener('message', onSandboxMessage)
  loadCard()
})
onBeforeUnmount(() => {
  document.body.classList.remove('inStage')
  window.removeEventListener('message', onSandboxMessage)
})
watch(cardId, loadCard)
</script>

<template>
  <div v-if="card" class="stage-shell" style="--h1: 215; --h2: 318">
    <!-- Atmospheric Ambient Background (1:1 Web5) -->
    <div class="stage-bg" aria-hidden="true">
      <div class="stage-bg-art photo" :style="coverStyle(card)"></div>
      <i class="glow g1"></i>
      <i class="glow g2"></i>
      <i class="glow g3"></i>
      <i class="stars"></i>
    </div>

    <!-- Top Floating Stage Bar (1:1 Web5) -->
    <div class="stage-topbar">
      <button class="stage-icon-btn" title="返回探索" @click="router.push('/')">‹</button>
      <div class="stage-title">
        <b>{{ stageHeaderTitle }}</b>
        <small>{{ card.stats_likes || 0 }} 人喜欢　|　{{ total ? '平均评分 ' + ratingNum : ratingNum }}　|　游玩 {{ card.stats_plays || 0 }}</small>
      </div>
      <div class="push flex" style="gap: 8px">
        <button class="soft stage-theme-btn" @click="toggleTheme">
          {{ appStore.theme === 'sakura' ? '✿ 樱梦' : appStore.theme === 'light' ? '☀ 晨光' : '☾ 星夜' }}
        </button>
        <button v-if="cardSessions.length" class="soft" @click="router.push(sessionPath(cardSessions[0]))">
          继续上次
        </button>
        <button class="stage-icon-btn" title="收藏" v-if="card.visibility==='public'" @click="toggleLike">{{appStore.favorites.some(f=>f.id===card.id)?'♥':'♡'}}</button>
        <button class="stage-icon-btn" title="评论区" @click="commentDrawerOpen = true">💬</button>
      </div>
    </div>

    <!-- Main 2-Column Stage Body (1:1 Web5) -->
    <div class="stage-cols stage-body">
      <div class="stage-main">
        <div class="stage-canvas">
          <div v-if="pending" role="status">正在载入开局…</div>
          <ReplyFrame :scripts="scripts" v-else-if="stOpening" class="custom-stage" :html="stOpening" :size="16" :theme="appStore.theme"
            :key="openingScope" :scope="openingScope" :user-name="appStore.user?.nickname" :char-name="card.title" :worldbook="openingBook"
            @prompt="showToast($event)" :raw="card.first_message" @send="sendOpening" @fill="quickMsg=$event" />
          <iframe
            v-else-if="card.opening_html" 
            ref="sandboxFrame"
            class="custom-stage"
            :src="sandboxSrc"
            sandbox="allow-scripts allow-forms allow-popups"
            :style="{ height: sandboxHeight + 'px' }"
            title="创作者自定义开局页"
          ></iframe>

          <!-- Standard Styled Stage Canvas when card has no custom HTML -->
          <div v-else class="stage-fallback">
            <div
              class="stage-fb-hero"
              :style="{ backgroundImage: `url(${resolveScene(card)})` }"
            >
              <div class="stage-fb-scrim"></div>
              <div class="stage-fb-avatar photo" :style="coverStyle(card)"></div>
              <div class="stage-fb-meta">
                <small>{{ genreLabel(card.card_genre) }} · {{ card.card_mode === 'native_theater' ? '原生剧场' : '经典长篇' }}</small>
                <h1>{{ card.subtitle || card.title }}</h1>
                <p>{{ cleanSummary }}</p>
              </div>
            </div>

            <div class="stage-fb-body">
              <div class="stage-fb-panel">
                <h3>开局设定</h3>
                <div class="stage-fb-grid">
                  <label class="field">你的称呼<input v-model="formRole" /></label>
                  <label class="field">开场地点<input v-model="formPlace" /></label>
                </div>
                <label class="field">补充设定（可选）<input v-model="formExtra" placeholder="写下你们的关系、约定或初始状态" /></label>
                <label class="field">故事开场<textarea v-model="formStory" rows="4"></textarea></label>
                <div class="stage-fb-actions">
                  <button class="cta" :disabled="starting" @click="submitFallbackOpening">
                    {{ starting ? '创建中…' : '生成开场并开始对话 →' }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Right Assist Sidebar (1:1 Web5 .stage-side) -->
      <aside class="stage-side" aria-label="卡面辅助信息">
        <section class="ss-hero">
          <div class="ss-cover photo" :style="coverStyle(card)"></div>
          <div class="ss-hero-copy">
            <div class="eyeline">✦ {{ genreLabel(card.card_genre) }} · {{ card.card_mode === 'native_theater' ? '原生剧场' : '经典 RP' }}</div>
            <h2>{{ card.title }}</h2>
            <p>{{ cleanSummary || card.subtitle || '创作者自定义角色卡' }}</p>
            <div class="ss-tags">
              <span>{{ genreLabel(card.card_genre) }}</span>
              <span v-if="customOpening">自定义开局页</span>
              <span v-if="card.card_mode === 'native_theater'">原生剧场</span>
            </div>
          </div>
        </section>

        <section class="ss-card ss-rate">
          <div class="ss-head">
            <h3>评分与热评</h3>
            <button class="ss-link" @click="commentDrawerOpen = true">全部 {{ comments.length }} 条 →</button>
          </div>
          <div class="ss-score">
            <div class="ss-num">
              <b v-if="total">{{ ratingNum }}</b>
              <span v-else class="xm-no-rating">暂无评分</span>
              <span class="stars" v-if="total">{{"★".repeat(Math.round(Number(ratingNum)))}}</span>
              <small>{{ card.stats_likes || 0 }} 人喜欢</small>
            </div>
            <div class="ss-dist">
              <div v-for="(p, k) in ratingDist" :key="k">
                <em>{{ 5 - k }}</em>
                <i><u :style="{ width: p + '%' }"></u></i>
                <small>{{ p }}%</small>
              </div>
            </div>
          </div>
          <blockquote v-for="cm in hotComments" :key="cm.id" class="ss-quote">
            <p>{{ cm.content }}</p>
            <footer>
              <b>{{ cm.author_nickname || '星梦旅人' }}</b>
              <span class="stars">{{ '★'.repeat(cm.rating || 5) }}</span>
            </footer>
          </blockquote>
          <p v-if="!hotComments.length" class="ss-empty">还没有评价，点击右上角写下第一条开局体验。</p>
        </section>

        <section class="ss-card">
          <div class="ss-head">
            <h3>同卡平行存档</h3>
            <span class="ss-count">{{ cardSessions.length }}</span>
          </div>
          <div class="ss-sessions">
            <button
              v-for="s in cardSessions.slice(0, 6)"
              :key="s.id"
              class="ss-sess"
              @click="router.push(sessionPath(s))"
            >
              <span class="ss-dot"></span>
              <span class="ss-sess-t">
                <b>{{ s.title }}</b>
                <small>模型 {{ s.model_key || '默认' }}</small>
              </span>
              <span class="ss-go">›</span>
            </button>
            <p v-if="!cardSessions.length" class="ss-empty">填写开局设定并「开始对话」后，存档会出现在这里。</p>
          </div>
        </section>
      </aside>
    </div>

    <!-- Bottom Floating Glass Dock (1:1 Web5 .stage-dock-wrap) -->
    <div class="stage-dock-wrap">
      <div class="stage-cols">
        <div class="stage-dock">
          <div class="dock-chips">
            <button class="dock-chip model-chip" @click="modelModalOpen = true"><i></i>{{ activeModelLabel }} ▾</button>
            <button class="dock-chip" @click="commentDrawerOpen = true">评论区 ({{ comments.length }})</button>
            <button class="dock-chip" @click="modDrawerOpen = true">MOD广场</button>
          </div>
          <div class="dock-input-row">
            <input
              v-model="quickMsg"
              placeholder="填完上方开局设定，或直接输入第一句话开始聊天…"
              @keydown.enter="customOpening ? startSession(card.first_message || '') : submitFallbackOpening()"
            />
            <button class="gold-btn" :disabled="starting" @click="customOpening ? startSession(card.first_message || '') : submitFallbackOpening()">
              {{ starting ? '启动中…' : '开始对话' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Model Picker Modal -->
    <div v-if="modelModalOpen" class="xm-modal-mask" @click.self="modelModalOpen = false">
      <div class="xm-modal-box">
        <div class="flex dialoghead">
          <h2>选择对话模型</h2>
          <button class="circle push" @click="modelModalOpen = false">✕</button>
        </div>
        <div style="display: grid; gap: 8px">
          <button
            v-for="m in chatModels"
            :key="m.model_key"
            :class="['soft', selectedModel === m.model_key ? 'on' : '']"
            style="display: flex; justify-content: space-between; width: 100%; padding: 12px 14px"
            @click="selectedModel = m.model_key; modelModalOpen = false"
          >
            <span><b>{{ m.display_name }}</b> <small style="opacity: 0.7">({{ Math.round((m.context_window || 65536) / 1024) }}K)</small></span>
            <span class="rate-pill">{{ m.price_output_per_1k }} 星尘/1K</span>
          </button>
          <p v-if="!chatModels.length" style="opacity: 0.7; font-size: 13px">当前后台暂未启用对话模型通道，将使用默认占位模型。</p>
        </div>
      </div>
    </div>

    <!-- Slide-Over Comment Drawer -->
    <div v-if="commentDrawerOpen" class="xm-modal-mask" style="justify-content: flex-end; padding: 0" @click.self="commentDrawerOpen = false">
      <div class="xm-modal-box" style="width: min(440px, 92vw); height: 100vh; max-height: 100vh; border-radius: 18px 0 0 18px">
        <div class="flex dialoghead">
          <h2>评论区 ({{ comments.length }})</h2>
          <button class="circle push" @click="commentDrawerOpen = false">✕</button>
        </div>
        <div style="display: grid; gap: 8px; margin-bottom: 16px">
          <textarea v-model="newComment" rows="3" placeholder="分享你的开局设定、推荐预设或游玩感受…"></textarea>
          <div class="flex" style="justify-content: space-between; align-items: center">
            <select v-model.number="newRating" style="width: 130px">
              <option :value="5">★★★★★ 5分</option>
              <option :value="4">★★★★ 4分</option>
              <option :value="3">★★★ 3分</option>
            </select>
            <button class="cta" @click="submitComment">发布评论</button>
          </div>
        </div>
        <div style="display: grid; gap: 10px">
          <div
            v-for="cm in comments"
            :key="cm.id"
            style="padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; font-size: 13.5px"
          >
            <div class="flex" style="justify-content: space-between; margin-bottom: 4px">
              <b>{{ cm.author_nickname || '星梦旅人' }}</b>
              <small style="color: #f5b971">{{ '★'.repeat(cm.rating || 5) }}</small>
            </div>
            <div style="opacity: 0.88; line-height: 1.6">{{ cm.content }}</div>
          </div>
          <p v-if="!comments.length" style="opacity: 0.65">暂无评论，来写下第一条吧。</p>
        </div>
      </div>
    </div>

    <CardModDrawer :show="modDrawerOpen" :card="card" :session="cardSessions[0]" @close="modDrawerOpen = false" />
  </div>
  <main v-else-if="loading" class="narrow"><p style="opacity: 0.7">正在加载角色卡详情…</p></main>
</template>
