<script setup lang="ts">
import { sessionPath } from "../stores/app"
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useConfirmAction } from '../confirmAction'
import { api } from '../api/client'
import { appStore, showToast } from '../stores/app'

const router = useRouter()
const modCat = ref('全部')
const showCreate = ref(false)
const saving = ref(false)
const form = ref({ name: '', mod_type: 'preset', description: '', prompt: '' })

const typeLabel: Record<string, string> = {
  preset: '预设与文风',
  regex: '正则与渲染',
  preflight: '检查与防崩',
  preflight_check: '检查与防崩',
  story_tool: '剧情工具',
}

const modTypeChoices = [
  { id: 'preset', label: '预设与文风', desc: '调整文笔、叙事节奏与角色语感' },
  { id: 'regex', label: '正则与渲染', desc: '清洗标签、美化状态栏与排版' },

]

const postHistory = ref(false)
const starterTemplates = [
  {
    label: '剧情记忆增强',
    name: '剧情记忆增强',
    mod_type: 'preset',
    description: '适合没有自带笔记的卡。每轮附加备忘，已有记忆栏时建议关闭，避免重复。',
    post: true,
    prompt: '【回复格式 · 本轮必填两部分】① 角色正文，按原卡写。② 玩家专用记录，每轮都另起一行写出完整的剧情备忘 HTML。对话字数、人称、只写对白等要求仅限①，②独立于正文，置于作者规定的末尾栏之前。沿用上轮仍有效的约定、暗号原文、地点及未办事项，写清谁从哪里获知，公开结果不公开私信来源。私事不可让不知情者说出，记不清不可断言没发生。首轮从当下建立，无变化也完整重写。按下列结构输出，替换括号，不要代码围栏：\n（本轮正文）\n<details data-xm-recap="1"><summary>剧情备忘</summary>（当前事实、知情人及来源，180字内纯文本）</details>',
  },
  {
    label: '状态栏格式优化',
    name: '状态栏格式优化',
    mod_type: 'preset',
    description: '按原卡模板核对字段、分隔符与标签，减少短回复漏栏。无需额外模型请求。',
    post: true,
    prompt: '状态栏校对：先为本轮满足触发条件的作者栏位预留篇幅。正文简短也须完整输出规定的表头、字段、列表与收尾，逐字保留标签内的空格、大小写、分隔符和闭合标签。严格按原模板位置各输出一次，不用省略号或“同上”替代，不把示例值当现状。只更新发生变化的内容，状态栏是玩家视图，不代表人物知情。没有要求的栏位不新增，不输出校对过程。',
  },
  {
    label: '细腻心理描写',
    name: '细腻心理与微表情增强',
    mod_type: 'preset',
    description: '放大眼神、呼吸停顿与情绪暗流，适合恋爱与日常慢热剧情。',
    prompt: '请放慢叙事节奏，重点刻画角色说话前的微表情、指尖动作与环境光影，避免跳段总结，每次回复保持沉浸的镜头感。',
  },
  {
    label: '隐藏思考过程',
    name: '隐藏模型思维链 <think>',
    mod_type: 'regex',
    description: '自动过滤回复中的 <think>...</think> 推理块，保持正文纯净。',
    prompt: '/<think>[\\s\\S]*?<\\/think>/gi => ""',
  },
  {
    label: '悬疑节奏推进',
    name: '高张力悬疑推进器',
    mod_type: 'preset',
    description: '在每轮结尾埋设可追查的新线索，避免对话原地打转。',
    prompt: '每轮剧情必须推动至少一个信息增量或环境变化，并在结尾自然留下一个可由玩家选择的悬念动作点。',
  },
]

function applyTemplate(tpl: (typeof starterTemplates)[number]) {
  postHistory.value = !!tpl.post
  form.value = {
    name: tpl.name,
    mod_type: tpl.mod_type,
    description: tpl.description,
    prompt: tpl.prompt,
  }
}

