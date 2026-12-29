// Card scripts never receive a Storage handle from the application origin.
type Area = 'localStorage'|'sessionStorage'
export type Mutation = {key:Area; op:'set'|'remove'|'clear'; k?:string; v?:string}
const prefix = (scope:string) => 'xm:card:v1:'+scope
export function readCard(scope:string, key:Area='localStorage'): [string,string][] {
  if (!scope) return []
  const data = window[key].getItem(prefix(scope))
  return data ? JSON.parse(data) : []
}
export function writeCard(scope:string, change:Mutation) {
  const {key,op,k,v} = change
  if(!scope || !['localStorage','sessionStorage'].includes(key)) return
  const map = new Map(readCard(scope,key))
  if(op==='clear')map.clear()
  else if(op==='set' && typeof k==='string' && typeof v==='string')map.set(k,v)
  else if(op==='remove' && typeof k==='string')map.delete(k)
  else return
  const entries = Array.from(map)
  window[key].setItem(prefix(scope),JSON.stringify(entries))
  window.dispatchEvent(new CustomEvent('xm:card-sync',{detail:{scope,key,entries}}))
}
export function copyOpening(from:string,to:string) {
  for (const area of ['localStorage','sessionStorage'] as const) {
    const entries=readCard(from,area)
    if(entries.length)window[area].setItem(prefix(to),JSON.stringify(entries))
  }
}
export function cardContext(scope:string, extra='', rows?:{id:string}[]) {
  const data=new Map(readCard(scope))
  const entries=JSON.parse(data.get('xm:entries')||'[]')
  const injects=JSON.parse(data.get('xm:injects')||'{}')
  const context=[...Object.values(injects).filter(v=>typeof v==='string'),extra].filter(Boolean)
  const changes=JSON.parse(data.get('xm:bookChanges')||'{}')
  const deleted=new Set(JSON.parse(data.get('xm:bookDeleted')||'[]'))
  const book=new Map<number,any>()
  if(Array.isArray(entries))for(const entry of entries)book.set(entry.uid,entry)
  for(const [id,patch] of Object.entries(changes))book.set(Number(id),{...book.get(Number(id)),...patch as object})
  const overlays=Array.from(book).filter(([id])=>!deleted.has(id)).map(([,v])=>v)
  const hidden=JSON.parse(data.get('xm:hidden')||'[]')
  if(rows){
    // ReplyFrame exposes zero-based indexes, while server overlays use worldbook row IDs.
    const edits: Record<string,object>={}
    const removed:string[]=[]
    rows.forEach((row,i)=>{
      if(!row.id)return
      if(deleted.has(i)||deleted.has(String(i)))removed.push(row.id)
      else if(changes[i])edits[row.id]=changes[i]
    })
    return {
      core_protocol:2,
      world_overlay:{changes:edits,deleted:removed,entries:overlays.filter(e=>e?.uid!=null&&!deleted.has(String(e.uid)))},
      card_context:context.join('\n'),
      hidden_messages:Array.isArray(hidden)?hidden.filter(Number.isInteger):[]
    }
  }
  return {
    card_context:[...context,Array.isArray(entries)?overlays.filter(e=>!e?.disable && e?.enabled!==false && typeof e?.content==='string')
      .map(e=>String(e.name||'')+'：'+e.content).join('\n'):''].filter(Boolean).join('\n'),
    hidden_messages:Array.isArray(hidden)?hidden.filter(Number.isInteger):[]
  }
}
