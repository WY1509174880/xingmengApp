<script setup lang="ts">
import { useConfirmAction } from '../confirmAction'
const ask=useConfirmAction()
import { computed, reactive, ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, API_BASE } from '../api/client'
import { refreshUserAndWallet, appStore, refreshCards, showToast } from '../stores/app'

const router = useRouter()
const steps = ['原画与人设', '角色定稿', '素材审核', '剧情与信息边界', '试演与发布']
const publishing = ref(false)
const compareId = ref<string | null>(null)

const draft = reactive({
  step: 1,
  name: '夏澄',
  title: '末班车前',
  cat: '治愈',
  persona: '24 岁，海边小镇的插画师。习惯把照片洗两份，越舍不得谁，就越爱装作若无其事。',
  originImg: '/theater-assets/summer.png',
  anchors: ['深棕微卷长发 + 白色小花发饰', '米白蕾丝立领衬衫 + 湖蓝丝带', '黄昏逆光海风质感'],
  opening: '「快收好。我洗了两张，另一张已经放在我那边了。」',
  propName: '随身票夹（两张同班次车票）',
  propRule: '玩家翻开票夹时仅自己可见，绝不写入角色上下文；只有选择「将票面朝向她」后才触发公开事件与情绪转折。',
  assets: [
    { id: 's1', kind: 'sprite', name: '平静', img: '/theater-assets/cast.png', pos: '0% 20%', size: '300% 100%', on: true },
    { id: 's2', kind: 'sprite', name: '微笑', img: '/theater-assets/cast.png', pos: '50% 20%', size: '300% 100%', on: true },
    { id: 's3', kind: 'sprite', name: '惊讶', img: '/theater-assets/cast.png', pos: '100% 20%', size: '300% 100%', on: true },
    { id: 's4', kind: 'sprite', name: '手捧相机', img: '/theater-assets/looks.png', pos: '0% 50%', size: '300% 100%', on: true },
    { id: 's5', kind: 'sprite', name: '绣球浴衣', img: '/theater-assets/looks.png', pos: '50% 50%', size: '300% 100%', on: true },
    { id: 's6', kind: 'sprite', name: '害羞抚发', img: '/theater-assets/looks.png', pos: '100% 50%', size: '300% 100%', on: true },
    { id: 'b1', kind: 'bg', name: '海岬站 · 黄昏', img: '/station.png', pos: 'center', size: 'cover', on: true },
    { id: 'b2', kind: 'bg', name: '灯塔港 · 夜色', img: '/port.png', pos: 'center', size: 'cover', on: true },
    { id: 'b3', kind: 'bg', name: '林间小径', img: '/woods.png', pos: 'center', size: 'cover', on: true },
    { id: 'c1', kind: 'cg', name: '递出合照', img: '/theater-assets/summer.png', pos: 'center', size: 'cover', on: true },
    { id: 'c2', kind: 'cg', name: '看见第二张票', img: '/theater-assets/surprise.png', pos: 'center', size: 'cover', on: true },
    { id: 'c3', kind: 'cg', name: '星夜回眸', img: '/theater-assets/night.png', pos: 'center', size: 'cover', on: true },
  ],
  testShown: false,
})

const enabledCount = computed(() => draft.assets.filter((a) => a.on).length)
const sprites = computed(() => draft.assets.filter((a) => a.kind === 'sprite'))
const scenes = computed(() => draft.assets.filter((a) => a.kind !== 'sprite'))
const compareAsset = computed(() => draft.assets.find((a) => a.id === compareId.value) || null)

function nextCompareAsset() {
  if (!compareId.value) return
  const idx = draft.assets.findIndex((a) => a.id === compareId.value)
  compareId.value = draft.assets[(idx + 1) % draft.assets.length].id
}

