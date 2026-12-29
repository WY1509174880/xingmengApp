import {test} from 'node:test'
import assert from 'node:assert/strict'
import {cardContext} from '../src/cardStorage.ts'

test('V2 sends structured edits exactly once and V1 keeps the legacy text',t=>{
  const data={
    'xm:entries':[{uid:100,name:'灯塔',content:'第一版'}],
    'xm:injects':{scene:'入夜'},
    'xm:bookChanges':{0:{content:'星港'},1:{content:'旧码头'},100:{content:'第二版'}},
    'xm:bookDeleted':[1],
    'xm:hidden':[7]
  }
  const saved=JSON.stringify(Object.entries(data).map(([k,v])=>[k,JSON.stringify(v)]))
  globalThis.window={localStorage:{getItem:key=>key==='xm:card:v1:user_story_branch'?saved:null}}
  t.after(()=>{delete globalThis.window})
  const old=cardContext('user_story_branch','起雾')
  assert.equal(old.core_protocol,undefined)
  assert.match(old.card_context,/星港/)
  const rows=[{id:'book-A'},{id:'book-B'}]
  const trial=cardContext('user_story_branch','起雾',rows)
  assert.deepEqual(trial,{
    core_protocol:2,card_context:'入夜\n起雾',hidden_messages:[7],
    world_overlay:{changes:{'book-A':{content:'星港'}},deleted:['book-B'],
      entries:[{uid:100,name:'灯塔',content:'第二版'}]}
  })
  assert.deepEqual(cardContext('user_story_other','',rows).world_overlay,{changes:{},deleted:[],entries:[]})
})
