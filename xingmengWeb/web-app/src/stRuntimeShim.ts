// Frame-local SillyTavern / TavernHelper / lightweight jQuery compatibility shim.
// Runs strictly inside sandboxed iframes (ReplyFrame & sandbox/frame.html) with zero host access.
export const ST_RUNTIME_SHIM = `
;(() => {
  // 1. Event bus + Tavern events
  const evMap = new Map();
  const tavern_events = {
    MESSAGE_RECEIVED: 'message_received',
    MESSAGE_SENT: 'message_sent',
    MESSAGE_UPDATED: 'message_updated',
    MESSAGE_SWIPED: 'message_swiped',
    CHAT_CHANGED: 'chat_changed',
    GENERATION_ENDED: 'generation_ended',
    GENERATION_STARTED: 'generation_started',
    WORLDINFO_UPDATED: 'worldinfo_updated',
  };
  const eventOn = (ev, fn) => {
    if (typeof fn !== 'function') return { stop() {} };
    if (!evMap.has(ev)) evMap.set(ev, new Set());
    evMap.get(ev).add(fn);
    return { stop() { evMap.get(ev)?.delete(fn); } };
  };
  function orderListener(first) {
    return (ev,fn)=>{
      const set=evMap.get(ev)||new Set();
      set.delete(fn);
      if(first)evMap.set(ev,new Set([fn,...set]));
      else {set.add(fn);evMap.set(ev,set)}
      return {stop:()=>evMap.get(ev)?.delete(fn)};
    }
  }
  const eventMakeFirst=orderListener(true), eventMakeLast=orderListener(false);
  const eventOnce = (ev, fn) => {
    if (typeof fn !== 'function') return { stop() {} };
    const wrap = (...args) => { evMap.get(ev)?.delete(wrap); return fn(...args); };
    return eventOn(ev, wrap);
  };
  const eventRemoveListener = (ev, fn) => { evMap.get(ev)?.delete(fn); };
  const eventEmit = (ev, ...args) => {
    if(ev==='era:requestWriteDone'){
      const stat=structuredClone(getVariables().stat_data||{});
      eventEmit('era:writeDone',{stat,statWithoutMeta:stat,message_id:window.getCurrentMessageId()});
      return;
    }
    const list = evMap.get(ev);
    if (!list) return;
    for (const fn of [...list]) { try { fn(...args); } catch {} }
  };

  // 2. Frame-local variables store
  const initial = window.__xmState || {};
  const varKey = 'xm:vars:'+(window.__xmMessageVersion||'')+window.getCurrentMessageId()+':'+JSON.stringify(initial).split('').reduce((h,c)=>(Math.imul(h,31)+c.charCodeAt(0))|0,0);
  let frameVars = JSON.parse(localStorage.getItem(varKey) || 'null') || {stat_data:initial,display_data:initial,delta_data:{},...window.__xmMessageData};
  const persist=()=>{
    const json=JSON.stringify(frameVars);
    if(localStorage.getItem(varKey)!==json) {
      localStorage.setItem(varKey,json);
      eventEmit('mvu_variable_update_ended',getVariables());
    }
    return getVariables();
  };
  window.addEventListener('xm:storage',()=>{
    const saved=localStorage.getItem(varKey);
    if(saved && saved!==JSON.stringify(frameVars)){
      frameVars=JSON.parse(saved);
      eventEmit('mvu_variable_update_ended',getVariables());
    }
  });
  const chatVars=()=>JSON.parse(localStorage.getItem('xm:chatVars')||'{}');
  const getVariables = () => {
    const data={...chatVars(),...frameVars};
    const seen=new WeakSet();
    const fill=(obj)=>{
      if(!obj || typeof obj!=='object' || seen.has(obj))return;
      seen.add(obj);
      for(const key of Object.keys(obj)){
        if(typeof obj[key]==='string' && obj[key].includes('{{'))obj[key]=window.Xingmeng.expand(obj[key]);
        else if(typeof obj[key]==='object')fill(obj[key]);
      }
    };
    if(window.Xingmeng?.expand)fill(data.stat_data);
    return structuredClone(data);
  };
  const setVariables=(id,v)=>{
    const data=v??id;
    if(!data || typeof data!=='object')return false;
    localStorage.setItem('xm:chatVars',JSON.stringify({...chatVars(),...data}));
    return true;
  };
  const getScriptId=()=> 'xm-script-'+window.getCurrentMessageId();
  const getCharWorldbookNames=()=>({primary:'character_book',additional:[]});
  const replaceVariables = (v) => { frameVars = v && typeof v === 'object' ? { ...v } : {}; return persist(); };
  const insertOrAssignVariables = (v) => {
    if (v && typeof v === 'object') frameVars = { ...frameVars, ...v };
    return persist();
  };
  const deleteVariable = (k) => { if (k in frameVars) delete frameVars[k]; return persist(); };
  const getAllVariables = () => getVariables();

  // 3. Lorebook / Worldbook safe async stubs backed by card's real worldbook entries
  const getLorebookEntries = async () => Array.isArray(window.__xmWorldbook) ? window.__xmWorldbook : [];
  const getCharLorebooks = async () => ({ primary: 'character_book', additional: [] });
  const getCurrentCharPrimaryLorebook = async () => 'character_book';
  const getLorebookSettings = async () => ({});
  const setLorebookEntries = async (book,changes) => {
    if(!Array.isArray(changes))return false;
    const overlay=JSON.parse(localStorage.getItem('xm:bookChanges')||'{}');
    for(const entry of changes) {
      const target=window.__xmWorldbook.find(e=>e.uid===entry.uid);
      if(!target)return false;
      const patch=overlay[target.uid]??={};
      for(const key of ['content','name','comment','constant','key','keys','enabled','disable']){
        if(Object.hasOwn(entry,key) && JSON.stringify(target[key])!==JSON.stringify(entry[key]))patch[key]=entry[key];
      }
      Object.assign(target,patch);
    }
    localStorage.setItem('xm:bookChanges',JSON.stringify(overlay));
    return true;
  };
  const createLorebookEntries = async (book,entries) => {
    const rows=window.__xmWorldbook
    const saved=JSON.parse(localStorage.getItem('xm:entries')||'[]')
    let uid=window.Xingmeng.nextEntryId()
    const fresh=entries.map(entry=>({...entry,uid:uid++,enabled:entry.enabled??!entry.disable,
      name:entry.name??entry.comment??'',comment:entry.comment??entry.name??'',file:book}))
    localStorage.setItem('xm:entries',JSON.stringify([...saved,...fresh]))
    rows.push(...fresh)
    eventEmit(tavern_events.WORLDINFO_UPDATED,book)
    return fresh.map(row=>row.uid)
  }
  const deleteLorebookEntries = async (book,ids) => {
    const wanted=new Set(ids)
    const rows=window.__xmWorldbook
    const removed=rows.filter(row=>wanted.has(row.uid))
    const deleted=JSON.parse(localStorage.getItem('xm:bookDeleted')||'[]')
    localStorage.setItem('xm:bookDeleted',JSON.stringify([...new Set([...deleted,...ids])]))
    window.__xmWorldbook=rows.filter(row=>!wanted.has(row.uid))
    eventEmit(tavern_events.WORLDINFO_UPDATED,book)
    return removed.length>0
  }
  const createWorldbookEntries=async(book,entries)=>{
    const ids=await createLorebookEntries(book,entries)
    return {worldbook:window.__xmWorldbook,new_entries:window.__xmWorldbook.filter(row=>ids.includes(row.uid))}
  }
  const deleteWorldbookEntries=async(book,filter)=>{
    const deleted_entries=window.__xmWorldbook.filter(filter)
    await deleteLorebookEntries(book,deleted_entries.map(e=>e.uid))
    return {worldbook:window.__xmWorldbook,deleted_entries}
  }
  const setChatMessage = async (...args) => window.Xingmeng?.replacePage?.(...args) ?? false;

  // 4. Lightweight jQuery-compatible $ / jQuery (attached on window to never shadow const $)
  function makeJQ(selector, ctx) {
    let els = [];
    if (!selector) {
      els = [];
    } else if (typeof selector === 'function') {
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => selector(jq), { once: true });
      else queueMicrotask(() => selector(jq));
      els = [document];
    } else if (typeof selector === 'string') {
      const s = selector.trim();
      if (s.startsWith('<') && s.endsWith('>')) {
        const tmp = document.createElement('div');
        tmp.innerHTML = s;
        els = [...tmp.childNodes];
      } else {
        try { els = [...(ctx || document).querySelectorAll(s)]; } catch { els = []; }
      }
    } else if (selector instanceof Node || selector === window) {
      els = [selector];
    } else if (selector && typeof selector.length === 'number') {
      els = Array.from(selector);
    }
    // Keep the backing array native: jQuery map/filter must not call themselves.
    const col = Object.assign([...els], {
      jquery: '3.7.1-xm',
      toArray(){return [...els]},
      get(i) { return i === undefined ? [...els] : els[i < 0 ? els.length + i : i]; },
      eq(i) { const n = els[i < 0 ? els.length + i : i]; return makeJQ(n ? [n] : []); },
      first() { return col.eq(0); },
      last() { return col.eq(-1); },
      each(fn) { els.forEach((el, i) => fn.call(el, i, el)); return col; },
      map(fn) { return makeJQ(els.map((el, i) => fn.call(el, i, el)).filter(Boolean)); },
      find(sel) {
        const out = [];
        els.forEach((el) => { if (el.querySelectorAll) out.push(...el.querySelectorAll(sel)); });
        return makeJQ(out);
      },
      closest(sel) { return makeJQ(els.map((el) => el.closest?.(sel)).filter(Boolean)); },
      parent() { return makeJQ(els.map((el) => el.parentElement).filter(Boolean)); },
      children(sel) {
        const out = [];
        els.forEach((el) => {
          [...(el.children || [])].forEach((c) => { if (!sel || c.matches?.(sel)) out.push(c); });
        });
        return makeJQ(out);
      },
      siblings(sel) {
        const out = [];
        els.forEach((el) => {
          [...(el.parentElement?.children || [])].forEach((c) => {
            if (c !== el && (!sel || c.matches?.(sel))) out.push(c);
          });
        });
        return makeJQ(out);
      },
      next() { return makeJQ(els.map((el) => el.nextElementSibling).filter(Boolean)); },
      prev() { return makeJQ(els.map((el) => el.previousElementSibling).filter(Boolean)); },
      filter(sel) {
        return makeJQ(els.filter((el,i) => typeof sel === 'function' ? sel.call(el, i, el) : el.matches?.(sel)));
      },
      is(sel) { return els.some((el) => typeof sel === 'string' ? el.matches?.(sel) : el === sel); },
      ready(fn) { return makeJQ(fn); },
      load(fnOrUrl, cb) {
        if (typeof fnOrUrl === 'function') {
          if (document.readyState === 'complete') queueMicrotask(() => fnOrUrl.call(els[0] || window));
          else window.addEventListener('load', () => fnOrUrl.call(els[0] || window), { once: true });
        } else if (typeof fnOrUrl === 'string') {
          fetch(fnOrUrl)
            .then((r) => (r.ok ? r.text() : Promise.reject(new Error('HTTP ' + r.status))))
            .then(async (html) => {
              for (const el of els) {
                if (!('innerHTML' in el)) continue;
                el.innerHTML = html;
                const scripts = [...(el.querySelectorAll?.('script') || [])];
                for (const old of scripts) {
                  await new Promise((resolve) => {
                    const rewrite = (code) => String(code || '').replace(
                      /\\b(?:window\\.)?(?:parent|top)\\.(TavernHelper|SillyTavern|EjsTemplate|Mvu|toastr|getTavernHelperVersion|getLorebookEntries|getCharLorebooks|getVariables|triggerSlash)\\b/g,
                      'window.$1',
                    );
                    const s = document.createElement('script');
                    for (const attr of old.attributes) s.setAttribute(attr.name, attr.value);
                    if (s.src && (!s.type || s.type === 'text/javascript' || s.type === 'application/javascript')) {
                      const srcUrl = s.src;
                      fetch(srcUrl)
                        .then((r) => (r.ok ? r.text() : Promise.reject(new Error('HTTP ' + r.status))))
                        .then((code) => {
                          if (/\\bimport\\s|import\\.meta/i.test(code)) throw new Error('esm');
                          s.removeAttribute('src');
                          s.textContent = rewrite(code);
                          old.replaceWith(s);
                          resolve(true);
                        })
                        .catch(() => {
                          s.async = false;
                          s.onload = () => resolve(true);
                          s.onerror = () => resolve(false);
                          old.replaceWith(s);
                        });
                    } else if (s.src) {
                      s.async = false;
                      s.onload = () => resolve(true);
                      s.onerror = () => resolve(false);
                      old.replaceWith(s);
                    } else {
                      s.textContent = rewrite(old.textContent);
                      old.replaceWith(s);
                      resolve(true);
                    }
                  });
                }
              }
              window.Xingmeng?.notifyResize?.();
              if (typeof cb === 'function') cb(html, 'success');
            })
            .catch((err) => {
              if (typeof cb === 'function') cb('', 'error', err);
            });
        }
        return col;
      },
      on(ev, selOrFn, maybeFn) {
        const evs = String(ev || '').split(/\\s+/).filter(Boolean);
        const delegated = typeof selOrFn === 'string' && typeof maybeFn === 'function';
        const handler = delegated ? maybeFn : selOrFn;
        if (typeof handler !== 'function') return col;
        els.forEach((el) => {
          evs.forEach((rawEv) => {
            const type = rawEv.split('.')[0];
            if (!type || !el.addEventListener) return;
            el.addEventListener(type, (e) => {
              if (delegated) {
                const match = e.target?.closest?.(selOrFn);
                if (match && el.contains(match)) handler.call(match, e);
              } else {
                handler.call(el, e);
              }
            });
          });
        });
        return col;
      },
      off() { return col; },
      one(ev, fn) {
        if (typeof fn === 'function') els.forEach((el) => el.addEventListener?.(String(ev).split('.')[0], (e) => fn.call(el, e), { once: true }));
        return col;
      },
      trigger(ev) {
        els.forEach((el) => el.dispatchEvent?.(new Event(String(ev), { bubbles: true })));
        return col;
      },
      click(fn) { return fn ? col.on('click', fn) : (els.forEach((el) => el.click?.()), col); },
      change(fn) { return fn ? col.on('change', fn) : col.trigger('change'); },
      input(fn) { return fn ? col.on('input', fn) : col.trigger('input'); },
      submit(fn) { return fn ? col.on('submit', fn) : col.trigger('submit'); },
      focus() { els[0]?.focus?.(); return col; },
      blur() { els[0]?.blur?.(); return col; },
      html(v) {
        if (v === undefined) return els[0]?.innerHTML ?? '';
        els.forEach((el) => { if ('innerHTML' in el) el.innerHTML = String(v); });
        window.Xingmeng?.notifyResize?.();
        return col;
      },
      text(v) {
        if (v === undefined) return els.map((el) => el.textContent || '').join('');
        els.forEach((el) => { el.textContent = String(v); });
        return col;
      },
      val(v) {
        if (v === undefined) return els[0]?.value ?? '';
        els.forEach((el) => { if ('value' in el) el.value = String(v); });
        return col;
      },
      attr(k, v) {
        if (v === undefined && typeof k === 'string') return els[0]?.getAttribute?.(k);
        if (typeof k === 'object' && k) Object.entries(k).forEach(([a, b]) => col.attr(a, b));
        else els.forEach((el) => el.setAttribute?.(k, String(v)));
        return col;
      },
      removeAttr(k) { els.forEach((el) => el.removeAttribute?.(k)); return col; },
      prop(k, v) {
        if (v === undefined) return els[0]?.[k];
        els.forEach((el) => { el[k] = v; });
        return col;
      },
      data(k, v) {
        const key = String(k || '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        if (v === undefined) return els[0]?.dataset?.[key];
        els.forEach((el) => { if (el.dataset) el.dataset[key] = String(v); });
        return col;
      },
      addClass(c) {
        const cls = String(c || '').split(/\\s+/).filter(Boolean);
        els.forEach((el) => el.classList?.add(...cls));
        return col;
      },
      removeClass(c) {
        const cls = String(c || '').split(/\\s+/).filter(Boolean);
        els.forEach((el) => el.classList?.remove(...cls));
        return col;
      },
      toggleClass(c, force) {
        const cls = String(c || '').split(/\\s+/).filter(Boolean);
        els.forEach((el) => cls.forEach((x) => force === undefined ? el.classList?.toggle(x) : el.classList?.toggle(x, force)));
        return col;
      },
      hasClass(c) { return els.some((el) => el.classList?.contains(c)); },
      css(k, v) {
        if (typeof k === 'string' && v === undefined) return els[0] ? getComputedStyle(els[0])[k] : '';
        const pairs = typeof k === 'object' && k ? Object.entries(k) : [[k, v]];
        els.forEach((el) => { if (el.style) pairs.forEach(([pk, pv]) => { el.style[pk] = pv; }); });
        return col;
      },
      show() { els.forEach((el) => { if (el.style) el.style.display = ''; }); window.Xingmeng?.notifyResize?.(); return col; },
      hide() { els.forEach((el) => { if (el.style) el.style.display = 'none'; }); window.Xingmeng?.notifyResize?.(); return col; },
      toggle(force) {
        els.forEach((el) => {
          if (!el.style) return;
          const hidden = getComputedStyle(el).display === 'none';
          const show = force === undefined ? hidden : Boolean(force);
          el.style.display = show ? '' : 'none';
        });
        window.Xingmeng?.notifyResize?.();
        return col;
      },
      fadeIn() { return col.show(); },
      fadeOut() { return col.hide(); },
      slideDown() { return col.show(); },
      slideUp() { return col.hide(); },
      slideToggle() { return col.toggle(); },
      append(x) {
        els.forEach((el) => {
          if (!el.append) return;
          if (typeof x === 'string') el.insertAdjacentHTML('beforeend', x);
          else if (x instanceof Node) el.appendChild(x);
          else if (x && x.length) [...x].forEach((n) => n instanceof Node && el.appendChild(n));
        });
        window.Xingmeng?.notifyResize?.();
        return col;
      },
      prepend(x) {
        els.forEach((el) => {
          if (typeof x === 'string') el.insertAdjacentHTML?.('afterbegin', x);
          else if (x instanceof Node) el.prepend?.(x);
        });
        window.Xingmeng?.notifyResize?.();
        return col;
      },
      after(x) { els.forEach((el) => typeof x === 'string' ? el.insertAdjacentHTML?.('afterend', x) : el.after?.(x)); return col; },
      before(x) { els.forEach((el) => typeof x === 'string' ? el.insertAdjacentHTML?.('beforebegin', x) : el.before?.(x)); return col; },
      remove() { els.forEach((el) => el.remove?.()); window.Xingmeng?.notifyResize?.(); return col; },
      empty() { els.forEach((el) => { if ('innerHTML' in el) el.innerHTML = ''; }); window.Xingmeng?.notifyResize?.(); return col; },
      clone() { return makeJQ(els.map((el) => el.cloneNode?.(true)).filter(Boolean)); },
      width() { return els[0]?.getBoundingClientRect?.().width ?? 0; },
      height() { return els[0]?.getBoundingClientRect?.().height ?? 0; },
      outerWidth() { return els[0]?.getBoundingClientRect?.().width ?? 0; },
      outerHeight() { return els[0]?.getBoundingClientRect?.().height ?? 0; },
      offset() { const r = els[0]?.getBoundingClientRect?.(); return r ? { top: r.top, left: r.left } : { top: 0, left: 0 }; },
      scrollTop(v) { if (v === undefined) return els[0]?.scrollTop ?? 0; els.forEach((el) => { el.scrollTop = v; }); return col; },
    });
    return col;
  }
  const jq = Object.assign((sel, ctx) => makeJQ(sel, ctx), {
    fn: {},
    extend: (target, ...srcs) => Object.assign(target || {}, ...srcs),
    each: (obj, fn) => {
      if (Array.isArray(obj)) obj.forEach((v, i) => fn.call(v, i, v));
      else if (obj && typeof obj === 'object') Object.entries(obj).forEach(([k, v]) => fn.call(v, k, v));
      return obj;
    },
    isArray: Array.isArray,
    trim: (s) => String(s ?? '').trim(),
    noop: () => {},
  });
  if (!window.$) window.$ = jq;
  if (!window.jQuery) window.jQuery = jq;

  // 5. Global TavernHelper / SillyTavern / Mvu APIs
  const Mvu = {
    events: {
      VARIABLE_UPDATE_ENDED: 'mvu_variable_update_ended',
      VARIABLE_UPDATE_STARTED: 'mvu_variable_update_started',
      SINGLE_VARIABLE_UPDATED: 'mvu_single_variable_updated',
    },
    getMvuData: getVariables, replaceMvuData: replaceVariables,
    getMvuVariable:(data,path,fallback)=>window._.get(data?.stat_data??data,path,fallback),
    getRecordVariable: (data, path, fallback) => {
      try {
        let cur = data?.stat_data ?? data;
        for (const k of String(path || '').split('.')) {
          if (cur == null || typeof cur !== 'object') return fallback;
          cur = cur[k];
        }
        return cur === undefined ? fallback : cur;
      } catch { return fallback; }
    },
    setMvuVariable: (data,path,val) => {
      if(typeof data==='string'){val=path;path=data;data=frameVars}
      if(!path || !data || String(path).split('.').some(k=>['__proto__','constructor','prototype'].includes(k)))return false;
      const target=data.stat_data || data;
      window._.set(target,path,val);
      if(target===frameVars.stat_data || data===frameVars)persist();
      eventEmit('mvu_variable_update_ended',data);
      return true;
    },
  };
  const waitGlobalInitialized = async (name) => window[name] || {};
  const substitudeMacros = (s) => window.Xingmeng?.expand?.(s) ?? String(s ?? '');
  const toastr = { success() {}, info() {}, warning() {}, error() {} };
  const errorCatched = (fn) => {
    if (typeof fn !== 'function') return fn;
    return function(...args) {
      try {
        const res = fn.apply(this, args);
        if (res && typeof res.catch === 'function') return res.catch((e) => console.warn('[xm-card]', e));
        return res;
      } catch (e) { console.warn('[xm-card]', e); }
    };
  };
  const makeZodType = () => {
    const base = { parse: (v) => v, safeParse: (v) => ({ success: true, data: v }) };
    const proxy = new Proxy(base, {
      get(target, prop) {
        if (prop in target) return target[prop];
        if (prop === 'then') return undefined;
        return () => proxy;
      },
    });
    return proxy;
  };
  const zStub = new Proxy({ coerce: new Proxy({}, { get: () => makeZodType }) }, {
    get(target, prop) {
      if (prop in target) return target[prop];
      if (prop === 'then') return undefined;
      return makeZodType;
    },
  });
  if (!window.z) window.z = zStub;
  if (!window._) {
    const toPath = (p) => Array.isArray(p) ? p : String(p ?? '').replace(/\\[(\\d+)\\]/g, '.$1').split('.').filter(Boolean);
    const _get = (obj, path, fb) => {
      if (obj == null) return fb;
      let cur = obj;
      for (const k of toPath(path)) {
        if (cur == null || typeof cur !== 'object' || !(k in cur)) return fb;
        cur = cur[k];
      }
      return cur === undefined ? fb : cur;
    };
    const _set = (obj, path, val) => {
      if (obj == null || typeof obj !== 'object') return obj;
      const ks = toPath(path);
      let cur = obj;
      for (let i = 0; i < ks.length - 1; i++) {
        const k = ks[i];
        if (cur[k] == null || typeof cur[k] !== 'object') cur[k] = /^\\d+$/.test(ks[i + 1]) ? [] : {};
        cur = cur[k];
      }
      if (ks.length) cur[ks[ks.length - 1]] = val;
      return obj;
    };
    const _has = (obj, path) => _get(obj, path, Symbol.for('xm_undef')) !== Symbol.for('xm_undef');
    const _cloneDeep = (v) => { try { return structuredClone(v); } catch { try { return JSON.parse(JSON.stringify(v)); } catch { return v; } } };
    const _merge = (target, ...srcs) => {
      const out = target && typeof target === 'object' ? target : {};
      for (const s of srcs) {
        if (!s || typeof s !== 'object') continue;
        for (const [k, v] of Object.entries(s)) {
          if (v && typeof v === 'object' && !Array.isArray(v) && out[k] && typeof out[k] === 'object' && !Array.isArray(out[k])) _merge(out[k], v);
          else out[k] = v;
        }
      }
      return out;
    };
    const _isEmpty = (v) => v == null || (Array.isArray(v) || typeof v === 'string' ? v.length === 0 : typeof v === 'object' ? Object.keys(v).length === 0 : false);
    const _debounce = (fn, ms = 150) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
    const _throttle = (fn, ms = 150) => { let last = 0; return (...a) => { const now = Date.now(); if (now - last >= ms) { last = now; return fn(...a); } }; };
    window._ = {
      get: _get, set: _set, has: _has, cloneDeep: _cloneDeep, merge: _merge,
      isString:v=>typeof v==='string' || v instanceof String,
      isArray:Array.isArray, isNumber:v=>typeof v==='number' || v instanceof Number,
      isBoolean:v=>typeof v==='boolean', isFinite:Number.isFinite, isInteger:Number.isInteger,
      isNil:v=>v==null, isNull:v=>v===null, isUndefined:v=>v===undefined, isFunction:v=>typeof v==='function',
      toNumber:Number, toString:v=>String(v??''), toPath,
      isEmpty: _isEmpty, isObject: (v) => v != null && (typeof v === 'object' || typeof v === 'function'),
      isPlainObject: (v) => v != null && typeof v === 'object' && !Array.isArray(v),
      isEqual: (a, b) => JSON.stringify(a) === JSON.stringify(b),
      debounce: _debounce, throttle: _throttle,
      clamp: (n, lo, hi) => Math.min(hi, Math.max(lo, n)),
      uniq: (a) => Array.isArray(a) ? [...new Set(a)] : [],
      keys: (o) => o && typeof o === 'object' ? Object.keys(o) : [],
      values: (o) => o && typeof o === 'object' ? Object.values(o) : [],
      entries: (o) => o && typeof o === 'object' ? Object.entries(o) : [],
      forEach: (o, fn) => { if (Array.isArray(o)) o.forEach(fn); else if (o && typeof o === 'object') Object.entries(o).forEach(([k, v]) => fn(v, k)); },
      pick: (o, ks) => { const r = {}; if (o) (ks || []).forEach((k) => { if (k in o) r[k] = o[k]; }); return r; },
      omit: (o, ks) => { const s = new Set(ks || []); const r = {}; if (o) Object.entries(o).forEach(([k, v]) => { if (!s.has(k)) r[k] = v; }); return r; },
    };
  }
  // Host utilities commonly look up a global on the parent via lodash.
  // Resolve those lookups against the same isolated runtime as the direct API.
  const boundLibraries = new WeakSet();
  function bindUtilities(){
    const lib=window._;
    if(!lib || !['function','object'].includes(typeof lib) || boundLibraries.has(lib))return;
    boundLibraries.add(lib);
    for(const key of ['get','has','hasIn','set','unset','update','updateWith','setWith']){
      const original=lib[key];
      if(typeof original==='function')lib[key]=(target,...args)=>
        original(target===window.parent || target===window.top ? window : target,...args);
    }
  }
  bindUtilities();
  // A card may load its own Lodash after our bootstrap.
  document.addEventListener('load',e=>{if(e.target instanceof HTMLScriptElement)bindUtilities()},true);
  let scriptButtons=[];
  const getButtonEvent=name=>'xm:script-button:'+name;
  const getScriptButtons=()=>scriptButtons.map(b=>({...b}));
  const replaceScriptButtons=buttons=>{
    scriptButtons=buttons.filter(b=>typeof b?.name==='string').map(b=>({...b}));
    let row=document.querySelector('[data-xm-script-actions]');
    const shown=scriptButtons.filter(b=>b.visible!==false);
    if(!shown.length){row?.remove();return;}
    if(!row){
      row=document.createElement('nav');
      row.setAttribute('data-xm-script-actions','');
      row.style.cssText='display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;align-items:center;justify-content:center';
      if(['flex','grid'].includes(getComputedStyle(document.body).display)){
        row.style.cssText+='position:fixed;bottom:6px;right:6px;z-index:9;margin:0;max-width:92%;'
      }
      document.body.append(row);
    }
    row.replaceChildren(...shown.map(b=>{
      const btn=document.createElement('button');
      btn.type='button';
      btn.textContent=b.name;
      btn.style.cssText='font:12px system-ui;background:#393248eb;color:#fff4fb;padding:5px 10px;line-height:1.4;border-radius:14px;border:0';
      btn.onclick=()=>eventEmit(getButtonEvent(b.name));
      return btn;
    }));
  };
  const appendInexistentScriptButtons=buttons=>replaceScriptButtons([
    ...scriptButtons,...buttons.filter(b=>!scriptButtons.some(v=>v.name===b.name))
  ]);
  const updateVariablesWith=async fn=>{
    const copy=structuredClone(getVariables());
    return replaceVariables((await fn(copy))??copy);
  };
  const updateWorldbookWith=async (name,fn)=>{
    const copy=structuredClone(await getLorebookEntries());
    const next=(await fn(copy))??copy;
    if(!await setLorebookEntries(name,next))throw new Error('无法保存卡内世界书');
    return next;
  };
  const getCharData=()=>({name:substitudeMacros('{{char}}'),data:{name:substitudeMacros('{{char}}'),
    first_mes:window.getCurrentMessageId()===0?message:'',character_book:{name:'character_book',entries:structuredClone(window.__xmWorldbook||[])},
    extensions:{world:'character_book',regex_scripts:getTavernRegexes()}}});
  const getTavernHelperVersion = () => '4.9.0';
  const EjsTemplate = {
    evalTemplate: async (tpl,ctx={}) => {
      const text=String(tpl??'');
      if(!text.includes('<%'))return text;
      if(!window.ejs)throw new Error('此页面未加载 EJS 模板引擎');
      return window.ejs.render(text,{...await EjsTemplate.prepareContext(),...ctx},{async:true});
    },
    prepareContext: async () => ({
      getMessageVar:(path,options={})=>window._.get(getVariables(),path,options.defaults),
      getvar:(path)=>window._.get(getVariables(),path),
      char:substitudeMacros('{{char}}'),user:substitudeMacros('{{user}}'),
      variables:getVariables(),YAML:window.YAML,_:window._
    }),
    getFeatureFlags: () => ({ enabled: !!window.ejs, ejs_enabled: !!window.ejs }),
    isEnabled: () => !!window.ejs,
  };
  Object.assign(window, {
    getTavernHelperVersion,
    EjsTemplate,
    Mvu,
    waitGlobalInitialized,
    errorCatched,
    tavern_events,
    eventOn,
    eventOnce,eventMakeFirst,eventMakeLast,
    eventRemoveListener,
    eventEmit,
    getVariables,
    replaceVariables,
    insertOrAssignVariables,
    deleteVariable,
    getAllVariables,
    getLorebookEntries,
    getTavernRegexes,
    getButtonEvent, getScriptButtons, replaceScriptButtons, appendInexistentScriptButtons,
    updateVariablesWith,updateWorldbookWith,generateRaw:window.generateRaw,
    getScriptId, setVariables, getCharWorldbookNames, getWorldbook:getLorebookEntries,
    getCharData,getCharLorebooks,
    getCurrentCharPrimaryLorebook,
    getLorebookSettings,
    setLorebookEntries,
    createLorebookEntries,createWorldbookEntries,deleteWorldbookEntries,
    deleteLorebookEntries,
    setChatMessage,
    substitudeMacros,
    substituteParams: substitudeMacros,
    toastr,
  });
  window.TavernHelper = {
    getVariables,
    replaceVariables,
    insertOrAssignVariables,
    deleteVariable,
    getAllVariables,
    getChatMessages: (...a) => window.getChatMessages ? window.getChatMessages(...a) : [],
    getCurrentMessageId: () => window.getCurrentMessageId ? window.getCurrentMessageId() : 0,
    generate:window.generate,
    getLastMessageId: () => window.getLastMessageId(),
    setChatMessage,
    triggerSlash: (cmd) => Promise.resolve(window.triggerSlash ? window.triggerSlash(cmd) : ''),
    getLorebookEntries,
    getTavernRegexes,
    getButtonEvent, getScriptButtons, replaceScriptButtons, appendInexistentScriptButtons,
    updateVariablesWith,updateWorldbookWith,generateRaw:window.generateRaw,
    getScriptId, setVariables, getCharWorldbookNames, getWorldbook:getLorebookEntries,
    getCharData,getCharLorebooks,
    getCurrentCharPrimaryLorebook,
    getLorebookSettings,
    setLorebookEntries,
    createLorebookEntries,createWorldbookEntries,deleteWorldbookEntries,
    deleteLorebookEntries,
    eventOn,
    eventOnce,eventMakeFirst,eventMakeLast,
    eventRemoveListener,
    eventEmit,
    tavern_events,
    substitudeMacros,
  };
  const powerUserSettings={auto_fix_generated_markdown:false,trim_sentences:false,forbid_external_media:false,encode_tags:false};
  const chat=window.getChatMessages?.().map(m=>({...m,mes:m.message,variables:[getVariables()]}))||[];
  const swipes=typeof greetings==='undefined'?[]:greetings
  const activeSwipe=swipes.indexOf(chat[0]?.mes)
  if(chat.length && activeSwipe>=0)Object.assign(chat[0],{swipes,swipe_id:activeSwipe})
  const getCurrentChatId = () => window.__xmChatId;
  window.getTavernRegexes = getTavernRegexes;
  function getTavernRegexes(options = {}) {
    if (options.scope === 'global' || typeof cardRegexes === 'undefined') return [];
    return structuredClone(cardRegexes.filter(rule => options.enable_state === 'enabled' ? rule.enabled :
      options.enable_state === 'disabled' ? !rule.enabled : true));
  }
  window.SillyTavern = {
    name1:substitudeMacros('{{user}}'),name2:substitudeMacros('{{char}}'),chat,powerUserSettings,getCurrentChatId,characterId:0,characters:[getCharData()],
    loadWorldInfo:async (book)=>({entries:Object.fromEntries((await getLorebookEntries(book)).map(e=>[e.uid,{...e,disable:!e.enabled}]))}),
    getLastMessageId:window.getLastMessageId,
    eventSource:{on:eventOn,once:eventOnce,off:eventRemoveListener,emit:eventEmit,makeFirst:eventMakeFirst,makeLast:eventMakeLast},
    event_types:tavern_events,
    saveChat:async()=>{
      if(chat.length && chat[0].variables?.[0])replaceVariables(chat[0].variables[0])
    },
    reloadCurrentChat:async()=>{
      const index=chat[0]?.swipe_id
      if(activeSwipe>=0 && index!==activeSwipe && swipes[index])window.Xingmeng.selectOpening(index)
    },
    saveSettingsDebounced:()=>localStorage.setItem('xm:settings',JSON.stringify(powerUserSettings)),
    getContext: () => ({
      chat,getCurrentChatId,chatId:getCurrentChatId(),
      characterId: 0,characters:window.SillyTavern.characters,
      powerUserSettings,
      name1: substitudeMacros('{{user}}'),
      name2: substitudeMacros('{{char}}'),
      extensionSettings: {
        prompt_template: { enabled: true },
        'ST-Prompt-Template': { enabled: true },
        EjsTemplate: { enabled: !!window.ejs },
      },
      eventSource: { on: eventOn, once: eventOnce, off: eventRemoveListener, emit: eventEmit },
      event_types: tavern_events,
      executeSlashCommands: (cmd) => window.triggerSlash ? window.triggerSlash(cmd) : '',
      substituteParams: substitudeMacros,
    }),
  };
})();
`;
