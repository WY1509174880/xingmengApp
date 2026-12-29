// Read-only AutoCardUpdater-compatible view. Never write guessed fields to the story.
;(() => {
  if(window.AutoCardUpdaterAPI)return
  const rows=initialHost.rows.filter(row=>row.id<=messageId)
  const turn=rows.find(row=>row.id===messageId)
  const isRecord=value=>value && typeof value==='object' && !Array.isArray(value)
  const own=(obj,key)=>Object.hasOwn(obj,key)?obj[key]:undefined
  // Only accept literal table and column references from the renderer. No code evaluation.
  let layout
  function columns(){
    if(layout)return layout
    layout=new Map()
    for(const el of document.scripts){
      const code=el.textContent
      if(!code.includes('exportTableAsJson') || code.includes('const initialHost='))continue
      const refs=[...code.matchAll(/(?:\b\w*name\s*\.includes\(\s*|\b\w*name\s*===?\s*)['"]([^'"\n]{1,64})['"]/gi)]
      refs.forEach((m,i)=>{
        const part=code.slice(m.index+m[0].length,refs[i+1]?.index)
        const headers=Array.from(part.matchAll(/\b\w+\(\s*\w+\s*,\s*\w+\s*,\s*['"]([^'"\n]{1,64})['"]/g),a=>a[1])
        if(headers.length)layout.set(m[1],Array.from(new Set(headers)))
      })
    }
    return layout
  }
  // Structured player input can supply initial keys omitted from later delta updates.
  const seed=new Map()
  for(const row of rows){
    if(row.role!=='user')continue
    for(const [,tag,body] of row.text.matchAll(/<([\p{L}\w]{1,64})>([^<>]{1,4096})<\/\1>/gu)){
      const pairs=[...body.matchAll(/(?:^|\s)([\p{L}\w]{1,40})[:：]([^\s<>]+)/gu)]
      if(pairs.length)seed.set(tag,Object.fromEntries(pairs.map(m=>[m[1],m[2]])))
    }
  }
  function resolve(row,key){
    if(Object.hasOwn(row,key))return row[key]
    const [field,unit]=key.split('_')
    if(unit && /^[年月日时分秒]$/.test(unit)){
      const value=own(row,field.replace(/时长$/,''))??own(row,field)
      return String(value??'').match(new RegExp('(\\d+)个?'+unit))?.[1]??''
    }
    // Only accept an unambiguous abbreviated field in a matching table.
    const canonical=s=>s.replace(/^总/,'').replace(/^(?:成员|人员|人)(?:数量|数)$/,'人数')
    const keys=Object.keys(row).filter(name=>name.length>=2 &&
      (field.endsWith(name)||canonical(field)===canonical(name)))
    return keys.length===1?row[keys[0]]:''
  }
  function exportTableAsJson(){
    const state=window.getVariables().stat_data||{}
    const tables={}
    const hints=columns()
    function add(uid,name,keys,data){
      if(!data.length || !keys.length)return
      tables[uid]={uid,name,content:[['',...keys],...data.map((row,index)=>
        [index+1,...keys.map(k=>resolve(row,k)??'')])]}
    }
    for(const [index,entries] of Object.entries(turn?.tables||{})){
      const keys=[...new Set(entries.flatMap(Object.keys))].sort((a,b)=>Number(a)-Number(b))
      add('sheet_'+index,'Table '+index,keys,entries)
    }
    for(const tag of new Set([...seed.keys(),...Object.keys(state)])){
      const value=own(state,tag)
      if(isRecord(value)&&Array.isArray(value.content)&&value.name){
        tables['sheet_'+tag]=structuredClone(value)
        continue
      }
      const data=Array.isArray(value)?value.filter(isRecord):
        isRecord(value)||seed.has(tag)?[{...seed.get(tag),...value}]:[]
      const name=hints.has(tag+'表')?tag+'表':tag
      const keys=new Set([...(hints.get(name)||[]),...data.flatMap(Object.keys)])
      add('sheet_data_'+tag,name,[...keys],data)
    }
    const block=turn?.text.match(/<options\b[^>]*>([\s\S]*?)<\/options>/i)?.[1]
    if(block){
      const values=block.trim().split(/\r?\n/).map(v=>v.replace(/^\s*(?:\d+[.、)]|[-*])\s*/,'').trim()).filter(Boolean)
      for(const [name,headers] of hints){
        const keys=headers.filter(k=>/^(选项|option)\s*[_一二三四五六七八九十\d]/i.test(k))
        if(keys.length && !Object.values(tables).some(t=>t.name===name))
          add('sheet_options',name,keys,[Object.fromEntries(keys.map((key,i)=>[key,values[i]||'']))])
      }
    }
    return tables
  }
  window.AutoCardUpdaterAPI={exportTableAsJson}
})()
