import {withUser} from './src/users.js'
import {stat,mkdir} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'

// Only administrator-selected modules receive this context. The identifier is
// supplied by the authenticated server, never from the card's query or payload.
export async function attachWorkspace(req,res,next){
  const name=req.get('X-XM-Workspace')
  if(!/^[0-9a-f]{64}$/.test(name||''))return res.sendStatus(403)
  const base=fileURLToPath(new URL('../backend/.st-private/workspaces/',import.meta.url))
  const root=join(base,name)
  if(!await stat(root).then(v=>v.isDirectory(),()=>false))return res.sendStatus(403)
  const directories={root}
  for(const [key,path] of Object.entries({files:'files',quickreplies:'QuickReplies',vectors:'vectors',
    extensions:'extensions',chats:'chats',worlds:'worlds',characters:'characters',assets:'assets'})){
    directories[key]=join(root,path)
    await mkdir(directories[key],{recursive:true})
  }
  req.user={directories,profile:{handle:name,admin:false}}
  return withUser(req.user,next)
}