const selected=ref<any>()
async function enableFor(s:any){
 try{
 const current=await api.getSession(s.id)
 const defaults=current.enabled_mod_ids?.length?current.enabled_mod_ids:(await api.getCardMods(current.card_id)).items.filter((m:any)=>m.is_default_enabled).map((m:any)=>m.id)
 await api.patchSession(s.id,{enabled_mod_ids:[...new Set([...defaults.filter((id:string)=>id!=='none'),selected.value.id])]})
 selected.value=null
 showToast('已启用，下一轮生效')
 router.push(sessionPath(s))
 }catch(e:any){showToast(e.message)}
}
const displayMods = computed(() =>
  appStore.mods
    .map((m) => ({
      ...m,
      cat: typeLabel[m.mod_type] || '剧情工具',
      desc: m.config_json?.description || m.description || (m.mod_type === 'preflight_check' ? '官方剧情一致性与防崩检查模块' : `${m.mod_type} MOD`),
    }))
    .filter((m) => modCat.value === '全部' || m.cat === modCat.value),
)

const changing=ref('')
const askVisibility=useConfirmAction()
async function changeVisibility(m:any){
  if(!await askVisibility(m.private?'公开 MOD':'撤回 MOD',m.private?'规则内容将公开，其他人可以在自己的存档中使用。':'撤回后，其他用户将无法继续加载这项 MOD。',m.private?'确认公开':'确认撤回'))return
  if(changing.value)return
  changing.value=m.id
  try{
    const result=await api.modVisibility(m.id,m.private)
    m.private=result.private
    appStore.mods=(await api.listMods()).items
  }catch(e:any){showToast(e.message)}finally{changing.value=""}
}
async function createMod() {
  if (!form.value.name.trim() || !form.value.prompt.trim()) return showToast('请填写 MOD 名称与规则内容')
  saving.value = true
  try {
    const rule=form.value.prompt.match(/^\/(.+)\/[gi]*\s*=>\s*(.*)$/s)
    if(form.value.mod_type==='regex'&&!rule)throw new Error('请输入 /匹配表达式/ => 替换文字')
    await api.createMod({
      name: form.value.name.trim(),
      mod_type: form.value.mod_type,
      description: form.value.description.trim() || form.value.prompt.slice(0, 80),
      config_json: form.value.mod_type==='regex'&&rule?{description:form.value.description,find_regex:rule[1],replace_string:rule[2].replace(/^"|"$/g,'')}:{description:form.value.description,[postHistory.value ? 'post' : 'prompt']:form.value.prompt},
    })
    const r = await api.listMods()
    appStore.mods = r.items || []
    form.value = { name: '', mod_type: 'preset', description: '', prompt: '' }
    postHistory.value = false
    showCreate.value = false
    showToast('已保存为私人 MOD，可先试用再公开')
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <main class="narrow">
    <div class="pagehead flex">
      <div>
        <div class="eyeline">✦ MOD PLAZA</div>
        <h1>MOD 广场</h1>
        <p>扩展剧情检查、文风预设与渲染正则。数据实时同步自云端，支持按角色卡独立启用。</p>
      </div>
      <div class="push">
        <button class="cta" @click="showCreate = true">＋ 制作自定义 MOD</button>
      </div>
    </div>

    <div class="mod-hero">
      <div>
        <div class="eyeline">✦ 官方精选组合</div>
        <h2>长篇叙事增强包（预设 + 正则 + 剧情防崩）</h2>
        <p style="color: #dce7ff; max-width: 560px">
          自动隐藏模型思维链、稳定状态栏排版，同时开启逻辑防崩预检，适合 40 轮以上深度角色扮演。
        </p>
      </div>
      <button class="gold-btn" @click="router.push('/stories')">前往聊天页按卡启用</button>
    </div>

    <div class="seg-tabs" style="margin-bottom: 20px">
      <button
        v-for="c in ['全部', '检查与防崩', '剧情工具', '预设与文风', '正则与渲染']"
        :key="c"
        :class="modCat === c ? 'on' : ''"
        @click="modCat = c"
      >
        {{ c }}
      </button>
    </div>

    <div class="stories" v-if="displayMods.length">
      <article v-for="m in displayMods" :key="m.id" class="session12" style="padding: 22px">
        <div class="mod-card-meta">
          <span class="mod-badge">{{ m.cat }}</span>
          <span>{{ m.mine ? (m.private?'仅自己可见':'已公开') : m.is_official ? '官方' : '创作者' }}</span>
        </div>
        <h3 style="font-size: 18px; margin-bottom: 8px">{{ m.name }}</h3>
        <p style="font-size: 13.5px; min-height: 44px; margin-bottom: 16px">{{ m.desc }}</p>
        <div class="mod-actions">
          <button class="soft" @click="selected=m">选择存档启用 →</button>
          <button v-if="m.mine" class="mod-visibility" :disabled="!!changing" @click="changeVisibility(m)">{{ changing===m.id?'更新中…':m.private?'公开到广场':'撤回公开' }}</button>
        </div>
      </article>
    </div>
    <div v-else class="empty">✧ 当前分类下暂无可用 MOD</div>

    <!-- Commercial Custom MOD Studio Modal -->
    <Teleport to="body">
      <div v-if="selected" class="xm-modal-mask" @click.self="selected=null"><section class="xm-picker"><button class="soft" style="float:right" @click="selected=null">关闭</button><h2>{{selected.name}}</h2><p>选择要启用这个模块的存档</p>
      <button class="row" v-for="s in appStore.sessions.filter(s=>!s.is_archived)" :key="s.id" @click="enableFor(s)">{{s.title}}　→</button>
      <button class="cta" v-if="!appStore.sessions.some(s=>!s.is_archived)" @click="router.push(appStore.user?'/':'/auth')">{{appStore.user?'先创建存档':'登录后启用'}}</button></section></div>
      <div v-if="showCreate" class="xm-modal-mask" @click.self="showCreate = false">
        <div class="xm-modal-box xm-com-modal mod-create-modal">
          <div class="com-modal-head">
            <div>
              <h2>创作自定义 MOD</h2>
              <p>先保存到私人区，可在自己的存档试用。确认公开后才进入广场。</p>
            </div>
            <button class="com-close" type="button" aria-label="关闭" @click="showCreate = false">✕</button>
          </div>

          <div class="mod-tpl-bar">
            <span>快捷参考模板</span>
            <div class="mod-tpl-list">
              <button
                v-for="tpl in starterTemplates"
                :key="tpl.label"
                type="button"
                class="mod-tpl-chip"
                @click="applyTemplate(tpl)"
              >
                {{ tpl.label }}
              </button>
            </div>
          </div>

          <div class="mod-type-grid">
            <button
              v-for="t in modTypeChoices"
              :key="t.id"
              type="button"
              :class="['mod-type-card', form.mod_type === t.id ? 'on' : '']"
              @click="form.mod_type = t.id"
            >
              <b>{{ t.label }}</b>
              <small>{{ t.desc }}</small>
            </button>
          </div>

          <div class="mod-form-grid">
            <label class="com-field">
              <span>MOD 名称</span>
              <input v-model="form.name" placeholder="例如：细腻心理描写增强" />
            </label>
            <label class="com-field">
              <span>一句话说明</span>
              <input v-model="form.description" placeholder="说明该模块会为对话带来什么变化" />
            </label>
          </div>

          <label class="com-field">
            <div class="com-field-head">
              <span>{{ form.mod_type === 'regex' ? '正则替换规则' : '提示词与行为指令' }}</span>
              <small>{{ form.prompt.length }} 字</small>
            </div>
            <textarea
              v-model="form.prompt"
              rows="5"
              :placeholder="
                form.mod_type === 'regex'
                  ? '输入匹配与替换规则，例如：/<think>[\\s\\S]*?<\\/think>/gi => &quot;&quot;'
                  : '清晰描述希望模型遵守的叙事风格、节奏控制或禁止项…'
              "
            ></textarea>
          </label>

          <label v-if="form.mod_type === 'preset'" class="mod-timing">
            <input type="checkbox" v-model="postHistory" />
            在对话历史后提示模型，适合校对输出格式
          </label>
          <div class="com-modal-foot">
            <button class="com-btn-ghost" type="button" @click="showCreate = false">取消</button>
            <button class="com-btn-primary" type="button" :disabled="saving" @click="createMod">
              {{ saving ? '正在保存…' : '保存私人 MOD' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </main>
</template>

<style scoped>
.mod-actions{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-top:auto}
.mod-visibility{color:inherit;background:none;border:none;padding:9px 4px;font-size:13px;cursor:pointer}
.mod-visibility:hover{text-decoration:underline;text-underline-offset:4px}
.session12{min-width:0;overflow-wrap:anywhere}

.mod-timing { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
.mod-timing input { width: 16px; height: 16px; flex: none; accent-color: var(--xm-shine); }
</style>
