import {api, jsonReq} from '../api/client'

// Whitelist the reader-visible fields. Never pass account/session records to a frame.
export type Turn = {id:number; turn:string; revision:number; st:Record<string,any>; role:string; text:string; state?:Record<string,unknown>; tables?:Record<string,unknown>; date?:string}
export type Snapshot = { rows:Turn[]; model:string; generating:boolean }
export type Host = { snapshot: Snapshot; request: (operation:string, args:any)=>Promise<any> }

export function historyRows(turns:any[]):Turn[] {
  return turns.filter(t=>!String(t.id).startsWith('tmp_')).map(t=>({
    id:t.turn_index-1, turn:t.id,revision:t.revision,st:t.st||{}, role:t.role==='system_opening'?'assistant':t.role,
    text:t.raw_content ?? t.content ?? '', state:t.stat_data, tables:t.card_tables, date:t.created_at,
  }))
}

export function createHost(getSession:()=>any, current:()=>Snapshot, reload:(page:any)=>void, wallet:()=>void):Host {
  let inflight:Promise<Turn[]>|undefined
  return {
    get snapshot(){return current()},
    async request(operation,args){
      const {id, active_branch_id:branch}=getSession()||{}
      if(!id || !branch)throw new Error('当前未打开存档')
      let result
      if(operation==='history'){
        inflight ??= api.listTurns(id,branch).then(page=>historyRows(page.items))
          .finally(()=>{inflight=undefined})
        result=await inflight
      }else if(operation==='quiet'){
        if(current().generating)throw new Error('请等待本轮回复结束')
        const selected=current().model
        if(selected && selected!==getSession().model_key){
          await api.patchSession(id,{model_key:selected})
          if(getSession()?.active_branch_id!==branch)throw new Error('当前存档已切换')
          getSession().model_key=selected
        }
        result=await jsonReq('/api/v1/sessions/'+id+'/st-quiet','POST',{
          branch_id:branch,request_id:crypto.randomUUID(),messages:args.messages,
          max_tokens:args.max_tokens,temperature:args.temperature
        })
        wallet()
      }else if(operation==='edit'){
        if(current().generating)throw new Error('请等待本轮回复结束')
        await jsonReq('/api/v1/sessions/'+id+'/st-messages','POST',{
          branch_id:branch,changes:args.changes
        })
        const page=await api.listTurns(id,branch)
        const before=current().rows
        result=historyRows(page.items)
        // Let the calling frame consume the acknowledgement before a revised turn remounts.
        setTimeout(()=>{
          if(getSession()?.id===id && getSession()?.active_branch_id===branch && current().rows===before && !current().generating){
            const count=current().rows.length
            const items=page.items.slice(-count)
            reload({...page,items,has_more:items.length<page.items.length,next_before_turn_id:items[0]?.id})
          }
        },80)
      }else if(operation==='resource'){
        result=await jsonReq('/api/v1/sessions/'+id+'/st-private','POST',{
          branch_id:branch,path:args.path,body:args.body
        })
      }else if(operation==='plugin'){
        const {method,path,query,payload}=args
        result=await jsonReq('/api/v1/sessions/'+id+'/st-plugin','POST',{
          branch_id:branch,method,path,query,payload
        })
      }else throw new Error('不支持此操作')
      if(getSession()?.id!==id || getSession()?.active_branch_id!==branch)throw new Error('当前存档已切换')
      return result
    }
  }
}
