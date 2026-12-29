import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {runInNewContext} from 'node:vm'

test('ST placements choose the correct side and never add AI panels to player text',()=>{
  const source=readFileSync(new URL('../src/stDisplay.worker.ts',import.meta.url),'utf8')
  let result
  const self={postMessage:value=>{result=value}}
  runInNewContext(stripTypeScriptTypes(source),{self})
  const rules=[
    {find_regex:'<open>',placement:[1],replace_string:'<button>enter</button>',max:3},
    {find_regex:'<open>',placement:[2],replace_string:'<div>scene</div>'},
    {find_regex:'<StatusPlaceHolderImpl/>',placement:[1,2],replace_string:'<b>status</b>'},
    {find_regex:'word',placement:[1,2],replace_string:'both'},
    {find_regex:'keep',placement:[],replace_string:'reject'},
    {find_regex:'legacy',replace_string:'assistant'}
  ]
  const turns=[1,2].flatMap(placement=>[
    {id:'a'+placement,placement,source:'<open>',hasData:true},
    {id:'b'+placement,placement,source:'word legacy keep'},
    {id:'c'+placement,placement,source:'<open>',depth:5}
  ])
  self.onmessage({data:structuredClone({rules,turns})})
  assert.deepEqual({...result.output},{a1:'<button>enter</button>',a2:'<div>scene</div>\n<b>status</b>',
    b1:'both legacy keep',b2:'both assistant keep',c1:'<open>',c2:'<div>scene</div>'})
})
