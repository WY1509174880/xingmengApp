<script setup lang="ts">
import { useConfirmAction } from '../confirmAction'
const ask=useConfirmAction()
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import StoryKit from '../components/StoryKit.vue'
import { api } from '../api/client'
import { appStore, coverStyle, genreLabel, refreshCards, showToast } from '../stores/app'

const router = useRouter()
const editorOpen = ref(false)
const form = ref({
  title: '',
  subtitle: '',
  card_mode: 'classic_rp',
  card_genre: '恋爱',
  summary: '',
  system_prompt: '',
  first_message: '',
  opening_html: '',
})
const saving = ref(false)
const uploading=ref(false)
type Row={kind:string;name:string;value:string}
const components=ref<Row[]>([])
const editing=ref<any>(null)
const existing=ref<Row[]>([])
function valid(rows:Row[]){
 const seen=new Set<string>()
 for(const {kind,name,value} of rows){
   if(!name||/[<>〔〕|]/.test(name+value))return showToast('请填写组件名称，避免使用标记符号')
   if(seen.has(kind+name))return showToast('同类组件请使用不同的名称')
   seen.add(kind+name)
   if(kind==='定位'&&!rows.some(r=>r.kind==='微信'&&r.name===value))return showToast('请重新选择定位发送人')
   if(kind==='QQ'&&!value)return showToast('请填写群成员')
   if(['立绘','CG'].includes(kind)&&!/^https?:\/\/|^\/(?!\/)/i.test(value))return showToast('请上传图片或填写有效的图片地址')
 }
 return true
}
async function configure(id:string){
 if(uploading.value||saving.value)return
 if(editing.value?.id===id){editing.value=null;return}
 try{
   const item=await api.getCard(id)
   existing.value=structuredClone(item.state_slots_schema_json?.story_inline_v1||[])
   editing.value=item
 }catch(e:any){showToast(e.message)}
}
async function saveKit(){
 if(!valid(existing.value)||uploading.value||saving.value)return
 saving.value=true
 try{
   const id=editing.value.id
   const current=await api.getCard(id)
   await api.patchCard(id,{state_slots_schema_json:{...current.state_slots_schema_json,story_inline_v1:existing.value}})
   editing.value=null
   showToast('正文组件已保存，从下一条新回复开始生效')
 }catch(e:any){showToast(e.message)}
 finally{saving.value=false}
}
const stInput = ref<HTMLInputElement | null>(null)
const deleteCardTarget = ref<any>(null)

const myCards = computed(() => appStore.mine)
async function setVisibility(c:any){
 const visible=c.visibility!=='public'
 if(!await ask('作品可见范围',visible?'确认公开《'+c.title+'》？任何访客都可访问这张卡和开局内容，请先确认分享权限。':'将作品撤回到私人草稿？','确认修改'))return
 try{
  await api.patchCard(c.id,{visibility:visible?'public':'draft',card_genre:c.card_genre})
  await refreshCards()
  showToast(visible?'作品已公开':'已转为私人草稿')
 }catch(e:any){showToast(e.message)}
}
async function changeGenre(c:any,event:Event){
 const val=(event.target as HTMLSelectElement).value
 try{await api.patchCard(c.id,{card_genre:val});c.card_genre=val;await refreshCards()}
 catch(e:any){(event.target as HTMLSelectElement).value=c.card_genre;showToast(e.message)}
}

async function publishCard() {
  if (!form.value.title.trim() || !form.value.first_message.trim()) {
    return showToast('请填写角色卡名称与开场白')
  }
  const kit=form.value.card_mode==="classic_rp"?components.value:[]
  if(uploading.value||!valid(kit))return
  saving.value = true
  try {
    const created = await api.createCard({
      ...form.value, visibility:'draft',
      ...(kit.length?{state_slots_schema_json:{story_inline_v1:kit}}:{}),
      system_prompt: form.value.system_prompt.trim() || `你是${form.value.title}，保持人设与场景连贯。`,
    })
    await refreshCards()
    components.value=[]
    editorOpen.value = false
    showToast(`角色卡《${created.title}》已保存至私人草稿`)
    router.push(`/card/${created.id}`)
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  } finally {
    saving.value = false
  }
}

