import { reactive } from 'vue'
import { api, API_BASE, clearTokens, getToken, saveTokens } from '../api/client'

export type ThemeName = 'dark' | 'light' | 'sakura'

export interface AppState {
  favorites: any[]
  mine: any[]
  ready: boolean
  online: boolean
  postgres: boolean
  redis: boolean
  theme: ThemeName
  user: any | null
  cardsMore: boolean
  cards: any[]
  sessions: any[]
  models: any[]
  taxonomies: any[]
  banners: any[]
  plans: any[]
  mods: any[]
  unread: Record<string,number> | null
  notifications: any[]
  maintenance: any | null
  searchQuery: string
  toastMsg: string
  toastVisible: boolean
  accountModalOpen: boolean
  authModalOpen: boolean
  authModalTab: 'login' | 'register'
  stImportModalOpen: boolean
  proModalOpen: boolean
  ledgerModalOpen: boolean
}

let toastTimer: any = null

export const appStore = reactive<AppState>({
  favorites: [], mine: [],
  ready: false,
  online: false,
  postgres: false,
  redis: false,
  theme: (['dark', 'light', 'sakura'].includes(localStorage.getItem('xm_theme') || '')
    ? (localStorage.getItem('xm_theme') as ThemeName)
    : 'dark'),
  user: null,
  cardsMore:false,
  cards: [],
  sessions: [],
  models: [],
  taxonomies: [],
  banners: [],
  plans: [],
  mods: [],
  unread: null,
  notifications: [],
  maintenance: null,
  searchQuery: '',
  toastMsg: '',
  toastVisible: false,
  accountModalOpen: false,
  authModalOpen: false,
  authModalTab: 'login',
  stImportModalOpen: false,
  proModalOpen: false,
  ledgerModalOpen: false,
})

export function openAuthModal(tab: 'login' | 'register' = 'login') {
  appStore.authModalTab = tab
  appStore.authModalOpen = true
}

export function showToast(msg: string) {
  appStore.toastMsg = msg
  appStore.toastVisible = true
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    appStore.toastVisible = false
  }, 2600)
}

export function applyTheme(t?: ThemeName) {
  if (t) appStore.theme = t
  localStorage.setItem('xm_theme', appStore.theme)
  document.body.classList.toggle('light', appStore.theme === 'light' || appStore.theme === 'sakura')
  document.body.classList.toggle('sakura', appStore.theme === 'sakura')
}

export async function setAppTheme(next: ThemeName, silent = false) {
  applyTheme(next)
  if (!silent) {
    const names: Record<ThemeName, string> = {
      dark: '已切换至星夜深色视觉',
      light: '已切换至晨光浅色视觉',
      sakura: '已切换至樱梦飞舞动态视觉',
    }
    showToast(names[next])
  }
  if (appStore.online && getToken()) {
    try {
      await api.updatePreferences({ theme_pref: next })
    } catch {
      showToast("同步失败，请重试")
    }
  }
}

export async function toggleTheme() {
  const order: ThemeName[] = ['dark', 'light', 'sakura']
  const idx = order.indexOf(appStore.theme)
  const next = order[(idx + 1) % order.length]
  await setAppTheme(next)
}

/* Map DB cover_url / slug to local Web5 high-res standalone portraits (zero aspect distortion) */
const SLUG_COVERS: Record<string, string> = {
  'before-last-train': '/theater-assets/night.png',
  'summer-breeze-xiacheng': '/covers/xiacheng.png',
  'shen-zhiyao': '/covers/shen_zhiyao.jpg',
  'spring-flower-linzhi': '/covers/linzhi.png',
  'fog-harbor-keeper': '/shen.jpg',
  'zero-weightless-echo': '/cyber.jpg',
  'crimson-lounge-wenying': '/queen.jpg',
  'clear-sky-radio-luyu': '/covers/luyu.png',
  'forest-elegy-evelyn': '/covers/evelyn.png',
  'neon-chase-jiangran': '/garnet.jpg',
  'innocent-defense-gu': '/lawyer.jpg',
  'moonshadow-pact-ling': '/witch.jpg',
  'night-shift-call-xu': '/doctor.jpg',
}

