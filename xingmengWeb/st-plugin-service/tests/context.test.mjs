import test from 'node:test'
import assert from 'node:assert/strict'
import {withUser,getUserDirectories,getAllUserHandles} from '../src/users.js'
import {clientRelativeUrl,getConfigValue,delay} from '../src/util.js'
import {resolve} from 'node:path'
test('overlapping plugin requests retain independent ST directory contexts',async()=>{
  await Promise.all(['a','b'].map(handle=>withUser({profile:{handle},directories:{handle}},async()=>{
    await delay(4)
    assert.deepEqual(await getAllUserHandles(),[handle])
    assert.equal(getUserDirectories(handle).handle,handle)
    assert.throws(()=>getUserDirectories('other'))
  })))
  assert.deepEqual(await getAllUserHandles(),[])
  assert.equal(clientRelativeUrl(resolve('scope'),resolve('scope/files/a b.txt')),'user/files/a%20b.txt')
  assert.throws(()=>clientRelativeUrl(resolve('scope'),resolve('outside')))
  assert.equal(getConfigValue('not.present',42),42)
})
