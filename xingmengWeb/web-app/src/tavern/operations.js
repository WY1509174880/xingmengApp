// Opt-in, metered calls that never create a user/assistant turn.
;(() => {
  const xm=window.Xingmeng, st=window.SillyTavern, ctx=st.getContext()
  const prompt=value=>({role:value.role==='system'||value.role==='assistant'?value.role:'user',
    content:xm.expand(value.content??value.message??'')})
  async function quiet(options, withHistory){
    const opts=typeof options==='string'?{quietPrompt:options}:options||{}
    if(opts.custom_api?.apiurl || opts.custom_api?.key)throw new Error('插件推理仅支持当前存档模型')
    const input=opts.quietPrompt??opts.user_input??(Array.isArray(opts.prompt)?'':opts.prompt)??''
    const messages=[]
    const addHistory=()=>{
      const limit=opts.max_chat_history??36
      if(limit>0)messages.push(...getChatMessages('0-{{lastMessageId}}',{hide_state:'unhidden'}).slice(-limit)
        .map(m=>({role:m.role,content:m.message})))
    }
    if(opts.systemPrompt)messages.push({role:'system',content:String(opts.systemPrompt)})
    for(const entry of opts.injects||[])if(entry?.content)messages.push(prompt(entry))
    const ordered=opts.ordered_prompts||opts.messages||(Array.isArray(opts.prompt)?opts.prompt:null)
    if(ordered){
      for(const entry of ordered){
        if(entry==='chat_history')addHistory()
        else if(entry==='user_input' && input)messages.push(prompt({content:input}))
        else if(entry==='char_description' && st.characters[0]?.data?.description)
          messages.push(prompt({role:'system',content:st.characters[0].data.description}))
        else if(entry && typeof entry==='object')messages.push(prompt(entry))
      }
    }else if(withHistory)addHistory()
    if(input && !ordered?.includes('user_input'))messages.push(prompt({content:input}))
    if(!messages.length || !messages.some(m=>m.content.trim()))throw new Error('缺少提示词')
    const args={messages,max_tokens:opts.max_tokens||opts.responseLength||1024,temperature:opts.temperature??0.7}
    const result=await xm.request('quiet',args)
    return result
  }
  xm.quiet=quiet
  const generateQuietPrompt=async(opts,...rest)=>(await quiet(typeof opts==='string'?
    {quietPrompt:opts,responseLength:rest[4]}:opts,true)).text
  const generateRaw=async(opts,...rest)=>(await quiet(typeof opts==='string'?
    {prompt:opts,systemPrompt:rest[1]}:opts,false)).text
  for(const target of [window,st,ctx,window.TavernHelper])Object.assign(target,{generateQuietPrompt,generateRaw})

  const saveAs=(data,name='export.txt',type='text/plain;charset=utf-8')=>{
    const blob=data instanceof Blob?data:new Blob([data],{type})
    const promise=xm.request('download',{blob,name})
    promise.catch(e=>window.alert(e.message))
    return promise
  }
  for(const target of [window,st,ctx,window.TavernHelper])Object.assign(target,{saveAs,download:saveAs})
  // Preserve local blob downloads (including detached anchors) inside an opaque sandbox.
  const aClick=HTMLAnchorElement.prototype.click
  const local=a=>a.hasAttribute('download') && /^(blob:|data:)/i.test(a.href)
  const transfer=async a=>{
    try{
      const response=await fetch(a.href)
      if(!response.ok)throw new Error()
      const blob=await response.blob()
      await saveAs(blob,a.download||'export.txt')
    }catch{window.alert('文件导出未完成')}
  }
  HTMLAnchorElement.prototype.click=function(){
    if(local(this)){void transfer(this);return}
    return aClick.call(this)
  }
  document.addEventListener('click',e=>{
    const a=e.target.closest?.('a[download]')
    if(a && local(a) && !e.defaultPrevented){e.preventDefault();void transfer(a)}
  })
  if(window.XLSX){
    const output=(book,name,opts={})=>{
      const bookType=opts.bookType||String(name).split('.').pop().toLowerCase()
      return saveAs(XLSX.write(book,{...opts,bookType,type:'array'}),name,'application/octet-stream')
    }
    XLSX.writeFile=output
    XLSX.writeFileXLSX=(book,name,opts)=>output(book,name,{...opts,bookType:'xlsx'})
  }
  xm.exportChat=async(format='jsonl')=>{
    await xm.history()
    const rows=st.chat.filter(Boolean)
    if(format==='txt')return rows.map(r=>r.name+': '+r.mes).join('\n\n')
    const header={user_name:st.name1,character_name:st.name2,chat_metadata:st.chatMetadata}
    const records=[header,...rows.map(r=>({...r,is_system:r.is_system||!!r.is_hidden}))]
    return format==='json'?JSON.stringify(records,null,2):records.map(r=>JSON.stringify(r)).join('\n')
  }
  const exportChat=async(format='jsonl',name)=>saveAs(await xm.exportChat(format),name||st.name2+'.'+format)
  Object.assign(ctx,{exportChat})
  Object.assign(st,{exportChat})
  // A real, optional plugin. Other plugins can also use the native fetch routes.
  const callPlugin=async(path,payload)=>{
    if(!/^[\w-]+(?:\/[\w-]+)*$/.test(path))throw new Error('插件路径无效')
    const res=await fetch('/api/plugins/'+path,payload===undefined?{}:{
      method:'POST',headers:st.getRequestHeaders(),body:JSON.stringify(payload)})
    const result=await res.json()
    if(!res.ok)throw new Error(result?.message||result?.error||'插件调用失败')
    return result
  }
  Object.assign(xm,{callPlugin,rollDice:notation=>callPlugin('dice/roll',{notation})})
  Object.assign(ctx,{callPlugin})
})()