export function resolveCover(card: any): string {
  if (!card) return '/covers/xiacheng.png'
  const raw = card.cover_url || ''
  if (raw.startsWith('http://') || raw.startsWith('https://')) return raw
  if (raw.startsWith('/uploads/') || raw.startsWith('/api/')) return `${API_BASE}${raw}`
  if (card.slug && SLUG_COVERS[card.slug]) return SLUG_COVERS[card.slug]
  if (raw.startsWith('/')) return raw
  if (raw && (raw.endsWith('.jpg') || raw.endsWith('.png') || raw.endsWith('.webp'))) return '/' + raw
  return '/covers/xiacheng.png'
}

export function coverStyle(card: any): Record<string, string> {
  return {
    backgroundImage: `url(${resolveCover(card)})`,
    backgroundPosition: 'center 20%',
    backgroundSize: 'cover',
    backgroundRepeat: 'no-repeat',
  }
}

export function resolveScene(card: any): string {
  if(card?.slug==='before-last-train')return '/theater-assets/night.png'
  if(card?.slug==='summer-breeze-xiacheng')return '/theater-assets/summer.png'
  const g = (card?.card_genre || '').toLowerCase()
  if (g.includes('悬疑') || g.includes('mystery') || g.includes('科幻') || g.includes('sci')) return '/port.png'
  if (g.includes('奇幻') || g.includes('fantasy')) return '/woods.png'
  return '/station.png'
}

const GENRE_ZH: Record<string, string> = {
  mystery: '悬疑',
  romance: '恋爱',
  healing: '治愈',
  urban: '都市',
  fantasy: '奇幻',
  scifi: '科幻',
  'sci-fi': '科幻',
  xianxia: '修仙',
  ensemble: '群像',
  rpg: '跑团',
}

export function genreLabel(g?: string): string {
  if (!g) return '综合'
  return GENRE_ZH[g.trim().toLowerCase()] || g
}

let refreshGeneration = 0
export function resetIdentity(){
  refreshGeneration++
  Object.assign(appStore,{user:null,mods:[],sessions:[],unread:null,notifications:[],favorites:[],mine:[],searchQuery:'',ledgerModalOpen:false,proModalOpen:false})
  for (const k of Object.keys(localStorage)) if (/^xm_(draft|position|card_mods|access_token|refresh_token)/.test(k)) localStorage.removeItem(k)
}
async function ensureAuth() {
  if (!getToken()) return
  appStore.user = await api.me()
  localStorage.setItem('xm_active_account',String(appStore.user.id))
  const prefs=appStore.user?.reading_prefs_json
  if(prefs?.font_size) localStorage.setItem('xm_font_size',String(prefs.font_size))
  if(prefs?.high_contrast!=null) localStorage.setItem('xm_high_contrast',prefs.high_contrast?'1':'0')
  const config=await api.getByok().catch(()=>null)
  if(config?.is_enabled && config.base_url) appStore.models.push({price_output_per_1k:0,purpose:'chat',model_key:'byok-custom',display_name:'自带 API · '+config.model_name})
}
export async function syncPersonal(){
  if(!getToken()) return
  const [m,f]=await Promise.all([api.myCards(),api.favorites()])
  appStore.mine=m.items
  appStore.favorites=f.items
}
export async function favorite(id:string){
  if(!appStore.user) return openAuthModal('login')
  try{
  const r=await api.toggleReaction('card',id,'favorite')
  appStore.favorites=(await api.favorites()).items
  showToast(r.active?'已收藏':'已取消收藏')
  }catch{showToast('收藏未同步，请刷新确认')}
}

