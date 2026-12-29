// Only data crosses this boundary. Never evaluate card code on the host page.
// A creator may have supplied a fenced key/value example but an unfenced
// renderer. Only try a local copy of the complete matching custom element.
// Never rewrite the raw reply, literal values, scripts, HTML documents or prose.
function compatiblePanel(source:string, rule:RegExp) {
  const tag = /^<([a-z][\w-]*)>/i.exec(rule.source)?.[1]
  if (!tag || !/[:：]/.test(rule.source) || /^(?:script|style|body|html|pre|code|textarea)$/i.test(tag)) return source
  const opening='<'+tag+'>'
  if (!source.includes(opening) || /<(?:html|body)\b/i.test(source)) return source
  const schema=rule.source.replace(/\\([\[\]:])/g,'$1')
  const blocks=new RegExp(opening+'([\\s\\S]*?)<\\/'+tag+'>','g')
  const protectedBlock=/(<(script|style|pre|code|textarea)\b[^>]*>[\s\S]*?(?:<\/\2\s*>|$))/gi
  return source.split(protectedBlock).map((part,i)=>{
    if (i%3===1) return part
    if (i%3===2) return ''
    return part.replace(blocks,(original:string,body:string)=>{
      if (body.length>64000 || /[<>]/.test(body.replace(/<br\s*\/?>/gi,""))) return original
      const fields=body.replace(/^\s*\x60{3}(?:ya?ml|text)?[ \t]*\r?\n/i,'').replace(/\r?\n[ \t]*\x60{3}\s*$/,'')
      const normalized=fields.replace(/^([ \t]*)([^:\n：<>]{1,48})([:：])[ \t]*/gm,
        (all:string,space:string,label:string,sep:string)=>{
          const expected=sep===':'?'：':':'
          return schema.includes(label+expected) ? space+label+expected : all
        })
      const panel=opening+normalized+'</'+tag+'>'
      rule.lastIndex=0
      const hit=rule.exec(panel)
      return hit && hit[0]===panel ? panel : original
    })
  }).join('')
}

self.onmessage = ({ data: { rules, turns, hideThink } }) => {
  const compiled: { placement:number[]; pattern: RegExp; template: string; min?:number; max?:number; legacy?:boolean }[] = []
  let invalid = 0
  for (const { find_regex: source, replace_string: replacement, placement=[2], min, max, legacy } of rules) {
    const parts = /^\/([\s\S]*)\/([dgimsuvy]*)$/.exec(source)
    try {
      const pattern = parts ? new RegExp(parts[1], parts[2]) : new RegExp(source, 'g')
      compiled.push({pattern,placement,min,max,legacy, template: (replacement || '').replace(/\{\{match\}\}/gi, () => '$&')})
    } catch { invalid++ }
  }
  const output: Record<string,string> = {}
  const playerRules=compiled.filter(r=>r.placement.includes(1))
  const storyRules=compiled.filter(r=>r.placement.includes(2))
  for (const {id, source, depth=0, hasData=false,placement=2} of turns) {
    const applicable=placement===1?playerRules:storyRules
    // Examples in model analysis can contain the same delimiters as actual story data.
    // Hide complete reasoning blocks before applying display rules, preserving authored code.
    let result = placement!==1 && hideThink ? source.replace(/<script\b[\s\S]*?<\/script\s*>|<style\b[\s\S]*?<\/style\s*>|<(think(?:ing)?)\b[^>]*>[\s\S]*?<\/\1\s*>/gi,
      (all:string, tag:string)=>tag?'':all) : source
    // Supply a missing ST status anchor only when an active author renderer consumes it.
    const active=applicable.filter(r=>depth>=(r.min??0) && depth<=(r.max??Infinity) && r.template)
    const hasStatusRenderer=placement!==1 && active.some(r=>{
      r.pattern.lastIndex=0
      return /StatusPlaceHolderImpl/i.test(r.pattern.source) && r.pattern.test('<StatusPlaceHolderImpl/>')
    })
    // A dedicated opening loader owns the entire document. A second loader in the
    // same body would replace its UI when the slower request completes.
    const ownsPage=active.some(({pattern,template})=>{
      if(!/<(?:html|!doctype|body|head)\b/i.test(template) || /StatusPlaceHolderImpl/i.test(pattern.source))return false
      pattern.lastIndex=0
      const match=pattern.exec(result.trim())
      return match && match[0].length===result.trim().length
    })
    if(hasStatusRenderer && !/<script\b/i.test(result)){
      const anchors=Array.from(result.matchAll(/<StatusPlaceHolderImpl\s*\/>/gi))
      if(anchors.length>1)result=result.replace(/<StatusPlaceHolderImpl\s*\/>/gi,(token,offset)=>
        offset===anchors[anchors.length-1].index ? token : '')
    }
    if ((hasData || /<UpdateVariable\b/i.test(result)) && !/<StatusPlaceHolderImpl\s*\/>/i.test(result) && !/(?:<html\b|<!doctype)/i.test(source) &&
      hasStatusRenderer && !ownsPage) {
      result += '\n<StatusPlaceHolderImpl/>'
    }
    for (const {pattern, template,min,max,legacy} of applicable) {
      if(depth<(min??0) || depth>(max??Infinity))continue
      pattern.lastIndex = 0
      if (!pattern.test(result)) {
        if (!template || placement!==2) continue
        const candidate=compatiblePanel(result,pattern)
        if (candidate===result) continue
        result=candidate
      }
      pattern.lastIndex = 0
      // Bound expansion before allocating large templates for global matches.
      if (pattern.global && template.length > 128) {
        let count = 0
        for (const _ of result.matchAll(pattern)) {
          if (++count * template.length > 8_000_000) break
        }
        if (count * template.length > 8_000_000) { invalid++; continue }
      }
      // $' and dollar-backtick in script string literals are JS, not suffix/prefix macros.
      // Keep numbered groups, named captures and {{match}} working in every fragment.
      const replacement = template.replace(/<script\b[\s\S]*?<\/script\s*>/gi,
        code=>code.replace(/\$(?=['\x60])/g,()=> '$$'))
      // Legacy imports did not retain depth. A history cleanup matching individual lines
      // must not rewrite JS operators, template strings or CSS emitted by a previous rule.
      if (legacy && (pattern.multiline || pattern.dotAll) && /<(script|style)\b/i.test(result) && !/<(?:script|style)/i.test(pattern.source)) {
        result=result.split(/(`{3}(?:html?)?\s*<(?:!doctype|html|head)\b[\s\S]*?<\/html>\s*`{3}|<script\b[\s\S]*?<\/script\s*>|<style\b[\s\S]*?<\/style\s*>)/gi)
          .map((s,i)=>i%2?s:s.replace(pattern,replacement)).join('')
      } else if (/<(?:!doctype|html|body|script)\b/i.test(replacement) && /<script\b/i.test(result) && !/<script/i.test(pattern.source)) {
        // A marker inside a button's JS string belongs to the next page, not this one.
        result=result.split(/(<script\b[\s\S]*?<\/script\s*>)/gi).map((s,i)=>i%2?s:s.replace(pattern,replacement)).join('')
      } else result = result.replace(pattern, replacement)
    }
    output[id] = placement===1 && result===source ? source : result.trim() || source
  }
  self.postMessage({output, invalid})
}
