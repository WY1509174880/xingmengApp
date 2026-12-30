/* Xingmeng Web 5.1 — Pure Backend API Client (100% PostgreSQL 16 + Redis 7, Zero Mock) */

const local = ['localhost','127.0.0.1'].includes(location.hostname)
export const API_BASE = (import.meta.env.VITE_API_BASE || (local ? 'http://127.0.0.1:8000' : location.origin)).replace(/\/$/, '')
export const SANDBOX_ORIGIN = (import.meta.env.VITE_SANDBOX_ORIGIN || (local ? 'http://127.0.0.1:5174' : 'https://sandbox.'+location.hostname)).replace(/\/$/, '')

const TOKEN_KEY = 'xm_v2_access'
const REFRESH_KEY = 'xm_v2_refresh'

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function getRefreshToken(): string {
  return localStorage.getItem(REFRESH_KEY) || ''
}

export function saveTokens(access: string, refresh: string) {
  localStorage.setItem(TOKEN_KEY, access || '')
  localStorage.setItem(REFRESH_KEY, refresh || '')
}

export function clearTokens() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(REFRESH_KEY)
  localStorage.removeItem('xm_active_account')
}

let renewing:Promise<void>|undefined
async function renew(old:string){
 if(getToken()!==old) throw new Error('身份已变化，请重试')
 if(!renewing){
 const key=getRefreshToken()
 renewing=(async()=>{
 const r=await fetch(API_BASE+'/api/v1/auth/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({refresh_token:key})})
 if(getRefreshToken()!==key)throw new Error('身份已变化')
 if(!r.ok){
 if(r.status===401){clearTokens();location.replace(location.pathname+'#/auth');location.reload()}
 throw new Error('登录续期失败，请重试')
 }
 const data=await r.json()
 if(getRefreshToken()===key) saveTokens(data.access_token,data.refresh_token)
 })().finally(()=>{renewing=undefined})
 }
 await renewing
}

export async function apiFetch<T = any>(path: string, opts: RequestInit & { _retried?: boolean } = {}): Promise<T> {
  const token = getToken()
  const headers: Record<string, string> = { ...(opts.headers as Record<string, string> || {}) }
  if (token) headers['Authorization'] = `Bearer ${token}`
  if (path.startsWith('/api/v1/sessions/') && opts.method && opts.method !== 'GET') headers['X-XM-Core']='2'

  const res = await fetch(`${API_BASE}${path}`, { ...opts, headers })

  if (res.status === 401 && !opts._retried && getRefreshToken()) {
    await renew(token)
    return apiFetch<T>(path, { ...opts, _retried: true })
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const err = await res.json()
      msg = err?.error?.message || err?.detail || msg
    } catch {
      // ignore
    }
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
  }

  const ct = res.headers.get('content-type') || ''
  return (ct.includes('application/json') ? res.json() : res.text()) as Promise<T>
}

export function jsonReq<T = any>(path: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', body?: unknown): Promise<T> {
  return apiFetch<T>(path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
}

export async function streamSse(
  path: string,
  payload: unknown,
  handlers: {
    onEvent?: (event: string, data: any) => void
    signal?: AbortSignal
    [event: string]: any
  } = {},
) {
  const token = getToken()
  const res = await fetch(API_BASE+path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload || {}),
    signal: handlers.signal,
  })
  if(res.status===401 && !handlers.retried && getRefreshToken()){await renew(token);return streamSse(path,payload,{...handlers,retried:true})}
  let complete=false
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const j = await res.json()
      msg = j?.error?.message || j?.detail || msg
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  const reader = res.body!.getReader()
  const decoder = new TextDecoder('utf-8')
  let buf = ''
  let curEvent = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) {if(!complete)throw new Error('连接中断，请检查最新消息后重试'); break}
    buf += decoder.decode(value, { stream: true })
    const lines = buf.split('\n')
    buf = lines.pop() || ''
    for (const rawLine of lines) {
      const line = rawLine.trimEnd()
      if (line.startsWith('event: ')) {
        curEvent = line.slice(7).trim()
      } else if (line.startsWith('data: ')) {
        const data = JSON.parse(line.slice(6))
        if(curEvent==='error')throw new Error(data.message||'模型暂不可用')
        if(curEvent==='turn_done')complete=true
        if (curEvent && typeof handlers[curEvent] === 'function') handlers[curEvent](data)
        handlers.onEvent?.(curEvent,data)
      }
    }
  }
}

