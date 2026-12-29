<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ThemeName } from '../stores/app'
import type {Host} from '../tavern/host'
import tableApi from '../tavern/tables.js?raw'
import historyApi from '../tavern/history.js?raw'
import hostDom from '../tavern/hostDom.js?raw'
import {localLibraries, recoverImports} from '../tavern/dependencies'
import resources from '../tavern/resources.js?raw'
import modules from '../tavern/modules.js?raw'
import operations from '../tavern/operations.js?raw'
import { useConfirmAction } from '../confirmAction'
import nativeRoutes from '../tavern/routes.js?raw'
import bridge from '../cardBridge.js?raw'
import { readCard, writeCard } from '../cardStorage'
import { showToast } from '../stores/app'
import { ST_RUNTIME_SHIM } from '../stRuntimeShim'

const props = defineProps<{ host?:Host; greetings?:string[]; html: string; raw?: string; index?: number; size: number; theme: ThemeName; worldbook?: any[]; scripts?: string[]; regexes?:any[]; scope?:string; state?:any; userName?:string; charName?:string; generate?:(text:string,isolated:boolean,context?:string)=>Promise<any> }>()
const emit = defineEmits<{
  swipe:[index:number]
  resize: []
  replace: [content:string]
  fill: [text:string]
  prompt: [text:string]
  send: [text: string, opts: Record<string, unknown>]
  preview: [url: string, caption: string]
  copy: [text: string]
  stage: [action: Record<string, unknown>]
}>()
const frame = ref<HTMLIFrameElement>()
const isFullDoc = computed(() => /<(?:!doctype|html|body|head)\b/i.test(props.html))
const usesViewportHeight = computed(() => isFullDoc.value && /(?:^|[;{\s])(?:min-)?height\s*:[^;}]*\b\d+vh\b/i.test(props.html))
const height = ref(usesViewportHeight.value ? 660 : 44)
// Resize the isolated viewport, leaving author units, breakpoints and pointer events intact.
const panel=ref<HTMLElement>()
const available=ref(0)
const virtualWidth=ref(0)
const originalSize=ref(false)
const fitScale=computed(()=>originalSize.value || !virtualWidth.value || !available.value ? 1 : Math.min(1,available.value/virtualWidth.value))
let panelObserver: ResizeObserver | undefined
function resetFit(){
  virtualWidth.value=0
  originalSize.value=false
}
watch(()=>props.html,resetFit)
const channel = crypto.getRandomValues(new Uint32Array(4)).join('-')
const initialTheme = props.theme
const openedAt = new Date()
const text = (value: unknown) => typeof value === 'string' ? value : ''

function normalizedWorldbook() {
  return (props.worldbook || []).map((w: any, idx: number) => ({
    uid: idx,
    comment: String(w.title || w.name || ''),
    name: String(w.title || w.name || ''),
    key: Array.isArray(w.keywords) ? w.keywords.map((k: any) => String(k)) : [],
    keys: Array.isArray(w.keywords) ? w.keywords.map((k: any) => String(k)) : [],
    content: String(w.content || ''),
    enabled: w.is_enabled !== false,
    disable: w.is_enabled === false,
    constant: Boolean(w.is_constant),
    order: Number(w.priority ?? 100),
  }))
}

