<script setup lang="ts">
import {computed,ref} from 'vue'
import {api} from '../api/client'
import {showToast} from '../stores/app'
import StoryFlow from './StoryFlow.vue'
import type {Snapshot} from '../storyInline'
type Row={kind:string;name:string;value:string}
const rows=defineModel<Row[]>({required:true})
const emit=defineEmits<{uploading:[busy:boolean]}>()
const catalog=[
 ['微信','联系人',''],['QQ','群聊名称','群成员，用顿号分开'],['传音','传音者',''],
 ['定位','地点名称','微信联系人'],['立绘','角色 · 服装 · 表情','图片地址'],['CG','场景描述','图片地址'],['状态','状态名称','初始值，如 3 或 晴朗']
]
const expanded=ref(!!rows.value.length)
const preview=ref(false)
const uploading=ref<Row>()
const contacts=computed(()=>rows.value.filter(r=>r.kind==='微信'&&r.name.trim()))
function insert(kind:string){
 rows.value.push({kind,name:'',value:kind==='定位'?contacts.value[0]?.name||'':''})
 preview.value=false
}
function field(r:Row,i:number){return catalog.find(a=>a[0]===r.kind)?.[i]||''}
async function upload(r:Row,event:Event){
 const el=event.target as HTMLInputElement
 const file=el.files?.[0]
 if(!file||uploading.value)return
 uploading.value=r
 emit('uploading',true)
 try{r.value=(await api.uploadImage(file,'studio')).url}
 catch{showToast('图片上传失败，请重试或粘贴图片地址')}
 finally{uploading.value=undefined;emit('uploading',false);el.value=''}
}
const sample=computed(()=>{
 const record:Snapshot={marks:[],state:{}}
 let text=''
 for(const r of rows.value){
   const name=r.name||field(r,1)
   const kind=r.kind
   if(kind==='状态'){record.state![name]=r.value;continue}
   const at=text.length
   text+='·'
   if(['CG','立绘'].includes(kind)){
     if(/^(https?:\/\/|\/(?!\/))/i.test(r.value))record.marks.push({kind,name,at,size:1,url:r.value})
     else text=text.slice(0,-1)+'请添加图片以预览「'+name+'」'
   }else if(kind==='定位') record.marks.push({kind,name:r.value,at,size:1,text:name})
   else record.marks.push({kind,name,at,size:1,sender:kind==='QQ'?r.value.split(/[,、，]/)[0]||'群友':name,text:kind==='传音'?'今夜月明，山门外见。':'到了给我发条消息吧。'})
 }
 return {text,record}
})
</script>
<template>
  <div class="inline-kit">
    <button class="kit-head" type="button" :aria-expanded="expanded" @click="expanded=!expanded">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M12 2 2 7l10 5 10-5zM2 12l10 5 10-5M2 17l10 5 10-5"/></svg>
      <strong>正文组件</strong><small>{{rows.length?'已添加 '+rows.length+' 项':'可选'}}</small><span>{{expanded?'收起':'添加'}}</span>
    </button>
    <template v-if="expanded">
      <p>选好故事中可能出现的内容，AI 会随剧情穿插。作者已写好的部分可跳过。</p>
      <div class="kit-add"><button v-for="[kind] in catalog" :key="kind" :disabled="kind==='定位'&&!contacts.length" type="button" @click="insert(kind)">＋ {{kind==='QQ'?'QQ 群聊':kind}}</button></div>
      <small v-if="!contacts.length">填写微信联系人后可添加定位。</small>
      <div v-for="(row,i) in rows" :key="i" class="kit-row">
        <b>{{row.kind}}</b>
        <input v-model.trim="row.name" maxlength="48" :aria-label="field(row,1)" :placeholder="field(row,1)" />
        <select v-if="row.kind==='定位'" v-model="row.value" aria-label="定位发送人"><option v-for="c in contacts" :key="c.name">{{c.name}}</option></select>
        <template v-else-if="field(row,2)">
          <input v-model.trim="row.value" :aria-label="field(row,2)" :placeholder="field(row,2)" maxlength="512"/>
          <label v-if="['立绘','CG'].includes(row.kind)" class="kit-upload">{{uploading===row?'上传中…':'上传'}}<input type="file" accept="image/*" :disabled="!!uploading" @change="upload(row,$event)" /></label>
        </template>
        <button type="button" class="remove" :aria-label="'移除'+row.kind+row.name" :disabled="!!uploading" @click="rows.splice(i,1)">×</button>
      </div>
      <small v-if="rows.some(r=>r.kind==='状态')">纯整数会核对增减算式。状态仅供阅读，不会扣除真实物品。</small>
      <button v-if="rows.length" class="sample-btn" type="button" @click="preview=!preview">{{preview?'收起示例':'预览排版'}}</button>
      <div v-if="preview&&rows.length" class="kit-preview"><small>排版示例 · 实际内容随故事变化</small><StoryFlow v-bind="sample" live @preview="showToast('在聊天中可放大原图')"/></div>
    </template>
  </div>
