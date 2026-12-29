// Module imports resolve inside each card. No exports point into the Vue application.
;(()=>{
  const xm=window.Xingmeng,context=SillyTavern.getContext()
  const imports={}
  const expose=(paths,code)=>{
    const data='data:text/javascript;charset=utf-8,'+encodeURIComponent(code)
    for(const path of paths)imports[new URL(path,document.baseURI).href]=data
  }
  const pre='const ctx=window.SillyTavern.getContext(),xm=window.Xingmeng;'
  expose(['/script.js'],pre+`
    export const {name1,name2,chat,characters,eventSource,event_types,getRequestHeaders,
      saveChat,saveSettingsDebounced,generateRaw,generateQuietPrompt,substituteParams,getCurrentChatId}=ctx
    export const this_chid=ctx.characterId,chat_metadata=ctx.chatMetadata
    export const reloadCurrentChat=()=>xm.history(),getCurrentChat=()=>chat
    export const saveChatConditional=saveChat, saveChatDebounced=saveChat
    export const getCurrentChatIdSafe=getCurrentChatId
  `)
  expose(['/scripts/extensions.js'],pre+'export const getContext=()=>ctx, extension_settings=ctx.extensionSettings, saveMetadataDebounced=ctx.saveMetadata, saveMetadata=ctx.saveMetadata')
  expose(['/scripts/st-context.js'],pre+'export const getContext=()=>ctx')
  expose(['/scripts/world-info.js'],pre+'export const loadWorldInfo=ctx.loadWorldInfo, saveWorldInfo=async(name,data)=>{const r=await fetch("/api/worldinfo/edit",{method:"POST",body:JSON.stringify({name,data})});if(!r.ok)throw Error("世界书保存失败")}')
  expose(['/scripts/chats.js'],pre+'export const {uploadFileAttachment,getFileAttachment,deleteFileAttachment}=ctx')
  expose(['/scripts/slash-commands.js'],pre+'export const executeSlashCommands=ctx.executeSlashCommands,executeSlashCommandsWithOptions=async cmd=>({pipe:await window.triggerSlash(cmd),isError:false})')
  expose(['/scripts/power-user.js'],pre+'export const power_user=ctx.powerUserSettings')
  expose(['/scripts/utils.js'],pre+'export const download=ctx.download, sanitizeFileName=ctx.sanitizeFileName,delay=ms=>new Promise(done=>setTimeout(done,ms)),uuidv4=()=>crypto.randomUUID(),debounce=(fn,delay=200)=>{let id;return function(...args){clearTimeout(id);id=setTimeout(()=>fn.apply(this,args),delay)}}')
  expose(['/lib.js'],pre+'export const {DOMPurify,_,moment,showdown,Popper}=window')
  for(const host of ['testingcf','cdn','gcore','fastly']){
    const base='https://'+host+'.jsdelivr.net/npm/'
    for(const [name,api] of [['pinia',window.Pinia],['opencc-js',window.OpenCC]]){
      if(!api)continue
      const names=Object.keys(api).filter(k=>/^[A-Za-z_$][\w$]*$/.test(k)&&k!=='default')
      const ref=name==='pinia'?'window.Pinia':'window.OpenCC'
      expose([base+name+'/+esm'],'export default '+ref+';export const {'+names.join(',')+'}='+ref)
    }
  }
  const script=document.createElement('script')
  script.type='importmap'
  script.textContent=JSON.stringify({imports})
  document.head.append(script)
  xm.dependencyFallbacks=[]
  xm.optionalMvu=async url=>{
    try{await import(url)}
    catch{xm.dependencyFallbacks.push('Mvu');return window.Mvu}
  }
  xm.schemaModule=async url=>{
    try{return (await import(url)).registerMvuSchema||xm.registerMvuSchema}
    catch{xm.dependencyFallbacks.push('registerMvuSchema');return xm.registerMvuSchema}
  }
  xm.registerMvuSchema=(schema,options={})=>{
    if(typeof schema?.safeParse!=='function')throw TypeError('需要 Zod 数据结构')
    let updating=false
    const validate=()=>{
      if(updating)return
      const vars=getVariables()
      const parsed=schema.safeParse(vars.stat_data||{})
      if(!parsed.success){xm.schemaIssues=parsed.error.issues;return}
      xm.schemaIssues=[]
      const merged={...vars.stat_data,...parsed.data}
      if(JSON.stringify(merged)===JSON.stringify(vars.stat_data))return
      updating=true
      try{replaceVariables({...vars,stat_data:merged,display_data:merged})}finally{updating=false}
    }
    validate()
    return eventOn(Mvu.events.VARIABLE_UPDATE_ENDED,validate)
  }
})()
