<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, isLiteSession } from '../api/client'
import { appStore,showToast } from '../stores/app'

const router = useRouter()

const props = defineProps<{
  show: boolean
  card: any
  session?: any
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const cardMods = ref<any[]>([])
const preflight = ref<'off' | 'standard' | 'strict'>('standard')
const syncing = ref(false)
const ids=ref<string[]>([])
function cache(){return 'xm_card_mods_'+appStore.user?.id+'_'+props.card.id}
watch(()=>props.show, async open=>{
 if(!open||!props.card)return
 const saved=localStorage.getItem(cache()+'_preflight')
 preflight.value=props.session?.preflight_level||(saved==='strict'||saved==='off'||saved==='standard'?saved:props.card.default_preflight_mode||'standard')
 try{
  const list=(await api.getCardMods(props.card.id)).items
  cardMods.value=[...new Map([...list,...appStore.mods].map(m=>[m.id,m])).values()]
  const selected:string[]=props.session?.enabled_mod_ids??JSON.parse(localStorage.getItem(cache())||'[]')
  ids.value=selected.some(id=>!id.includes(':'))?selected:list.filter((m:any)=>m.is_default_enabled).map((m:any)=>m.id)
 }catch{showToast('模块加载失败，请重试')}
})
async function toggle(m:any){
 if(!appStore.user)return showToast('请先登录')
 const next=ids.value.filter(id=>id!=='none'&&!id.includes(':'))
 if(next.includes(m.id))next.splice(next.indexOf(m.id),1)
 else next.push(m.id)
 if(!next.length)next.push('none')
 syncing.value=true
 try{
 if(props.session){await api.patchSession(props.session.id,{enabled_mod_ids:next});props.session.enabled_mod_ids=next}
 else localStorage.setItem(cache(),JSON.stringify(next))
 ids.value=next
 showToast(props.session?'本存档已同步':'下次开局生效')
 }catch{showToast('保存失败，请重试')}finally{syncing.value=false}
}

async function setPreflight(mode: 'off' | 'standard' | 'strict') {
  if (props.session?.id) {
    try {
      await api.patchSession(props.session.id, { preflight_level: mode })
      props.session.preflight_level = mode
    } catch (e: any) {
      showToast('同步剧情检查等级失败：' + e.message)
      return
    }
  } else {
    localStorage.setItem(cache()+'_preflight',mode)
  }
  preflight.value=mode
  showToast('本卡剧情检查已切换为：' + ({ off: '关闭', standard: '标准', strict: '增强' }[mode]))
}
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="xm-modal-mask xm-drawer-mask" @click.self="emit('close')">
      <aside class="xm-drawer-panel">
        <header class="drawer-top">
          <div class="drawer-title-group">
            <h2>MOD 与本卡配置</h2>
            <p>{{ card?.title || '当前角色卡' }} · {{ session?.id ? '仅对本存档生效' : '仅影响本机下次开局' }}</p>
          </div>
          <button class="com-close" type="button" aria-label="关闭" @click="emit('close')">✕</button>
        </header>

        <div class="drawer-scroll">
          <section class="drawer-sec">
            <div class="drawer-sec-head"><h3>作品与广场模块</h3><span>{{syncing?'同步中':'按需启用'}}</span></div>
            <button type="button" class="drawer-row xm-mod-row" v-for="m in cardMods" :key="m.id" :aria-pressed="ids.includes(m.id)" :disabled="syncing" @click="toggle(m)">
              <span class="drawer-row-copy"><b>{{m.name}}</b><small>{{m.mod_type==='st_script'?'卡内脚本':m.mod_type==='regex'?'回复排版':m.mod_type==='preset'?'文风与预设':'剧情检查'}}</small></span>
              <span class="drawer-tag">{{ids.includes(m.id)?'已启用':'启用'}}</span>
            </button>
            <p v-if="!cardMods.length">暂无可选模块</p>
          </section>
          <section class="drawer-sec">
            <div class="drawer-sec-head">
              <h3>剧情与文风检查</h3>
              <span>{{ isLiteSession(session) ? '仅使用主模型 · 记忆由卡片管理' : '题材检查按需启用 MOD' }}</span>
            </div>
            <div class="drawer-seg-box">
              <div class="drawer-seg">
                <button type="button" :class="{ on: preflight === 'off' }" @click="setPreflight('off')">关闭</button>
                <button type="button" :class="{ on: preflight === 'standard' }" @click="setPreflight('standard')">标准</button>
                <button type="button" :class="{ on: preflight === 'strict' }" @click="setPreflight('strict')">增强</button>
              </div>
              <p class="drawer-seg-hint">
                {{
                  preflight === 'off'
                    ? '关闭系统预检，保留角色卡原有设定。'
                    : isLiteSession(session)
                      ? (preflight === 'standard' ? '让主模型核对知情范围、文风与状态。' : '请主模型在输出前再次核对人物与数值，不额外调用模型。')
                    : preflight === 'standard'
                      ? '检查人物知情范围、状态衔接和文风。上一轮有冲突时追加预检。'
                      : '生成前由辅助模型核对人物、状态和文风。超时后按本轮规则继续。'
                }}
              </p>
            </div>
          </section>
        </div>

        <footer class="drawer-bottom">
          <button
            type="button"
            class="drawer-plaza-btn"
            @click="emit('close'); router.push('/mods')"
          >
            <span>浏览完整 MOD 广场</span>
            <span>→</span>
          </button>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
