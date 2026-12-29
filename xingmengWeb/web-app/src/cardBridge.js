// Injected as text into an opaque-origin frame, after Xingmeng and before author scripts.
;(() => {
  // ST extensions probe the host before initializing. Advertise a conservative
  // compatibility baseline, never a full installation or the main site's version.
  const nativeFetch = window.fetch.bind(window)
  const hostOrigin = new URL(document.baseURI).origin
  window.fetch = function(input, options) {
    const req = input instanceof Request ? input : null
    const method = (options?.method ?? req?.method ?? 'GET').toUpperCase()
    if (method === 'GET' && (req || typeof input === 'string' || input instanceof URL)) {
      let url
      try { url = new URL(req?.url ?? input, document.baseURI) } catch { /* native fetch handles invalid URLs */ }
      if (url && url.origin === hostOrigin && url.pathname === '/version') {
        const signal = options?.signal || req?.signal
        if (signal?.aborted) return Promise.reject(signal.reason)
        return Promise.resolve(new Response(JSON.stringify({agent:'Xingmeng', pkgVersion:'1.0.0'}), {
          headers: {'Content-Type':'application/json'}
        }))
      }
    }
    return nativeFetch(input, options)
  }
  // Leave author fallbacks and empty image slots alone. Retry a real failed URL only
  // after inline onerror handlers have had a chance to choose another asset.
  const retries = new WeakMap()
  const pendingImages = new Set()
  const failures = new WeakMap()
  let retryButton
  function paintRetries(){
    if(!document.body)return
    for(const img of pendingImages)if(!img.isConnected || img.naturalWidth || !img.getAttribute('src')) pendingImages.delete(img)
    if(!pendingImages.size){retryButton?.remove();return}
    if(!retryButton){
      retryButton=document.createElement('button')
      retryButton.type='button'
      retryButton.style.cssText='position:fixed;bottom:8px;right:8px;z-index:2147483646;border:none;border-radius:14px;padding:6px 12px;color:#fff;background:#30283de8;font:13px system-ui;cursor:pointer'
      retryButton.onclick=()=>{
        for(const img of pendingImages){retries.delete(img);img.src=img.src}
        pendingImages.clear()
        paintRetries()
      }
    }
    retryButton.textContent='重试图片 · '+pendingImages.size
    if(!retryButton.isConnected)document.body.append(retryButton)
  }
  document.addEventListener('load',e=>{
    const img=e.target
    if(img instanceof HTMLImageElement){
      failures.delete(img)
      retries.delete(img)
      if(pendingImages.delete(img))paintRetries()
      window.Xingmeng.notifyResize()
    }
  },true)
  document.addEventListener('error',e=>{
    const img=e.target
    if(!(img instanceof HTMLImageElement) || !img.getAttribute('src')?.trim() || !/^https?:/i.test(img.src))return
    const url=img.src
    // Keep the first author fallback. Interrupt only a burst that returns to
    // the same failed source (including A -> B -> A), and coalesce retry timers.
    const now=performance.now()
    const recent=(failures.get(img)||[]).filter(x=>now-x.time<750)
    if(recent.filter(x=>x.url===url).length>=2)e.stopImmediatePropagation()
    for(const item of recent)clearTimeout(item.timer)
    const failure={url,time:now}
    failures.set(img,[...recent.slice(-7),failure])
    const attempt=retries.get(img)
    const n=attempt?.url===url ? attempt.n : 0
    const stillBroken=()=>img.isConnected && img.src===url && img.complete && !img.naturalWidth
    failure.timer=setTimeout(()=>{
      if(!stillBroken())return
      if(n>=2 || img.srcset){
        if(img.getClientRects().length && img.offsetWidth>0){pendingImages.add(img);paintRetries()}
        return
      }
      retries.set(img,{url,n:n+1})
      // Read a public image from its original host only. Do not append parameters
      // to signed URLs or forward author URLs through a third party.
      img.src=url
    },n===0?800+Math.random()*400:n===1?3200:60)
  },true)
  // Some LazyLoad plugins are missing in exports. Respect existing non-placeholder sources.
  function wakeImages(root){
    const selector='img[data-src],img[data-original],img[data-lazy-src]'
    const imgs=root.matches?.(selector)?[root]:root.querySelectorAll?.(selector)||[]
    for(const img of imgs){
      if(img.getAttribute('src')?.trim() && !/^data:image\/gif;base64,R0lGODlhAQAB/.test(img.src))continue
      const original=img.dataset.src||img.dataset.original||img.dataset.lazySrc
      if(/^https?:\/\//i.test(original||'')){img.loading='lazy';img.src=original}
    }
  }
  document.addEventListener('DOMContentLoaded',()=>{
    wakeImages(document.body)
    new MutationObserver(records=>{for(const record of records)for(const node of record.addedNodes)if(node.nodeType===1)wakeImages(node)})
      .observe(document.body,{subtree:true,childList:true})
  })
  // Loaded ST pages run inside the same isolated window as their helper scripts.
  // Resolve helper globals there, and leave cross-window messaging alone.
  const adaptSource = code => code
    .replace(/\b(?:window|globalThis)\.(?:top|parent)\b(?!\??\.postMessage\b)/g,'window.Xingmeng.hostWindow')
    .replace(/\b(?:parent|top)(?=\??\.(?:SillyTavern|TavernHelper|Mvu|EjsTemplate|[A-Z][A-Z0-9_]+)\b)/g,'window')
  const modules=new Map()
  window.Xingmeng.importModule=url=>{
    if(!/^https?:\/\//i.test(url))return import(url)
    if(!modules.has(url))modules.set(url,(async()=>{
      const response=await fetch(url,{credentials:'omit'})
      if(!response.ok)throw new Error('HTTP '+response.status)
      const original=await response.text()
      const mapped=adaptSource(original)
      if(mapped===original || /\bimport\.meta\b|\b(?:from|import)\s*\(?\s*['"]\./.test(original))return import(url)
      const src=URL.createObjectURL(new Blob([mapped],{type:'text/javascript'}))
      try{return await import(src)}finally{URL.revokeObjectURL(src)}
    })().catch(err=>{modules.delete(url);throw err}))
    return modules.get(url)
  }
  if(window.jQuery?.fn?.load){
    const jq=window.jQuery
    // jQuery's load() runs fetched inline code before the caller can bind its callbacks.
    jq.ajaxPrefilter('html',settings=>{
      if(!/^https?:\/\//i.test(settings.url))return
      const prev=settings.dataFilter
      settings.dataFilter=(html,type)=>{
        const value=prev?prev(html,type):html
        return value.replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi,adaptSource)
      }
    })
  }
  let serial = 0
  const pending = new Map()
  const ask = (type, payload) => new Promise((resolve, reject) => {
    const id = ++serial
    const timer = type==='xm:generate' || (type==='xm:request' && ['edit','quiet','download'].includes(payload.operation)) ? undefined : setTimeout(() => {
      pending.delete(id)
      reject(new Error('卡片请求超时，请检查当前会话'))
    }, payload?.operation==='resource'?90000:10000)
    pending.set(id, {resolve, reject, timer})
    post(type, {...payload, id})
  })
  addEventListener('message', e => {
    if (e.source !== parent || e.data?.channel !== channel || e.data.type !== 'xm:result') return
    const {id, value, error} = e.data
    const task = pending.get(id)
    if (!task) return
    clearTimeout(task.timer)
    pending.delete(id)
    if (error) task.reject(new Error(error))
    else task.resolve(value)
  })
  const notify = text => post('xm:notice', {text:String(text)})
  window.alert = notify
  // No host document, tokens, or clipboard read capability are exposed.
  const composer = document.createElement('textarea')
  composer.id = 'send_textarea'
  // Legacy forms dispatch input, then click their send button on a short timer.
  // Avoid stealing focus or leaving a duplicate draft during that sequence.
  let fillTimer
  function scheduleFill(){
    clearTimeout(fillTimer)
    fillTimer=setTimeout(()=>post('xm:fill',{text:composer.value}),220)
  }
  composer.addEventListener('input',scheduleFill)
  composer.addEventListener('change',scheduleFill)
  window.Xingmeng.input = composer
  const sendButton=document.createElement('button')
  sendButton.id='send_but'
  sendButton.onclick=()=>{
    clearTimeout(fillTimer)
    if(composer.value.trim())window.Xingmeng.sendMessage(composer.value,{fromComposer:true})
  }
  window.Xingmeng.sendButton=sendButton
  window.Xingmeng.request=(operation,args)=>ask('xm:request',{operation,args})
  window.Xingmeng.generateTurn=(text,context)=>ask('xm:generate',{text,context,isolated:true,confirmTurn:true})
  const host=window.Xingmeng.hostDocument
  host.getElementById=id=>id===composer.id?composer:id===sendButton.id?sendButton:null
  host.querySelector=sel=>sel.startsWith('#')?host.getElementById(sel.slice(1)):null
  window.Xingmeng.replacePage=(value,id=messageId)=>{
    const content=typeof value==='string'?value:value?.message
    if(Number(id)!==messageId || !content)return Promise.resolve(false)
    return ask('xm:replace',{content})
  }
  const copy = value => {
    const result=ask('xm:clipboard', {text:String(value)})
    // Legacy callers often ignore the promise. Surface denial even for those callers.
    result.catch(()=>{
      const box=document.createElement('dialog')
      const area=document.createElement('textarea')
      const done=document.createElement('button')
      area.value=String(value)
      area.readOnly=true
      done.textContent='关闭'
      done.onclick=()=>box.close()
      box.onclose=()=>box.remove()
      box.append('请手动复制以下内容',document.createElement('br'),area,done)
      document.body.append(box)
      box.showModal()
      area.select()
    })
    return result
  }
  Object.defineProperty(navigator, 'clipboard', {configurable:true,value:{writeText:copy}})
  window.Xingmeng.copyText = copy
  const stores = {}
  for (const key of ['localStorage','sessionStorage']) {
    const data = stores[key] = new Map(storageSeed[key] || [])
    const write = (op,k,v) => {
      if(op==='clear') data.clear()
      if(op==='remove') data.delete(k)
      if(op==='set') data.set(k,v)
      post('xm:store',{key,op,k,v})
    }
    const storage = {
      get length(){return data.size}, key(i){return [...data.keys()][i]??null},
      getItem:k=>data.get(String(k))??null,
      setItem:(k,v)=>write('set',String(k),String(v)),
      removeItem:k=>write('remove',String(k)), clear:()=>write('clear')
    }
    Object.defineProperty(window,key,{configurable:true,value:new Proxy(storage,{
      get:(o,k)=>k in o ? o[k] : data.get(k),
      set(o,k,v){o.setItem(k,v);return true},
      deleteProperty(o,k){o.removeItem(k);return true}
    })})
  }
  addEventListener('message', e => {
    if (e.source !== parent || e.data?.channel !== channel || e.data.type !== 'xm:sync') return
    const {key,entries} = e.data
    const data = stores[key]
    if (!data) return
    data.clear()
    for (const [k,v] of entries) data.set(k,v)
    window.dispatchEvent(new Event('xm:storage'))
  })
  let last = {message_id:messageId,role:'assistant',message}
  window.getLastMessageId = () => last.message_id
  window.getChatMessages = id => {
    if (id == null || String(id)==='-1' || String(id).includes('lastMessageId') || String(id)===String(last.message_id))
      return [{swipe_id:0,swipes:[last.message],...last,data: last.message_id===messageId ? window.getVariables() : last.data}]
    if (String(id)===String(messageId)) return [{message_id:messageId,role:'assistant',message,data:window.getVariables()}]
    return []
  }
  const vars=()=>JSON.parse(localStorage.getItem('xm:chatVars')||'{}')
  const expand = s => String(s).replace(/\{\{(user|char|time|date|getvar::[^{}]+)\}\}/gi,(_,key)=>{
    const k=key.toLowerCase()
    if(k==='time')return new Date().toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'})
    if(k==='date')return new Date().toLocaleDateString()
    if(k.startsWith('getvar::'))return vars()[key.slice(8)]??''
    return names[k]
  })
  window.Xingmeng.expand=expand
  function restoreBook(){
    const patches=JSON.parse(localStorage.getItem('xm:bookChanges')||'{}')
    for(const entry of window.__xmWorldbook)Object.assign(entry,patches[entry.uid])
  }
  const entries = () => JSON.parse(localStorage.getItem('xm:entries') || '[]')
  window.Xingmeng.nextEntryId=()=>Math.max(-1,...window.__xmWorldbook.map(e=>e.uid),...JSON.parse(localStorage.getItem('xm:bookDeleted')||'[]'))+1
  const deletedBookIds=new Set(JSON.parse(localStorage.getItem('xm:bookDeleted')||'[]'))
  window.__xmWorldbook=[...window.__xmWorldbook,...entries()].filter(e=>!deletedBookIds.has(e.uid))
  restoreBook()
  window.generate = async (options={}) => {
    const text = typeof options==='string' ? options : options.user_input || options.prompt
    if(!text) throw new Error('生成请求缺少内容')
    const context=[...(options.injects||[]),...(options.ordered_prompts||[])]
      .map(p=>typeof p==='object' ? p?.content : '').filter(v=>typeof v==='string' && v!==text).join('\n')
    const result = await ask('xm:generate',{text,context,isolated:options.max_chat_history===0})
    last = result
    if(!window.Xingmeng.history)window.eventEmit?.('generation_ended',result.message)
    return result.message
  }
  // An unsolicited generation is confirmed in the host, outside author layout.
  window.generateRaw = window.generate
  document.addEventListener('DOMContentLoaded',()=>{
    const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT)
    while(walker.nextNode()){
      const n=walker.currentNode
      if(!n.parentElement?.closest('script,style,code,pre') && /\{\{getvar::/i.test(n.data))n.data=expand(n.data)
    }
    // Center single fixed-width canvases without resizing the author's internal layout.
    const children=[...document.body.children].filter(el=>el.offsetWidth)
    const inFlow=children.filter(el=>!['fixed','absolute'].includes(getComputedStyle(el).position))
    if(inFlow.length===1 && getComputedStyle(inFlow[0]).float!=='none' &&
       children.every(el=>el.offsetLeft===0 && el.offsetWidth===inFlow[0].offsetWidth)){
      const w=inFlow[0].offsetWidth
      for(const el of children)el.style.marginInlineStart='max(0px, calc(50% - '+w/2+'px))'
    }
  })
  if(plainMenu)document.addEventListener('click',e=>{
    const button=e.target.closest?.('button')
    if(!e.isTrusted || e.defaultPrevented || !button || button.onclick || button.closest('form,dialog'))return
    const value=button.dataset.message||button.dataset.msg||button.innerText.trim()
    if(value && value.length<256)post('xm:fill',{text:value})
  })
  window.triggerSlash = async cmd => {
    const line = String(cmd??'').trim()
    if (!line) return ''
    if (!line.startsWith('/')) { window.Xingmeng.sendMessage(line); return '' }
    const commands = line.split(/(?<!\\)\|\s*(?=\/[a-z])/i).map(s=>s.replace(/\\\|/g,'|').trim())
    const list = entries()
    const additions = []
    let send='',fill='',result=''
    const patches=JSON.parse(localStorage.getItem('xm:bookChanges')||'{}')
    let changed=false
    for(const part of commands) {
      const [,op,arg=''] = part.match(/^\/([\w-]+)(?:\s+([\s\S]*))?$/) || []
      switch(op?.toLowerCase()) {
        case 'setvar':
        case 'addvar':
        case 'getvar': {
          const m=arg.match(/^(?:key=)?(?:"([^"]+)"|(\S+))(?:\s+([\s\S]*))?$/)
          if(!m) return notify('缺少变量名')
          const key=m[1]||m[2]
          const v=vars()
          const value=expand(m[3]||'')
          result=op==='getvar' ? v[key]??'' : op==='addvar' ? Number(v[key]||0)+Number(value) : value
          if(op!=='getvar')localStorage.setItem('xm:chatVars',JSON.stringify({...v,[key]:result}))
          break
        }
        case 'addswipe': {
          const next=arg.replace(/^(?:switch=(?:true|1)\s+)?/i,'')
          if(!next || !navigator.userActivation?.isActive)return notify('请点击按钮切换当前页面')
          if(/^switch=false\b/i.test(next))return notify('暂不支持后台添加候选页')
          await window.Xingmeng.replacePage(next)
          return next
        }
        case 'inject': {
          const m=arg.match(/^(?:(?:id|position|depth|role|scan|ephemeral)=[^\s]+\s+)*([\s\S]+)$/)
          const id=arg.match(/(?:^|\s)id=([^\s]+)/)?.[1]||'default'
          const values=JSON.parse(localStorage.getItem('xm:injects')||'{}')
          localStorage.setItem('xm:injects',JSON.stringify({...values,[id]:m?.[1]||''}))
          break
        }
        case 'echo': notify(expand(arg));break
        case 'getentryfield':
        case 'setentryfield': {
          const meta={}
          let body=arg
          for(;;){
            const pair=body.match(/^(file|uid|field)=(?:"([^"]*)"|'([^']*)'|(\S+))\s*/i)
            if(!pair)break
            meta[pair[1].toLowerCase()]=pair[2]??pair[3]??pair[4]
            body=body.slice(pair[0].length)
          }
          const uid=Number(meta.uid??(op==='getentryfield'?body:NaN)),field=meta.field||'content'
          const entry=window.__xmWorldbook.find(e=>e.uid===uid)
          if(!entry || !['content','constant','position','role','disable','key','comment','name'].includes(field))
            return notify('无法匹配此世界书条目或字段')
          if(op==='getentryfield'){result=String(entry[field]??'');break}
          const patch=patches[uid]??={}
          if(field==='disable'){patch.disable=/^(1|true)$/i.test(body);patch.enabled=!patch.disable}
          else if(field==='constant')patch.constant=/^(1|true)$/i.test(body)
          else if(field==='key')patch.key=patch.keys=body.split(',').map(s=>s.trim())
          else patch[field]=expand(body)
          Object.assign(entry,patch)
          changed=true
          break
        }
        case 'createentry': {
          const meta = {}
          let content = arg
          while(true) {
            const pair = content.match(/^(file|key|name|comment|constant)=(?:"([^"]*)"|'([^']*)'|(\S+))\s*/i)
            if(!pair) break
            meta[pair[1].toLowerCase()] = expand(pair[2]??pair[3]??pair[4])
            content = content.slice(pair[0].length)
          }
          const name = meta.comment || meta.name || meta.key || meta.file || '条目'
          if(!content) return notify('世界书条目内容为空')
          if(!list.some(w=>w.file===meta.file && w.name===name && w.content===content)) {
            const entry = {uid:window.Xingmeng.nextEntryId()+additions.length,name,comment:name,file:meta.file,
              key:[meta.key||name],keys:[meta.key||name],content,enabled:true,constant:meta.constant==='true'}
            list.push(entry)
            additions.push(entry)
          }
          break
        }
        case 'send': {
          // Older menu scripts wrap the whole player choice in a comment and request
          // deletion after generating. Keep the persisted history and send the choice.
          const raw=arg.replace(/^<!--\s*([\s\S]+?)\s*-->$/,'$1')
          const updated=vars()
          let changed=false
          const clean=raw.replace(/\{\{setvar::([^{}:]+)::([^{}]*)\}\}/gi,(_,k,v)=>{
            changed=true
            if(!['__proto__','constructor','prototype'].includes(k))updated[k]=expand(v)
            return k+'：'+v
          })
          if(changed)localStorage.setItem('xm:chatVars',JSON.stringify(updated))
          send=window.Xingmeng.expand(clean)
          break
        }
        case 'del':
          if(!send)return notify('无法删除此消息')
          notify('已保留原始对话记录')
          break
        case 'setinput': fill = expand(arg); break
        case 'trigger': if(!send && fill){send=fill;fill=''} break
        case 'sendas': {
          const value=arg.replace(/^name=(?:"[^"]*"|'[^']*'|\S+)\s*/i,'')
          // generate() already committed this assistant turn via the normal metered stream.
          if(last.message_id===messageId || value.trim()!==last.message.trim()) return notify('当前只支持将本次生成结果作为角色消息')
          break
        }
        case 'hide':
        case 'unhide': {
          const index=Number(arg)
          if(!Number.isInteger(index)) return notify('需要指定楼层编号')
          const hidden = new Set(JSON.parse(localStorage.getItem('xm:hidden')||'[]'))
          if(op==='hide')hidden.add(index)
          else hidden.delete(index)
          localStorage.setItem('xm:hidden',JSON.stringify([...hidden]))
          break
        }
        default: return notify('未支持的卡片指令：'+part.split(/\s/)[0])
      }
    }
    if(changed)localStorage.setItem('xm:bookChanges',JSON.stringify(patches))
    if(additions.length){
      localStorage.setItem('xm:entries',JSON.stringify(list))
      window.__xmWorldbook.push(...additions)
    }
    if(fill) post('xm:fill',{text:fill})
    if(send) window.Xingmeng.sendMessage(send)
    return result
  }
  addEventListener('message',event=>{
    const d=event.data
    if(event.source===parent && d?.channel===channel && d.type==='xm:legacy_command')
      void window.triggerSlash(d.command)
  })
  window.triggerSlashWithResult=window.triggerSlash
  // Delegated ST send controls: snapshot before an author clears the input.
  // Give the author's own listener priority over this fallback.
  let sends=0
  const originalSend=window.Xingmeng.sendMessage
  window.Xingmeng.sendMessage=(...args)=>{sends++;return originalSend(...args)}
  document.addEventListener('click',e=>{
    const button=e.target.closest?.('.st-send-button')
    if(!button || !e.isTrusted)return
    const fields=(button.parentElement||document).querySelectorAll('.st-text')
    const text=fields.length===1 && fields[0].value?.trim()
    const before=sends
    if(text)setTimeout(()=>{
      if(sends===before && !e.defaultPrevented)window.Xingmeng.sendMessage(text)
    },0)
  },true)
  window.executeSlashCommands = window.executeSlashCommandsWithOptions = window.triggerSlash
  // Some exported menus rely on delegated host listeners. Never auto-send a label.
  document.addEventListener('click', e => {
    const button = e.target.closest?.('.menu-msg-button')
    if(!button || !e.isTrusted || e.defaultPrevented || button.onclick || button.hasAttribute('onclick')) return
    const label = button.dataset.message || button.dataset.msg || button.textContent.trim()
    if(label) post('xm:prompt',{text:label})
  })
})()
