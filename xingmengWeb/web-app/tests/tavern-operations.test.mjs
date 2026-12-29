import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'
import test from 'node:test'
import assert from 'node:assert/strict'

function sandbox(){
  const calls=[]
  const rows=['开场','去码头','船到了'].map((text,id)=>({
    id,text,turn:'turn'+id,revision:1,st:{},role:id===1?'user':'assistant'
  }))
  const ctx={characters:[{}],extensionSettings:{},powerUserSettings:{}}
  const st={getContext:()=>ctx,chat:[],event_types:{},eventSource:{emit(){}},saveChat:async()=>{}}
  const env={structuredClone,Blob,URL,Response,Request,location:new URL('https://example.test/'),
    document:{baseURI:'https://example.test/',addEventListener(){}},HTMLAnchorElement:class {},
    initialHost:{rows:structuredClone(rows)},initialRevision:1,messageId:0,greetings:[],names:{char:'船长',user:'旅人'},
    getVariables:()=>({}),localStorage:{getItem:()=>null,setItem(){}},navigator:{userActivation:{isActive:true}},
    addEventListener(){},SillyTavern:st,TavernHelper:{},fetch:async()=>{throw Error('unexpected network')},
    Xingmeng:{expand:String,input:{value:''},async request(op,body){
      calls.push({op,body})
      if(op==='quiet')return {text:'星港',usage:{input_tokens:4,output_tokens:1}}
      if(op==='download')return true
      if(op==='edit')for(const {turn,revision,message,...fields} of body.changes){
        const row=rows.find(r=>r.turn===turn)
        assert.equal(row.revision,revision)
        if(message!=null)row.text=message
        Object.assign(row.st,fields)
        row.revision++
      }
      return structuredClone(rows)
    }}
  }
  env.window=env
  for(const file of ['history','routes','operations']){
    const source=readFileSync(new URL('../src/tavern/'+file+'.js',import.meta.url),'utf8')
    runInNewContext(source,env)
  }
  return {env,calls}
}

test('edits use one request and returned versions, then native saveChat persists extras',async()=>{
  const {env,calls}=sandbox()
  await env.TavernHelper.setChatMessages([{message_id:1,message:'改道'},{message_id:-1,data:{x:9},is_hidden:true}])
  assert.equal(calls.length,1)
  assert.equal(calls[0].body.changes.length,2)
  assert.equal(env.getChatMessages(-1)[0].data.x,9)
  assert.equal(env.getChatMessages('0-2',{hide_state:'unhidden'}).length,2)
  const ctx=env.SillyTavern.getContext()
  ctx.chat[1].extra.place='码头'
  await ctx.saveChat()
  assert.equal(calls[1].body.changes[0].revision,2)
  assert.equal(env.getChatMessages(1)[0].extra.place,'码头')
  await assert.rejects(env.setChatMessages([{message_id:2},{message_id:-1}]))
  assert.equal(calls.length,2)
})

test('quiet prompt, raw generation and completion route never submit a regular turn',async()=>{
  const {env,calls}=sandbox()
  await env.SillyTavern.getContext().generateQuietPrompt({quietPrompt:'概括',max_chat_history:1})
  assert.equal(calls[0].body.messages.length,2)
  assert.equal(await env.generateRaw({ordered_prompts:[{role:'user',content:'港名'}]}),'星港')
  assert.equal(calls[1].body.messages.length,1)
  const response=await env.fetch('https://example.test/api/backends/chat-completions/generate',{
    method:'POST',body:JSON.stringify({messages:[{role:'user',content:'港名'}]})})
  const answer=await response.json()
  assert.equal(answer.choices[0].message.content,'星港')
  assert.equal(answer.usage.total_tokens,5)
  assert.deepEqual(calls.map(c=>c.op),['quiet','quiet','quiet'])
})

test('JSONL exports the full history with one header',async()=>{
  const {env,calls}=sandbox()
  await env.SillyTavern.exportChat('jsonl','存档.jsonl')
  assert.deepEqual(calls.map(c=>c.op),['history','download'])
  const rows=(await calls[1].body.blob.text()).split('\n').map(x=>JSON.parse(x))
  assert.equal(rows.length,4)
  assert.ok(rows[0].chat_metadata)
  assert.equal(rows[3].mes,'船到了')
})