const area=props.scope || ''
const firstSnapshot=props.host?.snapshot
let snapshot=firstSnapshot
const usesHost=()=>props.host && (props.scripts?.length || /<script\b|\son\w+\s*=/i.test(props.html))
function syncHost(){
  if(!usesHost() || (props.scope||'')!==area || !snapshot)return
  frame.value?.contentWindow?.postMessage({xm:1,channel,type:'xm:host',snapshot:JSON.parse(JSON.stringify(snapshot))},'*')
}
watch(()=>props.host?.snapshot,current=>{snapshot=current;syncHost()})
const ask=useConfirmAction()
const waiting=ref<{label:string;resolve:(ok:boolean)=>void}|null>(null)
function decide(accepted:boolean){
  const pending=waiting.value
  waiting.value=null
  pending?.resolve(accepted)
}
onBeforeUnmount(()=>decide(false))
async function approve(operation:string,args:any,current:HTMLIFrameElement){
  const activated=navigator.userActivation?.isActive && document.activeElement===current
  if(operation==='download' && activated)return
  const label=operation==='quiet'?'静默推理':operation==='edit'?'修改 '+args.changes.length+' 条消息':'导出文件'
  if(!activated){
    if(waiting.value || !await new Promise<boolean>(resolve=>{waiting.value={label,resolve}}))
      throw new Error('未授权卡片操作')
  }
  const help=operation==='quiet'?'使用当前存档模型，最多输出 '+args.max_tokens+' tokens，按用量计费。结果仅返回给卡片，不新增聊天消息。':
    operation==='edit'?'将更新当前分支的云端记录。受影响的剧情记忆会重新计算。':'将卡片生成的文件保存到本机。'
  if(!await ask('卡片请求'+label,help,'允许'+label))throw new Error('已取消'+label)
}
function download({blob,name}:{blob:Blob; name:string}){
  if(!(blob instanceof Blob)||blob.size>32*1024*1024)throw new Error('文件无效或大于 32 MB')
  const safe=String(name).replace(/[\\/:*?"<>|\u0000-\u001f\u202a-\u202e\u2066-\u2069]/g,'_').slice(-150)
  if(!/\.(?:jsonl?|txt|md|csv|tsv|xlsx?|ods|png|jpe?g|webp|zip|pdf|ya?ml)$/i.test(safe))
    throw new Error('不支持此文件扩展名')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(blob)
  a.download=safe
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),60000)
}
const confirmTurn=ref(false)
const seed = () => ({localStorage:readCard(area),sessionStorage:readCard(area,'sessionStorage')})
const failed = ref(false)
const revision = ref(0)
const opening = ref<null | (()=>Promise<void>)>(null)
function approveOpening(event: MouseEvent) {
  if (!event.isTrusted) return
  const generate = opening.value
  opening.value = null
  void generate?.()
}
function reloadFrame() {
  failed.value = false
  opening.value = null
  revision.value++
}
watch(() => props.html, () => { failed.value = false; opening.value = null })
function syncCard(e:Event) {
  const {scope,key,entries}=(e as CustomEvent).detail
  if(scope===area)frame.value?.contentWindow?.postMessage({xm:1,channel,type:'xm:sync',key,entries},'*')
}

