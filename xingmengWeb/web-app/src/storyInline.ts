export type Mark={at:number;size:number;kind:string;name:string;text?:string;sender?:string;url?:string}
export type Snapshot={marks:Mark[];state?:Record<string,string>;missing?:string[];rejected?:number}
type Scene={id:number;kind:string;name:string;text:string;url?:string;items:Mark[]}

// Offsets are UTF-16 units in the saved original, never in ST-transformed HTML.
export function groupScenes(text:string, marks:Mark[]){
  const out:Scene[]=[]
  let cursor=0
  function prose(end:number){
    const value=text.slice(cursor,end).trim()
    if(value) out.push({id:cursor,kind:'text',text:value,name:'',items:[]})
  }
  for(const m of marks){
    if(m.at<cursor || m.at+m.size>text.length)continue
    prose(m.at)
    cursor=m.at+m.size
    if(m.kind==='状态')continue
    const kind=m.kind==='定位'?'微信':m.kind
    const prev=out.at(-1)
    if(!m.url && prev?.kind===kind && prev.name===m.name) prev.items.push(m)
    else out.push({id:m.at,kind,name:m.name,text:'',url:m.url,items:[m]})
  }
  prose(text.length)
  return out
}
