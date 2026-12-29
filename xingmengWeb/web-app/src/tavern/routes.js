// Local ST protocol. Match only this host and known routes, never a remote provider URL.
;(() => {
  const xm=window.Xingmeng, st=window.SillyTavern, base=new URL(document.baseURI)
  const original=window.fetch.bind(window)
  const json=(value,status=200)=>Response.json(value,{status})
  const problem=(message,status=400)=>json({error:true,message},status)
  const model=()=>({id:xm.model,name:xm.model,object:'model'})
  const endpoints=new Map()
  const register=(path,fn)=>endpoints.set('/api/'+path,fn)
  const privateRoute=path=>/^\/api\/(?:files|vectors|settings|quick-replies)\/[a-z-]+$/.test(path)
  let lastRead
  register('chats/get',async body=>{
    if(body.file_name && body.file_name.replace(/\.jsonl$/,'')!==st.chatId)
      return problem('仅支持当前存档',404)
    const rows=await xm.history()
    lastRead=rows.slice()
    return json([{user_name:st.name1,character_name:st.name2,chat_metadata:st.chatMetadata},...rows])
  })
  register('chats/save',async body=>{
    if(body.file_name && body.file_name.replace(/\.jsonl$/,'')!==st.chatId)return problem('仅支持当前存档',404)
    if(!Array.isArray(body.chat))return problem('需要完整聊天记录')
    const rows=body.chat.slice()
    const header=rows[0]?.chat_metadata && rows[0]?.mes===undefined?rows.shift():null
    if(rows.length!==st.chat.length || rows.some((r,i)=>!st.chat[i] || r?.message_id!==i ||
       typeof r.mes!=='string'||r.role!==st.chat[i].role))return problem('仅支持原顺序编辑已读取的楼层',409)
    if(!lastRead || lastRead.length!==rows.length || rows.some((_,i)=>lastRead[i]!==st.chat[i]))
      return problem('楼层已更改，请重新读取聊天记录',409)
    await xm.saveRows(rows)
    lastRead=st.chat.slice()
    if(header){Object.assign(st.chatMetadata,header.chat_metadata);await st.saveMetadata()}
    return json({ok:true})
  })
  register('chats/export',async body=>{
    const name=body.file_name||body.file
    if(name && name.replace(/\.jsonl$/,'')!==st.chatId)return problem('仅支持当前存档',404)
    return json({result:await xm.exportChat(body.format||'jsonl'),message:'导出成功'})
  })
  register('characters/get',()=>json(st.characters[0]))
  register('characters/all',()=>json(st.characters))
  register('worldinfo/entries',()=>json([{name:'character_book',file_id:'character_book',extensions:{}}]))
  register('worldinfo/get',async body=>json(body.name==='character_book'?await st.loadWorldInfo(body.name):{entries:{}}))
  register('worldinfo/edit',async body=>{
    if(body.name!=='character_book'||!body.data?.entries)return problem('仅支持当前卡世界书')
    const rows=Object.entries(body.data.entries).map(([id,e])=>({...e,uid:Number(id),
      enabled:e.disable==null?e.enabled!==false:!e.disable,keys:e.key??e.keys??[]}))
    // Don't silently remove omitted rows or mutate the original shared worldbook.
    if(rows.some(r=>!window.__xmWorldbook.some(e=>e.uid===r.uid)))return problem('新增条目请使用 createWorldbookEntries',409)
    if(!await setLorebookEntries(body.name,rows))return problem('条目写入失败')
    eventEmit(tavern_events.WORLDINFO_UPDATED,body.name)
    return json({ok:true})
  })
  register('command',async body=>{
    if(typeof body.command!=='string'||!body.command.trim().startsWith('/'))return problem('需要斜杠指令')
    return new Response(String(await triggerSlash(body.command)??''))
  })
  register('backends/chat-completions/status',body=>{
    if(body.reverse_proxy||body.custom_url)return problem('请使用当前存档的模型，卡片不能指定外部代理',422)
    return json({data:xm.model?[model()]:[]})
  })
  register('backends/chat-completions/generate',async body=>{
    if(body.reverse_proxy||body.custom_url || body.stream || !Array.isArray(body.messages))
      return problem('仅支持当前模型的非流式文本生成',422)
    const parts=body.messages.slice(), input=parts.pop()
    if(!input?.content || [input,...parts].some(m=>typeof m?.content!=='string'))return problem('仅支持文本消息')
    const answer=await xm.quiet(body,false)
    return json({model:xm.model,object:'chat.completion',choices:[{index:0,finish_reason:'stop',message:{role:'assistant',content:answer.text}}],usage:{prompt_tokens:answer.usage.input_tokens,completion_tokens:answer.usage.output_tokens,total_tokens:answer.usage.input_tokens+answer.usage.output_tokens}})
  })
  const match=value=>{
    try{
      const u=new URL(value,base)
      if(u.origin===base.origin && (endpoints.has(u.pathname)||privateRoute(u.pathname)||u.pathname.startsWith("/user/files/")||u.pathname.startsWith('/api/plugins/')))return u
    }catch{}
  }
  window.fetch=async(input,init)=>{
    const url=match(input instanceof Request?input.url:input)
    if(!url)return original(input,init)
    const req=new Request(input,init)
    req.signal.throwIfAborted()
    const path=url.pathname, method=req.method
    if(!['GET','POST'].includes(method))return problem('不支持此方法',405)
    if(path.startsWith('/user/files/'))return method==='GET'?xm.fileResponse(url):problem('需要 GET',405)
    const text=await req.text()
    let body
    try{body=text?JSON.parse(text):{}}catch{return problem('请求体需要 JSON')}
    try{
      if(path.startsWith('/api/plugins/')){
        const res=await xm.request('plugin',{method,path,query:Array.from(url.searchParams),payload:body})
        return res.status===204?new Response(null,{status:204}):json(res.body,res.status)
      }
      if(method!=='POST' && !['/api/worldinfo/entries','/api/characters/all'].includes(path))
        return problem('需要 POST',405)
      if(privateRoute(path)){
        const res=await xm.request('resource',{path,body})
        return json(res.body,res.status)
      }
      return await endpoints.get(path)(body)
    }catch(err){return problem(err.message,err.message?.includes('未启用')?404:502)}
  }
  // jQuery uses XMLHttpRequest by default. Register a transport instead of patching XHR.
  const bound=new WeakSet()
  function attachJQuery(){
    const jq=window.jQuery
    if(!jq?.ajaxTransport || bound.has(jq.ajaxTransport))return
    bound.add(jq.ajaxTransport)
    jq.ajaxTransport('+*',options=>{
    if(!match(options.url))return
    const controller=new AbortController()
    return {
      async send(headers,done){
        try{
          const res=await fetch(options.url,{method:options.type,headers,body:options.hasContent?options.data:undefined,signal:controller.signal})
          done(res.status,res.statusText,{text:await res.text()},'Content-Type: '+res.headers.get('Content-Type'))
        }catch(e){done(0,e.message)}
      },abort(){controller.abort()}
    }
    })
  }
  attachJQuery()
  document.addEventListener('load',e=>{if(e.target instanceof HTMLScriptElement)attachJQuery()},true)
})()
