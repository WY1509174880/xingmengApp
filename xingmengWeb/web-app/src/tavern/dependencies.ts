// Only substitute exact mirrored versions. Keep unknown URLs, SRI and module semantics intact.
const vendors:Record<string,string>={
  'https://cdn.tailwindcss.com':'st/tailwind.js',
  'https://cdn.tailwindcss.com/':'st/tailwind.js',
  'https://cdn.tailwindcss.com/3.4.17':'st/tailwind.js',
  'jquery@3.7.1/dist/jquery.min.js':'jquery-3.7.1.min.js',
  'js-yaml@4.1.0/dist/js-yaml.min.js':'st/js-yaml.min.js',
  'lodash@4.17.21/lodash.min.js':'st/lodash.min.js',
  'marked@15.0.12/marked.min.js':'st/marked.min.js',
  'dompurify@3.2.6/dist/purify.min.js':'st/purify.min.js',
  '@fortawesome/fontawesome-free@6.4.2/css/all.min.css':'st/all.min.css',
  'jquery/3.7.1/jquery.min.js':'jquery-3.7.1.min.js',
  'js-yaml/4.1.0/js-yaml.min.js':'st/js-yaml.min.js',
  'lodash.js/4.17.21/lodash.min.js':'st/lodash.min.js',
  'font-awesome/6.4.2/css/all.min.css':'st/all.min.css'
}
export function localLibraries(html:string){
  return html.replace(/<(?:script|link)\b[^>]*>/gi,tag=>{
    if(/\b(?:integrity|crossorigin)\s*(?:=|>|\/)|\btype\s*=\s*["']module/i.test(tag))return tag
    return tag.replace(/(\s(?:src|href)\s*=\s*)(["'])(https:\/\/[^'"]+)\2/i,(match,attr,q,url)=>{
      const key=url.replace(/^https:\/\/(?:(?:cdn|fastly|testingcf|gcore)\.jsdelivr\.net\/npm\/|unpkg\.com\/|(?:cdnjs\.cloudflare\.com|cdn\.bootcdn\.net)\/ajax\/libs\/)/,'')
      if(key.startsWith('https://cdn.tailwindcss.com')){
        const parsed=new URL(key)
        const plugins=parsed.searchParams.get('plugins')||''
        if(parsed.hostname==='cdn.tailwindcss.com' && ['/','/3.4.17'].includes(parsed.pathname)
          && [...parsed.searchParams.keys()].length===1 && ['forms','typography','forms,container-queries','forms,typography,aspect-ratio'].includes(plugins)){
          return attr+q+window.location.origin+'/vendor/st/tailwind-'+plugins.replaceAll(',','-')+'.js'+q
        }
      }
      if(key.startsWith('https://fonts.googleapis.com/css2?')){
        const families=new URL(key).searchParams.getAll('family')
        if(families.length===1 && families[0].split(':')[0]==='Material Symbols Outlined')
          return attr+q+window.location.origin+'/vendor/st/symbols.css'+q
      }
      const file=Object.hasOwn(vendors,key)?vendors[key]:key==='https://code.jquery.com/jquery-3.7.1.min.js'?'jquery-3.7.1.min.js':null
      return file?attr+q+window.location.origin+'/vendor/'+file+q:match
    })
  })
}

// Keep the original plugin as the preferred implementation. Isolate a rejected
// module graph so a broken CDN provider doesn't abort the remaining card script.
export function recoverImports(code:string){
  return code
    .replace(/\bimport\s*['"](https:\/\/[\w.-]+\.jsdelivr\.net\/gh\/MagicalAstrogy\/MagVarUpdate(?:@[\w.-]+)?\/artifact\/bundle\.js)['"]\s*;?/gi,
      (_,url)=>'await window.Xingmeng.optionalMvu('+JSON.stringify(url)+');\n')
    .replace(/\bimport\s*\{\s*registerMvuSchema(?:\s+as\s+(\w+))?\s*\}\s*from\s*['"](https:\/\/[\w.-]+\.jsdelivr\.net\/gh\/StageDog\/tavern_resource(?:@[\w.-]+)?\/dist\/util\/mvu_zod\.js)['"]\s*;?/gi,
      (_,alias,url)=>'const '+(alias||'registerMvuSchema')+'=await window.Xingmeng.schemaModule('+JSON.stringify(url)+');\n')
}
