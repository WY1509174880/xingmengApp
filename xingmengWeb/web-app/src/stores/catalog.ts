import { ref, computed, watch, onScopeDispose } from 'vue'
import { api } from '../api/client'
import { appStore, showToast } from './app'

export function useCatalog(filters:()=>Record<string,string|undefined>) {
  const rows=ref<any[]>([])
  const more=ref(false)
  const busy=ref(false)
  const failed=ref(false)
  let generation=0
  const params=computed(filters)
  async function load(next=false){
    const token=++generation
    busy.value=true
    failed.value=false
    try{
      const result=await api.listCards({...params.value,limit:24,offset:next?rows.value.length:0})
      if(token!==generation)return
      rows.value=next?[...rows.value,...result.items]:result.items
      more.value=!!result.has_more
    }catch{
      if(token===generation){failed.value=true;showToast('作品列表加载失败，请重试')}
    }finally{if(token===generation)busy.value=false}
  }
  watch([params,()=>appStore.cards],([p,initial],_,cleanup)=>{
    generation++
    rows.value=[]
    more.value=false
    failed.value=false
    if(!Object.values(p).some(Boolean)){
      rows.value=initial
      more.value=appStore.cardsMore
      busy.value=false
      return
    }
    busy.value=true
    const id=setTimeout(()=>load(),p.q?240:0)
    cleanup(()=>clearTimeout(id))
  },{immediate:true})
  onScopeDispose(()=>generation++)
  return {rows, more, busy, failed, load}
}