/* ==================== Typed API Helpers ==================== */
export const api = {
  // Health & Public Config
  ready: () => fetch(`${API_BASE}/ready`).then((r) => r.json()),
  postById: (id:string) => apiFetch('/api/v1/community/posts?post_id='+encodeURIComponent(id)),
  myCards: () => apiFetch('/api/v1/me/cards'),
  favorites: () => apiFetch('/api/v1/me/favorites'),
  listModels: () => apiFetch<{ items: any[] }>('/api/v1/models'),
  listTaxonomies: () => apiFetch<{ items: any[] }>('/api/v1/taxonomies'),
  listBanners: (platform = 'web') => apiFetch<{ items: any[] }>(`/api/v1/ops/banners?platform=${platform}`),
  checkUpdate: () => apiFetch<any>('/api/v1/app/check-update?platform=web&version_code=100'),
  listPlans: () => apiFetch<{ items: any[]; pro_discount_rate?: number }>('/api/v1/billing/plans'),

  // Auth & Me
  login: (username: string, password: string) => jsonReq<any>('/api/v1/auth/login', 'POST', { username, password }),
  register: (username: string, password: string, nickname: string) =>
    jsonReq<any>('/api/v1/auth/register', 'POST', { username, password, nickname }),
  logout: (refresh_token: string) => jsonReq<any>('/api/v1/auth/logout', 'POST', { refresh_token }),
  changePassword: (old_password: string, new_password: string) =>
    jsonReq<any>('/api/v1/auth/change-password', 'POST', { old_password, new_password }),
  me: () => apiFetch<any>('/api/v1/me'),
  updatePreferences: (patch: Record<string, any>) => jsonReq<any>('/api/v1/me/preferences', 'PATCH', patch),
  deleteAccount: () => jsonReq<any>('/api/v1/me', 'DELETE'),
  dailyCheckin: () => jsonReq<any>('/api/v1/me/checkin', 'POST'),
  walletLedger: () => apiFetch<{ items: any[] }>('/api/v1/wallet/ledger'),
  getByok: () => apiFetch<any>('/api/v1/me/byok'),
  saveByok: (payload: Record<string, any>) => jsonReq<any>('/api/v1/me/byok', 'PUT', payload),
  listMyOrders: () => apiFetch<{ items: any[] }>('/api/v1/billing/orders'),
  createOrder: (plan_code: string, channel = 'sandbox') =>
    jsonReq<any>('/api/v1/billing/orders', 'POST', { plan_code, channel }),
  confirmOrder: (orderNo: string) => jsonReq<any>(`/api/v1/billing/orders/${orderNo}/confirm`, 'POST'),

  // Cards & Worldbook & Comments & ST Import
  listCards: (params: Record<string, string | number | undefined> = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== '' && v !== 'all') qs.set(k, String(v))
    })
    return apiFetch<{ items: any[]; total?: number; has_more?:boolean }>(`/api/v1/cards?${qs}`)
  },
  cardRanking: (period = 'day') => apiFetch<{ items: any[] }>(`/api/v1/cards/ranking?period=${period}`),
  getCard: (id: string) => apiFetch<any>(`/api/v1/cards/${id}`),
  createCard: (payload: Record<string, any>) => jsonReq<any>('/api/v1/cards', 'POST', payload),
  patchCard: (id: string, payload: Record<string, any>) => jsonReq<any>(`/api/v1/cards/${id}`, 'PATCH', payload),
  deleteCard: (id: string) => jsonReq<any>(`/api/v1/cards/${id}`, 'DELETE'),
  importStCard: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiFetch<any>('/api/v1/cards/import/st', { method: 'POST', body: fd })
  },
  getWorldbook: (cardId: string) => apiFetch<{ items: any[] }>(`/api/v1/cards/${cardId}/worldbook`),
  createWorldbookEntry: (cardId: string, payload: Record<string, any>) =>
    jsonReq<any>(`/api/v1/cards/${cardId}/worldbook`, 'POST', payload),
  deleteWorldbookEntry: (cardId: string, entryId: string) =>
    jsonReq<any>(`/api/v1/cards/${cardId}/worldbook/${entryId}`, 'DELETE'),
  getCardMods: (cardId: string) => apiFetch<{ items: any[] }>(`/api/v1/cards/${cardId}/mods`),
  getComments: (cardId: string) => apiFetch<any>(`/api/v1/cards/${cardId}/comments`),
  postComment: (cardId: string, content: string, rating = 5, tag = '体验') =>
    jsonReq<any>(`/api/v1/cards/${cardId}/comments`, 'POST', { content, rating, tag }),

  // Sessions, Turns, Branches, Memory, Books, CG
  listSessions: (includeArchived = true) =>
    apiFetch<{ items: any[] }>(`/api/v1/sessions?limit=100&include_archived=${includeArchived}`),
  createSession: (payload: { core_v2_trial?: boolean; preflight_level?: string; card_id: string; title?: string; enabled_mod_ids?: string[]; opening_payload?: Record<string,unknown>; opening_text?: string; model_key?: string }) =>
    jsonReq<any>('/api/v1/sessions', 'POST', payload),
  getSession: (id: string) => apiFetch<any>(`/api/v1/sessions/${id}`),
  patchSession: (id: string, patch: Record<string, any>) => jsonReq<any>(`/api/v1/sessions/${id}`, 'PATCH', patch),
  deleteSession: (id: string) => jsonReq<any>(`/api/v1/sessions/${id}`, 'DELETE'),
  listTurns: (
    sessionId: string,
    branchId?: string,
    opts?: { limit?: number; beforeTurnId?: string | null },
  ) => {
    const p = new URLSearchParams()
    if (branchId) p.set('branch_id', branchId)
    if (opts?.limit) p.set('limit', String(opts.limit))
    if (opts?.beforeTurnId) p.set('before_turn_id', opts.beforeTurnId)
    const qs = p.toString()
    return apiFetch<{
      items: any[]
      total_count?: number
      total_tokens?: number
      has_more?: boolean
      next_before_turn_id?: string | null
    }>(`/api/v1/sessions/${sessionId}/turns${qs ? `?${qs}` : ''}`)
  },
  patchTurn: (sessionId: string, turnId: string, patch: Record<string, any>) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/turns/${turnId}`, 'PATCH', patch),
  deleteTurn: (sessionId: string, turnId: string, branchId: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/turns/${turnId}?branch_id=${encodeURIComponent(branchId)}&cascade=true`, 'DELETE'),
  fetchMemory: (sessionId: string, branchId?: string) =>
    apiFetch<any>(`/api/v1/sessions/${sessionId}/memory${branchId ? `?branch_id=${encodeURIComponent(branchId)}` : ''}`),
  fetchStoryV3MemoryTable: (sessionId: string, branchId?: string) =>
    apiFetch<any>(`/api/v1/story-v3/sessions/${sessionId}/memory-table${branchId ? `?branch_id=${encodeURIComponent(branchId)}` : ''}`),
  addStoryV3MemoryRow: (sessionId: string, body: { branch_id?: string; tier: 'short' | 'long'; turn_range?: string; summary_text: string }) =>
    jsonReq<any>(`/api/v1/story-v3/sessions/${sessionId}/memory-rows`, 'POST', body),
  patchStoryV3MemoryRow: (sessionId: string, rowId: string, body: { summary_text?: string; turn_range?: string }) =>
    jsonReq<any>(`/api/v1/story-v3/sessions/${sessionId}/memory-rows/${rowId}`, 'PATCH', body),
  deleteStoryV3MemoryRow: (sessionId: string, rowId: string) =>
    jsonReq<any>(`/api/v1/story-v3/sessions/${sessionId}/memory-rows/${rowId}`, 'DELETE'),
  patchStoryV3Settings: (sessionId: string, managed_memory_delta: boolean) =>
    jsonReq<any>(`/api/v1/story-v3/sessions/${sessionId}/settings`, 'PATCH', { managed_memory_delta }),
  saveMemorySummary: (sessionId: string, branchId: string | undefined, summaryText: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/memory/summary`, 'PUT', {
      branch_id: branchId || null,
      summary_text: summaryText,
    }),
  autoGenerateMemorySummary: (sessionId: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/memory/summary/auto`, 'POST', {}),
  fetchMemoryLens: (sessionId: string, turnId: string) =>
    apiFetch<any>(`/api/v1/sessions/${sessionId}/turns/${turnId}/memory-lens`),
  fetchStarmap: (sessionId: string) => apiFetch<any>(`/api/v1/sessions/${sessionId}/starmap`),
  forkBranch: (sessionId: string, name: string, fork_from_turn_id: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/branches`, 'POST', { name, fork_from_turn_id }),
  activateBranch: (sessionId: string, branchId: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/branches/${branchId}/activate`, 'POST'),
  listCg:(id:string)=>apiFetch('/api/v1/sessions/'+id+'/cg'),
  freezeCg: (sessionId: string, turnId: string) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/turns/${turnId}/freeze-cg`, 'POST', { execute_inline: true }),
  applyCardAction: (sessionId: string, branchId: string, action: Record<string, unknown>) =>
    jsonReq(`/api/v1/sessions/${sessionId}/stage-action`, 'POST', {
      branch_id: branchId, action_type: action.action_type ?? action.type,
      prop_key: action.prop_key, target_character: action.target_character, bg: action.bg, cg_key: action.cg_key,
    }),
  peekProp:(sid:string,key:string)=>apiFetch<{text:string}>('/api/v1/sessions/'+sid+'/props/'+encodeURIComponent(key)),
  triggerStageAction: (
    sessionId: string,
    branchId: string,
    prop_key: string,
    target_character = '主角',
    cg_key = 'surprise',
  ) =>
    jsonReq<any>(`/api/v1/sessions/${sessionId}/stage-action`, 'POST', {
      branch_id: branchId,
      action_type: 'reveal_prop',
      prop_key,
      target_character,
      cg_key,
    }),
  previewBook: (data:Record<string, unknown>) => jsonReq<any>('/api/v1/books','POST',data),
  publishBook: (id:string) => jsonReq<any>('/api/v1/books/'+id+'/publish','POST',{}),

  listMods: () => apiFetch<{ items: any[] }>('/api/v1/mods'),
  modVisibility: (id:string,publicly:boolean)=>jsonReq<any>('/api/v1/mods/'+id+'/visibility','PATCH',{public:publicly}),
  createMod: (payload: Record<string, any>) => jsonReq<any>('/api/v1/mods', 'POST', payload),
  listCommunityPosts: (topic?: string) =>
    apiFetch<{ items: any[] }>(`/api/v1/community/posts${topic && topic !== '全部' ? `?topic=${encodeURIComponent(topic)}` : ''}`),
  createCommunityPost: (payload: Record<string, any>) => jsonReq<any>('/api/v1/community/posts', 'POST', payload),
  listPostComments: (postId: string) => apiFetch<{ items: any[] }>(`/api/v1/community/posts/${postId}/comments`),
  addPostComment: (postId: string, content: string) =>
    jsonReq<any>(`/api/v1/community/posts/${postId}/comments`, 'POST', { content }),
  likeCommunityPost: (postId: string) => jsonReq<any>(`/api/v1/community/posts/${postId}/like`, 'POST'),
  toggleReaction: (target_type: string, target_id: string, reaction = 'like') =>
    jsonReq<any>('/api/v1/reactions/toggle', 'POST', { target_type, target_id, reaction }),
  submitReport: (payload: { target_type: string; target_id: string; reason_code: string; detail: string }) =>
    jsonReq<any>('/api/v1/reports', 'POST', payload),
  notificationSummary:()=>apiFetch('/api/v1/notifications/summary'),
  listNotifications: (offset=0) => apiFetch<{ items: any[] }>(`/api/v1/notifications?limit=40&offset=${offset}`),
  markNotificationsRead: (notification_ids?: string[]) =>
    jsonReq<any>('/api/v1/notifications/mark-read', 'POST', notification_ids ? { notification_ids } : {}),
  studioOptions:()=>apiFetch('/api/v1/ai-studio/options'),
  studioDetail:(id:string)=>apiFetch('/api/v1/ai-studio/projects/'+id),
  saveProject:(id:string,body:any)=>jsonReq('/api/v1/ai-studio/projects/'+id,'PATCH',body),
  generatePack:(id:string)=>jsonReq('/api/v1/ai-studio/projects/'+id+'/generate-pack','POST'),
  assetEnabled:(id:string,asset:string,on:boolean)=>jsonReq('/api/v1/cards/'+id+'/assets/'+asset,'PATCH',{is_enabled:on}),
  createStudioProject: (draft_json: Record<string, any>, pack_tier = 'pro_12') =>
    jsonReq<any>('/api/v1/ai-studio/projects', 'POST', { draft_json, pack_tier }),
  uploadImage: (file: File, category = 'misc') => {
    const fd = new FormData()
    fd.append('file', file)
    return apiFetch<any>(`/api/v1/uploads/image?category=${encodeURIComponent(category)}`, { method: 'POST', body: fd })
  },
}
