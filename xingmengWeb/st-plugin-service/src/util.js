import {relative,isAbsolute,sep} from 'node:path'
import {readFileSync,existsSync} from 'node:fs'

const file=new URL('../plugin-config.json',import.meta.url)
const config=existsSync(file)?JSON.parse(readFileSync(file,'utf8')):{}
export function getConfigValue(key,fallback,type){
  const value=key.split('.').reduce((v,k)=>v && Object.hasOwn(v,k)?v[k]:undefined,config)
  if(value===undefined || value===null)return fallback
  if(type==='number')return Number(value)
  if(type==='boolean')return value===true || value===1 || value==='true'
  if(type==='string')return String(value)
  return value
}
export function clientRelativePath(root,file){
  const path=relative(root,file)
  if(isAbsolute(path)||path.split(sep)[0]==='..')throw Error('Outside workspace')
  const url=path.split(sep).join('/')
  return url.startsWith('files/')?'user/'+url:url
}
export function clientRelativeUrl(root,file){
  return clientRelativePath(root,file).split('/').map(encodeURIComponent).join('/')
}
export function sanitizeFileName(s){
  return String(s).replace(/[<>:"/\\|?*\x00-\x1f]/g,'').replace(/^[. ]+|[. ]+$/g,'').slice(0,160)
}
export function delay(ms){return new Promise(resolve=>setTimeout(resolve,ms))}
