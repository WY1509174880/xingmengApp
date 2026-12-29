// ST plugins use this module from plugins/<name>/index.js.
// Never enumerate unrelated accounts even for extensions with a shared process.
import {AsyncLocalStorage} from 'node:async_hooks'
const active = new AsyncLocalStorage()
export function withUser(user,next){return active.run(user,next)}
export function getUserDirectories(handle){
  const user=active.getStore()
  if(!user || handle!==user.profile.handle)throw Error('No matching active workspace')
  return user.directories
}
export async function getAllUserHandles(){
  const user=active.getStore()
  return user?[user.profile.handle]:[]
}
