// The Vue host owns authentication. A cross-origin embed cannot use this bridge.
;(() => {
  if (window.parent === window) {
    location.replace('/#/theater/summer')
    return
  }
  // In a LAN preview randomUUID may be unavailable even with Web Crypto.
  function requestId() {
    if (crypto.randomUUID) return crypto.randomUUID()
    const bytes = crypto.getRandomValues(new Uint8Array(16))
    bytes[6] = (bytes[6] & 15) | 64
    bytes[8] = (bytes[8] & 63) | 128
    const hex = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')
    return [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join('-')
  }
  const calls = new Map()
  let state = null
  let running = null
  const send = (method, data) => {
    const id = requestId()
    return new Promise((resolve, reject) => {
      calls.set(id, {resolve, reject})
      parent.postMessage({channel:'xm-summer', method, data, id}, location.origin)
    })
  }
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== parent || event.data?.channel !== 'xm-summer') return
    const {id, value, error} = event.data
    const pair = calls.get(id)
    if (!pair) return
    calls.delete(id)
    if (error) pair.reject(Object.assign(new Error(error.message), {status:error.status,code:error.code}))
    else pair.resolve(value)
  })
  function visibleTrail(nodes, head) {
    // The server returns only the new node on /turn. A replay can therefore
    // leave a previously visible sibling in memory until the next full sync.
    const index = new Map(nodes.map(n => [n.id,n]))
    const route = new Set()
    for (let id = head; id; id = index.get(id).parent) {
      if (!index.has(id) || route.has(id)) throw Error('星轨不完整，请重新同步进度')
      route.add(id)
    }
    return nodes.map(n => {
      if (route.has(n.id)) return n
      const {id,parent,branch,frame} = n
      const turn = frame?.turn
      const {episode,time} = frame?.scene || {}
      return {id,parent,branch,frame:{turn,scene:{episode,time,title:'其他路线'}}}
    })
  }
  function load(data, append=false) {
    let nodes = data.nodes
    const frame = nodes.find(n=>n.id===data.head)?.frame
    if (!frame) throw Error('当前幕未找到，请重新打开作品')
    if (append && state) {
      if (data.id !== state.id) throw Error('存档已变化，请重新同步进度')
      // A turn is a delta, including a replay from the current node's parent.
      // An idempotent reply must not discard the original path or add a duplicate.
      const all = new Map(state.nodes.map(n => [n.id,n]))
      for (const node of nodes) all.set(node.id,node)
      nodes = [...all.values()]
    }
    nodes = visibleTrail(nodes,data.head)
    state = {...data, nodes, frame, source_session: data.source_session || (append && state?.source_session)}
    return state
  }
  function cursor() {
    return {sid:state.id, head:state.head, generation:state.generation}
  }
  window.XM = {
    get model(){return state?.model || ''},
    async open(mode, options={}) {
      const resume = new URLSearchParams(location.search).get('save')
      const resume_id = options.restart ? null : state?.id || resume
      return load(await send('open',{mode,restart:!!options.restart,resume_id}))
    },
    async turn(action, redoTurn) {
      if(running) throw Error('请等待本幕结束')
      if(redoTurn && redoTurn!==state.head) throw Error('当前幕已变化，请重新同步进度')
      const request_id = running = requestId()
      try {
        const reply = await send('turn',{...cursor(), request_id, action, ...(redoTurn ? {redo_turn:redoTurn} : {})})
        return load(reply,true)
      } finally {running=null}
    },
    async cancel(){
      if(running) await send('cancel',{sid:state.id,request_id:running})
    },
    async restore(target){
      return load(await send('restore',{...cursor(),target}))
    },
    async intervene(){
      const opened = await send('open',{mode:'free',source_turn:state.head})
      return send('navigate',{mode:'free',save:opened.id})
    },
    navigate(mode){return send('navigate',{mode,save:mode==='original'?state?.source_session:undefined})},
    exit(){return send('exit',{})}
  }
})()
