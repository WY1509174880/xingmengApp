<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { appStore } from '../stores/app'
import { apiFetch } from '../api/client'

type Save = {id:string, mode:'free'|'original', title:string, episode:number, at:string}
const router=useRouter()
const saves=ref<Save[]>([])
const dialog=ref<HTMLDialogElement>()
const error=ref(false)
onMounted(async()=>{
  if(!appStore.user) return
  try { saves.value=await apiFetch('/api/v1/theater/saves') }
  catch { error.value=true }
})
function play(mode:'original'|'free', save?:string){
  dialog.value?.close()
  router.push({name:'summer',query:{mode,save}})
}
</script>

<template>
  <section class="summer-poster" aria-label="末班车前 · 夏澄">
    <div class="summer-copy">
      <div class="summer-label">✦　星梦剧场　 /　夏澄篇</div>
      <h1>末班车前</h1>
      <p>离末班车还有七分钟。夏澄把照片递给你，<br>而你的口袋里，藏着两张相邻的车票。</p>
      <div class="summer-start">
        <button @click="play('original')">▶　原作模式</button>
        <button @click="play('free')">✧　自由演绎</button>
        <button v-if="saves.length" @click="dialog?.showModal()">我的星轨　›</button>
      </div>
      <small>{{error?'暂时无法读取星轨，进入作品后可重试':'原作全两话 · 自由演绎按模型用量消耗星尘'}}</small>
    </div>
    <dialog ref="dialog" aria-label="我的星轨" @click.self="dialog?.close()">
      <div class="summer-list">
        <button class="summer-close" aria-label="关闭" @click="dialog?.close()">×</button>
        <h2>我的星轨</h2>
        <button v-for="s in saves" :key="s.id" @click="play(s.mode,s.id)">
          <span>{{s.mode==='free'?'自由演绎':'原作模式'}}　·　第 {{s.episode}} 话<br><strong>{{s.title}}</strong></span>
          <span>{{new Date(s.at).toLocaleDateString()}}　›</span>
        </button>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
.summer-poster{position:relative;isolation:isolate;background:#172849 url(/theater-assets/summer.png) center 30% / cover;border-radius:24px;overflow:hidden;color:#fff;margin:0 0 32px;box-shadow:0 15px 42px #0002}
.summer-copy{background:linear-gradient(90deg,#04152cee,rgba(6,19,46,.72) 28%,transparent 60%),linear-gradient(0deg,#06163399,transparent 40%);padding:clamp(30px,4.3vw,72px)}
.summer-label{letter-spacing:.18em;color:#c0f4ff;font-size:14px}
.summer-poster h1{font:600 clamp(42px,4.6vw,82px)/1.25 KaiTi,STKaiti,serif;color:#fff;letter-spacing:.12em;margin:18px 0}
.summer-poster p{font-size:16px;line-height:1.95;letter-spacing:.05em;text-shadow:0 1px 7px #05162b;margin:0}
.summer-start{display:flex;gap:12px;flex-wrap:wrap;margin:32px 0 14px}
.summer-poster button{border:1px solid #ddf5ff77;border-radius:32px;background:#10244191;backdrop-filter:blur(12px);font-size:15px;padding:12px 22px;color:#f0fbff;cursor:pointer}
.summer-start button:first-child{background:linear-gradient(110deg,#e8ffff,#9eeaff);font-weight:600;color:#102344}
.summer-poster button:hover{border-color:white;box-shadow:0 0 20px #96f6ff55}
.summer-poster small{color:#c6d8ef;font-size:13px}
.summer-poster dialog{margin:auto;position:fixed;width:min(500px,94vw);max-height:80dvh;border-radius:22px;color:#eeffff;background:#0a1a32;border:1px solid #bdedff50;padding:0}
.summer-poster dialog::backdrop{background:#05172e9c;backdrop-filter:blur(12px)}
.summer-list{display:grid;gap:14px;padding:24px}
.summer-list .summer-close{position:absolute;right:18px;top:18px;padding:7px 13px}
.summer-list button:not(.summer-close){text-align:left;display:flex;align-items:center;justify-content:space-between;gap:10px;border-radius:16px;font-size:13px;border-color:#87d9ff33;color:#bad7f1}
.summer-list strong{display:inline-block;color:#fff;font-size:16px;margin-top:6px}
@media(max-width:800px){.summer-copy{padding:145px 18px 25px;background:linear-gradient(0deg,#041530ed 25%,transparent 95%)}.summer-poster{background-position:55% top}.summer-poster p{font-size:14px}.summer-start{gap:7px;margin:18px 0 12px}.summer-start button{padding:9px 13px;font-size:14px}}
</style>
