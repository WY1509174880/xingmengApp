<script setup lang="ts">
import { useConfirmAction } from '../confirmAction'
const ask=useConfirmAction()
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, API_BASE, streamSse } from '../api/client'
import StarMapModal from '../components/StarMapModal.vue'
import StoryBookModal from '../components/StoryBookModal.vue'
import { appStore, refreshUserAndWallet, resolveScene, showToast } from '../stores/app'

const route = useRoute()
const router = useRouter()

const sessionId = computed(() => String(route.params.id || ''))
const session = ref<any>(null)
const card = ref<any>(null)
const turns = ref<any[]>([])
const starmapData = ref<any>(null)

// 1:1 Web5 Stage State
const uiHidden = ref(false)
const propOpen = ref(false)
const moreOpen = ref(false)
const cgBusy = ref(false)
const manifest=computed(()=>card.value?.theater_manifest_json||{})
const propsInScene=computed<any[]>(()=>manifest.value.private_props||[])
const selectedProp=ref(0)
const prop=computed(()=>propsInScene.value[selectedProp.value])
const state=computed(()=>latestTurn.value?.stage_state_json||manifest.value.initial_stage||{})
const ticketShown=computed(()=>state.value.revealed_props?.includes(prop.value?.key))
const sceneImg=computed(()=>{
 const a=card.value?.assets?.find((x:any)=>x.is_enabled&&x.asset_key===(state.value.cg_key||state.value.bg))
 const src=a?.image_url||((state.value.cg_key&&manifest.value.reveal_image)||manifest.value.scene_image)
 if(src)return /^\/(api|uploads)\//.test(src)?API_BASE+src:src
 return card.value?.slug==='before-last-train'?'/theater-assets/night.png':resolveScene(card.value)
})
const choices=computed(()=>state.value.choices||manifest.value.choices||['仔细观察周围的环境。','询问接下来的打算。'])
const revealing=ref(false)
const freeInput = ref('')
const streaming = ref(false)
const streamingText = ref('')

// Signature Modals
const starMapOpen = ref(false)
const storyBookOpen = ref(false)

const latestTurn = computed(() => turns.value[turns.value.length - 1] || null)