</template>
<style scoped>
.inline-kit{margin:14px 0;padding:16px 18px;border:1px solid var(--line);background:color-mix(in srgb,var(--xm-shine) 5%,transparent);border-radius:16px;color:var(--xm-ink);line-height:1.6}
.inline-kit button{color:inherit;font:inherit;border:0;background:none;cursor:pointer;white-space:nowrap;padding:0}
.kit-head,.kit-add,.kit-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.kit-head{width:100%;text-align:left}
.kit-head svg{width:21px;color:var(--xm-shine)}
.kit-head span,.inline-kit .sample-btn{margin-left:auto;font-size:14px;color:var(--xm-shine)}
.inline-kit p,.inline-kit small{font-size:13px;color:var(--xm-sub)}
.kit-add{margin:14px 0 8px}
.kit-add button,.kit-upload{padding:6px 12px;border-radius:10px;background:color-mix(in srgb,var(--xm-shine) 11%,transparent);font-size:14px}
.kit-add button:hover,.kit-upload:hover{background:color-mix(in srgb,var(--xm-shine) 19%,transparent)}
.kit-add button:disabled{opacity:.48;cursor:default}
.kit-row{margin:12px 0}
.inline-kit .kit-row :is(input:not([type=file]),select){
 background:color-mix(in srgb,var(--xm-surface) 76%,transparent)!important;
 color:var(--xm-ink)!important;border:1px solid color-mix(in srgb,var(--xm-sub) 26%,transparent)!important;
 line-height:1.6;font-size:14px
}
.inline-kit .kit-row :is(input,select):focus{outline:2px solid var(--xm-shine)!important}
.inline-kit .kit-row input::placeholder{color:var(--xm-sub);opacity:.85}
.inline-kit .kit-row .remove:hover{color:var(--xm-shine);background:color-mix(in srgb,var(--xm-shine) 12%,transparent);border-radius:10px}
.kit-row+.kit-row{padding-top:2px}
@media(max-width:700px){.inline-kit .kit-row{display:grid;grid-template-columns:39px minmax(0,1fr) 34px}
.kit-row .remove{grid-area:1/3}.kit-row :is(input,select,.kit-upload){grid-column:2}}

.kit-row b{width:38px;font-size:14px}
.kit-row input,.kit-row select{min-width:0;flex:1 1 140px;width:100%;padding:9px 12px;border-radius:10px}
.kit-upload{position:relative;overflow:hidden;cursor:pointer}
.kit-upload input{position:absolute;inset:0;opacity:0;cursor:pointer}
.kit-upload:focus-within{outline:2px solid var(--xm-shine)}
.inline-kit .remove{font-size:20px;width:32px;color:var(--xm-sub)}
.inline-kit .sample-btn{display:block;margin-top:8px}
.kit-preview{max-width:660px;margin:12px auto 0}
</style>
