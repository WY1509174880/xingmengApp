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
const historyDialog = ref<HTMLDialogElement>()
const propText=ref('')
const propReady=ref(false)
let propRequest=0

const moreOpen = ref(false)
const cgBusy = ref(false)
const manifest=computed(()=>card.value?.theater_manifest_json||{})
const propsInScene=computed<any[]>(()=>manifest.value.private_props||[])
const selectedProp=ref(0)
const prop=computed(()=>propsInScene.value[selectedProp.value])
watch([prop,propOpen,sessionId], async ([item,open,sid])=>{
  const id=++propRequest
  propReady.value=false
  propText.value=''
  if(!open||!item?.key)return
  try{
    const result=await api.peekProp(String(sid),item.key)
    if(id===propRequest){propText.value=result.text;propReady.value=true}
  }catch{if(id===propRequest)propText.value='道具暂不可用'}
})
const state=computed(()=>latestTurn.value?.stage_state_json||manifest.value.initial_stage||{})
const ticketShown=computed(()=>state.value.revealed_props?.includes(prop.value?.key))
const focalX=computed(()=>{
  const x = Number(state.value.focus_x ?? manifest.value.focus_x ?? 82)
  return (Number.isFinite(x) ? Math.max(0, Math.min(100,x)) : 50) + '%'
})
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
    .replace(/<(style|script|think)\b[^>]*>[\s\S]*?<\/\1>/gi, '')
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

const preparing=ref(true)
const stageFailed=ref(false)
async function loadStage() {
  const requested = sessionId.value
  preparing.value=true
  stageFailed.value=false
  if (!sessionId.value) return
  try {
    const s = await api.getSession(sessionId.value)
    if(s.id!==sessionId.value)return
    if(s.view_mode!=='theater'){await router.replace('/chat/'+s.id);return}
    session.value = s
    const [c, t] = await Promise.all([
      api.getCard(s.card_id).catch(() => null),
      api.listTurns(s.id, s.active_branch_id),
    ])
    if(s.id!==sessionId.value)return
    preparing.value=false
    card.value = c
    turns.value = t.items || []
    const first=sessionStorage.getItem('xm_first_'+s.id)
    if(first){
      sessionStorage.removeItem('xm_first_'+s.id)
      freeInput.value=first
      await sendStageLine(first)
    }
    if(route.query.history==='1')historyDialog.value?.showModal()
  } catch (e: any) {
    if(requested===sessionId.value){ stageFailed.value=true;preparing.value=false }
  }
}