function plain(t: any): string {
  if (!t) return ''
  return String(t.raw_content || t.narrative_text || t.content || '')
    .replace(/<style[\s\S]*?<\/style>/g, '')
    .replace(/<details[\s\S]*?<\/details>/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

const displaySpeech = computed(() => {
  if (streaming.value) return streamingText.value || '正在演绎下一幕…'
  if (latestTurn.value) return plain(latestTurn.value)
  return card.value?.first_message || '故事开始。'
})

async function loadStage() {
  if (!sessionId.value) return
  try {
    const s = await api.getSession(sessionId.value)
    session.value = s
    const [c, t] = await Promise.all([
      api.getCard(s.card_id).catch(() => null),
      api.listTurns(s.id, s.active_branch_id).catch(() => ({ items: [] })),
    ])
    card.value = c
    turns.value = t.items || []
  } catch (e: any) {
    showToast('加载剧场舞台失败：' + e.message)
  }
}

async function sendStageLine(text: string) {
  const clean = text.trim()
  if (!clean || !session.value || streaming.value) return
  streaming.value = true
  streamingText.value = ''
  try {
    const onChunk = (d: any) => {
      streamingText.value += d.text || d.delta || ''
    }
    await streamSse(
      `/api/v1/sessions/${session.value.id}/chat/stream`,
      { branch_id: session.value.active_branch_id, content: clean, ...(session.value.core_v2_trial ? {core_protocol:2} : {}) },
      {
        text_delta: onChunk,
        delta: onChunk,
        error: (err: any) => showToast('模型返回错误：' + (err.message || JSON.stringify(err))),
      },
    )
    const t = await api.listTurns(session.value.id, session.value.active_branch_id)
    turns.value = t.items || []
    if(freeInput.value.trim()===clean)freeInput.value=''
    await refreshUserAndWallet()
  } catch (e: any) {
    showToast('推进剧情失败：' + e.message)
  } finally {
    streaming.value = false
    streamingText.value = ''
  }
}

async function revealTicketProp() {
  if (!session.value) return
  if(revealing.value||!prop.value)return
  revealing.value=true
  try {
    await api.triggerStageAction(session.value.id,session.value.active_branch_id,prop.value.key,card.value?.title || '主角',prop.value.cg_key||'cg_key')
    propOpen.value=false
    showToast('道具已公开')
    const t = await api.listTurns(session.value.id, session.value.active_branch_id)
    turns.value = t.items || []
  } catch (e: any) {
    showToast('道具状态同步失败 · ' + e.message)
  }finally{revealing.value=false}
}

async function freezeCurrentCg() {
  if (!session.value || !latestTurn.value || cgBusy.value) return
  cgBusy.value = true
  try {
    const opts=await api.studioOptions()
    if(!opts.enabled)return showToast('当前未启用生图服务，未扣费')
    if(!await ask('定格此幕','为这一幕生成 CG？消耗 '+opts.cg_cost+' 星尘，结果保存在故事档案。','生成 CG'))return
    const job=await api.freezeCg(session.value.id, latestTurn.value.id)
    showToast(job.status==='succeeded'?'定格完成 · 前往故事档案查看':job.status==='failed'?'定格失败，请检查余额与任务记录':'生成中，可在故事档案查看')
  } catch (e: any) {
    showToast('定格 CG 失败：' + e.message)
  } finally {
    cgBusy.value = false
  }
}

async function openStarMap() {
  moreOpen.value = false
  if (!session.value) return
  try {
    starmapData.value = await api.fetchStarmap(session.value.id)
    starMapOpen.value = true
  } catch (e: any) {
    showToast('加载星轨图失败：' + e.message)
  }
}

async function onBranchSwitched(branchId: string) {
  if (!session.value) return
  propOpen.value=false
  session.value.active_branch_id = branchId
  const t = await api.listTurns(session.value.id, branchId)
  turns.value = t.items || []
}

onMounted(() => {
  document.body.classList.add('inTheater')
  loadStage()
})
onBeforeUnmount(() => document.body.classList.remove('inTheater'))
watch(sessionId, loadStage)
</script>

<template>
  <div :class="['play-shell', uiHidden ? 'ui-hidden' : '']">
    <div
      :class="['play-backdrop', propOpen ? 'dimmed' : '']"
      :style="{ backgroundImage: `url(${sceneImg})` }"
    ></div>
    <div class="play-scrim"></div>

    <!-- Streamlined Top Bar (1:1 Web5: 3 high-freq buttons + ··· menu) -->
    <div class="play-top">
      <button class="play-back" @click="router.push('/theater')">‹ 剧场</button>
      <div class="play-loc">
        <b>{{ card?.title || session?.title || '互动剧场' }}</b>
        <span>/</span>
        <span>{{ card?.subtitle || '沉浸演出' }}</span>
        <span>·</span>
        <span>第 {{ turns.length || 1 }} 条</span>
      </div>
      <div class="play-tools">
        <button class="play-btn" @click="moreOpen = false; router.push(`/chat/${sessionId}`)">展开原文</button>
        <button class="play-btn gold" :disabled="cgBusy" @click="moreOpen = false; freezeCurrentCg()">
          {{ cgBusy ? '显影中…' : '✦ 定格此幕 CG' }}
        </button>
        <button class="play-btn" @click="moreOpen = false; uiHidden = true">隐藏界面</button>
        <div class="play-more-wrap">
          <button class="play-btn" aria-label="更多操作" @click="moreOpen = !moreOpen">···</button>
          <div v-if="moreOpen" class="play-more-menu">
            <button @click="openStarMap"><span>星轨分叉图</span><small>平行线</small></button>
            <button @click="moreOpen = false; storyBookOpen = true"><span>星梦成书</span><small>排版导出</small></button>
            <button @click="moreOpen = false; router.push(`/archive/${sessionId}`)"><span>故事档案</span><small>时间轴</small></button>
          </div>
        </div>
      </div>
    </div>

    <!-- Interactive Scene Hotspots -->
    <div class="play-hotspots">
      <button v-for="(item,i) in propsInScene" :key="item.key" class="play-hot" :style="{left:'18%',top:(28+i*8)+'%'}" @click="selectedProp=i;propOpen=true"><i></i>{{item.name||'随身道具'}}</button>
    </div>
    <aside v-if="propOpen&&prop" class="prop-card">
      <span class="prop-badge">{{ticketShown?'已公开':'仅自己可见'}}</span>
      <h3>{{prop.name||'随身道具'}}</h3><p>{{prop.fact_text}}</p>
      <div class="prop-actions">
        <button v-if="!ticketShown" :disabled="revealing" class="cta" @click="revealTicketProp">向角色展示</button>
        <button class="soft" @click="propOpen=false">收起</button>
      </div>
    </aside>

    <!-- Bottom Stage Dialogue & Choices -->
    <div class="play-bottom">
      <div class="play-grid">
        <div class="play-speech">
          <div class="play-speaker">
            <b>✦ {{ card?.title || '主角' }}</b>
            <small v-if="prop">{{ ticketShown ? '信息状态：已公开关键道具' : '信息状态：未公开私密道具' }}</small>
          </div>
          <p class="play-text">{{ displaySpeech }}</p>
          <div class="play-input-row">
            <input
              v-model="freeInput"
              placeholder="或者输入你的台词或行动，按 Enter 发送…"
              @keydown.enter="sendStageLine(freeInput)"
            />
            <button class="cta" :disabled="streaming" @click="sendStageLine(freeInput)">
              {{ streaming ? '生成中…' : '发送' }}
            </button>
          </div>
          <div class="play-subbar">
            <div class="left">
              <span>模型：{{ session?.model_key || '默认' }}</span>
              <span>·</span>
              <span>余额 {{ Math.round(appStore.user?.wallet?.available_stardust || 0) }} 星尘</span>
            </div>
            <div class="right">
              <button @click="router.push(`/chat/${sessionId}`)">历史回想</button>
              <button v-if="prop" @click="propOpen = !propOpen">随身物品</button>
              <button @click="openStarMap">从此幕分叉</button>
            </div>
          </div>
        </div>

        <div class="play-choices">
          <button v-if="prop" class="play-choice primary" @click="propOpen=true">{{prop.name||'查看随身道具'}}　›</button>
          <button v-for="c in choices" :key="c" :disabled="streaming" class="play-choice" @click="sendStageLine(c)"><span>{{c}}</span><span>›</span></button>
        </div>
      </div>
    </div>

    <button v-if="uiHidden" class="play-unhide" @click="uiHidden = false">显示演出界面</button>

    <StarMapModal
      :show="starMapOpen"
      :session="session"
      :card="card"
      :starmap="starmapData"
      :turns="turns"
      @close="starMapOpen = false"
      @switched="onBranchSwitched"
    />
    <StoryBookModal
      :show="storyBookOpen"
      :session="session"
      :card="card"
      :turns="turns"
      @close="storyBookOpen = false"
    />
  </div>
</template>
