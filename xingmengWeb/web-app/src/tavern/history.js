// Runs after the lightweight shim. Keep shared references stable as turns arrive.
;(() => {
  const st=window.SillyTavern, xm=window.Xingmeng, chat=st.chat
  const ctx=st.getContext(), events=st.event_types
  const load=(key,init={})=>JSON.parse(localStorage.getItem('xm:'+key)||'null')??init
  const save=(key,obj)=>localStorage.setItem('xm:'+key,JSON.stringify(obj))
  const notify=(type,...args)=>st.eventSource.emit(type,...args)
  Object.assign(events,{USER_MESSAGE_RENDERED:'user_message_rendered',CHARACTER_MESSAGE_RENDERED:'character_message_rendered',
    MESSAGE_DELETED:'message_deleted',APP_READY:'app_ready',GENERATION_STOPPED:'generation_stopped'})
  const lastId=()=>chat.length-1
  const defaults=structuredClone(ctx.extensionSettings)
  const metadata=load('metadata'), settings=Object.assign(ctx.extensionSettings,load('extensions'))
  Object.assign(ctx.powerUserSettings,load('settings'))
  // Apply extension macros in registration order, inside the sandbox only.
  const macros=new Map()
  function registerMacroLike(pattern,handler){
    if(!(pattern instanceof RegExp) || typeof handler!=='function')throw new TypeError('需要正则与宏函数')
    macros.set(pattern,handler)
    const stop=()=>macros.delete(pattern)
    return Object.assign(stop,{stop})
  }
  const builtins=xm.expand
  xm.expand=text=>{
    let output=builtins(text)
    for(const [re,callback] of macros)output=output.replace(re,callback)
    return output
  }
  Object.assign(window,{registerMacroLike})
  Object.assign(TavernHelper,{registerMacroLike,substituteMacros:xm.expand})
  const headers=()=>({'Content-Type':'application/json'})
  const baseSave=st.saveChat
  function syncObject(obj,values){
    for(const k of Object.keys(obj))if(!Object.hasOwn(values,k))delete obj[k]
    Object.assign(obj,values)
  }
  addEventListener('xm:storage',()=>{
    syncObject(metadata,load('metadata'))
    syncObject(settings,{...defaults,...load('extensions')})
  })
  events.MESSAGE_EDITED='message_edited'
  const saveMetadata=async()=>save('metadata',metadata)
  function saveSettingsDebounced(){ save('settings',ctx.powerUserSettings);save('extensions',settings) }
  async function persistRows(rows){
    const edits=[]
    rows.forEach((r,id)=>{
      const source=originals.get(id)
      if(!source)return
      const old=makeRow(source)
      const item={message_id:id}
      if(r.mes!==source.text)item.message=r.mes
      if(r.is_system!==old.is_system && old.role!=='system')item.is_hidden=!!r.is_system
      for(const [key,field] of Object.entries({extra:'extra',swipes:'swipes',swipe_id:'swipe_id',
        swipes_data:'variables',swipes_info:'swipe_info',is_hidden:'is_hidden'})){
        if(r[field]!=null && JSON.stringify(r[field])!==JSON.stringify(old[field]))item[key]=r[field]
      }
      if(Object.keys(item).length>1)edits.push(item)
    })
    if(edits.length)await setChatMessages(edits,{persist:true})
    return edits.length
  }
  xm.saveRows=persistRows
  const saveChat=async()=>{
    const count=await persistRows(chat)
    await saveMetadata()
    if(!count && messageId===0 && chat[0]?.swipes?.length>1)await baseSave()
  }
  const character=ctx.characters[0]
  character.chat=ctx.chatId
  character.avatar ||= names.char+'.png'
  Object.assign(st,ctx,{getContext:()=>ctx, getRequestHeaders:headers,saveMetadata,saveSettingsDebounced,saveChat,
    chatMetadata:metadata,extensionSettings:settings, getLastMessageId:lastId, eventSource:st.eventSource})
  Object.assign(ctx,st)
  Object.assign(window,{getRequestHeaders:headers,eventSource:st.eventSource,event_types:events,
    getLastMessageId:lastId,getCurrentChatId:st.getCurrentChatId,saveMetadata,saveChat,saveSettingsDebounced})
  const toId=n=>n<0?chat.length+n:n
  function getChatMessages(range=-1,{role='all',hide_state='all',include_swipes=false}={}){
    const match=String(range??-1).replace(/\{\{lastMessageId\}\}/gi,String(lastId())).match(/^\s*(-?\d+)(?:\s*-\s*(-?\d+))?\s*$/)
    if(!match)return []
    const from=Math.max(0,toId(+match[1])), end=toId(+(match[2]??match[1]))
    const hidden=new Set(load('hidden',[]))
    const result=[]
    chat.forEach((row,id)=>{
      if(id<from || id>end)return
      const is_hidden=row.is_hidden??(hidden.has(id)||row.is_system)
      if(role!=='all'&&role!==row.role || hide_state!=='all'&&is_hidden!==(hide_state==='hidden'))return
      const data=id===messageId && originals.get(id)?.revision===initialRevision?getVariables():row.variables[row.swipe_id]??row.variables[0]
      const item={message_id:id,role:row.role,is_hidden,name:row.name,message:row.mes,data,extra:row.extra}
      if(include_swipes || row.swipes.length>1 || id===messageId)Object.assign(item,{
        swipe_id:row.swipe_id,swipes:row.swipes,swipes_info:row.swipe_info||[],swipes_data:row.variables
      })
      result.push(structuredClone(item))
    })
    return result
  }
  function makeRow(r){
    const ext=r.st||{}
    const data=ext.data??(r.id===messageId?getVariables():{stat_data:r.state||{},display_data:r.state||{},delta_data:{}})
    const i=r.id===0?greetings.indexOf(r.text):-1
    const swipes=ext.swipes?.slice()??(i<0?[r.text]:greetings.slice())
    const variables=swipes.map((_,id)=>structuredClone(ext.swipes_data?.[id]??data))
    return {message_id:r.id,role:r.role,is_user:r.role==='user',is_system:r.role==='system',
      name:r.role==='user'?names.user:names.char,mes:r.text,message:r.text,send_date:r.date||'',
      extra:structuredClone(ext.extra||{}),is_hidden:ext.is_hidden,swipe_id:ext.swipe_id??Math.max(0,i),
      swipes,variables,swipe_info:structuredClone(ext.swipes_info||[])}
  }
  // Reuse old rows, including data added by a plugin, until the backend replaces them.
  let generating=initialHost.generating
  const originals=new Map()
  function refresh(rows,notifyChanges=false,full=false){
    const before=lastId()
    const after=rows.at(-1)?.id??-1
    if(full || after<before)chat.length=after+1
    const updates=[]
    for(const r of rows){
      const previous=originals.get(r.id)
      if(chat[r.id] && previous && previous.turn===r.turn && previous.revision===r.revision && previous.text===r.text && JSON.stringify(previous.state)===JSON.stringify(r.state))continue
      originals.set(r.id,r)
      chat[r.id]=makeRow(r)
      if(notifyChanges&&(r.id>before||previous))updates.push([r.id,r.id<=before])
    }
    xm.renderHost?.(chat)
    for(const [id,changed] of updates){
      const user=chat[id].is_user
      if(user && xm.input.value.trim()===chat[id].mes.trim())xm.input.value=''
      notify(changed?events.MESSAGE_UPDATED:user?events.MESSAGE_SENT:events.MESSAGE_RECEIVED,id)
      notify(user?events.USER_MESSAGE_RENDERED:events.CHARACTER_MESSAGE_RENDERED,id)
    }
    if(notifyChanges && after<before)notify(events.MESSAGE_DELETED,chat.length)
  }
  chat.length=0
  refresh(initialHost.rows.length?initialHost.rows:[{id:messageId,role:'assistant',text:message}],false,true)
  window.getChatMessages=getChatMessages
  xm.history=async()=>{
    const rows=await xm.request('history')
    refresh(rows,false,true)
    return chat
  }
  xm.model=initialHost.model
  addEventListener('message',e=>{
    if(e.source!==parent || e.data?.channel!==channel || e.data.type!=='xm:host')return
    const data=e.data.snapshot
    xm.model=data.model
    if(!generating&&data.generating)notify(events.GENERATION_STARTED,'normal',{},false)
    refresh(data.rows,true)
    if(generating&&!data.generating)notify(events.GENERATION_ENDED,lastId())
    generating=data.generating
  })
  // Keep passive one-frame initialization local. Explicit writes use optimistic versions.
  async function setChatMessages(items,options={}){
    if(!Array.isArray(items)||items.length>200)throw new Error('单次最多修改 200 条消息')
    const ids=items.map(m=>toId(m.message_id))
    if(ids.some(id=>!Number.isSafeInteger(id)||id<0)||new Set(ids).size!==ids.length)
      throw new Error('楼层编号无效或重复')
    if(ids.some(id=>!originals.has(id)))await xm.history()
    const changes=[]
    for(const [pos,id] of ids.entries()){
      const source=originals.get(id), item=items[pos]
      if(!source?.turn || !chat[id])throw new Error('楼层不存在或仍在生成')
      const row=makeRow(source)
      const old={message:source.text,data:source.st?.data??row.variables[row.swipe_id],
        extra:row.extra,is_hidden:!!row.is_hidden,swipe_id:row.swipe_id,swipes:row.swipes,
        swipes_data:row.variables,swipes_info:row.swipe_info}
      const patch={}
      for(const key of Object.keys(old)){
        if(item[key]!=null && JSON.stringify(item[key])!==JSON.stringify(old[key]))patch[key]=item[key]
      }
      if(!Object.keys(patch).length)continue
      if(!source.st?.swipes && ('swipe_id' in patch||'swipes_data' in patch||'swipes_info' in patch||'swipes' in patch)){
        patch.swipes??=row.swipes
        patch.swipe_id??=row.swipe_id
      }
      if(items.length===1 && id===messageId && !navigator.userActivation?.isActive &&
        Object.keys(patch).every(k=>k==='data'||k==='extra') && !options.persist){
        if(patch.data)chat[id].variables[row.swipe_id]=replaceVariables(patch.data)
        if(patch.extra)chat[id].extra=structuredClone(patch.extra)
        if(options.refresh!=='none')notify(events.MESSAGE_UPDATED,id)
        return
      }
      changes.push({turn:source.turn,revision:source.revision,...patch})
    }
    if(!changes.length)return
    const saved=await xm.request('edit',{changes})
    refresh(saved,options.refresh!=='none',true)
    for(const id of ids)if(options.refresh!=='none')notify(events.MESSAGE_EDITED,id)
  }
  Object.assign(window, {setChatMessages})
  Object.assign(st,{setChatMessages})
  Object.assign(ctx,{setChatMessages})
  Object.assign(TavernHelper,{setChatMessages,getChatMessages,getCurrentChatId:st.getCurrentChatId})
  document.addEventListener('DOMContentLoaded',()=>notify(events.APP_READY),{once:true})
})()