async function onImportSt(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  try {
    const res = await api.importStCard(file)
    await refreshCards()
    showToast(`ST 角色卡《${res.title}》导入成功（世界书 ${res.imported_worldbook_count || 0} 条）`)
    router.push(`/card/${res.id}`)
  } catch (err: any) {
    showToast('导入失败：' + err.message)
  }
}

async function confirmRemoveCard() {
  if (!deleteCardTarget.value) return
  try {
    await api.deleteCard(deleteCardTarget.value.id)
    await refreshCards()
    deleteCardTarget.value = null
    showToast('已删除角色卡')
  } catch (e: any) {
    showToast('删除失败：' + e.message)
  }
}
</script>

<template>
  <main class="narrow xm-workshop">
    <!-- 1:1 Web5 Studio Header (matching orig_09_studio.png) -->
    <div class="pagehead flex">
      <div>
        <h1>创作工坊</h1>
        <p>导入的角色卡默认仅自己可见。预览确认后，可单独公开。</p>
      </div>
      <div class="push flex" style="gap: 8px">
        <input ref="stInput" type="file" accept=".png,.json" style="display: none" @change="onImportSt" />
        <button class="soft" @click="stInput?.click()">私人导入 PNG / JSON</button>
        <button class="soft" @click="editorOpen = !editorOpen">{{ editorOpen ? '收起编辑器' : '新建 HTML 角色卡' }}</button>

      </div>
    </div>

    <!-- 1:1 Web5 Forest AI Hero Banner (matching orig_09_studio.png) -->
    <div
      class="mod-hero"
      style="margin-bottom: 24px; background-image: linear-gradient(90deg, rgba(13, 21, 40, 0.92), rgba(13, 21, 40, 0.45)), url('/woods.png')"
    >
      <div>
        <h2 style="margin: 0 0 8px">让你的角色走上舞台</h2>
        <p style="color: #dce7ff; max-width: 560px; margin: 0">
          从一张原画开始，编排表情、服装、场景与互动道具。先在私人草稿中试演，再决定是否公开。
        </p>
      </div>
      <div class="flex" style="gap: 10px">
        <button class="gold-btn" @click="router.push('/ai-studio')">开启 AI 制卡向导 →</button>

      </div>
    </div>

    <!-- Inline HTML Card Creator (Shown when clicking 新建 HTML 角色卡) -->
    <div v-if="editorOpen" class="session12" style="padding: 24px; margin-bottom: 24px">
      <div class="flex" style="justify-content: space-between; margin-bottom: 14px">
        <h3 style="margin: 0">新建自定义 HTML / RP 角色卡</h3>
        <button class="soft" @click="editorOpen = false">收起</button>
      </div>
      <div class="two">
        <label class="field">角色名称 *<input v-model="form.title" placeholder="例如：林晚" /></label>
        <label class="field">副标题 / 故事名<input v-model="form.subtitle" placeholder="例如：海边车站的最后一班车" /></label>
        <label class="field">
          角色卡形态
          <select v-model="form.card_mode">
            <option value="classic_rp">经典长篇 RP</option>
            <option value="native_theater">✦ 原生互动剧场</option>
          </select>
        </label>
        <label class="field">
          主分类
          <select v-model="form.card_genre">
            <option v-for="g in ['恋爱', '治愈', '悬疑', '都市', '奇幻', '科幻', '修仙']" :key="g" :value="g">{{ g }}</option>
          </select>
        </label>
      </div>
      <label class="field">简介<input v-model="form.summary" placeholder="一句话介绍角色魅力与故事背景" /></label>
      <label class="field">角色人设 / System Prompt<textarea v-model="form.system_prompt" rows="3" placeholder="性格、说话风格、隐藏秘密…"></textarea></label>
      <label class="field">首轮开场白 *<textarea v-model="form.first_message" rows="3" placeholder="故事第一幕的场景与对白…"></textarea></label>
      <label class="field">
        自定义 HTML 开局页（可选，独立沙箱运行，支持 window.Xingmeng.startStory）
        <textarea v-model="form.opening_html" rows="4" placeholder="留空则使用默认星梦开局表单"></textarea>
      </label>
      <StoryKit v-if="form.card_mode==='classic_rp'" v-model="components" @uploading="uploading=$event" />
      <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
        <button class="soft" @click="editorOpen = false">取消</button>
        <button class="cta" :disabled="saving||uploading" @click="publishCard">{{ saving ? '保存中…' : '保存私人草稿' }}</button>
      </div>
    </div>

    <!-- My Cards Section (matching orig_09_studio.png) -->
    <h2 style="margin: 0 0 14px; font-size: 20px">我的角色卡</h2>
    <div v-if="myCards.length" class="stories">
      <article v-for="c in myCards" :key="c.id" class="session12" style="padding: 18px">
        <div class="flex" style="gap: 12px; align-items: center; margin-bottom: 10px">
          <div class="avatar photo" :style="coverStyle(c)"></div>
          <div>
            <h3 style="margin: 0; font-size: 16px">{{ c.title }}</h3>
            <small style="opacity: 0.7">{{c.visibility==='public'?'公开':'私人'}} · <select aria-label="作品分类" class="xm-genre" :value="genreLabel(c.card_genre)" @change="changeGenre(c,$event)"><option v-for="g in new Set([genreLabel(c.card_genre),'恋爱','治愈','都市','悬疑','修仙','奇幻','科幻','跑团','综合'])" :key="g">{{g}}</option></select> · 游玩 {{ c.stats_plays || 0 }}</small>
          </div>
        </div>
        <div class="flex" style="gap: 8px;flex-wrap:wrap">
          <button v-if="c.card_mode==='classic_rp' && !c.slug?.startsWith('st-')" class="soft" :disabled="uploading||saving" @click="configure(c.id)">{{editing?.id===c.id?'取消':'正文组件'}}</button>
          <button class="cta" @click="router.push(`/card/${c.id}`)">查看详情</button>
          <button class="soft" @click="setVisibility(c)">{{c.visibility==='public'?'撤回':'公开发布'}}</button>
          <button class="soft" @click="deleteCardTarget = c">删除</button>
        </div>
        <template v-if="editing?.id===c.id">
          <StoryKit v-model="existing" @uploading="uploading=$event"/>
          <button class="cta" :disabled="saving||uploading" @click="saveKit">保存组件</button>
        </template>
      </article>
    </div>
    <div
      v-else
      style="
        padding: 24px 26px;
        border-radius: 16px;
        border: 1px solid var(--line);
        background: rgba(255, 255, 255, 0.02);
        color: #9bb0d4;
        font-size: 14px;
      "
    >
      <div class="xm-empty"><b>从第一张角色卡开始</b><p>已有酒馆角色卡？导入后可以直接试聊，再调整题材和设定。</p><button class="soft" @click="stInput?.click()">＋ 选择 PNG 或 JSON</button></div>
    </div>

    <Teleport to="body">
      <div v-if="deleteCardTarget" class="xm-modal-mask" @click.self="deleteCardTarget = null">
        <div class="xm-modal-box" style="width: min(420px, 90vw)">
          <div class="flex dialoghead">
            <h2>删除角色卡</h2>
            <button class="circle push" @click="deleteCardTarget = null">✕</button>
          </div>
          <p style="font-size: 13.5px; opacity: 0.85">确认删除《{{ deleteCardTarget.title }}》？</p>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="deleteCardTarget = null">取消</button>
            <button class="cta" @click="confirmRemoveCard">确认删除</button>
          </div>
        </div>
      </div>
    </Teleport>
  </main>
</template>
