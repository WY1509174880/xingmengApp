// Keep host selectors separate from the author's own #chat, forms and styles.
;(() => {
  const xm=window.Xingmeng
  const mount=document.createElement('div')
  mount.style.cssText='display:contents'
  // jQuery refuses event handlers on a ShadowRoot (nodeType 11). An inner
  // element preserves delegated selectors and the original targets inside the shadow.
  const shadow=mount.attachShadow({mode:'open'})
  const root=document.createElement('div')
  root.style.display='contents'
  shadow.append(root)
  root.getElementById=id=>shadow.getElementById(id)
  root.innerHTML='<style>:host{display:contents} [hidden]{display:none!important} #extensionsMenu,#options{display:flex;gap:6px;flex-wrap:wrap} #extensionsMenu>*{cursor:pointer;padding:4px 10px;border:1px solid currentColor;border-radius:8px}</style>'+
    '<div id="sheld" hidden><div id="chat"></div><form id="send_form"><div id="leftSendForm"></div><div id="rightSendForm"></div></form></div>'+
    '<div id="extensionsMenu"></div><div id="options"></div><div id="extensions_settings"></div><div id="extensions_settings2"></div><div id="xm-host-panels"></div>'
  const el=id=>root.getElementById(id)
  el('send_form').insertBefore(xm.input,el('rightSendForm'))
  el('rightSendForm').append(xm.sendButton)
  el('send_form').onsubmit=e=>{e.preventDefault();xm.sendButton.click()}
  xm.input.addEventListener('keydown',e=>{
    if(e.key==='Enter' && !e.shiftKey && !e.isComposing){e.preventDefault();xm.sendButton.click()}
  })
  // Mount only when the plugin actually adds controls. Empty hosts never affect layout.
  const mountIfUsed=()=>{
    if(!mount.isConnected && document.body &&
      [...root.children].some(node=>node.tagName==='DIV' && !node.hidden && node.childNodes.length)){
      document.body.append(mount)
      xm.notifyResize()
    }
  }
  const mo=new MutationObserver(mountIfUsed)
  for(const node of root.children)if(!node.hidden && node.tagName==='DIV')mo.observe(node,{childList:true})
  document.addEventListener('DOMContentLoaded',mountIfUsed)
  const chat=el('chat')
  xm.renderHost=rows=>{
    const ids=new Set()
    rows.forEach((r,id)=>{
      ids.add(String(id))
      let row=chat.querySelector('[mesid="'+id+'"]')
      if(!row){
        row=document.createElement('div')
        row.className='mes'
        row.setAttribute('mesid',id)
        row.innerHTML='<div class="avatar"></div><div class="mes_block"><div class="ch_name"><span class="name_text"></span><div class="mes_buttons"></div></div><div class="mes_text"></div></div>'
        chat.insertBefore(row,[...chat.children].find(n=>Number(n.getAttribute('mesid'))>id)||null)
      }
      row.setAttribute('is_user',String(r.is_user))
      row.setAttribute('is_system',String(r.is_system))
      row.setAttribute('ch_name',r.name)
      row.classList.toggle('last_mes',id===rows.length-1)
      const field=row.querySelector('.mes_text')
      if(field && field.textContent!==r.mes)field.textContent=r.mes
      const name=row.querySelector('.name_text')
      if(name && name.textContent!==r.name)name.textContent=r.name
    })
    for(const row of chat.querySelectorAll('.mes[mesid]'))if(!ids.has(row.getAttribute('mesid')))row.remove()
  }
  xm.renderHost(SillyTavern.chat)
  // ShadowRoot supplies native DOM identity, MutationObserver and delegated events.
  Object.assign(root,{body:el('xm-host-panels'),head:root.querySelector('style').parentNode,
    documentElement:document.documentElement,createElement:document.createElement.bind(document),
    createTextNode:document.createTextNode.bind(document),createDocumentFragment:document.createDocumentFragment.bind(document),
    getElementsByClassName:k=>root.querySelectorAll('.'+CSS.escape(k)),
    getElementsByTagName:k=>root.querySelectorAll(k)})
  xm.hostDocument=root
  let activeJQ=window.jQuery
  function hostEvents(fn){
    const jq=fn(root)
    // Continue tracking a drag when the pointer leaves the plugin panel.
    for(const key of ['on','one','off']){
      const own=jq[key]
      if(!own)continue
      jq[key]=function(...args){
        if(typeof args[1]!=='string' && typeof args[0]==='string' &&
           /^(?:mouse|pointer|touch|key|drag)/.test(args[0])){
          fn(document)[key](...args)
          return jq
        }
        return own.apply(this,args)
      }
    }
    return jq
  }
  const hostJQ=new Proxy(function(){},{
    get(_,key){return activeJQ[key]},
    apply(_,thisArg,[sel,context]){
      const fn=activeJQ
      if(sel===root)return hostEvents(fn)
      if(typeof sel==='string' && !context && !sel.trim().startsWith('<')){
        if(sel==='body')sel=root.body
        else if(sel==='head')sel=root.head
        else return fn(root).find(sel)
      }
      return fn(sel,context)
    }
  })
  // Some helpers mix parent.jQuery and bare $ selectors. Card-owned nodes win.
  let wrapped
  function bindJQuery(){
    if(!window.jQuery.fn?.jquery || window.jQuery===wrapped)return
    activeJQ=window.jQuery
    const fallback=new Proxy(window.jQuery,{
      apply(fn,self,args){
        if(args[0]===root)return hostEvents(fn)
        const found=fn(...args)
        if(!found.length && typeof args[0]==='string' && /^#/.test(args[0]) && !args[1])
          return hostJQ(args[0])
        return found
      }
    })
    if(window.$===window.jQuery)window.$=fallback
    wrapped=window.jQuery=fallback
  }
  bindJQuery()
  document.addEventListener('load',e=>{if(e.target instanceof HTMLScriptElement)bindJQuery()},true)
  new MutationObserver(changes=>{
    for(const change of changes)for(const el of change.addedNodes){
      if(el.nodeName==='STYLE')el.textContent=el.textContent.replace(/:root\b/g,':host')
    }
  }).observe(root,{childList:true})
  const hostMethods=new Map(['addEventListener','removeEventListener','dispatchEvent','getComputedStyle',
    'requestAnimationFrame','cancelAnimationFrame','setTimeout','setInterval','clearTimeout','clearInterval',
    'matchMedia','focus','blur','scroll','scrollBy','scrollTo','atob','btoa']
    .filter(key=>typeof window[key]==='function').map(key=>[key,window[key].bind(window)]))
  xm.hostWindow=new Proxy(Object.create(null),{
    get(obj,key){
      if(key==='document')return root
      if(hostMethods.has(key))return hostMethods.get(key)
      if(key==='$'||key==='jQuery')return hostJQ
      if(key==='parent'||key==='top'||key==='window')return xm.hostWindow
      if(key==='postMessage')return parent.postMessage.bind(parent)
      return Object.hasOwn(obj,key)?obj[key]:window[key]
    }
  })
  xm.composer=()=>hostJQ(xm.input)
  root.defaultView=xm.hostWindow
})()
