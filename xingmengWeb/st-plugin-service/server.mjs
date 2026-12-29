import express from 'express'
import {readFile} from 'node:fs/promises'
import {attachWorkspace} from './workspace.mjs'
import {pathToFileURL} from 'node:url'

export async function buildService(manifest = new URL('./plugins.json',import.meta.url)){
  const config=JSON.parse(await readFile(manifest,'utf8'))
  const app=express(), plugins=[], routes={}
  app.disable('x-powered-by')
  app.use((req,res,next)=>{
    if(req.headers.origin || req.headers['sec-fetch-site'])return res.sendStatus(403)
    next()
  })
  app.use(express.json({limit:'256kb'}))
  for(const entry of config.plugins){
    const pkg=await import(new URL(entry.module,manifest))
    const api=pkg.default?.init?pkg.default:pkg
    const id=api.info?.id
    if(!/^[a-z][a-z0-9_-]*$/i.test(id)||typeof api.init!=='function'||plugins.some(p=>p.info.id===id))
      throw Error('Invalid or duplicate plugin '+id)
    const router=express.Router()
    await api.init(router)
    plugins.push(api)
    const prefix='/api/plugins/'+id
    for(const spec of entry.routes){
      if(!/^(GET|POST) \/(?:[\w-]+\/?)*$/.test(spec))throw Error('Expected a fixed JSON endpoint')
      const [method,path]=spec.split(' ')
      routes[method+' '+prefix+path]=config.port
    }
    app.use(prefix,(req,res,next)=>{
      if(!Object.hasOwn(routes,req.method+' '+prefix+req.path))return res.sendStatus(404)
      next()
    },...(entry.workspace?[attachWorkspace]:[]),router)
  }
  app.get('/health',(_,res)=>res.json({plugins:plugins.map(p=>p.info.id),routes}))
  app.use((err,req,res,next)=>res.status(400).json({error:'插件请求无效'}))
  return {app,port:config.port,exit:()=>Promise.all(plugins.map(p=>p.exit?.()))}
}

if(import.meta.url===pathToFileURL(process.argv[1]).href){
  const {app,port,exit}=await buildService()
  const server=app.listen(port,'127.0.0.1',()=>console.log('ST service ready on loopback',port))
  for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>server.close(exit))
}
