<script setup lang="ts">
import { sessionPath, availableModels } from "../stores/app"
import { useConfirmAction } from '../confirmAction'
const ask=useConfirmAction()
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, streamSse, isLiteSession } from '../api/client'
import { cleanFences, useStDisplay } from '../stDisplay'
import {cardContext,copyOpening} from '../cardStorage'
import {createHost, historyRows} from '../tavern/host'
import StoryFlow from '../components/StoryFlow.vue'
import type {Snapshot} from '../storyInline'
import ReplyFrame from '../components/ReplyFrame.vue'
import ThemeAmbientCanvas from '../components/ThemeAmbientCanvas.vue'
import StarMapModal from '../components/StarMapModal.vue'
import StoryBookModal from '../components/StoryBookModal.vue'
import CardModDrawer from '../components/CardModDrawer.vue'
import { appStore, coverStyle, genreLabel, refreshSessions, refreshUserAndWallet, resolveScene, showToast, toggleTheme } from '../stores/app'

const route = useRoute()
const router = useRouter()

const sessionId = computed(() => String(route.params.id || ''))
const session = ref<any>(null)
const card = ref<any>(null)
const turns = ref<any[]>([])
const loading = ref(true)

const inputText = ref('')
const cardHint=ref('')
function promptFromCard(label:string){
  cardHint.value=label
  feedRef.value?.parentElement?.querySelector('textarea')?.focus()
}
async function generateFromCard(text:string,isolated:boolean,context=''){
  if(loading.value || streaming.value || stageBusy.value)throw new Error('请等待当前操作结束')
  const result=await sendMessage(text,undefined,isolated,context)
  if(!result)throw new Error('生成未完成，请检查会话')
  return {message:result.raw_content,message_id:result.turn_index-1,role:'assistant',data:{stat_data:result.stat_data||{}}}
}
const previewDialog = ref<HTMLDialogElement>()
const preview = ref<{url:string; caption:string}>()
const stageBusy = ref(false)
async function cardSend(text:string, opts:Record<string,unknown>) {
  if (loading.value || streaming.value || stageBusy.value) return showToast('请等当前操作结束再选择')
  // Only the active page selects the account, session, branch and model.
  const action = opts.stage_action as Record<string,unknown> | undefined
  const sentScope=scope.value
  const linked=opts.fromComposer===true && inputText.value.trim()===text
  const result=await sendMessage(text, action?.type === 'reveal_prop' ? { type:'reveal_prop', prop_key:action.prop_key, target_character:action.target_character } : undefined)
  if(result && linked && scope.value===sentScope && inputText.value.trim()===text)inputText.value=''
  return result
}
async function cardStage(action:Record<string,unknown>) {
  if (!session.value || stageBusy.value || streaming.value || loading.value) return showToast('请等当前操作结束再选择')
  const type = action.action_type ?? action.type ?? (action.prop_key ? 'reveal_prop' : undefined)
  if (!['reveal_prop','set_scene','set_sprite'].includes(String(type))) return showToast('这张卡使用了暂不支持的舞台动作')
  stageBusy.value = true
  try {
    await api.applyCardAction(session.value.id,session.value.active_branch_id,{...action,action_type:type})
    showToast('已更新当前分支的舞台状态')
    await refreshMemorySilent(true)
  } catch (err:any) {
    showToast('舞台动作失败 · '+err.message)
  } finally {
    stageBusy.value = false
  }
}
async function cardCopy(text:string) {
  try {
    await navigator.clipboard.writeText(text)
    showToast('已复制到剪贴板')
  } catch {
    showToast('复制失败，请允许访问剪贴板')
  }
}
function cardImage(url:string, caption:string) {
  try {
    const src = new URL(url, location.href)
    if (!['https:','http:','blob:'].includes(src.protocol) && !/^data:image\//i.test(src.href)) throw new Error()
    preview.value = { url:src.href, caption }
    previewDialog.value?.showModal()
  } catch {
    showToast('无法打开这张图片')
  }
}
const follow=ref(true)
const contrast=localStorage.getItem('xm_high_contrast')!=='0'
const PAGE_SIZE = 36
const scope=computed(()=>session.value ? [appStore.user?.id,session.value.id,session.value.active_branch_id].join('_') : '')
const totalTurnsCount = ref(0)
const totalTokensEst = ref(0)
const hasMoreHistory = ref(false)
const nextBeforeTurnId = ref<string | null>(null)
const historyBusy = ref(false)
const bookTurns = ref<any[]>([])
// Card-local page transitions never PATCH the stored story or another branch.
const localPages=ref(new Map<string,{original:string,content:string}>())
watch(scope,()=>localPages.value.clear())
const greetings=computed<string[]>(()=>{
  const options=card.value?.opening_schema_json?.alternate_greetings
  return Array.isArray(options)?[card.value.first_message||'',...options]:[]
})
let switchingOpening=false
async function chooseOpening(index:number) {
  const opening=greetings.value[index]
  if(!opening?.trim() || switchingOpening || loading.value || streaming.value || !session.value)return
  switchingOpening=true
  const from=scope.value
  try {
    const created=await api.createSession({
      card_id:session.value.card_id,title:card.value.title+' · 开场 '+(index+1),
      ...(session.value.core_lite_trial ? {core_lite_trial:true} : session.value.core_v2_trial ? {core_v2_trial:true} : {}),
      opening_text:opening,enabled_mod_ids:session.value.enabled_mod_ids,preflight_level:session.value.preflight_level,
      model_key:selectedModel.value||undefined
    })
    if(session.value?.core_lite_trial && !created.core_lite_trial)throw new Error("后端未确认极简试演")
    if(scope.value!==from)return
    try{copyOpening(from,[appStore.user.id,created.id,created.active_branch_id].join('_'))}
    catch{showToast('请检查浏览器存储空间')}
    await refreshSessions()
    if(scope.value===from)await router.push('/chat/'+created.id)
  }catch(err:any){showToast('切换开场失败 · '+err.message)}
  finally{switchingOpening=false}
}
function showCardPage(t:any,content:string) {
  const original=turns.value.find(x=>x.id===t.id)
  if(original && original.role!=='user')localPages.value.set(t.id,{original:original.raw_content,content})
}
const visibleTurns = computed(() => turns.value.map(t=>{
  const page=localPages.value.get(t.id)
  return page && t.raw_content===page.original ? {...t,raw_content:page.content} : t
}))
const stRows=computed(()=>historyRows(turns.value))
const stSnapshot=computed(()=>({rows:stRows.value,model:selectedModel.value||session.value?.model_key||'',generating:streaming.value}))
const stHost=computed(()=>{
  const activeScope=scope.value
  return createHost(()=>scope.value===activeScope?session.value:null,()=>stSnapshot.value,
    page=>{if(activeScope===scope.value)applyTurnsPage(page)},()=>{void refreshUserAndWallet().catch(()=>{})})
})
const openedAt=new Date()
function storyMacros(source:string) {
  const fields:Record<string,string>={
    char:card.value?.title || '角色', user:session.value?.opening_payload_json?.player_name || appStore.user?.nickname || '旅人',
    time:openedAt.toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'}),
    date:openedAt.toLocaleDateString()
  }
  return source.replace(/<script\b[\s\S]*?<\/script\s*>|<style\b[\s\S]*?<\/style\s*>|\{\{\s*(char|user|time|date)\s*\}\}/gi,
    (all,key)=>key ? String(fields[key.toLowerCase()]).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;") : all)
}
// Only the current card's own rules are visible to its TavernHelper scripts.
const cardRegexes = computed(() => {
  const selected = new Set((session.value?.enabled_mod_ids || []).filter((id:string)=>!id.includes(':')))
  return (card.value?.mods || []).filter((m:any)=>m.mod_type==='regex' && m.config_json?.find_regex)
    .sort((a:any,b:any)=>(a.config_json.st_order??0)-(b.config_json.st_order??0))
    .map((m:any)=>{
      const r=m.config_json
      return {id:m.id,script_name:m.name,enabled:selected.size?selected.has(m.id):!!m.is_default_enabled,
        find_regex:r.find_regex,replace_string:r.replace_string||'',run_on_edit:false,
        source:{user_input:r.placement?.includes(1)??false,ai_output:r.placement?.includes(2)??true,
          slash_command:r.placement?.includes(3)??false,world_info:r.placement?.includes(5)??false},
        destination:{display:r.scope!=='prompt',prompt:r.scope!=='display'},
        min_depth:r.min_depth??null,max_depth:r.max_depth??null}
    })
})
const {rendered,pending,scripts}=useStDisplay(()=>card.value,()=>session.value?.enabled_mod_ids,()=>visibleTurns.value.map(t=>t.role==='user'?t:{...t,raw_content:storyMacros(t.raw_content||t.content||'')}))
function displayText(t:any):string {return rendered.value[t.id] ?? t.raw_content ?? t.content ?? ''}
// A complete embedded document must not style the surrounding narrative or another widget.
function expandTableMacros(source:string,tables?:Record<string,Record<string,string>[]>){
  if(!tables)return source
  return source.replace(/\{\{(表格记忆变量|单一行)_(\d+)_(\d+)(?:_(\d+))?\}\}/g,(_,kind,table,row,col)=>{
    const cells=tables[table]?.[Number(row)]
    if(!cells)return ''
    const value=kind==='单一行' ? Object.keys(cells).sort((a,b)=>Number(a)-Number(b)).map(k=>cells[k]).join('|') : String(cells[col]??'')
    return value.replace(/\\/g,'\\\\').replace(/'/g,"\\'").replace(/</g,'\\x3c')
  })
}
// Keep raw player text inert unless an enabled author display rule produced markup.
function hasPlayerPanel(t:any) {
  if(t.role!=='user')return false
  const output=rendered.value[t.id]
  return !!output && output!==(t.raw_content??t.content??'') && /<(?:[a-z][\w-]*[\s/>]|!doctype)/i.test(output)
}
function replyBlocks(t:any) {
  const source=expandTableMacros(displayText(t),t.card_tables)
  if(t.role==='user' && !hasPlayerPanel(t)) {
    // Keep command payloads verbatim for the model, copy and edit. Show the chosen values in the bubble.
    if(/^<updateMemory>/i.test(source)) {
      const fields=Array.from(source.matchAll(/\*\.memory\(\s*"[^"]*"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\)/g))
      if(fields.length)return [fields.map(m=>m[1]+' · '+m[2]).join('\n')]
    }
    return [source]
  }
  return source.split(/(^`{3}[ \t]*(?:html?|xml|text)?[ \t]*\r?\n\s*<(?:!doctype|html|head|body)\b[\s\S]*?^`{3}[ \t]*\r?$)/gim)
    .map(s=>s.trim()).filter(s=>s && (!/^<(?:variable|memory|map)_?analyze\b/i.test(s) || visibleStory(s).trim()))
}
function visibleStory(s:string) {
  return s.replace(/<(think(?:ing)?|(?:variable|memory|map)_?analyze|update(?:variable|memory)?|json_?patch|variable(?:insert|edit|delete)|init_?var|status_current_variables)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi,'')
}
function fillFromCard(value:string) {
  if(streaming.value || loading.value) return
  if(inputText.value.includes(value))return
  if(inputText.value && value.startsWith(inputText.value+'\n')){inputText.value=value;return}
  inputText.value += (inputText.value ? '\n' : '') + value
  window.setTimeout(()=>feedRef.value?.parentElement?.querySelector('textarea')?.focus(),50)
}
function storeDraft(){
 if(!scope.value)return
 try{localStorage.setItem('xm_draft_'+scope.value,inputText.value)}catch{showToast('本机存储不足，草稿未保存')}
}
watch(inputText,storeDraft,{flush:'sync'})
function syncSession(latest = false) {
  const s = session.value
  if (!s) return
  const index = appStore.sessions.findIndex(item => item.id === s.id)
  if (index < 0) return
  const stored = appStore.sessions[index]
  Object.assign(stored, { active_branch_id:s.active_branch_id, turn_count:totalTurnsCount.value, model_key:s.model_key })
  if (latest && index > 0) {
    appStore.sessions.splice(index, 1)
    appStore.sessions.unshift(stored)
  }
}
function applyTurnsPage(res: any) {
  const items = res?.items || []
  turns.value = items
  totalTurnsCount.value = Number(res?.total_count ?? items.length)
  totalTokensEst.value = Number(res?.total_tokens ?? items.reduce((n: number, t: any) => n + Number(t.token_count || 0), 0))
  hasMoreHistory.value = Boolean(res?.has_more)
  nextBeforeTurnId.value = res?.next_before_turn_id || null
  bookTurns.value = []
  syncSession()
}

let restoring = ''
function remember(){
 const el=feedRef.value
 if (!el || !scope.value || restoring === scope.value || loading.value || historyBusy.value) return
 follow.value=el.scrollHeight-el.scrollTop-el.clientHeight<65
 const top = el.getBoundingClientRect().top
 const anchor = follow.value ? undefined : Array.from(el.querySelectorAll<HTMLElement>('[data-turn-id]'))
   .find(row => row.getBoundingClientRect().bottom > top+24)
 const position = [follow.value ? -1 : el.scrollTop, turns.value.length, anchor?.dataset.turnId,
   anchor ? anchor.getBoundingClientRect().top - top : 0, totalTurnsCount.value]
 try { localStorage.setItem('xm_position_'+scope.value,JSON.stringify(position)) } catch {}
}
async function moreHistory(){
 const el=feedRef.value
 if(!el || !session.value || historyBusy.value || !hasMoreHistory.value || !nextBeforeTurnId.value)return
 historyBusy.value = true
 try {
   const requestScope = scope.value
   const before = el.scrollHeight
   const res = await api.listTurns(session.value.id, session.value.active_branch_id, {
     limit: PAGE_SIZE,
     beforeTurnId: nextBeforeTurnId.value,
   })
   if (requestScope !== scope.value) return
   const older = res.items || []
   if (older.length) {
     const seen = new Set(turns.value.map((x) => x.id))
     turns.value = [...older.filter((x) => !seen.has(x.id)), ...turns.value]
   }
   if (typeof res.total_count === 'number') totalTurnsCount.value = res.total_count
   if (typeof res.total_tokens === 'number') totalTokensEst.value = res.total_tokens
   hasMoreHistory.value = Boolean(res.has_more)
   nextBeforeTurnId.value = res.next_before_turn_id || null
   await nextTick()
   el.scrollTop += el.scrollHeight - before
 } catch (e: any) {
   showToast('加载更早对话失败，请稍后重试')
 } finally {
   historyBusy.value = false
 }
}
async function openStoryBook() {
  storyBookOpen.value = true
  if (hasMoreHistory.value && session.value && !bookTurns.value.length) {
    try {
      const requestScope = scope.value
      const full = await api.listTurns(session.value.id, session.value.active_branch_id)
      if (requestScope !== scope.value) return
      bookTurns.value = full.items || []
    } catch {
      bookTurns.value = []
    }
  }
}
async function restore(){
 inputText.value=localStorage.getItem('xm_draft_'+scope.value)||''
 const target = scope.value
 restoring = target
 try {
   let saved: any[] = []
   try {
     const value = JSON.parse(localStorage.getItem('xm_position_'+target) || '[]')
     if (Array.isArray(value)) saved = value
   } catch {}
   const [top=-1, length=PAGE_SIZE, id, offset=0, previousTotal=totalTurnsCount.value] = saved
   follow.value = top < 0
   await nextTick()
   if (target !== scope.value) return
   if (follow.value) {
     if (turns.value.length===1 && !hasMoreHistory.value && turns.value[0]?.role==='system_opening') {
       follow.value=false
       if (feedRef.value) feedRef.value.scrollTop=0
     } else scrollBottom()
     return
   }
   // Load preceding pages only for readers who explicitly left the tail.
   const required = Math.min(totalTurnsCount.value, length + Math.max(0,totalTurnsCount.value-previousTotal))
   while (hasMoreHistory.value && turns.value.length < required && !turns.value.some(t=>t.id===id)) {
     const cursor = nextBeforeTurnId.value
     await moreHistory()
     if (target !== scope.value) return
     if (cursor === nextBeforeTurnId.value) break
   }
   const el = feedRef.value
   if (!el) return
   const row = Array.from(el.querySelectorAll<HTMLElement>('[data-turn-id]')).find(r=>r.dataset.turnId===id)
   if (row) el.scrollTop += row.getBoundingClientRect().top - el.getBoundingClientRect().top - offset
   else el.scrollTop = top
 } finally {
   if (restoring === target) restoring = ''
 }
}
function enter(e:KeyboardEvent){
 if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();sendMessage()}
}

const streaming = ref(false)
const streamingText = ref('')
const liveScene=ref<Snapshot>({marks:[]})
const streamSaved = ref(false)
function streamProse(value:string){
  return visibleStory(value).replace(/<(?:style|script)\b[\s\S]*?(?:<\/(?:style|script)>|$)/gi,'').replace(/<[^>]*>/g,'')
}
// Offsets refer to the unmodified source. Never reinterpret a card's own
// regex/script output or user input as an official component.
function hasScene(t:any){
  return t.role==='assistant' && t.inline && t.inline.revision===t.revision &&
    displayText(t)===t.raw_content && !scripts.value.length &&
    (t.inline.marks.length || t.inline.rejected || Object.keys(t.inline.state).length)
}
const streamElapsedSec = ref(0)
const streamStage = ref<'preflight' | 'thinking' | 'writing' | 'retry'>('thinking')
const abortCtrl = ref<AbortController | null>(null)
const selectedModel = ref('')
const lastUsage = ref({ input: 0, cached: 0, output: 0, stardust: 0 })
const feedRef = ref<HTMLElement | null>(null)
const memJustUpdated = ref(false)

let streamTickTimer: number | null = null
let memTimers: number[] = []

function clearMemTimers() {
  memoryPoll++
  memTimers.forEach((id) => window.clearTimeout(id))
  memTimers = []
}

function startStreamTicker() {
  stopStreamTicker()
  streamElapsedSec.value = 0
  streamStage.value = 'thinking'
  streamTickTimer = window.setInterval(() => {
    streamElapsedSec.value += 1
  }, 1000)
}

function stopStreamTicker() {
  if (streamTickTimer !== null) {
    window.clearInterval(streamTickTimer)
    streamTickTimer = null
  }
}

async function refreshMemorySilent(highlightIfChanged = false) {
  if (!session.value || isLiteSession(session.value)) return false
  const before = scope.value
  const prevTotal = l2List.value.length + l3List.value.length
  const data = await api.fetchMemory(session.value.id, session.value.active_branch_id).catch(() => null)
  if (!data || before !== scope.value) return false
  memoryData.value = data
  const nextTotal = (data.l2_facts?.length || data.facts?.length || 0) + (data.l3_threads?.length || data.threads?.length || 0)
  if (highlightIfChanged && nextTotal !== prevTotal) {
    memJustUpdated.value = true
    const t = window.setTimeout(() => {
      memJustUpdated.value = false
    }, 2600)
    memTimers.push(t)
    return true
  }
  return nextTotal !== prevTotal
}

const extractionStatus = computed(() => memoryData.value?.extraction?.status)
let memoryPoll = 0
function scheduleMemoryRefresh() {
  clearMemTimers()
  if (isLiteSession(session.value)) return
  const token = ++memoryPoll
  const startScope = scope.value
  const waits = [2400, 3800, 5500, 8000, 12000, 15000, 18000]
  const poll = (index: number) => {
    const timer = window.setTimeout(async () => {
      if (token !== memoryPoll || scope.value !== startScope) return
      await refreshMemorySilent(true)
      if (token !== memoryPoll || scope.value !== startScope) return
      if (index + 1 < waits.length && ['pending','retry'].includes(extractionStatus.value)) poll(index + 1)
    }, waits[index])
    memTimers.push(timer)
  }
  poll(0)
}

// 1:1 Web5 3-column workspace controls
const compact=window.matchMedia('(max-width: 1120px)')
const leftCollapsed = ref(compact.matches)
const rightOpen = ref(false)
function fitSidebars(){
  if(compact.matches)leftCollapsed.value=true
}
compact.addEventListener('change',fitSidebars)
function toggleSessions(){
  if(compact.matches && leftCollapsed.value)rightOpen.value=false
  leftCollapsed.value=!leftCollapsed.value
}
const rightTab = ref<'worldbook' | 'memory' | 'settings'>('worldbook')
const sessQuery = ref('')
const bgDim = ref(Number(localStorage.getItem('xm_bg_dim') || 58))
const fontSize = ref(Number(localStorage.getItem('xm_font_size') || 15.5))

// Inspector data
const memoryData = ref<any>(null)
const showAllL2 = ref(false)
const showAllL3 = ref(false)
const worldbookItems = ref<any[]>([])
const wbQuery = ref('')
const cardMods = ref<any[]>([])
const starmapData = ref<any>(null)
const newWbKey = ref('')
const newWbContent = ref('')

const l2List = computed(() => memoryData.value?.l2_facts || memoryData.value?.facts || [])
const l3List = computed(() => memoryData.value?.l3_threads || memoryData.value?.threads || [])
const totalMemoryCount = computed(() => l2List.value.length + l3List.value.length)
const visibleL2 = computed(() => (showAllL2.value ? l2List.value : l2List.value.slice(0, 4)))
const visibleL3 = computed(() => (showAllL3.value ? l3List.value : l3List.value.slice(0, 4)))
function retryGeneration() {
  streamingText.value = ''
  startStreamTicker()
  streamStage.value = 'retry'
}
const thinkingLabel = computed(() => {
  if (streamStage.value === 'retry') return '连接暂时中断，正在重新生成（1/1）…'
  if (streamStage.value === 'preflight') return '正在核对人物记忆与防崩预检…'
  if (streamElapsedSec.value >= 10) return `模型正在深度推演长文，请稍候… (${streamElapsedSec.value}s)`
  if (streamElapsedSec.value >= 3) return `正在深度构思剧情与状态… (${streamElapsedSec.value}s)`
  return '正在深度构思剧情与状态…'
})

const FACT_TYPE_META: Record<string, { label: string; tone: string }> = {
  event: { label: '事件', tone: 'blue' },
  relationship: { label: '关系', tone: 'pink' },
  agreement: { label: '约定', tone: 'amber' },
  promise: { label: '约定', tone: 'amber' },
  secret: { label: '秘密', tone: 'violet' },
  item: { label: '物品', tone: 'teal' },
  location: { label: '地点', tone: 'teal' },
}
function factBadge(type?: string) {
  return FACT_TYPE_META[String(type || 'event').toLowerCase()] || { label: '事实', tone: 'blue' }
}
function threadStatusBadge(status?: string) {
  const s = String(status || 'open').toLowerCase()
  if (s === 'due') return { label: '待触发', tone: 'amber' }
  if (s === 'hinted') return { label: '已暗示', tone: 'violet' }
  if (s === 'resolved') return { label: '已回收', tone: 'teal' }
  return { label: '进行中', tone: 'blue' }
}

const worldbookLimit = ref(24)
watch([wbQuery,scope],()=>{worldbookLimit.value=24})
const filteredWorldbook = computed(() => {
  const q = wbQuery.value.trim().toLowerCase()
  if (!q) return worldbookItems.value
  return worldbookItems.value.filter((w) => {
    const hay = `${w.title || w.name || ''} ${(w.keywords || []).join(' ')} ${w.content || ''}`.toLowerCase()
    return hay.includes(q)
  })
})

// Signature Modals
const starMapOpen = ref(false)
const storyBookOpen = ref(false)
const modDrawerOpen = ref(false)
const modelModalOpen = ref(false)

// Styled Action Modals (ZERO window.prompt / confirm)
const editModal = ref<{ turn: any; text: string } | null>(null)
const rewriteModal = ref<{ turn: any; instruction: string } | null>(null)
const forkModal = ref<{ turn: any; name: string } | null>(null)
const deleteModal = ref<any>(null)
const deleteBusy = ref(false)
const deleteImpact = computed(() => {
  const turn = deleteModal.value
  if (!turn) return null
  const idx = turns.value.findIndex((x) => x.id === turn.id)
  if (idx < 0) {
    return {
      turn,
      isOpening: false,
      affectedCount: 1,
      followingCount: 0,
      hasPairedAi: false,
      pairedAiIndex: null as number | null,
      isHistorical: false,
    }
  }
  const affected = turns.value.slice(idx)
  const affectedCount = affected.length
  const followingCount = Math.max(0, affectedCount - 1)
  const isOpening = idx === 0 && !hasMoreHistory.value
  const hasPairedAi = turn.role === 'user' && affectedCount >= 2 && affected[1]?.role !== 'user'
  const pairedAiIndex = hasPairedAi ? affected[1].turn_index : null
  // Latest round = either the very last message, OR the last user message + its single paired AI reply
  const isLatestRound = !isOpening && (affectedCount === 1 || (hasPairedAi && affectedCount === 2))
  return {
    turn,
    isOpening,
    affectedCount,
    followingCount,
    hasPairedAi,
    pairedAiIndex,
    isHistorical: !isOpening && !isLatestRound,
  }
})

function switchDeleteToFork() {
  const turn = deleteModal.value
  if (!turn) return
  deleteModal.value = null
  forkModal.value = { turn, name: `分支 · 第 ${turn.turn_index} 条` }
}

function goNewOpening() {
  const cardId = card.value?.id
  deleteModal.value = null
  router.push(cardId ? `/card/${cardId}` : '/')
}
const sessionActionModal = ref<any>(null)
const sessionActionBusy = ref(false)

// The public /models endpoint already filters to chat and can omit purpose.
const chatModels = computed(availableModels)
const activeModelObj = computed(() => chatModels.value.find((m) => m.model_key === selectedModel.value))
const activeModelLabel = computed(() => activeModelObj.value?.display_name || selectedModel.value || '系统默认模型')
const reportedWindow = ref(0)
watch([scope,selectedModel],()=>{
  reportedWindow.value=0
  lastUsage.value={input:0,cached:0,output:0,stardust:0}
})
const ctxMax = computed(() => Number(reportedWindow.value || activeModelObj.value?.context_window || 65536))
const ctxUsed = computed(() => lastUsage.value.input || totalTokensEst.value || turns.value.reduce((n,t)=>n+Number(t.token_count||0),0))
const ctxPct = computed(() => Math.min(100, Math.round((ctxUsed.value / ctxMax.value) * 100)))

const siblingSessions = computed(() => {
  const q = sessQuery.value.trim().toLowerCase()
  const list=appStore.sessions
  const active=session.value
  return (active && !list.some(s=>s.id===active.id) ? [active,...list] : list)
    .filter((s) => s.card_id === session.value?.card_id && !s.is_archived)
    .filter((s) => !q || String(s.title || '').toLowerCase().includes(q))
})

function scrollBottom() {
  nextTick(() => {
    if (follow.value && feedRef.value) feedRef.value.scrollTop = feedRef.value.scrollHeight
  })
}

function saveReadingPrefs() {
  localStorage.setItem('xm_bg_dim', String(bgDim.value))
  localStorage.setItem('xm_font_size', String(fontSize.value))
}

function formatTextChunk(seg: string): string {
  // Lightweight Markdown for plain-text segments outside raw HTML tags
  let s = seg.replace(/\r\n/g, '\n').replace(/\n{3,}/g, '\n\n')
  // Markdown images: ![alt](url)
  s = s.replace(/!\[([^\]]*)\]\((https?:\/\/[^\s)]+|\/[^\s)]+)\)/g, (_m, alt, url) => {
    const safeAlt = String(alt || '插图').replace(/"/g, '&quot;')
    return `<img class="xm-md-img" src="${url}" alt="${safeAlt}" loading="lazy" />`
  })
  // Headings: ## / ### Title
  s = s.replace(/^[ \t]*#{2,4}[ \t]+(.+)$/gm, '<div class="xm-md-h">$1</div>')
  // Horizontal rules: --- or ***
  s = s.replace(/^[ \t]*(?:---+|===+|\*\*\*+)[ \t]*$/gm, '<hr class="xm-md-hr" />')
  // Blockquotes: group consecutive `> ...` lines cleanly without raw `>` noise
  s = s.replace(/(?:^[ \t]*(?:>[ \t]*)+.*(?:\n|$))+/gm, (block) => {
    const inner = block
      .split('\n')
      .map((line) => line.replace(/^[ \t]*(?:>[ \t]*)+/, '').trimEnd())
      .filter((line, idx, arr) => line.length > 0 || (idx > 0 && idx < arr.length - 1))
      .join('\n')
      .trim()
    return inner ? `<blockquote class="xm-md-quote">${inner}</blockquote>\n` : ''
  })
  // Inline code `...`
  s = s.replace(/`([^`\n]+?)`/g, '<code class="xm-md-code">$1</code>')
  // Bold **...**
  s = s.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>')
  // Italic action *...*
  s = s.replace(/(^|[^\w*])\*([^*\n]+?)\*(?!\*)/g, '$1<em class="xm-md-act">$2</em>')
  return s
}

function renderAiHtml(raw?: string): string {
  const charName = card.value?.title || '角色'
  const userName = session.value?.opening_payload_json?.player_name || appStore.user?.nickname || '旅人'
  const mods: string[] = Array.isArray(session.value?.enabled_mod_ids) ? session.value.enabled_mod_ids : []
  const hideThink = !mods.some(x => x.startsWith('regex:')) || mods.includes('regex:hide_think')
  // Keep author code and attributes intact, including quoted > signs in inline handlers.
  const blocks = /(<script\b[\s\S]*?<\/script\s*>|<style\b[\s\S]*?<\/style\s*>|<!--[\s\S]*?-->|<think>[\s\S]*?<\/think>)/gi
  const tags = /(<[!/?a-z](?:[^"'<>]|"[^"]*"|'[^']*')*>)/gi
  const source=storyMacros(cleanFences(String(raw || '').trim()))
  if(/^(?:<!doctype|<html|<head)\b/i.test(source)) return source
  return source.split(blocks).map((block, i) => {
    if (i % 2) return hideThink && /^<think>/i.test(block) ? '' : block
    return (hideThink ? visibleStory(block) : block).replace(/\{\{\s*char\s*\}\}/gi, () => charName)
      .replace(/\{\{\s*user\s*\}\}/gi, () => userName)
      .replace(/<\/details>\s+(?=<details\b)/gi, '</details>')
      .split(tags).map((part, j) => j % 2 ? part : formatTextChunk(part)).join('')
  }).join('')
}

function copyTurn(t: any) {
  const txt = String(t.raw_content || t.narrative_text || t.content || '')
  navigator.clipboard?.writeText(txt).then(() => showToast('已复制这条消息')).catch(() => showToast('复制失败'))
}

async function toggleBookmark(t: any) {
  if (!session.value) return
  try {
    const next = !t.is_bookmarked
    await api.patchTurn(session.value.id, t.id, { is_bookmarked: next })
    t.is_bookmarked = next
    showToast(next ? '已收藏到故事档案' : '已取消收藏')
  } catch (e: any) {
    showToast('操作失败：' + e.message)
  }
}

async function loadChat() {
  if (!sessionId.value) return
  clearMemTimers()
  loading.value = true
  try {
    const s = await api.getSession(sessionId.value)
    if(s.id!==sessionId.value)return
    if(s.view_mode==='theater'){await router.replace(sessionPath(s));return}
    session.value = s
    if(isLiteSession(s) && rightTab.value === "memory") rightTab.value = "worldbook"
    lastUsage.value={input:0,cached:0,output:0,stardust:0}
    selectedModel.value = s.model_key || chatModels.value[0]?.model_key || ''
    const [c, t, mem, wb] = await Promise.all([
      api.getCard(s.card_id).catch(() => null),
      api.listTurns(s.id, s.active_branch_id, { limit: PAGE_SIZE }),
      isLiteSession(s) ? null : api.fetchMemory(s.id, s.active_branch_id).catch(() => null),
      api.getWorldbook(s.card_id).catch(() => ({ items: [] })),
    ])
    if (s.id !== sessionId.value || session.value?.active_branch_id !== s.active_branch_id) return
    card.value = c
    applyTurnsPage(t)
    memoryData.value = mem
    if (['pending','retry'].includes(extractionStatus.value)) scheduleMemoryRefresh()
    worldbookItems.value = wb?.items || []
    loading.value=false
    await restore()
    const first=sessionStorage.getItem('xm_first_'+s.id)
    if(first){
      sessionStorage.removeItem('xm_first_'+s.id)
      inputText.value=first
      await sendMessage()
    }
  } catch (e: any) {
    showToast('加载会话失败：' + e.message)
  } finally {
    loading.value = false
  }
}

// A dropped SSE connection can race the DB commit. Reconcile by server ID,
// never by repeated message text, and never POST again on a transport error.
async function reconcileLite(sendingScope:string, id?:string, revision?:number) {
  const s=session.value
  if (!s || !isLiteSession(s) || sendingScope!==scope.value) return false
  try {
    const page=await api.listTurns(s.id,s.active_branch_id,{
      limit:Math.min(200,Math.max(PAGE_SIZE,turns.value.length+2))
    })
    if(sendingScope!==scope.value) return false
    applyTurnsPage(page)
    const found=page.items.find((t:any)=>t.id===id && t.role==='assistant')
    if (!found || (revision!=null && found.revision!==revision)) return false
    syncSession(true)
    void refreshUserAndWallet().catch(()=>{})
    return true
  } catch { return false }
}

async function sendMessage(overrideText?: string, stage_action?: Record<string, unknown>,isolated=false,context='') {
  const text = (overrideText ?? inputText.value).trim()
  if (!text || !session.value || streaming.value || loading.value) return
  cardHint.value=''
  const sendingScope=scope.value
  const previousId=turns.value.at(-1)?.id
  const previousRevision=turns.value.at(-1)?.revision
  let pendingReply:string|undefined
  let waitingTimer:number|undefined
  function trackIdle() {
    window.clearTimeout(waitingTimer)
    waitingTimer=window.setTimeout(()=>{
      if(streaming.value && scope.value===sendingScope)
        showToast('模型响应较慢，可以继续等待，或停止后检查最新消息。')
    },45000)
  }
  trackIdle()
  if(!overrideText)storeDraft()
  follow.value=true

  turns.value.push({ id: 'tmp_u_' + Date.now(), role: 'user', raw_content: text, turn_index: turns.value.length + 1 })
  streaming.value = true
  streamingText.value = ''
  liveScene.value={marks:[]}
  streamSaved.value=false
  startStreamTicker()
  abortCtrl.value = new AbortController()
  scrollBottom()

  try {
    if (selectedModel.value && selectedModel.value !== session.value.model_key) {
      await api.patchSession(session.value.id, { model_key: selectedModel.value })
      if (scope.value !== sendingScope) return
      session.value.model_key = selectedModel.value
    }
    const onTextChunk = (d: any) => {
      if (scope.value !== sendingScope) return
      if (!streamingText.value) {
        streamStage.value = 'writing'
        stopStreamTicker()
      }
      if(d.inline)liveScene.value.marks.push(d.inline)
      streamingText.value += d.text || d.delta || ''
      scrollBottom()
    }
    const onPreflight = (pf: any) => {
      if (pf?.phase==='skipped_timeout'||pf?.phase==='skipped_error') showToast('预检未完成，已沿用本轮检查规则')
      if (pf?.phase === 'running') streamStage.value = 'preflight'
      else if (!streamingText.value) streamStage.value = 'thinking'
    }
    const onUsage = (u: any) => {
      lastUsage.value = {
        input: u.input_tokens || 0,
        cached: u.cached_input_tokens || 0,
        output: u.output_tokens || 0,
        stardust: Number(u.stardust_cost ?? u.stardust_charged ?? 0),
      }
    }
    await streamSse(
      `/api/v1/sessions/${session.value.id}/chat/stream`,
      { branch_id: session.value.active_branch_id, content: text, stage_action, ...cardContext(sendingScope,context,session.value.core_v2_trial || isLiteSession(session.value) ? worldbookItems.value : undefined), ...(isLiteSession(session.value) ? {core_protocol:3,expected_head_id:previousId ?? null,expected_head_revision:previousRevision} : {}), isolated_generation:isolated },
      {
        signal: abortCtrl.value.signal,
        onEvent: trackIdle,
        turn_started: (d:any)=>{
          pendingReply=d.assistant_turn_id
          if(scope.value===sendingScope)reportedWindow.value=Number(d.context_budget?.limit)||0
        },
        generation_retry: retryGeneration,
        preflight_status: onPreflight,
        inline_end: (record:Snapshot)=>{liveScene.value=record},
        text_delta: onTextChunk,
        delta: onTextChunk,
        usage_settled: onUsage,
        usage: onUsage,
        error: (err: any) => showToast('模型响应暂时异常，请稍后重试' + (err?.message ? '：' + err.message : '')),
      },
    )
    if(sendingScope!==scope.value)return
    const t = await api.listTurns(session.value.id, session.value.active_branch_id, {
      limit: Math.min(200, Math.max(PAGE_SIZE, turns.value.length + 2)),
    })
    if(sendingScope!==scope.value)return
    // Once the replacement frame is laid out, keep the beginning of a long reply
    // in view. Never interrupt a reader who has already scrolled into history.
    const wasFollowing=follow.value
    applyTurnsPage(t)
    if(liveScene.value.marks.length)streamSaved.value=true
    if(wasFollowing && t.items.at(-1)?.role==='assistant') {
      const lastId=t.items.at(-1).id
      const pinStart=()=>{
        const feed=feedRef.value
        if(!feed || !follow.value || turns.value.at(-1)?.id!==lastId || sendingScope!==scope.value)return
        const row=feed.querySelector<HTMLElement>('.xm-msg-row:last-child')
        if(!row || row.offsetHeight<feed.clientHeight-28)return
        follow.value=false
        feed.scrollTop+=row.getBoundingClientRect().top-feed.getBoundingClientRect().top-18
        remember()
      }
      window.setTimeout(pinStart,400)
      window.setTimeout(pinStart,1200)
    }
    syncSession(true)
    await refreshUserAndWallet()
    if(sendingScope===scope.value&&!overrideText&&inputText.value.trim()===text) inputText.value=''
    scheduleMemoryRefresh()
    const last=t.items.at(-1)
    if(last && last.id!==previousId && last.role==='assistant')return last
  } catch (e: any) {
    if(sendingScope!==scope.value)return
    turns.value=turns.value.filter(t=>!String(t.id).startsWith('tmp_'))
    if(await reconcileLite(sendingScope,pendingReply)){
      if(!overrideText && inputText.value.trim()===text)inputText.value=''
      showToast('回复已保存，已恢复最新对话')
      return turns.value.find(t=>t.id===pendingReply)
    }
    if(sendingScope!==scope.value)return
    if(overrideText && !inputText.value)inputText.value=text
    if (e.name !== 'AbortError') showToast('发送失败，原文已保留 · ' + e.message)
  } finally {
    window.clearTimeout(waitingTimer)
    stopStreamTicker()
    streaming.value = false
    streamingText.value = ''
    abortCtrl.value = null
    scrollBottom()
  }
}

function stopStream() {
  abortCtrl.value?.abort()
}

const editBusy=ref(false)
const editKey=(id:string)=>'xm_draft_edit_'+scope.value+'_'+id
function openEdit(turn:any){
  const source=turn.raw_content||turn.narrative_text||''
  let saved=null
  try{saved=localStorage.getItem(editKey(turn.id))}catch{}
  editModal.value={turn,text:saved??source}
  if(saved!==null && saved!==source)showToast('已恢复编辑草稿，请核对后再保存')
}
watch(()=>editModal.value?.text,value=>{
  if(!editModal.value||value===undefined)return
  try{localStorage.setItem(editKey(editModal.value.turn.id), value)}catch{showToast('编辑草稿未保存，本机空间不足')}
},{flush:'sync'})
function closeEdit(discard=false){
 if(editBusy.value)return
 if(discard && editModal.value)localStorage.removeItem(editKey(editModal.value.turn.id))
 editModal.value=null
}
async function confirmEdit() {
  if (!editModal.value || !session.value) return
  const { turn, text } = editModal.value
  if (!text.trim() || editBusy.value) return
  editBusy.value=true
  const key=editKey(turn.id)
  try {
    const editScope=scope.value
    await api.patchTurn(session.value.id, turn.id, { raw_content: text, expected_revision:turn.revision, branch_id:session.value.active_branch_id })
    if(scope.value!==editScope)return
    const updated=await api.listTurns(session.value.id,session.value.active_branch_id,{limit:Math.min(200,Math.max(PAGE_SIZE,turns.value.length))})
    if(scope.value!==editScope)return
    // A shared ancestor edit may change several turn IDs and revisions.
    applyTurnsPage(updated)
    editModal.value = null
    localStorage.removeItem(key)
    showToast('已保存修改')
  } catch (e: any) {
    showToast('编辑失败：' + e.message)
  } finally {editBusy.value=false}
}

async function confirmRewrite() {
  if (!rewriteModal.value || !session.value || streaming.value) return
  const { turn, instruction } = rewriteModal.value
  const sendingScope=scope.value
  rewriteModal.value = null
  streaming.value = true
  streamingText.value = ''
  liveScene.value={marks:[]}
  streamSaved.value=false
  abortCtrl.value=new AbortController()
  startStreamTicker()
  try {
    const onTextChunk = (d: any) => {
      if (scope.value !== sendingScope) return
      if (!streamingText.value) {
        streamStage.value = 'writing'
        stopStreamTicker()
      }
      if(d.inline)liveScene.value.marks.push(d.inline)
      streamingText.value += d.text || d.delta || ''
      scrollBottom()
    }
    const onPreflight = (pf: any) => {
      if (pf?.phase==='skipped_timeout'||pf?.phase==='skipped_error') showToast('预检未完成，已沿用本轮检查规则')
      if (pf?.phase === 'running') streamStage.value = 'preflight'
      else if (!streamingText.value) streamStage.value = 'thinking'
    }
    await streamSse(
      `/api/v1/sessions/${session.value.id}/turns/${turn.id}/rewrite/stream`,
      { instruction, ...(isLiteSession(session.value)
          ? {core_protocol:3, expected_revision:turn.revision, branch_id:session.value.active_branch_id}
          : session.value.core_v2_trial ? {core_protocol:2} : {}) },
      {
        signal:abortCtrl.value.signal,
        generation_retry: retryGeneration,
        preflight_status: onPreflight,
        inline_end: (record:Snapshot)=>{liveScene.value=record},
        text_delta: onTextChunk,
        delta: onTextChunk,
      },
    )
    if (sendingScope !== scope.value) return
    const t = await api.listTurns(session.value.id, session.value.active_branch_id, {
      limit: Math.min(200, Math.max(PAGE_SIZE, turns.value.length + 2)),
    })
    if (sendingScope !== scope.value) return
    // Once the replacement frame is laid out, keep the beginning of a long reply
    // in view. Never interrupt a reader who has already scrolled into history.
    const wasFollowing=follow.value
    applyTurnsPage(t)
    if(liveScene.value.marks.length)streamSaved.value=true
    if(wasFollowing && t.items.at(-1)?.role==='assistant') {
      const lastId=t.items.at(-1).id
      const pinStart=()=>{
        const feed=feedRef.value
        if(!feed || !follow.value || turns.value.at(-1)?.id!==lastId || sendingScope!==scope.value)return
        const row=feed.querySelector<HTMLElement>('.xm-msg-row:last-child')
        if(!row || row.offsetHeight<feed.clientHeight-28)return
        follow.value=false
        feed.scrollTop+=row.getBoundingClientRect().top-feed.getBoundingClientRect().top-18
        remember()
      }
      window.setTimeout(pinStart,400)
      window.setTimeout(pinStart,1200)
    }
    syncSession(true)
    await refreshUserAndWallet()
    scheduleMemoryRefresh()
    showToast('已重写这条回复')
  } catch (e: any) {
    if(await reconcileLite(sendingScope,turn.id,turn.revision+1)){
      showToast('回复已更新，已恢复最新对话')
    } else if (sendingScope===scope.value && e.name!=='AbortError') {
      showToast('重写失败：' + e.message)
    }
  } finally {
    stopStreamTicker()
    streaming.value = false
    streamingText.value = ''
  }
}

async function confirmFork() {
  if (!forkModal.value || !session.value) return
  const { turn, name } = forkModal.value
  const finalName = name.trim() || `分支 · 第 ${turn.turn_index} 条`
  try {
    const br = await api.forkBranch(session.value.id, finalName, turn.id)
    await api.activateBranch(session.value.id, br.id)
    await onBranchSwitched(br.id)
    forkModal.value = null
    showToast(`已切换至平行分支《${finalName}》`)
  } catch (e: any) {
    showToast('创建分支失败：' + e.message)
  }
}

async function confirmDelete() {
  if (!deleteModal.value || !session.value || deleteBusy.value) return
  const turn = deleteModal.value
  const wasOpening = Boolean(deleteImpact.value?.isOpening)
  const targetCardId = card.value?.id || session.value.card_id
  deleteBusy.value = true
  try {
    const res = await api.deleteTurn(session.value.id, turn.id, session.value.active_branch_id)
    const t = await api.listTurns(session.value.id, session.value.active_branch_id, {
      limit: Math.min(200, Math.max(PAGE_SIZE, turns.value.length)),
    })
    applyTurnsPage(t)
    await Promise.all([refreshMemorySilent(false), refreshSessions()])
    deleteModal.value = null
    if (wasOpening || turns.value.length === 0) {
      showToast('已清空当前开局，请重新选择或设定开场')
      router.push(targetCardId ? `/card/${targetCardId}` : '/')
      return
    }
    const delCnt = Number(res?.affected_count || res?.deleted_turn_ids?.length || 1)
    const mc = res?.memory_cleanup || {}
    const memTouched = Number(mc.l2_retracted || 0) + Number(mc.l2_restored || 0) + Number(mc.l3_abandoned || 0) + Number(mc.l3_restored || 0)
    showToast(
      memTouched > 0
        ? `已删除 ${delCnt} 条对话，并同步回滚 ${memTouched} 条记忆与伏笔`
        : `已删除 ${delCnt} 条对话，记忆状态已同步更新`,
    )
  } catch (e: any) {
    showToast('删除失败，请稍后重试' + (e?.message ? '：' + e.message : ''))
  } finally {
    deleteBusy.value = false
  }
}

async function handleSessionAction(mode: 'archive' | 'delete') {
  const target = sessionActionModal.value
  if (!target || sessionActionBusy.value) return
  sessionActionBusy.value = true
  try {
    if (mode === 'archive') {
      await api.patchSession(target.id, { is_archived: true })
      showToast(`已归档《${target.title}》`)
    } else {
      await api.deleteSession(target.id)
      showToast(`已永久删除《${target.title}》`)
    }
    sessionActionModal.value = null
    await refreshSessions()
  } catch (e: any) {
    showToast((mode === 'archive' ? '归档' : '删除') + '失败：' + e.message)
  } finally {
    sessionActionBusy.value = false
  }
}

const cgBusy=ref(false)
async function freezeCg(turn: any) {
  if(cgBusy.value)return
  cgBusy.value=true
  try {
    const opts=await api.studioOptions()
    if(!opts.enabled)return showToast('当前未启用生图服务，未扣费')
    if(!await ask('定格此幕','为这一幕生成 CG？消耗 '+opts.cg_cost+' 星尘，结果保存在故事档案。','生成 CG'))return
    const job=await api.freezeCg(session.value.id, turn.id)
    showToast(job.status==='succeeded'?'定格完成 · 前往故事档案查看':job.status==='failed'?'定格失败，请检查余额与任务记录':'生成中，可在故事档案查看')
  } catch (e: any) {
    showToast('定格 CG 失败：' + e.message)
  } finally {cgBusy.value=false}
}

async function openInspector(tab: 'worldbook' | 'memory' | 'settings') {
  if (rightOpen.value && rightTab.value === tab) {
    rightOpen.value = false
    return
  }
  rightTab.value = tab
  fitSidebars()
  rightOpen.value = true
  try {
    const cid = card.value?.id || session.value?.card_id
    if (tab === 'memory' && session.value) {
      memoryData.value = await api.fetchMemory(session.value.id, session.value.active_branch_id)
    } else if (tab === 'worldbook' && cid) {
      const r = await api.getWorldbook(cid)
      // Reusing the current snapshot avoids serializing a whole book into every
      // iframe again when the reader simply opens the parallel inspector.
      if(cid===(card.value?.id||session.value?.card_id) &&
        JSON.stringify(worldbookItems.value)!==JSON.stringify(r.items||[]))worldbookItems.value=r.items||[]
    } else if (tab === 'settings' && cid) {
      const r = await api.getCardMods(cid)
      cardMods.value = r.items || []
    }
  } catch (e: any) {
    showToast('加载失败：' + e.message)
  }
}

async function openStarMap() {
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
  abortCtrl.value?.abort()
  cardHint.value=''
  remember()
  clearMemTimers()
  loading.value = true
  editModal.value = null
  rewriteModal.value = null
  bookTurns.value = []
  turns.value = []
  memoryData.value = null
  session.value.active_branch_id = branchId
  const target = scope.value
  inputText.value = localStorage.getItem('xm_draft_'+target) || ''
  try {
    const t = await api.listTurns(session.value.id, branchId, { limit: PAGE_SIZE })
    if (scope.value !== target) return
    applyTurnsPage(t)
    loading.value = false
    await restore()
    if (scope.value === target) await refreshMemorySilent(false)
  } catch {
    if (scope.value === target) {
      showToast('分支读取失败，正在重新同步')
      await loadChat()
    }
  }
}

async function addWorldbook() {
  const cid = card.value?.id || session.value?.card_id
  if (!cid || !newWbKey.value.trim() || !newWbContent.value.trim()) return
  try {
    await api.createWorldbookEntry(cid, {
      title: newWbKey.value.trim(),
      keywords: [newWbKey.value.trim()],
      content: newWbContent.value.trim(),
    })
    newWbKey.value = ''
    newWbContent.value = ''
    const r = await api.getWorldbook(cid)
    worldbookItems.value = r.items || []
    showToast('世界书条目已保存')
  } catch (e: any) {
    showToast('新增世界书失败：' + e.message)
  }
}

function onKeyDown(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  if (deleteModal.value && !deleteBusy.value) { deleteModal.value = null; return }
  if (forkModal.value) { forkModal.value = null; return }
  if (rewriteModal.value) { rewriteModal.value = null; return }
  if (sessionActionModal.value && !sessionActionBusy.value) { sessionActionModal.value = null; return }
  if (modelModalOpen.value) { modelModalOpen.value = false; return }
  if (editModal.value && !editBusy.value) { closeEdit(false); return }
}

onMounted(() => {
  loadChat()
  window.addEventListener('keydown', onKeyDown)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeyDown)
  compact.removeEventListener('change',fitSidebars)
  abortCtrl.value?.abort()
  stopStreamTicker()
  clearMemTimers()
})

</script>

<template>
  <div
    class="xm-chat-shell"
    :class="{ 'left-off': leftCollapsed, 'right-on': rightOpen }"
    :style="{
      '--bg-dim': (bgDim / 100).toFixed(2),
      backgroundImage: `url(${resolveScene(card)})`,
    }"
  >
    <div class="xm-chat-scrim"></div>
    <ThemeAmbientCanvas />

    <!-- 1:1 Web5 Top Commercial Chat Header (matching orig_05_chat.png) -->
    <header class="xm-chat-top">
      <button class="chat-brand-btn" @click="router.push('/stories')">
        <span style="font-size: 18px">‹</span>
        <b style="font-size: 17px; letter-spacing: 1px">星梦</b>
      </button>
      <div class="chat-top-title">
        <b>{{ card?.title || session?.title || '沉浸式对话' }}</b>
        <span>|</span>
        <span>{{ session?.core_lite_trial ? '极简试演' : '私聊' }} · {{ totalTurnsCount }} 条</span>
      </div>
      <div class="push flex" style="gap: 8px; align-items: center">
        <div class="chat-ctx-pill" :title="lastUsage.input ? '上次输入 '+lastUsage.input+' Token，缓存命中 '+lastUsage.cached+' Token（'+Math.round(100*lastUsage.cached/lastUsage.input)+'%）' : '按当前存档的消息估算，实际用量以模型返回为准'">
          <span>{{lastUsage.input?'上次输入':'上下文估算'}}</span>
          <b>{{ (ctxUsed / 1024).toFixed(1) }}K / {{ Math.round(ctxMax / 1024) }}K</b>
          <div class="chat-ctx-bar"><i :style="{ width: Math.max(4, ctxPct) + '%' }"></i></div>
        </div>
        <button class="chat-top-pill" @click="openStarMap">星轨图</button>
        <button class="chat-top-pill" @click="openStoryBook">成书</button>
        <button v-if="card" class="chat-top-pill" @click="router.push(`/card/${card.id}`)">+ 新开档</button>
        <button class="chat-top-pill" @click="toggleTheme">
          {{ appStore.theme === 'sakura' ? '✿ 樱梦' : appStore.theme === 'light' ? '☀ 晨光' : '☾ 星夜' }}
        </button>
        <button class="chat-top-link" @click="router.push(`/archive/${sessionId}`)">故事档案</button>
        <button class="chat-icon-btn" title="切换左侧栏" aria-label="会话列表" :aria-expanded="!leftCollapsed" @click="toggleSessions">◫</button>
      </div>
    </header>

    <!-- 3-Column Locked Viewport Workspace -->
    <div class="xm-chat-workspace">
      <!-- Left Workspace Sidebar (1:1 orig_05_chat.png) -->
      <aside class="xm-chat-left" :inert="leftCollapsed">
        <div class="ls-head">
          <div class="ls-av photo" :style="coverStyle(card)"></div>
          <div class="ls-meta">
            <b>{{ card?.title || '角色' }}</b>
            <small>{{ card?.subtitle || genreLabel(card?.card_genre) || '星梦角色卡' }}</small>
          </div>
          <button class="ls-collapse" title="收起侧栏" @click="leftCollapsed = true">‹</button>
        </div>

        <button v-if="card" class="ls-new flex" @click="router.push(`/card/${card.id}`)">
          ＋ 新建平行存档
        </button>

        <div class="ls-sec-head">
          <span>本卡会话与分支</span>
          <span>{{ siblingSessions.length }}</span>
        </div>

        <div class="ls-search">
          <input v-model="sessQuery" placeholder="筛选本卡存档…" />
        </div>

        <div class="branch-list">
          <div
            v-for="s in siblingSessions"
            :key="s.id"
            :class="['branch-row', s.id === sessionId ? 'on' : '']"
          >
            <button
              :class="['branch-item', s.id === sessionId ? 'on' : '']"
              @click="router.push(sessionPath(s))"
            >
              <span class="branch-title">{{ s.title }}</span>
              <span class="branch-meta">
                <em class="branch-turns">{{ s.id === sessionId ? totalTurnsCount : (s.turn_count ?? 0) }}条</em>
                <small>{{ s.id === sessionId ? '当前' : '切换' }}</small>
              </span>
            </button>
            <button
              v-if="s.id !== sessionId"
              class="branch-del-btn"
              title="归档或删除此存档"
              aria-label="归档或删除此存档"
              @click.stop="sessionActionModal = s"
            >
              ✕
            </button>
          </div>
        </div>

        <div class="ls-nav">
          <button class="ls-link flex" @click="openStarMap">✦ 星轨分叉图</button>
          <button class="ls-link flex" @click="openStoryBook">▤ 星梦成书 · 导出排版</button>
          <button v-if="card" class="ls-link flex" @click="router.push(`/card/${card.id}`)">◫ 回到开局设定</button>
          <button v-if="!isLiteSession(session)" :class="['ls-link flex', memJustUpdated ? 'mem-updated-pulse' : '']" @click="openInspector('memory')">
            <span>✧ 记忆与伏笔 ({{ totalMemoryCount }})</span>
            <i v-if="memJustUpdated" class="mem-fresh-dot" title="刚刚自动更新"></i>
          </button>
          <button class="ls-link flex" @click="router.push(`/archive/${sessionId}`)">◇ 故事档案与收藏</button>
        </div>

        <div class="ls-foot">
          <div class="ls-prog">
            <span :title="card?.subtitle || card?.title">{{ card?.subtitle || card?.title || '当前进度' }}</span>
            <span>{{ totalTurnsCount }} 条消息</span>
          </div>
          <div class="ls-track"><div class="ls-fill" :style="{ width: Math.max(8, ctxPct) + '%' }"></div></div>
        </div>
      </aside>

      <!-- Center Reading & Composer Stage (1:1 orig_05_chat.png) -->
      <section class="xm-chat-main">
        <button class="xm-history" v-if="hasMoreHistory" :disabled="historyBusy" @click="moreHistory">
          {{ historyBusy ? '正在加载更早的对话…' : `查看更早的对话 ↑（还有 ${Math.max(0, totalTurnsCount - turns.length)} 条）` }}
        </button>
        <div ref="feedRef" @scroll.passive="remember" class="xm-chat-feed" :class="{contrast}" :style="{ fontSize: fontSize + 'px' }">
          <div v-if="loading" style="opacity: 0.65; text-align: center; padding: 48px">正在加载云端对话记录…</div>

          <div
            v-for="t in visibleTurns"
            :key="t.id"
            :data-turn-id="t.id"
            :class="['xm-msg-row', t.role === 'user' ? 'row-user' : 'row-ai']"
          >
            <!-- AI Avatar outside left -->
            <div v-if="t.role !== 'user'" class="xm-msg-av photo" :style="coverStyle(card)"></div>

            <article :class="['xm-turn', t.role === 'user' ? 'is-user' : 'is-ai', {'xm-player-panel':hasPlayerPanel(t)}]">
              <div v-if="t.role !== 'user'" class="xm-turn-head">
                <div class="flex" style="gap: 8px; align-items: baseline">
                  <b style="color: #ffdcaa; font-size: 14.5px">{{ card?.title || 'AI' }}</b>
                  <small style="opacity: 0.55">/ {{ String(t.turn_index || 1).padStart(2, '0') }}</small>
                </div>
                <div class="xm-turn-head-icons" v-if="t.id && !String(t.id).startsWith('tmp_')">
                  <button v-if="t.role==='assistant'" title="重写 · 留空可用原输入重试" @click="rewriteModal = { turn: t, instruction: '' }">↩</button>
                  <button title="复制" @click="copyTurn(t)">❐</button>
                  <button :title="t.is_bookmarked ? '已收藏' : '收藏片段'" :style="{ color: t.is_bookmarked ? '#ffdcaa' : undefined }" @click="toggleBookmark(t)">
                    {{ t.is_bookmarked ? '★' : '☆' }}
                  </button>
                </div>
              </div>

              <div v-if="t.role!=='user' && pending && rendered[t.id]===undefined" role="status" class="xm-turn-body">正在排版…</div>
              <StoryFlow v-else-if="hasScene(t)" :key="t.id+'_'+t.revision" :text="t.raw_content" :record="t.inline"
                @preview="cardImage" @fill="fillFromCard">
                <template #default="{text:block}">
                  <ReplyFrame :greetings="t.turn_index===1?greetings:undefined" @swipe="chooseOpening" :regexes="cardRegexes" :scripts="scripts" v-if="/<[\w!]|!\[|\*[^*\n]+\*|\{\{\s*(?:char|user)\s*\}\}/i.test(block)"
                    :key="scope+'_'+t.id+'_'+t.revision" :scope="scope" :host="stHost" :state="t.stat_data" :generate="generateFromCard"
                    :user-name="session?.opening_payload_json?.player_name || appStore.user?.nickname" :char-name="card?.title" @prompt="promptFromCard"
                    :html="renderAiHtml(block)" :raw="t.raw_content || t.content" :index="t.turn_index - 1" :worldbook="worldbookItems" @fill="fillFromCard" :size="fontSize" :theme="appStore.theme"
                    @replace="showCardPage(t,$event)" @resize="scrollBottom" @send="cardSend" @preview="cardImage" @copy="cardCopy" @stage="cardStage"/>
                  <template v-else>{{block}}</template>
                </template>
              </StoryFlow>
              <template v-else v-for="(block,i) in replyBlocks(t)" :key="i">
              <ReplyFrame :greetings="t.turn_index===1?greetings:undefined" @swipe="chooseOpening" :regexes="cardRegexes" :scripts="scripts" v-if="(t.role!=='user' || hasPlayerPanel(t)) && /<[\w!]|!\[|\*[^*\n]+\*|\{\{\s*(?:char|user)\s*\}\}/i.test(block)"
                :key="scope+'_'+t.id+'_'+t.revision+'_'+i" :scope="scope" :host="stHost" :state="t.stat_data" :generate="generateFromCard"
                :user-name="session?.opening_payload_json?.player_name || appStore.user?.nickname" :char-name="card?.title" @prompt="promptFromCard"
                :html="renderAiHtml(block)" :raw="t.raw_content || t.content" :index="t.turn_index - 1" :worldbook="worldbookItems" @fill="fillFromCard" :size="fontSize" :theme="appStore.theme"
                @replace="showCardPage(t,$event)" @resize="scrollBottom" @send="cardSend" @preview="cardImage" @copy="cardCopy" @stage="cardStage"/>
              <div v-else class="xm-turn-body" style="white-space: pre-wrap">
                {{ block }}
              </div>
              </template>

              <div class="xm-turn-actions" v-if="t.id && !String(t.id).startsWith('tmp_')">
                <button @click="openEdit(t)">编辑</button>
                <button v-if="t.role === 'assistant'" title="用原输入重试，也可填写重写引导" @click="rewriteModal = { turn: t, instruction: '' }">重写</button>
                <button @click="forkModal = { turn: t, name: `分支 · 第 ${t.turn_index} 条` }">分支</button>
                <button v-if="t.role !== 'user'" :disabled="cgBusy" @click="freezeCg(t)">✦ CG</button>
                <button @click="deleteModal = t">删除</button>
              </div>
            </article>

            <!-- User Avatar outside right -->
            <div v-if="t.role === 'user'" class="xm-msg-av photo" style="background-image: url('/sky.png')"></div>
          </div>

          <div v-if="streaming && !streamSaved" class="xm-msg-row row-ai">
            <div class="xm-msg-av photo" :style="coverStyle(card)"></div>
            <article class="xm-turn is-ai">
              <div class="xm-turn-head">
                <b style="color: #ffdcaa">{{ card?.title || 'AI' }}</b>
                <small class="xm-stream-tag">{{ streamingText ? '流式生成中…' : '构思中…' }}</small>
              </div>
              <StoryFlow v-if="streamingText && liveScene.marks.length" :text="streamingText" :record="liveScene" live
                @preview="cardImage"><template #default="{text}">{{streamProse(text)}}</template></StoryFlow>
              <div v-else-if="streamingText && streamProse(streamingText).trim()" class="xm-turn-body"
                style="white-space:pre-wrap">{{streamProse(streamingText)}}</div>
              <div v-else class="xm-think-pulse" role="status" aria-live="polite">
                <span class="xm-think-dots" aria-hidden="true"><i></i><i></i><i></i></span>
                <span class="xm-think-text">{{ thinkingLabel }}</span>
              </div>
            </article>
          </div>
        </div>

        <!-- 1:1 Web5 Purified Glass Dock (matching orig_05_chat.png) -->
        <button class="xm-history" v-if="!follow && turns.length>1" @click="follow=true;scrollBottom()">回到最新消息 ↓</button>
        <div class="xm-chat-dock">
          <div class="dock-chips">
            <button class="dock-chip model-chip" @click="modelModalOpen = true"><i></i>{{ activeModelLabel }} ▾</button>
            <button v-if="card" class="dock-chip" @click="router.push(`/card/${card.id}`)">评论区</button>
            <button class="dock-chip" @click="modDrawerOpen = true">演出与 MOD</button>
            <span class="push" style="font-size: 12px; color: #9ab0d4">
              ✦ {{ Math.round(appStore.user?.wallet?.available_stardust || 0) }} 星尘
            </span>
          </div>
          <div v-if="cardHint" class="xm-card-hint">{{ cardHint }} <button @click="cardHint=''" aria-label="收起提示">×</button></div>
          <div class="xm-dock-input-row">
            <textarea rows="1" :readonly="streaming" aria-label="输入对话，Shift 加回车换行"
              v-model="inputText"
              :placeholder="`对 ${card?.title || '角色'} 说点什么…　Shift + Enter 换行`"
              @keydown="enter"
            />
            <button v-if="streaming" class="soft" @click="stopStream">停止</button>
            <button v-else class="xm-send-gold" :disabled="!inputText.trim()" @click="sendMessage()">➤ 发送</button>
          </div>
        </div>
      </section>

      <!-- Right 3-Tab Commercial Context Inspector -->
      <aside class="xm-chat-right" v-if="rightOpen">
        <div class="flex" style="justify-content: space-between; margin-bottom: 12px">
          <div class="seg-tabs" style="margin: 0">
            <button :class="rightTab === 'worldbook' ? 'on' : ''" @click="openInspector('worldbook')">世界书</button>
            <button v-if="!isLiteSession(session)" :class="rightTab === 'memory' ? 'on' : ''" @click="openInspector('memory')">记忆</button>
            <button :class="rightTab === 'settings' ? 'on' : ''" @click="openInspector('settings')">设置</button>
          </div>
          <button class="circle" aria-label="关闭侧栏" @click="rightOpen = false">✕</button>
        </div>

        <div v-if="rightTab === 'worldbook'" style="display: grid; gap: 10px">
          <input
            v-if="worldbookItems.length > 4"
            v-model="wbQuery"
            class="wb-input"
            :placeholder="`检索本卡 ${worldbookItems.length} 条世界书…`"
          />
          <details v-if="card?.author_id===appStore.user?.id" class="xm-wb-create"><summary>＋ 新增条目</summary>
          <input v-model="newWbKey" class="wb-input" placeholder="条目名称 / 触发关键词" />
          <textarea v-model="newWbContent" class="wb-input" rows="2" placeholder="世界书设定内容"></textarea>
          <button class="cta" @click="addWorldbook">保存条目</button></details><small v-else>作者设定 · 只读</small>
          <div v-for="w in filteredWorldbook.slice(0,worldbookLimit)" :key="w.id" class="wb-item-card">
            <div class="wb-item-head">
              <b>{{ w.title || w.name || (w.keywords || []).join(', ') || '世界书条目' }}</b>
              <span v-if="w.is_constant" class="wb-const-pill">常驻</span>
            </div>
            <div v-if="(w.keywords || []).length" class="wb-keys">{{ (w.keywords || []).slice(0, 4).join(' · ') }}</div>
            <div class="wb-body">{{ w.content }}</div>
          </div>
          <button v-if="filteredWorldbook.length>worldbookLimit" class="soft" @click="worldbookLimit+=24">
            加载更多条目 · {{ worldbookLimit }} / {{ filteredWorldbook.length }}
          </button>
          <p v-if="!filteredWorldbook.length" class="xm-book-empty">
            {{ worldbookItems.length ? '未找到匹配的世界书条目。' : '本卡暂无世界书条目。' }}
          </p>
        </div>

        <div v-else-if="rightTab === 'memory'" class="mem-inspector">
          <div class="mem-section">
            <div class="mem-section-head">
              <b>当前记忆</b>
              <span class="mem-count">{{ l2List.length }}</span>
            </div>
            <p v-if="['pending','retry'].includes(extractionStatus)" class="mem-sync" role="status">
              {{ extractionStatus === 'retry' ? '正在重试记忆整理' : '正在整理最新记忆' }} · 可继续聊天
            </p>
            <p v-else-if="['failed','queue_unavailable'].includes(extractionStatus)" class="mem-sync" role="status">本轮记忆未更新，聊天原文已保存</p>
            <div v-if="visibleL2.length" class="mem-card-list">
              <div v-for="f in visibleL2" :key="f.id" class="mem-item-card">
                <div class="mem-item-top">
                  <span :class="['mem-tag', 'tone-' + factBadge(f.fact_type).tone]">{{ factBadge(f.fact_type).label }}</span>
                  <span v-if="f.importance >= 4" class="mem-imp">关键</span>
                </div>
                <div class="mem-item-text">{{ f.text || f.fact_text || f.content }}</div>
              </div>
            </div>
            <p v-else-if="!['pending','retry','failed','queue_unavailable'].includes(extractionStatus)" class="mem-empty">暂无已提取记忆事实</p>
            <button v-if="l2List.length > 4" class="mem-more-btn" @click="showAllL2 = !showAllL2">
              {{ showAllL2 ? '收起记忆' : `展开全部 ${l2List.length} 条记忆 ▾` }}
            </button>
          </div>

          <div class="mem-section">
            <div class="mem-section-head">
              <b>未解伏笔</b>
              <span class="mem-count">{{ l3List.length }}</span>
            </div>
            <div v-if="visibleL3.length" class="mem-card-list">
              <div v-for="th in visibleL3" :key="th.id" class="mem-item-card">
                <div class="mem-item-top">
                  <span :class="['mem-tag', 'tone-' + threadStatusBadge(th.status).tone]">{{ threadStatusBadge(th.status).label }}</span>
                  <span class="mem-kind">{{ th.kind === 'agreement' ? '约定' : th.kind === 'mystery' ? '悬念' : '伏笔' }}</span>
                </div>
                <div class="mem-item-text">{{ th.one_liner || th.title }}</div>
              </div>
            </div>
            <p v-else class="mem-empty">暂无未结线索</p>
            <button v-if="l3List.length > 4" class="mem-more-btn" @click="showAllL3 = !showAllL3">
              {{ showAllL3 ? '收起伏笔' : `展开全部 ${l3List.length} 条伏笔 ▾` }}
            </button>
          </div>
        </div>

        <div v-else style="display: grid; gap: 14px">
          <div class="session12" style="padding: 14px">
            <b style="font-size: 13.5px">阅读沉浸调节</b>
            <label class="field" style="margin-top: 10px">
              背景暗度遮罩 ({{ bgDim }}%)
              <input v-model.number="bgDim" type="range" min="30" max="88" @input="saveReadingPrefs" />
            </label>
            <label class="field">
              正文字号 ({{ fontSize }}px)
              <input v-model.number="fontSize" type="range" min="13.5" max="19" step="0.5" @input="saveReadingPrefs" />
            </label>
          </div>

          <div class="session12" style="padding: 14px">
            <b style="font-size: 13.5px">本卡挂载 MOD ({{ cardMods.length }})</b>
            <div v-for="m in cardMods" :key="m.id" style="margin-top: 8px; font-size: 12.5px">
              <b>{{ m.name }}</b>
              <div style="opacity: 0.7">{{ m.mod_type }} · {{ m.is_default_enabled ? '默认启用' : '可选' }}</div>
            </div>
            <p v-if="!cardMods.length" style="opacity: 0.6; font-size: 12.5px; margin: 8px 0 0">暂无卡级专属 MOD。</p>
          </div>
        </div>
      </aside>
    </div>

    <!-- 1:1 Web5 Right Edge Floating Rail (matching orig_05_chat.png: 世界 / 记忆 / 设置) -->
    <div v-if="!rightOpen" class="xm-edge-rail">
      <button title="世界书" @click="openInspector('worldbook')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5Q17 3 12 6v14"/></svg><span>世界</span></button>
      <button v-if="!isLiteSession(session)" title="记忆透视" @click="openInspector('memory')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 3Q9 11 2 12q7 1 8 9 1-8 8-9-7-1-8-9ZM19 2v6m-3-3h6m-3 12v4m-2-2h4"/></svg><span>记忆</span></button>
      <button title="设置与 MOD" @click="openInspector('settings')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h4m6 0h8M3 17h8m6 0h4"/><circle cx="10" cy="7" r="3"/><circle cx="14" cy="17" r="3"/></svg><span>设置</span></button>
    </div>

    <!-- Signature Modals -->
    <StarMapModal
      :show="starMapOpen"
      :session="session"
      :card="card"
      :starmap="starmapData"
      :turns="bookTurns.length ? bookTurns : turns"
      @close="starMapOpen = false"
      @switched="onBranchSwitched"
    />
    <StoryBookModal
      :show="storyBookOpen"
      :session="session"
      :card="card"
      :turns="bookTurns.length ? bookTurns : turns"
      @close="storyBookOpen = false"
    />
    <CardModDrawer :show="modDrawerOpen" :card="card" :session="session" @close="modDrawerOpen = false" />

    <!-- Model Picker Modal -->
    <Teleport to="body">
      <dialog ref="previewDialog" class="xm-card-image" aria-label="角色卡图片预览" @click.self="previewDialog?.close()" @close="preview=undefined">
        <button aria-label="关闭图片" autofocus @click="previewDialog?.close()">✕</button>
        <template v-if="preview">
          <img :src="preview.url" :alt="preview.caption || '角色卡图片'" referrerpolicy="no-referrer" @error="showToast('图片加载失败')"/>
          <figcaption v-if="preview.caption">{{preview.caption}}</figcaption>
        </template>
      </dialog>
      <div v-if="modelModalOpen" class="xm-modal-mask" @click.self="modelModalOpen = false">
        <div class="xm-modal-box">
          <div class="flex dialoghead">
            <h2>切换对话模型</h2>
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
            <p v-if="!chatModels.length" style="opacity: 0.7; font-size: 13px">暂未获取可选模型，将使用系统默认模型。</p>
          </div>
        </div>
      </div>

      <!-- Styled Modals -->
      <div v-if="editModal" class="xm-modal-mask" @click.self="closeEdit()">
        <div class="xm-modal-box">
          <div class="flex dialoghead">
            <h2>编辑第 {{ editModal.turn.turn_index }} 条内容</h2>
            <button class="circle push" @click="closeEdit()">✕</button>
          </div>
          <textarea aria-label="编辑消息" :readonly="editBusy" v-model="editModal.text" rows="9"></textarea>
          <small>关闭窗口会在本机保留草稿。选择「放弃修改」可清除。</small>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="closeEdit(true)">放弃修改</button>
            <button class="cta" :disabled="editBusy || !editModal.text.trim()" @click="confirmEdit">{{editBusy?'保存中…':'保存修改'}}</button>
          </div>
        </div>
      </div>

      <div v-if="rewriteModal" class="xm-modal-mask" @click.self="rewriteModal = null">
        <div class="xm-modal-box">
          <div class="flex dialoghead">
            <h2>重写第 {{ rewriteModal.turn.turn_index }} 条回复</h2>
            <button class="circle push" @click="rewriteModal = null">✕</button>
          </div>
          <label class="field">
            重写引导（可选，留空直接重新生成）
            <textarea v-model="rewriteModal.instruction" rows="3" placeholder="例如：语气更克制一些，多描写她的微表情…"></textarea>
          </label>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="rewriteModal = null">取消</button>
            <button class="cta" @click="confirmRewrite">开始重写</button>
          </div>
        </div>
      </div>

      <div v-if="forkModal" class="xm-modal-mask" @click.self="forkModal = null">
        <div class="xm-modal-box">
          <div class="flex dialoghead">
            <h2>从第 {{ forkModal.turn.turn_index }} 条创建平行分支</h2>
            <button class="circle push" @click="forkModal = null">✕</button>
          </div>
          <label class="field">分支名称<input v-model="forkModal.name" /></label>
          <p style="font-size: 13px; opacity: 0.78">{{ isLiteSession(session) ? '从这条消息分叉，沿用之前的对话与角色卡变量。' : '将基于该回合的完整上下文、世界书与记忆创建独立星轨，互不影响。' }}</p>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="forkModal = null">取消</button>
            <button class="cta" @click="confirmFork">创建并切换</button>
          </div>
        </div>
      </div>

      <div v-if="deleteModal && deleteImpact" class="xm-modal-mask" role="dialog" aria-modal="true" @click.self="!deleteBusy && (deleteModal = null)">
        <div class="xm-modal-box" style="width: min(520px, 92vw)">
          <div class="flex dialoghead">
            <h2>
              {{
                deleteImpact.isOpening
                  ? '重新选择开局'
                  : deleteImpact.isHistorical
                    ? '删除历史对话提醒'
                    : deleteImpact.hasPairedAi
                      ? '删除本轮对话'
                      : `删除第 ${deleteModal.turn_index} 条`
              }}
            </h2>
            <button class="circle push" aria-label="关闭弹窗" :disabled="deleteBusy" @click="deleteModal = null">✕</button>
          </div>

          <template v-if="deleteImpact.isOpening">
            <div class="xm-del-warn">
              <strong>注意：你正在删除本存档的第一条开场白</strong>
              <p v-if="deleteImpact.affectedCount > 1">
                继续操作将清空当前分支的全部 <b>{{ deleteImpact.affectedCount }}</b> 条对话与对应记忆，并跳转回开局页重新选择或设定开场。
              </p>
              <p v-else>
                删除这条开场白后，将清空当前未开始的存档并返回开局页，方便你重新选择或自定义开场。
              </p>
            </div>
            <div v-if="deleteImpact.affectedCount > 1" class="xm-del-tip">
              <span>✦ 保留当前进度：</span>如果只是想体验另一种开场，建议直接「新开一个存档」，当前主线与记忆将完好保留。
            </div>
            <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 16px; flex-wrap: wrap">
              <button class="soft" :disabled="deleteBusy" @click="deleteModal = null">取消</button>
              <button v-if="deleteImpact.affectedCount > 1" class="soft xm-del-branch-btn" :disabled="deleteBusy" @click="goNewOpening">
                ✦ 新开一个存档
              </button>
              <button class="cta danger-cta" :disabled="deleteBusy" @click="confirmDelete">
                {{ deleteBusy ? '处理中…' : deleteImpact.affectedCount > 1 ? '清空并重选开局' : '确认并重选开局' }}
              </button>
            </div>
          </template>

          <template v-else-if="deleteImpact.isHistorical">
            <div class="xm-del-warn">
              <strong>注意：你正在删除历史记录（第 {{ deleteModal.turn_index }} 条）</strong>
              <p>
                为避免上下文断层与记忆混乱，删除此条将把后续共 <b>{{ deleteImpact.followingCount }}</b> 条对话（总计
                <b>{{ deleteImpact.affectedCount }}</b> 条{{ deleteImpact.hasPairedAi ? '，含对应的 AI 回复' : '' }}）一并删除，并自动回滚这些回合写入的所有记忆事实与伏笔。
              </p>
            </div>
            <div class="xm-del-tip">
              <span>✦ 推荐替代方案：</span>想保留当前主线、从这条回复换一种走向继续游玩？可直接使用「分支」功能，将在新分支中从此处续写，原存档与记忆完好无损。
            </div>
            <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 16px; flex-wrap: wrap">
              <button class="soft" :disabled="deleteBusy" @click="deleteModal = null">取消</button>
              <button class="soft xm-del-branch-btn" :disabled="deleteBusy" @click="switchDeleteToFork">
                ✦ 改用分支从此处继续
              </button>
              <button class="cta danger-cta" :disabled="deleteBusy" @click="confirmDelete">
                {{ deleteBusy ? '删除中…' : `一并删除（共 ${deleteImpact.affectedCount} 条）` }}
              </button>
            </div>
          </template>

          <template v-else>
            <p v-if="deleteImpact.hasPairedAi" style="font-size: 13.5px; line-height: 1.75; opacity: 0.9; margin: 4px 0 0">
              删除你发送的第 <b>{{ deleteModal.turn_index }}</b> 条消息时，对应的 AI 回复（第
              <b>{{ deleteImpact.pairedAiIndex }}</b> 条）也会一并删除，并自动回滚该轮写入的记忆事实与伏笔，避免对话错乱。
            </p>
            <p v-else style="font-size: 13.5px; line-height: 1.75; opacity: 0.9; margin: 4px 0 0">
              将删除第 <b>{{ deleteModal.turn_index }}</b> 条对话，并自动撤回或回滚该条已写入的记忆事实与伏笔。
            </p>
            <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 16px">
              <button class="soft" :disabled="deleteBusy" @click="deleteModal = null">取消</button>
              <button class="cta danger-cta" :disabled="deleteBusy" @click="confirmDelete">
                {{ deleteBusy ? '删除中…' : deleteImpact.affectedCount > 1 ? `确认删除（共 ${deleteImpact.affectedCount} 条）` : '确认删除' }}
              </button>
            </div>
          </template>
        </div>
      </div>

      <div v-if="sessionActionModal" class="xm-modal-mask" @click.self="sessionActionModal = null">
        <div class="xm-modal-box" style="width: min(440px, 92vw)">
          <div class="flex dialoghead">
            <h2>清理平行存档</h2>
            <button class="circle push" @click="sessionActionModal = null">✕</button>
          </div>
          <p style="font-size: 13.5px; opacity: 0.88; line-height: 1.6; margin: 0 0 8px">
            存档「<b>{{ sessionActionModal.title }}</b>」（{{ sessionActionModal.turn_count ?? 0 }} 条）
          </p>
          <p style="font-size: 12.5px; opacity: 0.68; line-height: 1.55; margin: 0">
            「归档隐藏」会从本卡侧栏移出但保留在故事手记；「永久删除」将彻底移除该存档及其记忆记录。
          </p>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 16px">
            <button class="soft" :disabled="sessionActionBusy" @click="sessionActionModal = null">取消</button>
            <button class="soft" :disabled="sessionActionBusy" @click="handleSessionAction('archive')">归档隐藏</button>
            <button class="cta danger-cta" :disabled="sessionActionBusy" @click="handleSessionAction('delete')">永久删除</button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.mem-sync { color:var(--xm-sub);font-size:12px;line-height:1.6;margin:6px 0 10px }
</style>