async function receive(e: MessageEvent) {
  const current = frame.value
  const d = e.data
  if (!current || e.source !== current.contentWindow) return
  // Legacy frontend-helper command envelopes predate the xm channel.
  if(d?.request==='command' && typeof d.commandText==='string'){
    if((props.scope||'')===area && navigator.userActivation?.isActive && document.activeElement===current)
      current.contentWindow?.postMessage({channel,type:'xm:legacy_command',command:d.commandText},'*')
    return
  }
  if(d?.xm!==1 || d.channel!==channel)return
  const p = d.payload
  if (d.type === 'xm:script_error') { failed.value = true; return }
  if (d.type === 'xm:ready') {syncHost();return syncReading()}
  if (d.type === 'xm:resize') {
    if (!Number.isFinite(p?.height) || p.height < 0) return
    if (available.value && !originalSize.value && Number.isFinite(p.width) &&
      Number.isFinite(p.viewport) && Math.abs(p.viewport-(virtualWidth.value||available.value))<3 &&
      p.width>p.viewport+8 && p.width<=2400) {
      // Bounded probes also cover responsive cards with off-screen panels below a breakpoint.
      const nextWidth=Math.min(Math.ceil(p.width),Math.max(720,Math.ceil(available.value*1.32)))
      virtualWidth.value=virtualWidth.value && p.width>virtualWidth.value+8 ? Math.ceil(p.width) : nextWidth
    }
    const minH = usesViewportHeight.value ? 620 : 24
    const next = Math.min(36000, Math.max(minH, Math.ceil(p.height)))
    if (next !== height.value) {
      height.value = next
      emit('resize')
    }
    return
  }
  if(!p || typeof p!=='object' || (props.scope||'')!==area)return
  const answer=(value?:unknown,error?:string)=>current.contentWindow?.postMessage({
    channel,type:'xm:result',id:p.id,value,error
  },'*')
  if(d.type==='xm:request'){
    try{
      if(!props.host)throw new Error('请进入会话后重试')
      if(['download','quiet','edit'].includes(p.operation)){
        await approve(p.operation,p.args,current)
        if(frame.value!==current || (props.scope||'')!==area)return
        if(p.operation==='download'){download(p.args);answer(true);return}
      }
      const value=await props.host.request(p.operation,p.args)
      if(frame.value===current && (props.scope||'')===area)answer(value)
    }catch(err:any){answer(null,err.message)}
    return
  }
  if(d.type==='xm:store'){
    try{writeCard(area,p)}catch{showToast('卡内存档写入失败，请检查浏览器可用空间')}
    return
  }
  // An automatic greeting must stay outside the author's grid and viewport.
  // Keep this pending until a trusted click. Never trigger generation during replay.
  if (d.type === 'xm:generate') {
    const generate = async () => {
      if(frame.value!==current || (props.scope||'')!==area) return
      try{
        if(!props.generate || !text(p.text).trim())throw new Error('请进入会话后生成')
        answer(await props.generate(p.text, p.isolated===true,text(p.context)))
      }catch(err:any){answer(null,err.message);showToast(err.message)}
    }
    if(!p.confirmTurn && navigator.userActivation?.isActive && document.activeElement===current) await generate()
    else if(!opening.value){confirmTurn.value=!!p.confirmTurn;opening.value=generate}
    else answer(null,'已有待确认的生成请求')
    return
  }
  // Replaying history must never send another turn or modify the active branch.
  if (!navigator.userActivation?.isActive || document.activeElement !== current || !p || typeof p !== 'object') {
    if(d.type==='xm:replace' || d.type==='xm:clipboard')answer(null,'请先点击卡片控件')
    return
  }
  switch (d.type) {
    case 'xm:swipe':
      if(Number.isInteger(p.index) && props.greetings?.[p.index])emit('swipe',p.index)
      break
    case 'xm:replace':
      if(text(p.content).trim()){answer(true);emit('replace',p.content)}
      else answer(null,'缺少卡片内容')
      break
    case 'xm:clipboard':
      try{
        try{
          await navigator.clipboard.writeText(text(p.text))
        }catch{
          // A browser may deny async writes while the focused document is a sandbox.
          const field=document.createElement('textarea')
          field.style.cssText='position:fixed;left:-10000px;top:0'
          field.value=text(p.text)
          document.body.append(field)
          try{
            field.select()
            if(!document.execCommand('copy'))throw new Error('clipboard denied')
          }finally{field.remove();current.focus({preventScroll:true})}
        }
        answer(true)
        showToast('已复制到剪贴板')
      }catch{
        answer(null,'复制失败')
        showToast('复制失败，请手动复制预览内容')
      }
      break
    case 'xm:notice': showToast(text(p.text).slice(0,180)); break
    case 'xm:prompt': emit('prompt',text(p.text));break
    case 'xm:start_story':
    case 'xm:send_message': {
      const input = text(d.type === 'xm:start_story' ? p.opening_text : p.text).trim()
      if (input) emit('send', input, p)
      break
    }
    case 'xm:fill':
      if(text(p.text)) emit('fill',p.text)
      break
    case 'xm:preview_image':
      if (text(p.url)) emit('preview', p.url, text(p.caption))
      break
    case 'xm:copy':
      if (typeof p.text === 'string') emit('copy', p.text)
      break
    case 'xm:stage_action':
      emit('stage', p)
  }
}

// A theme change should not reset an author's script, form or open details.
function syncReading() {
  frame.value?.contentWindow?.postMessage({
    xm: 1, channel, type: 'xm:theme_change', payload: { theme: props.theme, size: props.size },
  }, '*')
}
watch(() => [props.theme, props.size], syncReading)
onMounted(() => {
  panelObserver=new ResizeObserver(([entry])=>{
    const w=Math.floor(entry.contentRect.width)
    if(w>0 && w!==available.value){
      available.value=w
      resetFit()
      syncReading()
    }
  })
  if(panel.value)panelObserver.observe(panel.value)
  window.addEventListener('message', receive)
  window.addEventListener('xm:card-sync',syncCard)
})
onBeforeUnmount(() => {panelObserver?.disconnect();window.removeEventListener('message', receive);window.removeEventListener('xm:card-sync',syncCard)})