export async function refreshAll() {
  applyTheme()
  const request = ++refreshGeneration
  try {
    const rd = await api.ready()
    if (request !== refreshGeneration) return
    appStore.online = true
    appStore.postgres = !!rd.postgres
    appStore.redis = !!rd.redis
    // Optional shelves must not gate first paint or overwrite a newer identity.
    const shelves = Promise.all([
      api.listTaxonomies().then(r => {if (request === refreshGeneration) appStore.taxonomies = r.items || []}),
      api.listBanners('web').then(r => {if (request === refreshGeneration) appStore.banners = r.items || []}),
      api.listPlans().then(r => {if (request === refreshGeneration) appStore.plans = r.items || []}),
      api.listMods().then(r => {if (request === refreshGeneration) appStore.mods = r.items || []}),
    ].map(p => p.catch(() => undefined)))
    const [cardsR, modelsR, update] = await Promise.all([
      api.listCards({limit:24}).catch(()=>({items:[],has_more:false})),
      api.listModels().catch(()=>({items:[]})),
      api.checkUpdate().catch(() => ({maintenance:null})),
    ])
    if (request !== refreshGeneration) return
    appStore.cardsMore = !!cardsR.has_more
    appStore.cards = cardsR.items || []
    appStore.models = modelsR.items || []
    appStore.maintenance = update.maintenance || null
    if (getToken()) {
      await ensureAuth()
      if (request !== refreshGeneration) return
      const [sessR, notifR] = await Promise.all([
        api.listSessions(true),
        api.listNotifications().catch(()=>({items:[]})),
        refreshUnread(),
        syncPersonal().catch(()=>showToast("个人作品加载失败")),
      ])
      if (request !== refreshGeneration) return
      appStore.sessions = sessR.items || []
      appStore.notifications = notifR.items || []
    }
    if (
      appStore.user?.theme_pref === 'light' ||
      appStore.user?.theme_pref === 'dark' ||
      appStore.user?.theme_pref === 'sakura'
    ) {
      applyTheme(appStore.user.theme_pref)
    }
    await Promise.race([shelves, new Promise(resolve => setTimeout(resolve, 180))])
  } catch {
    if (request !== refreshGeneration) return
    appStore.online = false
    showToast('部分数据加载失败，请重试')
  } finally {
    if (request === refreshGeneration) appStore.ready = true
  }
}

export function hasMembership(user: {pro_tier?: string; pro_expires_at?: string | null} | null) {
  return !!user && ['pro','pro_max'].includes(user.pro_tier || '') &&
    (!user.pro_expires_at || Date.parse(user.pro_expires_at) > Date.now())
}

export async function refreshUserAndWallet() {
  if (!getToken()) return
  try {
    appStore.user = await api.me()
  } catch {
    showToast("同步失败，请重试")
  }
}

let sessionRequest = 0
export async function refreshSessions() {
  const account = appStore.user?.id
  const request = ++sessionRequest
  if (!getToken()) return
  const current = () => request === sessionRequest && !!getToken() && appStore.user?.id === account
  try {
    const r = await api.listSessions(true)
    if (current()) appStore.sessions = r.items || []
  } catch {
    if (current()) showToast("同步失败，请重试")
  }
}

export function sessionPath(s:any):string {
  return (s.view_mode==='theater'?'/stage/':'/chat/')+s.id
}
export function availableModels(){
  return appStore.models.filter(x=>(!x.purpose||x.purpose==='chat') && x.provider_enabled!==false)
}

export async function refreshCards() {
  try {
    const r = await api.listCards({limit:24})
    appStore.cardsMore=!!r.has_more
    appStore.cards = r.items || []
    await syncPersonal()
  } catch {
    showToast("同步失败，请重试")
  }
}

let summaryRequest = 0
export async function refreshUnread(){
  const owner = appStore.user?.id
  if (!owner) return
  const request = ++summaryRequest
  try {
    const result = await api.notificationSummary()
    if(request===summaryRequest && appStore.user?.id===owner)
      appStore.unread={...result.categories,all:result.total_unread}
  } catch {
    if(request===summaryRequest && appStore.user?.id===owner) {
      appStore.unread=null
      showToast('未读总数同步失败，暂显示已加载的消息')
    }
  }
}
export function unreadCount(cat='all'){
  return appStore.unread?.[cat] ?? appStore.notifications.filter(n=>!n.is_read && (cat==='all'||n.category===cat)).length
}