const project=ref('')
const target=ref('')
const options=ref({enabled:false,cost:0})
const busy=ref(false)
const progress=ref('')
const isSample=computed(()=>draft.originImg==='/theater-assets/summer.png')
const key='xm_studio_v2_'+appStore.user.id
const url=(src:string)=>/^\/(api|uploads)\//.test(src)?API_BASE+src:src
const scene=computed(()=>draft.assets.find(a=>a.on&&a.kind==='bg')?.img||draft.originImg)
const reveal=computed(()=>draft.assets.find(a=>a.on&&a.kind==='cg')?.img||scene.value)
function snapshot(){
 try{localStorage.setItem(key,JSON.stringify({draft,project:project.value,target:target.value}))}catch{showToast('本机草稿保存失败')}
}
watch([draft,project,target],snapshot,{deep:true})
onMounted(async()=>{
 try{
 const saved=JSON.parse(localStorage.getItem(key)||'null')
 if(saved){Object.assign(draft,saved.draft);project.value=saved.project;target.value=saved.target}
 options.value=await api.studioOptions()
 if(target.value&&project.value)await syncPack()
 }catch{showToast('服务暂不可用，仍可预览样例与编辑草稿')}
})
async function upload(event:Event){
 const file=(event.target as HTMLInputElement).files?.[0]
 if(!file)return
 if(file.size>10485760)return showToast('请使用 10 MB 以内的图片')
 busy.value=true
 try{
 const img=await api.uploadImage(file,'studio')
 draft.originImg=url(img.url)
 draft.anchors=['','','']
 draft.assets=[]
 draft.step=1
 project.value='';target.value=''
 progress.value='原画已上传，请填写人物特征'
 }catch(e:any){showToast(e.message)}finally{busy.value=false}
}
function cardBody(){
 return {title:draft.title+' · '+draft.name,subtitle:draft.title,summary:draft.persona,cover_url:draft.originImg,
 card_mode:'native_theater',card_genre:draft.cat,system_prompt:'你是'+draft.name+'。'+draft.persona,first_message:draft.opening,
 theater_manifest_json:{initial_stage:{bg:draft.assets.find(a=>a.kind==='bg'&&a.on)?.id||''},scene_image:scene.value,reveal_image:reveal.value,
 private_props:draft.propName.trim()?[{key:'prop1',name:draft.propName,fact_text:draft.propRule,cg_key:draft.assets.find(a=>a.on&&a.kind==='cg')?.id||'cg_key'}]:[]}}
}
async function persist(){
 if(!draft.title.trim()||!draft.name.trim()||!draft.opening.trim())throw new Error('请先填写标题、角色和开场')
 const data={...draft,visual_prompt:[draft.persona,...draft.anchors].join('，')}
 if(!project.value)project.value=(await api.createStudioProject(data,'standard_12')).id
 if(!target.value)target.value=(await api.createCard({...cardBody(),visibility:'draft'})).id
 else await api.patchCard(target.value,cardBody())
 await api.saveProject(project.value,{target_card_id:target.value,anchor_image_url:draft.originImg,current_step:draft.step,draft_json:data})
 await refreshCards()
}
async function syncPack(){
 const r=await api.studioDetail(project.value)
 if(!r.jobs.length)return
 const card=await api.getCard(target.value)
 draft.assets=card.assets.map((a:any)=>({id:a.asset_key,assetId:a.id,kind:a.asset_type==='background'?'bg':a.asset_type,name:a.label,img:url(a.image_url),pos:'center',size:'cover',on:a.is_enabled}))
 progress.value='已生成 '+draft.assets.length+' / 12 份'
}
async function generate(){
 if(isSample.value){draft.step=3;return}
 if(!options.value.enabled)return showToast('尚未启用生图服务，可先保存私人草稿')
 if(!draft.anchors.some(x=>x.trim()))return showToast('请填写人物外观特征')
 if(busy.value||draft.assets.length>=12)return
 if(!await ask('生成演出素材',draft.assets.length?'补齐失败的素材？已生成的部分不会重复计费。':'整套将消耗 '+options.value.cost+' 星尘，部分成功也按整套结算，可补齐失败素材。确认生成？','确认生成'))return
 busy.value=true
 progress.value='正在准备素材，请保持页面打开…'
 try{
 await persist()
 await api.generatePack(project.value)
 await syncPack()
 draft.step=3
 }catch(e:any){progress.value='生成未完成，请刷新核对任务';showToast(e.message)}
 finally{busy.value=false;await refreshUserAndWallet()}
}
async function toggleAsset(a:any){
 try{if(a.assetId)await api.assetEnabled(target.value,a.assetId,!a.on)
 a.on=!a.on}catch(e:any){showToast(e.message)}
}
async function publishNativeCard(){
 if(publishing.value||busy.value)return
 publishing.value=true
 try{
 await persist()
 showToast('私人草稿已保存，可在工坊预览并确认公开')
 if(draft.step===5)router.push('/card/'+target.value)
 }catch(e:any){showToast('项目保存未完成 · '+e.message)}
 finally{publishing.value=false}
}
</script>