function asScriptLiteral(value:unknown) {
  return JSON.stringify(value).replace(/</g,'\\u003c')
}
// Some legacy ST options access only the composer via jQuery, or read ST shims off window.parent.
// Relay those safe ST globals to the frame-local shim without granting access to the parent host.
function bindHost(code:string){
  return code
    .replace(/\b(?:window\.)?(?:parent|top)(?:\?\.|\.)document\b/g,'window.Xingmeng.hostDocument')
    .replace(/(?<![\w.])(?:parent|top)(?:\?\.|\.)(?=(?:jQuery\b|\$|SillyTavern\b|TavernHelper\b))/g,'window.Xingmeng.hostWindow.')
    .replace(/\b(?:window|globalThis)\.(?:parent|top)\b(?!\??\.postMessage\b)/g,'window.Xingmeng.hostWindow')
}
function bridgeComposer(source:string) {
  // Exports sometimes auto-link a URL inside an attribute, JS fallback or CSS.
  // Only unwrap identical label + target in a resource slot, never prose links.
  source = source.replace(/((?:\b(?:src|href|poster)\s*=\s*|url\(\s*|@import\s+)(["']))\[(https?:\/\/[^\s"'<>[\]]{1,4096})\]\(\3\)(?=\2)/gi, '$1$3')
  return localLibraries(source).replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi, script =>
    bindHost(/<script\b[^>]*type\s*=\s*["']module/i.test(script)?recoverImports(script):script)
      .replace(/\b(?:window\.)?(?:parent|top)\.document\.(?:getElementById|querySelector)\(\s*['"]#?send_textarea['"]\s*\)/g,'window.Xingmeng.input')
      .replace(/\$\(\s*(?:window\.)?parent\.document\s*\)\.find\(\s*['"]#send_textarea['"]\s*\)/g,'window.Xingmeng.composer()')
      .replace(/\b(?:window\.)?(?:parent|top)\.(TavernHelper|SillyTavern|EjsTemplate|Mvu|toastr|getTavernHelperVersion|getLorebookEntries|getCharLorebooks|getVariables|triggerSlash)\b/g,'window.$1')
      .replace(/\b(?:window\.)?(?:parent|top)\.document\b/g,'window.Xingmeng.hostDocument')
      .replace(/\b(?:window\.)?(?:top|parent)(?:\?\.|\.)AutoCardUpdaterAPI\b/g,'window.AutoCardUpdaterAPI')
      .replace(/\b(?:window\.)?(?:parent|top)\.(?=[A-Z][A-Z0-9_]*\b|get[A-Z]\w*\b|event(?:On|Emit)\b)/g,'window.')
      .replace(/\{\{time\}\}/gi,()=>openedAt.toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'}))
      .replace(/\b(?:const|let)\s+\$\s*=/g,'var $ ='))
}
const optionalLibraries=computed(()=>{
  const source=[props.html,...(props.scripts||[])].join('\n')
  const tags=[]
  if(source.includes('/npm/pinia/+esm'))tags.push('pinia.iife.prod.js')
  if(source.includes('/npm/opencc-js/+esm'))tags.push('full.js')
  return tags.map(name=>'<script src="'+window.location.origin+'/vendor/st/'+name+'"><\/script>').join('')
})
const vueVendorTag = computed(() =>
  (props.scripts?.length || isFullDoc.value || /Vue|createApp|cdn\.|load\(|\/npm\/pinia/i.test(props.html))
    ? `<script src="${window.location.origin}/vendor/vue.global.prod.js"><\/script><script src="${window.location.origin}/vendor/vue-router.global.prod.js"><\/script><script src="${window.location.origin}/vendor/ejs.min.js"><\/script>`
    : '',
)
// Keep helper code in the sandbox. Separate module scopes prevent global name collisions.
const authorScripts=computed(()=>(props.scripts||[]).map(code=>
  '<script type="module">'+bindHost(recoverImports(code))
    // Some ST export tools append dialogue-closing tags after a JS statement.
    .replace(/;[ \t]*<\/(?:user|char|assistant)>[ \t]*$/gim,';')
    .replace(/\b(?:window\.)?(?:parent|top)\.document\b/g,'document')
    .replace(/\(\s*window\.(?:parent|top)\s*\|\|\s*window\s*\)\.document\b/g,'document')
    .replace(/\btypeof\s+window\.parent\s*!==?\s*['"]undefined['"]\s*\?\s*window\.parent\s*:\s*window\b/g,'window')
    .replace(/\bimport\s*\((?=\s*(?:[a-zA-Z_$]\w*\s*(?:\.|\+)|["']https?:))/g,'window.Xingmeng.importModule(')
    .replace(/<\/script/gi,'<\\/script')+'<\/script>'
).join(''))
const storageSeed = computed(() => {
  // Refresh the branch-local snapshot only on an explicit retry, not on every keystroke.
  void revision.value
  return JSON.stringify(seed())
})
const doc = computed(() => `<!doctype html>
<html lang="zh-CN" data-xm-theme="${initialTheme}">
<meta charset="utf-8"><meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="form-action 'none'">
${/\bXLSX\b/i.test(props.html) || props.scripts?.some(code=>/\bXLSX\b/i.test(code)) ? '<script src="'+window.location.origin+'/vendor/xlsx.full.min.js"><\/script>' : ''}
${/<script\b/i.test(props.html) || props.scripts?.length ? '<script src="'+window.location.origin+'/vendor/st-libs-idb.js"><\/script>' : ''}
${vueVendorTag.value}${optionalLibraries.value}
${props.scripts?.length || /(?:jquery|\$\(|\.parent\b|\.top\b)/i.test(props.html) ? '<script src="'+window.location.origin+'/vendor/jquery-3.7.1.min.js"><\/script>' : ''}
${[props.html,...(props.scripts||[])].some(s=>/\.(?:draggable|resizable|sortable|droppable)\s*\(|jquery-ui/i.test(s)) ? '<script src="'+window.location.origin+'/vendor/st/jquery-ui.min.js"><\/script>' : ''}
${props.scripts?.length || /\b(?:YAML|z\.object)\b/.test(props.html) ? '<script src="'+window.location.origin+'/vendor/st-libs.js"><\/script>' : ''}
<style>
@layer xm_base {
  :where(html) {
    color-scheme:dark; --ink:#f2f5ff; --accent:#a9e2ff; --panel:#8398ba20;
    --head:#83beff22; --line:#adcffe33; --hover:#76baff33;
  }
  :where(html[data-xm-theme="light"]) {
    color-scheme:light; --ink:#282737; --accent:#305b88; --panel:#547aaa0c;
    --head:#547aaa19; --line:#44689933; --hover:#497fc523;
  }
  :where(html[data-xm-theme="sakura"]) {
    color-scheme:dark; --ink:#fff2f7; --accent:#ffb5d2; --panel:#ffc2dc0e;
    --head:#ff98c526; --line:#ffcbe43b; --hover:#ffa5c933;
  }
  :where(html,body){background:transparent;overflow-x:auto;overflow-y:hidden;max-width:100%;box-sizing:border-box}
  :where(body){display:flow-root;margin:0;font:var(--xm-size,16px)/1.9 system-ui;color:var(--ink);overflow-wrap:anywhere;white-space:pre-wrap}
  :where(body.xm-document){white-space:normal;line-height:normal;margin-inline:auto}
  :where(body:not(.xm-document) :is(div,section,main,article,form,nav,ul,ol,table,header,footer):has(> :is(div,section,button,style,form,li,article,header,nav,table,p))){white-space:normal}
  :where(body:not(.xm-document) > hr){margin-block:6px}
  :where([data-xm-surface="light"]){color:#302a38;color-scheme:light}
  :where([data-xm-surface="dark"]){color:#fff4f9;color-scheme:dark}
  :where(*){scrollbar-width:thin;scrollbar-color:var(--line) transparent}
  :where(*::-webkit-scrollbar){width:6px;height:6px}
  :where(*::-webkit-scrollbar-track){background:transparent}
  :where(*::-webkit-scrollbar-thumb){background:var(--line);border-radius:99px}
  :where(button){cursor:pointer}
  :where(body.xm-document > :is(div,main,section,article,form)){max-width:100%;box-sizing:border-box}
  :where(img){max-width:100%;height:auto}
  :where(.xm-md-img){display:block;margin:12px auto;border-radius:10px;max-height:620px}
  :where(.xm-md-act){opacity:.84}
  :where(.xm-md-h){margin:14px 0 6px;font-size:1.05em;font-weight:700;color:var(--accent);line-height:1.45}
  :where(.xm-md-quote){margin:8px 0;padding:8px 12px;border-left:3px solid var(--accent);background:var(--panel);border-radius:0 10px 10px 0;white-space:pre-wrap;line-height:1.75}
  :where(.xm-md-code){padding:1px 6px;border-radius:6px;background:var(--head);color:var(--accent);font-family:ui-monospace,Consolas,monospace;font-size:.9em}
  :where(.xm-md-hr){border:0;border-top:1px solid var(--line);margin:14px 0}
  :where(body:not(.xm-document)) :where(details){box-sizing:border-box;max-width:100%;margin:12px 0 0;padding:0 14px;white-space:pre-wrap;overflow-x:auto;background:var(--panel);border:1px solid var(--line);border-radius:14px;scrollbar-width:thin;line-height:1.78}
  :where(body:not(.xm-document)) :where(details[open]){padding-bottom:12px}
  :where(body:not(.xm-document)) :where(summary){cursor:pointer;list-style:none;display:block;color:var(--ink);font-weight:600;padding:8px 0;position:sticky;left:0;white-space:normal}
  :where(body:not(.xm-document) summary > :is(h1,h2,h3,h4,h5,h6):only-child){display:inline;margin:0;font-size:1em}
  :where(body:not(.xm-document)) :where(summary)::-webkit-details-marker{display:none}
  :where(body:not(.xm-document)) :where(summary)::before{content:'▸';display:inline-block;width:1.3em;color:var(--accent)}
  :where(body:not(.xm-document)) :where(details[open]>summary)::before{content:'▾'}
  :where(body:not(.xm-document)) :where(summary:focus-visible,button:focus-visible){outline:2px solid var(--accent);outline-offset:-2px}
  :where(body:not(.xm-document)) :where(table){width:100%;border-spacing:0;border-collapse:collapse;white-space:normal;font-size:.94em;line-height:1.65}
  :where(body:not(.xm-document)) :where(th,td){box-sizing:border-box;min-width:96px;vertical-align:top;text-align:left;padding:9px 12px;border:1px solid var(--line);overflow-wrap:anywhere}
  :where(body:not(.xm-document)) :where(th){background:var(--head);color:var(--accent);font-weight:650}
  :where(body:not(.xm-document)) :where(button){max-width:100%;box-sizing:border-box;margin-block:3px;font:inherit;font-size:.93em;padding:3px 12px;border:1px solid var(--line);border-radius:12px;color:inherit;background:var(--head);cursor:pointer}
  :where(body:not(.xm-document)) :where(button:hover,button:focus-visible){background:var(--hover)}
}
</style>
<script>
(() => {
  const channel = '${channel}'
  const post = (type,payload) => parent.postMessage({xm:1,channel,type,payload},'*')
  // Use a theme offered by the document itself, until the reader selects one.
  let customTheme=false
  function matchPalette(theme,manual) {
    if(customTheme || !document.body)return
    // Preserve the reader's own persisted choice across page reloads.
    const choice=manual || (theme==='light'?'day':'night')
    if(!document.querySelector('[data-theme="'+choice+'"]'))return
    const modes=['night','day','romantic','jade','classic','fresh']
    const body=document.body
    if(!modes.some(x=>body.classList.contains(x+'-mode')))return
    for(const key of modes)body.classList.toggle(key+'-mode',key===choice)
    document.querySelectorAll('.theme-option[data-theme]').forEach(el=>el.classList.toggle('active',el.dataset.theme===choice))
  }
  document.addEventListener('click',event=>{
    if(event.isTrusted && event.target.closest?.('.theme-option[data-theme]')){
      customTheme=true
      localStorage.setItem('xm:palette',event.target.closest('.theme-option').dataset.theme)
    }
  },true)
  const apply = ({theme,size}) => {
    notifyResize()
    matchPalette(theme)
    document.documentElement.dataset.xmTheme = theme
    document.documentElement.style.setProperty('--xm-size',size+'px')
    adaptSurfaces(document.body)
  }
  // Report a runtime failure once. The host never receives author stack traces.
  let reported = false
  function reportFailure(e) {
    if(reported || e.defaultPrevented) return
    reported=true
    post('xm:script_error',{})
  }
  window.addEventListener('unhandledrejection',reportFailure)
  window.addEventListener('error',e=>{ if(e.error)reportFailure(e) })
  post('xm:ready',{})
  window.addEventListener('message', e => {
    if(e.source===parent && e.data?.channel===channel && e.data.type==='xm:theme_change')apply(e.data.payload)
  })
  // Supply only missing foreground defaults for opaque author surfaces. Author declarations
  // outrank the platform layer. Never recolor the surface, descendants or illustrations.
  function adaptSurfaces(root) {
    if(!root || root.nodeType!==1)return
    for(const node of [root,...root.querySelectorAll('div,section,article,form,dialog,ul,ol,li,select,input,textarea,main,button,td,th')]){
      const css = getComputedStyle(node)
      const color=css.backgroundColor.match(/^rgb\\((\\d+), (\\d+), (\\d+)\\)$/)
      let mode=''
      if(color && css.backgroundImage==='none'){
        const lum=(+color[1]*.2126 + +color[2]*.7152 + +color[3]*.0722)
        if(lum>205)mode='light'
        else if(lum<70)mode='dark'
      }
      if(mode && node.dataset.xmSurface!==mode)node.dataset.xmSurface=mode
      else if(!mode && node.dataset.xmSurface)delete node.dataset.xmSurface
    }
  }
  let resizeTimer = 0
  let lastSentH = ''
  function notifyResize() {
    if(resizeTimer) return
    resizeTimer = setTimeout(() => {
      resizeTimer = 0
      if(!document.body) return
      const body = document.body
      const cs = getComputedStyle(body)
      const mt = parseFloat(cs.marginTop) || 0
      const mb = parseFloat(cs.marginBottom) || 0
      let contentH = body.getBoundingClientRect().height + mt + mb
      // Clipped animation layers (e.g. falling petals) must not resize the chat on every frame.
      const clipped = ['hidden','clip'].includes(cs.overflowY) &&
        Array.from(body.children).some(el=>getComputedStyle(el).position==='absolute' &&
          (el.getAnimations().length || getComputedStyle(el).pointerEvents==='none'))
      // Measure actual child content bottoms without depending on window.innerHeight (prevents infinite +px creep)
      for (const child of body.children) {
        if (child.tagName === 'SCRIPT' || child.tagName === 'STYLE') continue
        const r = child.getBoundingClientRect()
        if (r.height > 0) {
          const ccs = getComputedStyle(child)
          if (clipped && (ccs.position==='fixed' || ccs.position==='absolute')) continue
          contentH = Math.max(contentH, r.bottom + (parseFloat(ccs.marginBottom) || 0))
        }
      }
      // Only include body.scrollHeight if it genuinely overflows the current viewport
      if (!clipped && body.scrollHeight > window.innerHeight + 2) {
        contentH = Math.max(contentH, body.scrollHeight)
      }
      const h = Math.ceil(contentH)
      if(h>36000)document.documentElement.style.overflowY='auto' 
      const width=Math.max(body.scrollWidth,document.documentElement.scrollWidth)
      const metrics=[h,width,innerWidth].join(':')
      if (h > 0 && metrics !== lastSentH) {
        lastSentH = metrics
        post('xm:resize', { height: h, width, viewport: innerWidth })
      }
    },16)
  }
  const storageSeed = JSON.parse(${asScriptLiteral(storageSeed.value)})
  const names = ${asScriptLiteral({user:props.userName||'旅人',char:props.charName||'角色'})}
  window.__xmChatId = ${asScriptLiteral('xm-'+Array.from(area).reduce((a,c)=>Math.imul(a ^ c.charCodeAt(0),16777619)>>>0,2166136261).toString(36))}
  const cardRegexes = ${asScriptLiteral(props.scripts?.length || /<script\b/i.test(props.html) ? props.regexes || [] : [])}
  window.__xmState = JSON.parse(${asScriptLiteral(JSON.stringify(props.state||{}))})
  const plainMenu=${!props.scripts?.length && !/<(?:script|form)\b|\son\w+\s*=/i.test(props.html)}
  const greetings=${asScriptLiteral(props.greetings||[])}
  const messageId=${asScriptLiteral(props.index ?? 0)}
  const message=${asScriptLiteral(props.raw || '')}
  const xmWorldbook=${asScriptLiteral(normalizedWorldbook())}
  window.__xmWorldbook = xmWorldbook;
  window.getCurrentMessageId=()=>messageId
  window.Xingmeng = {
    hostDocument:{
      getElementById(id){return id==='send_textarea'?window.Xingmeng.input:null},
      querySelector(id){return id==='#send_textarea'?window.Xingmeng.input:document.querySelector(id)},
      querySelectorAll(selector){return document.querySelectorAll(selector)}
    },
    composer(){
      let value=''
      return {
        length:1,
        val(v){if(v===undefined)return value;value=String(v);return this},
        trigger(name){if(name==='input' && value.trim())post('xm:fill',{text:value.trim()});return this}
      }
    },
    startStory(payload){post('xm:start_story',typeof payload==='string'?{opening_text:payload,structured_fields:{}}:payload)},
    sendMessage(value,opts){post('xm:send_message',{...opts,text:String(value??'')})},
    triggerStageAction(action){post('xm:stage_action',action||{})},
    openImage(url,caption){post('xm:preview_image',{url:String(url||''),caption:String(caption||'')})},
    copyText(value){post('xm:copy',{text:String(value??'')})},
    selectOpening(index){post('xm:swipe',{index})},
    notifyResize
  }
  const initialRevision=${asScriptLiteral(firstSnapshot?.rows.find(r=>r.id===props.index)?.revision||1)}
  window.__xmMessageVersion=initialRevision>1?initialRevision+':':''
  window.__xmMessageData=JSON.parse(${asScriptLiteral(JSON.stringify(firstSnapshot?.rows.find(r=>r.id===props.index)?.st?.data||null))})
  ${bridge}
  ${ST_RUNTIME_SHIM}
  ${usesHost() ? 'const initialHost='+asScriptLiteral(firstSnapshot)+';\n'+historyApi+'\n'+hostDom+'\n'+nativeRoutes+'\n'+operations+'\n'+resources+'\n'+modules + (/AutoCardUpdaterAPI/.test(props.html) ? '\n'+tableApi : '') : ''}

  // Module imports may wait on external CDNs. Size parsed content even during a slow load.
  if(document.readyState==='loading')document.addEventListener('readystatechange', notifyResize)
  document.addEventListener('DOMContentLoaded',()=>{
    setTimeout(()=>{
      const saved=localStorage.getItem('xm:palette')
      if(saved && Array.from(document.querySelectorAll('.theme-option[data-theme]')).some(el=>el.dataset.theme===saved)){
        matchPalette(saved==='day'?'light':'dark',saved)
        customTheme=true
      }else matchPalette(document.documentElement.dataset.xmTheme)
    },0)
    const ro = new ResizeObserver(notifyResize)
    ro.observe(document.body)
    ro.observe(document.documentElement)
    adaptSurfaces(document.body)
    const mo = new MutationObserver(records=>{
      for(const r of records)for(const el of r.addedNodes)adaptSurfaces(el)
      notifyResize()
    })
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'style', 'class'] })
    document.addEventListener('toggle', () => setTimeout(notifyResize, 16), true)
    window.addEventListener('load', notifyResize)
    notifyResize()
    setTimeout(notifyResize, 150)
    setTimeout(notifyResize, 500)
  })
})()
<\/script>
<body class="${/<(?:html|body|head)\b/i.test(props.html) || /^(?:<!--[\s\S]*?-->\s*)*<(?:style|script|div|section|main|article|form|nav)\b/i.test(props.html.trim()) && /<(?:script|style)\b/i.test(props.html)?'xm-document':''}">${bridgeComposer(props.html)}${authorScripts.value}`)
</script>

<template>
  <div v-if="failed" class="xm-frame-recovery" role="status">
    <span>卡内脚本运行异常</span>
    <button type="button" title="保留聊天记录，重置这块内容的临时输入" @click="reloadFrame">重新载入此内容</button>
    <button type="button" aria-label="关闭提示" @click="failed=false">×</button>
  </div>
  <div v-if="waiting" class="xm-frame-recovery" role="status">
    <span>卡片请求{{ waiting.label }}</span>
    <button type="button" @click="decide(true)">查看</button>
    <button type="button" @click="decide(false)">忽略</button>
  </div>
  <button v-if="opening" type="button" class="xm-opening" @click="approveOpening">{{ confirmTurn?'使用当前模型生成并保存为一轮对话':'生成开场消息 · 使用当前模型' }}</button>
  <div class="xm-card-viewport" ref="panel" :class="{native:originalSize}" :style="{height:Math.ceil(height*fitScale)+'px'}">
  <iframe :key="revision" ref="frame" sandbox="allow-scripts allow-forms" scrolling="no" referrerpolicy="no-referrer" title="角色回复与互动内容"
    :srcdoc="doc" @load="syncReading" :style="{ colorScheme: theme === 'light' ? 'light' : 'dark', height: height + 'px',width:virtualWidth?virtualWidth+'px':'100%',transform:fitScale<1?'scale('+fitScale+')':'none' }" />
  </div>
  <button v-if="virtualWidth" type="button" class="xm-card-scale" @click="originalSize=!originalSize">{{ originalSize?'适应宽度':'查看原尺寸' }}</button>
</template>

<style scoped>
.xm-opening{display:block;margin:6px auto 12px;padding:9px 15px;background:#44395e;color:#fff4fb;border-radius:16px;border:0;cursor:pointer;font:inherit;font-size:14px}
.xm-opening:hover{background:#584875}
.xm-frame-recovery{display:flex;gap:10px;align-items:center;flex-wrap:wrap;color:var(--xm-sub);font-size:13px;margin-bottom:8px;line-height:1.6}
.xm-frame-recovery button{cursor:pointer;border:0;background:none;color:var(--xm-ink);font:inherit;padding:4px;text-decoration:underline;text-underline-offset:3px}
.xm-frame-recovery button:last-child{margin-left:auto;font-size:18px;text-decoration:none}
.xm-card-viewport{display:block;position:relative;width:100%;min-width:0;max-width:100%;overflow:auto;border-radius:inherit}
.xm-card-viewport:not(.native){overflow:clip}
.xm-card-scale{display:block;margin:4px auto 0;background:none;border:0;font-size:12px;color:var(--xm-sub);cursor:pointer}
iframe { position:absolute;left:0;top:0;transform-origin:top left;max-width:none;display:block; width:100%; border:0; background:transparent; overflow:hidden; border-radius:inherit }
</style>
