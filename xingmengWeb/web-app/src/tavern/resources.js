// Private files are opaque to the page outside the sandbox, including static uploads.
;(()=>{
  const xm=window.Xingmeng, st=window.SillyTavern
  const ctx=st.getContext()
  const request=(path,body={})=>xm.request('resource',{path,body})
  const mime=name=>({
    txt:'text/plain',json:'application/json',png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',
    webp:'image/webp',gif:'image/gif',csv:'text/csv',pdf:'application/pdf',md:'text/markdown'
  })[name.split('.').pop().toLowerCase()]||'application/octet-stream'
  const from64=data=>{
    const binary=atob(data),bytes=new Uint8Array(binary.length)
    for(let i=0;i<binary.length;i++)bytes[i]=binary.charCodeAt(i)
    return bytes
  }
  xm.fileResponse=async url=>{
    const {status,body}=await request('/api/files/read',{path:url.pathname})
    if(status!==200)return Response.json(body,{status})
    return new Response(from64(body.data),{headers:{'Content-Type':mime(url.pathname)}})
  }
  const useFile=async(path,body)=>{
    const response=await request('/api/files/'+path,body)
    if(response.status!==200)throw Error(response.body.message)
    return response.body
  }
  const api={
    uploadFileAttachment:async(name,data)=>{
      if(data instanceof Blob)data=await data.arrayBuffer()
      if(data instanceof ArrayBuffer)data=new Uint8Array(data)
      if(data instanceof Uint8Array){
        const chunks=[]
        for(let i=0;i<data.length;i+=32768)chunks.push(String.fromCharCode(...data.subarray(i,i+32768)))
        data=btoa(chunks.join(''))
      }
      return (await useFile('upload',{name,data:String(data).replace(/^data:[^,]*;base64,/,'')})).path
    },
    getFileAttachment:async path=>{
      const res=await fetch(path)
      if(!res.ok)throw Error('附件读取失败')
      return res.text()
    },
    deleteFileAttachment:path=>useFile('delete',{path}),
    sanitizeFileName:async fileName=>(await useFile('sanitize-filename',{fileName})).fileName
  }
  Object.assign(ctx,api)
  Object.assign(st,api)
  Object.assign(xm,api)
  // Resolve author-created image elements using the same scoped attachment API.
  const loaded=new WeakMap()
  async function resolve(img){
    const src=img.getAttribute('src')
    if(!/^\/?user\/files\//.test(src||'')||loaded.get(img)===src)return
    loaded.set(img,src)
    try{
      const res=await fetch(src)
      if(!res.ok||!res.headers.get('content-type')?.startsWith('image/'))return
      const blob=await res.blob()
      if(img.getAttribute('src')!==src)return
      const url=URL.createObjectURL(blob)
      img.addEventListener('load',()=>URL.revokeObjectURL(url),{once:true})
      img.src=url
    }finally{loaded.delete(img)}
  }
  const scan=n=>{
    if(n instanceof HTMLImageElement)resolve(n).catch(()=>{})
    else n.querySelectorAll?.('img[src]').forEach(img=>resolve(img).catch(()=>{}))
  }
  new MutationObserver(changes=>{
    for(const c of changes)if(c.type==='attributes')scan(c.target);else c.addedNodes.forEach(scan)
  }).observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['src']})
})()