async function sendStageLine(text: string) {
  const clean = text.trim()
  if (!clean || !session.value || streaming.value || revealing.value || session.value.id !== sessionId.value) return
  let failed = false
  const target = session.value
  streaming.value = true
  streamingText.value = ''
  try {
    const onChunk = (d: any) => {
      streamingText.value += d.text || d.delta || ''
    }
    await streamSse(
      `/api/v1/sessions/${session.value.id}/chat/stream`,
      { branch_id: session.value.active_branch_id, content: clean, expected_head_id:latestTurn.value?.id||null, core_protocol:session.value.core_lite_trial?3:session.value.core_v2_trial?2:1 },
      {
        generation_retry: ()=>{streamingText.value=""},
        text_delta: onChunk,
        delta: onChunk,
        error: (err: any) => {failed=true;showToast('模型返回错误：' + (err.message || JSON.stringify(err)))},
      },
    )
    const t = await api.listTurns(target.id, target.active_branch_id)
    if(target.id !== sessionId.value || target.active_branch_id!==session.value?.active_branch_id)return
    turns.value = t.items || []
    if(!failed && freeInput.value.trim()===clean)freeInput.value=''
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
  if(revealing.value||streaming.value||!prop.value)return
  revealing.value=true
  try {
    const target=session.value
    await api.triggerStageAction(target.id,target.active_branch_id,prop.value.key,card.value?.title || '主角',prop.value.cg_key||'')
    if(target.id!==sessionId.value)return
    propOpen.value=false
    showToast('道具已公开')
    const t = await api.listTurns(target.id, target.active_branch_id)
    if(target.id===sessionId.value&&target.active_branch_id===session.value?.active_branch_id) turns.value = t.items || []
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
watch(sessionId, () => {
  session.value = null
  turns.value = []
  card.value = null
  propOpen.value = false
  selectedProp.value = 0
  freeInput.value = ''
  loadStage()
})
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
      <div v-if="!preparing&&!stageFailed" class="play-tools">
        <button class="play-btn" @click="moreOpen = false; historyDialog?.showModal()">展开原文</button>
        <button class="play-btn gold" :disabled="cgBusy" @click="moreOpen = false; freezeCurrentCg()">
          {{ cgBusy ? '显影中…' : '✦ 定格此幕 CG' }}
        </button>
        <button class="play-btn" @click="moreOpen = false; uiHidden = true">隐藏界面</button>
        <div class="play-more-wrap">
          <button class="play-btn" aria-label="更多操作" @click="moreOpen = !moreOpen">···</button>
          <div v-if="moreOpen" class="play-more-menu">
            <button class="small-cg" :disabled="cgBusy" @click="moreOpen=false;freezeCurrentCg()">定格此幕 CG</button>
            <button @click="openStarMap"><span>星轨分叉图</span><small>平行线</small></button>
            <button @click="moreOpen = false; storyBookOpen = true"><span>星梦成书</span><small>排版导出</small></button>
            <button @click="moreOpen = false; router.push(`/archive/${sessionId}`)"><span>故事档案</span><small>时间轴</small></button>
          </div>
        </div>
      </div>
    </div>

    <!-- Interactive Scene Hotspots -->
    <div class="play-hotspots">
      <button v-for="(item,i) in propsInScene.slice(0,3)" :key="item.key" class="play-hot" :style="{left:'18%',top:(28+i*8)+'%'}" @click="selectedProp=i;propOpen=true"><i></i>{{item.name||'随身道具'}}</button>
    </div>
    <aside v-if="propOpen&&prop&&!uiHidden" class="prop-card">
      <span class="prop-badge" :class="{public:ticketShown}">{{ticketShown?'已公开':'仅自己可见'}}</span>
      <select v-if="propsInScene.length>1" v-model="selectedProp" aria-label="切换随身道具" :disabled="revealing">
        <option v-for="(item,i) in propsInScene" :value="i" :key="item.key">{{item.name||'道具 '+(i+1)}}</option>
      </select>
      <h3>{{prop.name||'随身道具'}}</h3><p>{{propText || "正在查看…"}}</p>
      <div class="prop-actions">
        <button v-if="!ticketShown" :disabled="!propReady||revealing||streaming" class="cta" @click="revealTicketProp">{{revealing?"展示中…":"向角色展示"}}</button>
        <button class="soft" @click="propOpen=false">收起</button>
      </div>
    </aside>

    <!-- Bottom Stage Dialogue & Choices -->
    <div v-if="stageFailed || preparing" class="stage-wait" role="status">
      <span>{{stageFailed ? '暂时无法载入这一幕' : '✦　正在准备舞台…'}}</span>
      <button v-if="stageFailed" class="play-btn" @click="loadStage">重新加载</button>
    </div>
    <div v-else class="play-bottom">
      <div class="play-grid">
        <div class="play-speech">
          <div class="play-speaker">
            <b>✦ {{ card?.title || '主角' }}</b>
            <small v-if="prop">{{prop.name||'道具'}} · {{ ticketShown ? '已展示' : '仅自己可见' }}</small>
          </div>
          <p class="play-text">{{ displaySpeech }}</p>
          <div class="play-input-row">
            <input
              aria-label="台词或行动" v-model="freeInput"
              placeholder="输入台词或行动…"
              @keydown.enter="!$event.isComposing && sendStageLine(freeInput)"
            />
            <button class="cta" :disabled="streaming||revealing||!freeInput.trim()" @click="sendStageLine(freeInput)">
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
              <button @click="historyDialog?.showModal()">历史回想</button>
              <button v-if="propsInScene.length>1" @click="propOpen = !propOpen">随身物品</button>
              <button @click="openStarMap">从此幕分叉</button>
            </div>
          </div>
        </div>

        <div class="play-choices">
          <button v-if="prop" class="play-choice primary" @click="propOpen=true">{{prop.name||'查看随身道具'}}　›</button>
          <button v-for="c in choices" :key="c" :disabled="streaming||revealing" class="play-choice" @click="sendStageLine(c)"><span>{{c}}</span><span>›</span></button>
        </div>
      </div>
    </div>

    <button v-if="uiHidden" class="play-unhide" @click="uiHidden = false">显示演出界面</button>

    <dialog ref="historyDialog" class="xm-recall" aria-label="演出回想">
      <header><b>演出回想 · 只读</b><button class="soft" autofocus @click="historyDialog?.close()">回到舞台</button></header>
      <article v-for="t in turns.filter(t=>!t.st?.is_hidden)" :key="t.id">
        <small>{{t.role==='user'?'我':card?.title}}</small><p>{{plain(t)}}</p>
      </article>
    </dialog>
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
<style scoped>
.stage-wait{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:18px;background:radial-gradient(ellipse at 60% 35%,#2e3052,#0b1022);color:#ffe4bd;letter-spacing:2px}
.xm-recall{background:#171b2a;color:#f4f1f8;width:min(680px,91vw);max-height:78dvh;padding:0 28px 24px;border:1px solid #ffffff32;border-radius:20px}
.xm-recall::backdrop{background:#0f0f1cb8;backdrop-filter:blur(8px)}
.xm-recall header{display:flex;justify-content:space-between;align-items:center;position:sticky;top:0;padding:20px 0;background:#171b2a}
.xm-recall small{color:#d4b8ec}.xm-recall p{line-height:1.95;overflow-wrap:anywhere;margin:6px 0 22px}
.play-shell .prop-card{right:auto;left:clamp(16px,4vw,64px);width:min(348px,calc(100vw - 32px));max-height:calc(100dvh - 130px);overflow:auto}
.play-shell .play-speaker small{color:#e7ddf5!important;opacity:1}
.xm-recall .soft{background:#37334a!important;color:#f4f1f8!important}
.play-shell .prop-card{z-index:30;overflow-wrap:anywhere}
.prop-card select{display:block;width:100%;padding:10px;background:#20273e;color:white;border:1px solid #ffffff44;border-radius:10px;margin-bottom:12px}
.play-shell button:disabled{cursor:not-allowed;opacity:.62}
.play-text,.play-choices{overflow:auto;max-height:26dvh;overscroll-behavior:contain;overflow-wrap:anywhere}
.play-choices{max-height:37dvh}
.play-choice{flex-shrink:0}
.play-input-row input,.play-loc,.play-speaker,.play-speech,.play-loc b{min-width:0}
.play-loc b,.play-speaker b,.play-speaker small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.play-loc span,.play-tools,.play-back{flex-shrink:0}
.play-loc span:nth-child(3){min-width:0;flex-shrink:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.play-speaker b{max-width:72%}
.play-input-row input:focus-visible{box-shadow:0 0 0 2px #ffdca880}
@media(max-width:980px){
.play-bottom{padding:0 18px 16px}
.play-grid{gap:10px;grid-template-columns:minmax(0,1fr)}
.play-choices{display:flex;flex-flow:row wrap;max-height:17dvh;gap:8px}
.play-choices .play-choice{flex:1 0 120px;min-width:0;padding:12px;font-size:14px}
.play-subbar .left,.play-loc span{display:none}
.play-subbar{justify-content:flex-end}
.play-speech{padding:15px}
.play-text{font-size:16px;max-height:20dvh}
.play-input-row{margin-top:8px;padding-top:10px}
.play-top{gap:6px;padding:12px}
.play-tools{gap:4px}
}
@media(min-width:681px){.play-more-menu .small-cg{display:none}}
@media(max-width:680px){
.play-top .play-loc{display:none}
.play-back,.play-tools .play-btn{font-size:12px;padding:8px}
.play-tools .play-btn.gold{display:none}
.play-choice>span:last-child{display:none}
.play-shell .play-backdrop{background-position:v-bind(focalX) 30%}
.play-choices .play-choice{flex-basis:92px;text-wrap:balance;padding:10px 8px;gap:3px;font-size:13px;justify-content:center}
.play-shell .prop-card{top:auto;bottom:18px}
.play-hotspots{display:none}
}
</style>
