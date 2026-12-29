import { computed, shallowRef, watch } from 'vue'
import { appStore, showToast } from './stores/app'

export function cleanFences(s:string) {
  // Adjacent ST panels may wrap an already fenced document in a second HTML fence.
  s=s.replace(/^`{3}html[ \t]*\r?\n\s*(?=`{3}html[ \t]*\r?\n)/gim,'')
    .replace(/(^`{3}[ \t]*)\r?\n[ \t]*`{3}[ \t]*$/gm,'$1')
  return s.replace(/^`{3}[ \t]*(?:html?|xml|text)?[ \t]*\r?\n([\s\S]*?)^`{3}[ \t]*\r?$/gim,
    (all, body) => /<[a-z!]/i.test(body) ? body.trim() : all)
}

// Render from the stored original, never feed a previous HTML transformation back into a rule.
export function useStDisplay(card:()=>any, enabled:()=>string[], rows:()=>any[]) {
  const active = computed(() => {
    const chosen = new Set((enabled() || []).filter(id => !id.includes(':')))
    const local = card()?.mods || []
    const global = appStore.mods.filter(m => chosen.has(m.id) && !local.some((l:any)=>l.id===m.id))
    return [...local, ...global].filter(m => chosen.size ? chosen.has(m.id) : m.is_default_enabled)
  })
  const scripts=computed(()=>active.value.filter(m=>m.mod_type==='st_script' && card()?.mods?.some((x:any)=>x.id===m.id))
    .sort((a,b)=>a.config_json.st_order-b.config_json.st_order)
    .map(m=>m.config_json.content).filter(s=>typeof s==='string'))
  const rules = computed(() => {
    return active.value.filter(m => m.mod_type==='regex')
      .map(m=>m.config_json).filter(r=>r?.find_regex && r.scope!=='prompt' &&
        (!Array.isArray(r.placement) || r.placement.includes(2) || r.placement.includes(1)))
      .sort((a,b)=>(a.st_order??0)-(b.st_order??0))
      .map(r=>({find_regex:r.find_regex,replace_string:r.replace_string,placement:Array.isArray(r.placement)?Array.from(r.placement):[2],min:r.min_depth,max:r.max_depth,legacy:!('min_depth' in r)}))
  })
  const rendered=shallowRef<Record<string,string>>({})
  const pending=shallowRef(false)
  const inputs=computed(()=>{
    const list=rows().filter(t=>!String(t.id).startsWith('tmp_'))
    const depthRules=rules.value.filter(r=>r.min!=null || r.max!=null)
    const hasUserRules=rules.value.some(r=>r.placement.includes(1))
    return list.flatMap((t,i)=>{
      if(t.role==='user' && !hasUserRules)return []
      const depth=list.length-i-1
      const enabled=depthRules.map(r=>depth>=(r.min??0)&&depth<=(r.max??Infinity)?1:0).join('')
      return [[t.id,t.raw_content||t.content||'',depth,enabled,!!t.stat_data && Object.keys(t.stat_data).length>0,t.role==='user'?1:2]]
    })
  })
  watch([rules,inputs],([list,source],prev,cleanup)=>{
    const cached = list===prev[0] ? rendered.value : {}
    const old = new Map(prev[1]?.map(a=>[a[0],a] as const))
    const next:Record<string,string>={}
    const turns=source.filter(([id,raw,,enabled,hasData,placement])=>{
      if(old.get(id)?.[5]!==placement || old.get(id)?.[1]!==raw || old.get(id)?.[3]!==enabled || old.get(id)?.[4]!==hasData || cached[id]===undefined) return true
      next[id]=cached[id]
      return false
    })
    rendered.value=next
    pending.value=!!(list.length && turns.length)
    if(!pending.value)return
    const worker=new Worker(new URL('./stDisplay.worker.ts',import.meta.url),{type:'module'})
    function stop(){worker.terminate();clearTimeout(timer)}
    function fail(){
      stop()
      pending.value=false
      showToast('角色卡排版未完成，已保留原文')
    }
    const timer=setTimeout(fail,2400)
    cleanup(stop)
    worker.onerror=fail
    worker.onmessage=({data})=>{
      stop()
      rendered.value={...next,...data.output}
      pending.value=false
      if(data.invalid)showToast('部分角色卡排版规则无法应用')
    }
    const mods=enabled()||[]
    const hideThink=!mods.some(x=>x.startsWith('regex:')) || mods.includes('regex:hide_think')
    worker.postMessage({rules:list,turns:turns.map(([id,raw,depth,,hasData,placement])=>({id,source:raw,depth,hasData,placement})),hideThink})
  },{immediate:true})
  return {rendered,pending,scripts}
}