<template>
  <main class="narrow">
    <div class="pagehead flex">
      <div>
        <div class="eyeline">✦ AI STUDIO WIZARD</div>
        <h1>AI 辅助制作原生剧场卡</h1>
        <p>上传原画，设定外观，审核演出素材，再编排互动与开局。</p>
      </div>
      <div class="push flex" style="gap: 8px">
        <button class="soft" @click="router.push('/studio')">返回创作工坊</button>
        <button class="cta" :disabled="publishing" @click="publishNativeCard">
          {{ publishing ? '保存中…' : '保存私人草稿' }}
        </button>
      </div>
    </div>

    <!-- 1:1 Web5 5-Step Bar (.ai-steps) -->
    <div v-if="progress||busy||project" class="flex" style="padding:12px;gap:12px"><span>{{progress||'私人草稿'}}</span><button v-if="project" class="soft" @click="syncPack">刷新素材</button><button class="soft" v-if="!isSample && draft.assets.length && draft.assets.length<12" :disabled="busy" @click="generate">补齐失败素材</button></div>
    <div class="ai-steps">
      <button
        v-for="(lbl, idx) in steps"
        :key="lbl"
        :class="['ai-step', idx + 1 === draft.step ? 'on' : idx + 1 < draft.step ? 'done' : '']"
        :disabled="busy || idx+1>draft.step" @click="draft.step = idx + 1"
      >
        <i>0{{ idx + 1 }}</i>
        <span>{{ lbl }}</span>
      </button>
    </div>

    <section class="ai-panel">
      <!-- STEP 1 -->
      <div v-if="draft.step === 1" class="ai-split">
        <div class="ai-origin-card" :style="{ backgroundImage: `url(${draft.originImg})` }">
          <div class="ai-origin-cap">
            <b>{{ draft.title }}</b>
            <small>主角：{{ draft.name }} · 一张原画开启沉浸剧场</small>
          </div>
        </div>
        <div>
          <h2 style="margin: 0 0 12px">从一张角色原画开始</h2>
          <label class="xm-media-upload">{{busy?'正在上传…':isSample?'＋ 上传自己的原画　·　目前为夏澄样例':'替换原画并新建项目'}}<input type="file" accept="image/png,image/jpeg,image/webp" hidden :disabled="busy" @change="upload"></label>
          <div class="two">
            <label class="field">作品名称<input v-model="draft.title" /></label>
            <label class="field">角色姓名<input v-model="draft.name" /></label>
          </div>
          <label class="field">
            作品题材
            <select v-model="draft.cat">
              <option v-for="c in ['恋爱', '治愈', '悬疑', '都市', '奇幻', '科幻', '修仙']" :key="c" :value="c">{{ c }}</option>
            </select>
          </label>
          <label class="field">角色人设与性格锚点<textarea v-model="draft.persona" rows="3"></textarea></label>
          <div class="ai-cost-strip">
            <span>{{isSample?'示例素材，不会消耗星尘':'原画模式 · 生成前会确认费用'}}</span>
            <b>本机自动保存</b>
          </div>
          <div class="flex" style="margin-top: 18px; justify-content: flex-end">
            <button class="cta" @click="draft.step = 2">确认原画，编辑特征 →</button>
          </div>
        </div>
      </div>

      <!-- STEP 2 -->
      <div v-else-if="draft.step === 2" class="ai-split">
        <div>
          <h2 style="margin: 0 0 10px">角色视觉特征</h2>
          <p style="font-size: 14px; color: #b8c8e6; margin-bottom: 16px">
            生成时将复用参考图与特征描述。请在审核时检查脸型、瞳色和衣着。
          </p>
          <div v-for="(a, idx) in draft.anchors" :key="idx" class="model-tier" style="padding: 11px 14px">
            <div>
              <b>视觉锚点 0{{ idx + 1 }}</b>
              <input v-model="draft.anchors[idx]" class="xm-genre" placeholder="填写人物特征" />
            </div>
            <span style="color: #83dfff; font-size: 12.5px; font-weight: 700">可编辑</span>
          </div>
          <div class="ai-cost-strip">
            <span>预计生成：6 张立绘 + 3 张可复用空景 + 3 张剧情 CG（共 12 份）</span>
            <b>{{isSample?'示范流程 · 不计费':options.enabled?options.cost+' 星尘 / 套':'生图服务未开启'}}</b>
          </div>
          <div class="flex" style="margin-top: 18px">
            <button class="soft" @click="draft.step = 1">← 上一步</button>
            <button class="cta push" :disabled="busy" @click="draft.assets.length===12?draft.step=3:generate()">
              {{busy?'生成中…':isSample?'查看示例素材 →':draft.assets.length===12?'审核素材':'确认生成'}}
            </button>
          </div>
        </div>
        <div class="ai-origin-card" :style="{ backgroundImage: `url(${draft.originImg})` }">
          <div class="ai-origin-cap">
            <b>{{ draft.name }} · 定稿参考</b>
            <small>原始参考图</small>
          </div>
        </div>
      </div>

      <!-- STEP 3: Material Review with Top-Right Check Badges + Zoom Compare Modal -->
      <div v-else-if="draft.step === 3">
        <div class="flex" style="margin-bottom: 8px; flex-wrap: wrap; gap: 10px">
          <div>
            <h2 style="margin: 0">挑选并审核演出素材</h2>
            <small style="color: #9eb1d2">
              点击图片可与原画放大对照，点击右上角 ✓ 切换启用/停用，已启用 {{ enabledCount }} / {{ draft.assets.length }} 份
            </small>
          </div>
          <div class="push flex" style="gap: 8px">
            <button class="soft" @click="draft.step = 2">← 返回定稿</button>
            <button class="cta" @click="draft.step = 4">下一步：编排剧情与信息边界 →</button>
          </div>
        </div>

        <h3 style="margin: 14px 0 8px; font-size: 14.5px; color: #ffdca8">角色立绘（表情 / 动作 / 服装）</h3>
        <div class="ai-asset-grid">
          <div
            v-for="a in sprites"
            :key="a.id"
            :class="['ai-asset', a.on ? '' : 'off']"
            @click="compareId = a.id"
          >
            <button
              :class="['ai-check-btn', a.on ? 'on' : '']"
              :title="a.on ? '停用素材' : '启用素材'"
              @click.stop="toggleAsset(a)"
            >
              ✓
            </button>
            <div
              class="ai-asset-img"
              :style="{ backgroundImage: `url(${a.img})`, backgroundPosition: a.pos, backgroundSize: a.size }"
            ></div>
            <div class="ai-asset-foot"><b>{{ a.name }}</b><span>对照</span></div>
          </div>
        </div>

        <h3 style="margin: 16px 0 8px; font-size: 14.5px; color: #ffdca8">可复用场景与关键剧情 CG</h3>
        <div class="ai-scene-grid">
          <div
            v-for="a in scenes"
            :key="a.id"
            :class="['ai-asset', a.on ? '' : 'off']"
            @click="compareId = a.id"
          >
            <button
              :class="['ai-check-btn', a.on ? 'on' : '']"
              :title="a.on ? '停用素材' : '启用素材'"
              @click.stop="toggleAsset(a)"
            >
              ✓
            </button>
            <div class="ai-asset-img" :style="{ backgroundImage: `url(${a.img})` }"></div>
            <div class="ai-asset-foot"><b>{{ a.name }}</b><span>对照</span></div>
          </div>
        </div>
      </div>

      <!-- STEP 4 -->
      <div v-else-if="draft.step === 4">
        <h2 style="margin: 0 0 12px">配置开场与信息可见性边界</h2>
        <p style="font-size: 14px; color: #b8c8e6; margin-bottom: 16px">
          原生剧场卡的核心在于明确「谁在什么时候知道什么」。未公开物件与暗线绝不写入角色上下文。
        </p>
        <div class="two">
          <label class="field">首幕开场台词<textarea v-model="draft.opening" rows="3"></textarea></label>
          <label class="field">核心互动道具名称<input v-model="draft.propName" /></label>
        </div>
        <label class="field">信息差与公开规则（由平台隔离执行）<textarea v-model="draft.propRule" rows="3"></textarea></label>
        <div class="flex" style="margin-top: 18px">
          <button class="soft" @click="draft.step = 3">← 返回素材审核</button>
          <button class="cta push" @click="draft.step = 5">进入舞台试演 →</button>
        </div>
      </div>

      <!-- STEP 5 -->
      <div v-else>
        <div class="flex" style="margin-bottom: 14px; flex-wrap: wrap; gap: 10px">
          <div>
            <h2 style="margin: 0">{{ draft.title }} · 发布前舞台试演</h2>
            <small style="color: #9eb1d2">本页预览切图和道具规则，保存后进入实际开局</small>
          </div>
          <div class="push flex" style="gap: 8px">
            <button class="soft" @click="draft.step = 4">← 编辑规则</button>
            <button class="cta" :disabled="publishing" @click="publishNativeCard">
              {{ publishing ? '保存中…' : '保存并进入开局页' }}
            </button>
          </div>
        </div>

        <div
          style="
            position: relative;
            aspect-ratio: 16 / 9;
            border-radius: 16px;
            overflow: hidden;
            background-position: center 28%;
            background-size: cover;
            border: 1px solid rgba(255, 255, 255, 0.15);
          "
          :style="{ backgroundImage: `url(${draft.testShown ? reveal : scene})` }"
        >
          <div style="position: absolute; inset: 0; background: linear-gradient(180deg,rgba(8,12,26,.5),transparent 30%,rgba(8,12,26,.92) 100%)"></div>
          <div
            style="
              position: absolute;
              left: 22px;
              top: 18px;
              padding: 5px 12px;
              border-radius: 999px;
              background: rgba(10, 16, 32, 0.8);
              color: #ffdca8;
              font-size: 12.5px;
              border: 1px solid rgba(255, 220, 168, 0.35);
            "
          >
            状态：{{ draft.testShown ? '已公开 · '+draft.propName : '仅玩家可见 · '+draft.propName }}
          </div>
          <div
            style="
              position: absolute;
              left: 26px;
              right: 26px;
              bottom: 22px;
              display: flex;
              align-items: flex-end;
              justify-content: space-between;
              gap: 20px;
            "
          >
            <div style="max-width: 66%">
              <b style="color: #ffdca8; font-size: 17px">✦ {{ draft.name }}</b>
              <p style="margin: 6px 0 0; font-size: 17px; color: #fff; line-height: 1.65">
                {{ draft.testShown ? draft.propRule : draft.opening }}
              </p>
            </div>
            <div class="flex" style="gap: 8px">
              <button class="soft" @click="draft.testShown = false">重置为未公开</button>
              <button class="cta" @click="draft.testShown = true">试演 · 公开道具</button>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Side-by-Side Original Art Zoom Compare Modal (.ai-compare-grid) -->
    <Teleport to="body">
      <div v-if="compareAsset" class="xm-modal-mask" @click.self="compareId = null">
        <div class="xm-modal-box wide-dlg" style="width: min(920px, 94vw)">
          <div class="flex dialoghead">
            <h2>素材一致性对照 · {{ compareAsset.name }}</h2>
            <button class="circle push" @click="compareId = null">✕</button>
          </div>
          <div class="ai-compare-grid">
            <div class="ai-compare-pane">
              <header><b>原始参考原画（{{ draft.name }}）</b><span>锁定锚点基准</span></header>
              <div class="ai-compare-view" :style="{ backgroundImage: `url(${draft.originImg})` }"></div>
              <div style="font-size: 12.5px; color: #9cb0d1">锚点：{{ draft.anchors.join(' · ') }}</div>
            </div>
            <div class="ai-compare-pane">
              <header>
                <b>产出素材：{{ compareAsset.name }}</b>
                <span :style="{ color: compareAsset.on ? '#83dfff' : '#ff9b9b' }">{{ compareAsset.on ? '✓ 已启用' : '已停用' }}</span>
              </header>
              <div
                :class="['ai-compare-view', compareAsset.kind === 'sprite' ? 'portrait' : '']"
                :style="{
                  backgroundImage: `url(${compareAsset.img})`,
                  backgroundPosition: compareAsset.pos,
                  backgroundSize: compareAsset.size,
                }"
              ></div>
              <div style="font-size: 12.5px; color: #9cb0d1">核对要点：发饰位置、领结配色与五官神态与原画保持一致。</div>
            </div>
          </div>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="compareAsset.on = !compareAsset.on">
              {{ compareAsset.on ? '停用此素材' : '重新启用此素材' }}
            </button>
            <button class="cta" @click="nextCompareAsset">对照下一张 →</button>
          </div>
        </div>
      </div>
    </Teleport>
  </main>
</template>
