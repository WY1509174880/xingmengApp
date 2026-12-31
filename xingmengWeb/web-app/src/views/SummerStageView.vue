<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiFetch } from '../api/client'
import { refreshUserAndWallet } from '../stores/app'

const router = useRouter()
const route = useRoute()
const player = ref<HTMLIFrameElement>()
const mode = route.query.mode === 'free' ? 'free' : 'original'
const uuid = /^[a-f0-9-]{36}$/i
const save = String(route.query.save || '')
const url = computed(() => '/theater-summer/index.html' + (uuid.test(save) ? '?save='+save : '') + '#'+mode)
type StageRequest = { sid: string, controller: AbortController, cancelling?: Promise<unknown> }
const requests = new Map<string, StageRequest>()
const root = '/api/v1/theater/'
function call(path:string, body:unknown, signal?:AbortSignal) {
  return apiFetch(root+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal})
}
function cancel(requestId: string, request: StageRequest) {
  request.cancelling ??= call(request.sid+'/cancel/'+requestId,{})
  request.controller.abort()
  return request.cancelling
}
async function handle(event:MessageEvent) {
  const frame = player.value?.contentWindow
  if (!frame || event.source !== frame || event.origin !== location.origin || event.data?.channel !== 'xm-summer') return
  const {id, method, data} = event.data
  if (!uuid.test(id) || !data) return
  const respond = (result:object) => frame.postMessage({channel:'xm-summer',id,...result},location.origin)
  try {
    if (method === 'navigate' || method === 'exit') {
      respond({value:true})
      if (method === 'exit') await router.push('/theater')
      else await router.replace({name:'summer',query:{mode:data.mode==='free'?'free':'original',
        save:uuid.test(data.save)?data.save:undefined}})
      return
    }
    const {sid,...body} = data
    if (method==='open') {
      respond({value:await call('open',body)})
      return
    }
    if (!uuid.test(sid)) return
    if (method==='restore') {
      respond({value:await call(sid+'/restore',body)})
    } else if (method==='cancel' && uuid.test(body.request_id)) {
      const request = requests.get(body.request_id)
      respond({value:request?.sid === sid ? await cancel(body.request_id, request) : {ok:false}})
    } else if (method==='turn' && uuid.test(body.request_id)) {
      const request: StageRequest = {sid, controller:new AbortController()}
      requests.set(body.request_id, request)
      try {
        const value = await call(sid+'/turn',body,request.controller.signal)
        respond({value})
        if (value.mode==='free') void refreshUserAndWallet()
      } catch (error) {
        if (!request.cancelling) throw error
        // Keep the player locked until the server has handled the cancellation.
        await request.cancelling
        respond({error:{message:'已停止等待', code:'CANCELLED', status:409}})
      } finally {requests.delete(body.request_id)}
    }
  } catch (error:any) {
    respond({error:{message:error.name==='AbortError'?'已取消演出':error.message,code:error.code,status:error.status}})
  }
}
window.addEventListener('message', handle)
onBeforeUnmount(()=>{
  window.removeEventListener('message',handle)
  for (const [key,item] of requests) {
    void cancel(key,item).catch(()=>{})
  }
})
</script>

<template>
  <iframe ref="player" class="summer-runtime" :src="url" allowfullscreen title="末班车前 · 夏澄" />
</template>

<style scoped>
.summer-runtime { position:fixed; inset:0; width:100%; height:100%; border:0; background:#071631; z-index:100; }
</style>
