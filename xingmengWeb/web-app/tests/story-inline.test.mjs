import {test} from 'node:test'
import assert from 'node:assert/strict'
import {groupScenes} from '../src/storyInline.ts'

test('preserves order and separates private messages from groups after narration',()=>{
 const marks=[]
 let raw='📷 傍晚'
 function put(kind,name,text){
   const at=raw.length
   raw+='〔'+kind+'|'+name+'|'+text+'〕'
   marks.push({kind,name,at,size:raw.length-at,text})
 }
 put('QQ','夜航','到了')
 raw+='\n'
 put('QQ','夜航','到了')
 raw+='\n手机响了。'
 put('微信','游','看这里')
 put('定位','游','岸边')
 raw+='她收起手机。'
 put('微信','游','好')
 put('状态','相纸','2')
 const scenes=groupScenes(raw,marks)
 assert.deepEqual(scenes.map(s=>s.kind),['text','QQ','text','微信','text','微信'])
 assert.equal(scenes[0].text,'📷 傍晚')
 assert.equal(scenes[1].items.length,2)
 assert.equal(scenes[3].items[1].text,'岸边')
 assert.equal(scenes[4].text,'她收起手机。')
})
test('without server marks author source remains intact',()=>{
 const source='<details>〔微信|游|不做替换〕</details>'
 assert.equal(groupScenes(source,[])[0].text,source)
})
