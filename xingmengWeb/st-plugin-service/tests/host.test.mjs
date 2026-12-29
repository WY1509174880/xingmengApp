import {buildService} from '../server.mjs'
import test from 'node:test'
import assert from 'node:assert/strict'
test('loads a router, rolls real dice, and rejects off-manifest routes',async t=>{
  const {app,exit}=await buildService()
  const server=app.listen(0,'127.0.0.1')
  await new Promise(resolve=>server.once('listening',resolve))
  t.after(async()=>{server.close();await exit()})
  const base='http://127.0.0.1:'+server.address().port+'/api/plugins/dice/'
  const roll=notation=>fetch(base+'roll',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({notation})})
  const result=await (await roll('4d6kh3')).json()
  assert.ok(result.total>=3&&result.total<=18)
  assert.equal((await roll('999999d6')).status,422)
  assert.equal((await fetch(base+'roll')).status,404)
  assert.equal((await fetch(base+'status',{headers:{Origin:'null'}})).status,403)
})
