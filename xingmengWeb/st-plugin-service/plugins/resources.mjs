import {readdir} from 'node:fs/promises'
import {getUserDirectories} from '../src/users.js'
import {clientRelativeUrl} from '../src/util.js'
import {join} from 'node:path'
export const info={id:'resources',name:'Workspace attachments'}
export function init(router){
  router.get('/list',async(req,res)=>{
    const dirs=getUserDirectories(req.user.profile.handle)
    const entries=await readdir(dirs.files,{withFileTypes:true})
    const files=entries.filter(e=>e.isFile()).map(e=>e.name).sort()
    res.json({files,urls:files.map(name=>clientRelativeUrl(dirs.root,join(dirs.files,name)))})
  })
}
