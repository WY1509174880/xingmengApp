<script setup lang="ts">
import { sessionPath } from "../stores/app"
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, clearTokens } from '../api/client'
import { hasMembership, resetIdentity, favorite, appStore, coverStyle, genreLabel, openAuthModal, refreshUserAndWallet, setAppTheme, showToast, type ThemeName } from '../stores/app'

const router = useRouter()
const tab = ref<'assets' | 'favs' | 'models' | 'reading' | 'security'>('assets')

// Reading prefs
const fontSize = ref(Number(localStorage.getItem('xm_font_size') || 15.5))
const highContrast = ref(localStorage.getItem('xm_high_contrast') !== '0')

// Profile + Security
const nickname = ref('')
const bio = ref('')
const oldPass = ref('')
const newPass = ref('')
const deleteConfirmOpen = ref(false)

// BYOK
const byok = ref({ provider_type: 'openai_compat', base_url: '', api_key: '', model_name: 'gpt-4o-mini', is_enabled: true })

const isPro = computed(() => hasMembership(appStore.user))
const stardust = computed(() => Math.round(Number(appStore.user?.wallet?.available_stardust || 0)))
const recentSessions = computed(() => appStore.sessions.filter((s) => !s.is_archived).slice(0, 3))
const favCards = computed(() => appStore.favorites)

function findCard(cardId: string) {
  return appStore.sessions.find(s=>s.card_id===cardId)?.card || [...appStore.cards,...appStore.mine].find((c) => c.id === cardId) || null
}

function syncProfile() {
  nickname.value = appStore.user?.nickname || ''
  bio.value = appStore.user?.bio || ''
}

async function checkin() {
  try {
    const r = await api.dailyCheckin()
    await refreshUserAndWallet()
    showToast(`签到成功 +${r.reward_stardust || 120} 星尘`)
  } catch (e: any) {
    showToast(e.message || '今日已签到')
  }
}

async function loadByok() {
  try {
    const r = await api.getByok()
    if (r) {
      byok.value.provider_type = r.provider_type || 'openai_compat'
      byok.value.base_url = r.base_url || ''
      byok.value.model_name = r.model_name || 'gpt-4o-mini'
      byok.value.is_enabled = !!r.is_enabled
    }
  } catch {
    // ignore
  }
}

async function saveByok() {
  try {
    await api.saveByok(byok.value)
    appStore.models=appStore.models.filter(m=>m.model_key!=='byok-custom')
    if(byok.value.is_enabled) appStore.models.push({price_output_per_1k:0,model_key:'byok-custom',purpose:'chat',display_name:'自带 API · '+byok.value.model_name})
    byok.value.api_key = ''
    showToast('BYOK 自有 API 配置已加密保存')
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  }
}

async function setTheme(next: ThemeName) {
  await setAppTheme(next)
}

async function saveReading() {
  localStorage.setItem('xm_font_size', String(fontSize.value))
  localStorage.setItem('xm_high_contrast', highContrast.value ? '1' : '0')
  try {
    await api.updatePreferences({
      reading_prefs_json: { font_size: fontSize.value, high_contrast: highContrast.value },
    })
  } catch {
    return showToast('已保存在本机，云端同步失败，请重试')
  }
  showToast('阅读偏好已保存并同步云端')
}

async function saveProfile() {
  try {
    await api.updatePreferences({ nickname: nickname.value.trim(), bio: bio.value.trim() })
    await refreshUserAndWallet()
    showToast('个人资料已同步云端')
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  }
}

async function changePassword() {
  if (!oldPass.value || newPass.value.length < 6) return showToast('请输入旧密码与至少 6 位新密码')
  try {
    await api.changePassword(oldPass.value, newPass.value)
    oldPass.value = ''
    newPass.value = ''
    showToast('密码已更新')
  } catch (e: any) {
    showToast('修改失败：' + e.message)
  }
}

async function confirmDeleteAccount() {
  try {
    await api.deleteAccount()
    clearTokens()
    resetIdentity()
    router.replace("/")
    deleteConfirmOpen.value = false
    showToast('账号已合规永久注销')
  } catch (e: any) {
    showToast('注销失败：' + e.message)
  }
}

watch(()=>router.currentRoute.value.query.tab,v=>{if(v==='models')tab.value='models'},{immediate:true})
onMounted(() => {
  syncProfile()
  loadByok()
})
</script>

<template>
  <main class="narrow xm-profile">
    <!-- 1:1 Web5 Commercial Profile Banner (.profile-banner) -->
    <div class="profile-banner">
      <div class="avatar photo" style="width: 72px; height: 72px; background-image: url('/sky.png')"></div>
      <div style="flex: 1">
        <div class="flex" style="align-items: center; gap: 10px">
          <h1 style="font-size: 28px; margin: 0">{{ appStore.user?.nickname || '星梦旅人' }}</h1>
          <span v-if="isPro" class="rate-pill">✦ 星梦 PRO</span>
        </div>
        <p style="margin: 4px 0 0; color: #cad8f5">{{ appStore.user?.bio || '在无数个故事里，遇见另一个自己。' }}</p>
        <div class="profile-stats">
          <div><b>{{ stardust }}</b><small>可用星尘</small></div>
          <div><b>{{ appStore.sessions.length }} 条</b><small>故事存档</small></div>
          <div><b>{{ appStore.mine.length }} 部</b><small>我的作品</small></div>
          <div><b>{{ appStore.models.length }} 个</b><small>可用模型通道</small></div>
        </div>
      </div>
      <div class="flex" style="gap: 8px">
        <button class="soft" @click="tab = 'security'">编辑资料</button>
        <button class="soft" @click="router.push('/auth')">切换账号</button>
      </div>
    </div>

    <!-- 1:1 Web5 5-Tab Me Grid (.me-grid) -->
    <div class="me-grid">
      <div class="menu">
        <button :class="['row', tab === 'assets' ? 'on' : '']" @click="tab = 'assets'">概览与资产</button>
        <button class="row" @click="appStore.proModalOpen = true">✦ 会员权益与订阅</button>
        <button :class="['row', tab === 'favs' ? 'on' : '']" @click="tab = 'favs'">我的收藏</button>
        <button :class="['row', tab === 'models' ? 'on' : '']" @click="tab = 'models'">模型与算力</button>
        <button :class="['row', tab === 'reading' ? 'on' : '']" @click="tab = 'reading'">阅读偏好</button>
        <button :class="['row', tab === 'security' ? 'on' : '']" @click="tab = 'security'">资料与安全</button>
      </div>

      <div id="setting">
        <!-- Tab 0: Two-Column Asset + Pro Cards + Recent Sessions -->
        <template v-if="tab === 'assets'">
          <div class="asset-row">
            <div class="asset-card">
              <div class="eyeline">✦ STARDUST BALANCE</div>
              <div class="asset-num">{{ stardust }} <span style="font-size: 15px; color: var(--dim)">星尘</span></div>
              <p style="font-size: 13px; margin: 0 0 14px">可用于调用官方高速/高阶模型；接入自带 API（BYOK）不消耗星尘。</p>
              <div class="flex" style="gap: 8px">
                <button class="gold-btn" @click="checkin">每日签到</button>
                <button class="soft" @click="tab = 'models'">模型设置</button>
              </div>
            </div>

            <div class="asset-card pro">
              <div class="eyeline">✧ MY LIBRARY</div>
              <h3 style="font-size:22px;margin:10px 0">我的收藏 · {{favCards.length}}</h3>
              <p>{{favCards.length?'回到熟悉的世界，继续未完的故事。':'在探索页点亮爱心，保存喜欢的角色。'}}</p>
              <button class="cta" @click="favCards.length?tab='favs':router.push('/')">{{favCards.length?'打开收藏':'去探索'}} →</button>
            </div>
          </div>

          <div class="card-box" style="padding: 20px 24px">
            <div class="flex" style="margin-bottom: 14px">
              <h3 style="margin: 0">最近游玩与分支</h3>
              <button class="push soft" @click="router.push('/stories')">全部存档 →</button>
            </div>
            <button
              v-for="s in recentSessions"
              :key="s.id"
              class="row flex"
              style="width: 100%"
              @click="router.push(sessionPath(s))"
            >
              <div class="avatar photo" :style="coverStyle(findCard(s.card_id))"></div>
              <div style="text-align: left">
                <b>{{ s.title }}</b>
                <small style="display: block">{{ findCard(s.card_id)?.title || '角色卡' }} · 模型 {{ s.model_key || '默认' }}</small>
              </div>
              <span class="push" style="color: var(--blue)">继续 →</span>
            </button>
            <p v-if="!recentSessions.length" style="opacity: 0.65; margin: 0">暂无游玩存档。</p>
          </div>
        </template>

        <!-- Tab 1: Favorites 3-Col Grid -->
        <template v-else-if="tab === 'favs'">
          <h2 style="margin: 0 0 16px">我的收藏（{{ favCards.length }}）</h2>
          <div v-if="!favCards.length" class="xm-empty"><b>还没收藏角色</b><p>点亮卡片上的爱心，下一次就能在这里找到。</p><button class="cta" @click="router.push('/')">发现角色</button></div>
          <div class="grid" style="grid-template-columns: repeat(3, minmax(0, 1fr))">
            <div v-for="c in favCards" :key="c.id" class="tile">
              <button class="poster" @click="router.push(`/card/${c.id}`)">
                <div class="cover-img photo" :style="coverStyle(c)"></div>
                <strong>{{ c.title }}</strong>
                <div class="meta-row">
                  <span>♥ {{ c.stats_likes || 0 }}</span>
                  <span>★ {{ c.stats_rating_avg ? Number(c.stats_rating_avg).toFixed(1) : '暂无评分' }}</span>
                </div>
              </button>
              <button class="heart" aria-label="取消收藏" @click="favorite(c.id)">♥</button>
              <button class="tileTitle" @click="router.push(`/card/${c.id}`)">{{ c.subtitle || c.title }}</button>
              <small>{{ genreLabel(c.card_genre) }}</small>
            </div>
          </div>
        </template>

        <!-- Tab 2: Official Model Tiers + BYOK -->
        <template v-else-if="tab === 'models'">
          <h2 style="margin: 0 0 6px">官方算力倍率 &amp; 自带 API（BYOK）</h2>
          <p style="margin: 0 0 16px; font-size: 13.5px">普通玩家直接使用官方星尘直连，零配置开玩；高阶玩家可填写自有接口（0 星尘消耗）。</p>
          <div v-for="m in appStore.models" :key="m.model_key" class="model-tier">
            <div>
              <b>{{ m.display_name }} <small style="color: var(--blue)">{{ m.provider_name || '自带 API' }}</small></b>
              <small>主扮演 · 上下文 {{ Math.round((m.context_window || 65536) / 1024) }}K</small>
            </div>
            <span class="rate-pill">{{ m.price_output_per_1k }} 星尘 / 1K 输出</span>
          </div>
          <p v-if="!appStore.models.length" style="opacity: 0.65; font-size: 13px">请在后台「算力与模型路由」启用通道后查看实时模型列表。</p>

          <div class="card-box" style="padding: 20px 24px; margin-top: 18px">
            <h3 style="margin: 0 0 10px">BYOK 自有接口配置（可选）</h3>
            <label class="field">API Base URL（公网 HTTPS）<input v-model="byok.base_url" placeholder="https://api.example.com/v1" /></label>
            <div class="two">
              <label class="field">模型名称<input v-model="byok.model_name" placeholder="gpt-4o / claude-sonnet" /></label>
              <label class="field">API Key（留空保持不变，加密存储）<input v-model="byok.api_key" type="password" placeholder="sk-..." /></label>
            </div>
            <button class="cta" style="margin-top: 8px" @click="saveByok">保存 BYOK 配置</button>
          </div>
        </template>

        <!-- Tab 3: Reading Preferences & Theme -->
        <template v-else-if="tab === 'reading'">
          <div class="card-box" style="padding: 22px 26px">
            <h2 style="margin: 0 0 14px">阅读偏好与界面视觉</h2>
            <div class="me-theme-picker">
              <div class="me-theme-head">
                <span>全局视觉主题</span>
                <b>{{ appStore.theme === 'sakura' ? '樱梦动态' : appStore.theme === 'light' ? '晨光浅色' : '星夜深色' }}</b>
              </div>
              <div class="me-theme-grid">
                <button :class="['me-theme-card', appStore.theme === 'dark' ? 'on' : '']" @click="setTheme('dark')">
                  <span class="me-theme-swatch dark"></span>
                  <b>星夜深色</b>
                  <small>沉浸夜幕 · 星尘流星</small>
                </button>
                <button :class="['me-theme-card', appStore.theme === 'light' ? 'on' : '']" @click="setTheme('light')">
                  <span class="me-theme-swatch light"></span>
                  <b>晨光浅色</b>
                  <small>晴朗晨雾 · 暖阳光斑</small>
                </button>
                <button :class="['me-theme-card', appStore.theme === 'sakura' ? 'on' : '']" @click="setTheme('sakura')">
                  <span class="me-theme-swatch sakura"></span>
                  <b>樱梦动态</b>
                  <small>绯樱粉雾 · 花瓣飘落</small>
                </button>
              </div>
            </div>
            <label class="field">聊天正文字号（14–22 px）<input v-model.number="fontSize" type="number" min="14" max="22" step="0.5" /></label>
            <label class="check" style="margin: 10px 0 16px">
              <input v-model="highContrast" type="checkbox" /> 增强暗色文字对比度
            </label>
            <button class="cta" @click="saveReading">保存偏好</button>
          </div>
        </template>

        <!-- Tab 4: Profile, Password, Delete Account -->
        <template v-else>
          <div class="card-box" style="padding: 22px 26px; display: grid; gap: 18px">
            <div>
              <h3 style="margin: 0 0 10px">个人资料</h3>
              <label class="field">昵称<input v-model="nickname" /></label>
              <label class="field">个人签名<input v-model="bio" /></label>
              <button class="cta" @click="saveProfile">保存资料</button>
            </div>
            <hr style="border: 0; border-top: 1px solid var(--line)" />
            <div>
              <h3 style="margin: 0 0 10px">修改登录密码</h3>
              <div class="two">
                <label class="field">当前密码<input v-model="oldPass" type="password" /></label>
                <label class="field">新密码（至少 6 位）<input v-model="newPass" type="password" /></label>
              </div>
              <button class="soft" @click="changePassword">更新密码</button>
            </div>
            <hr style="border: 0; border-top: 1px solid var(--line)" />
            <div>
              <button class="soft" style="color: #f87171" @click="deleteConfirmOpen = true">注销账号（合规永久删除）</button>
            </div>
          </div>
        </template>
      </div>
    </div>

    <Teleport to="body">
      <div v-if="deleteConfirmOpen" class="xm-modal-mask" @click.self="deleteConfirmOpen = false">
        <div class="xm-modal-box" style="width: min(420px, 92vw)">
          <div class="flex dialoghead">
            <h2>确认永久注销账号</h2>
            <button class="circle push" @click="deleteConfirmOpen = false">✕</button>
          </div>
          <p style="font-size: 13.5px; opacity: 0.85">此操作不可撤销：将匿名化个人资料并吊销全部设备登录态。</p>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 14px">
            <button class="soft" @click="deleteConfirmOpen = false">取消</button>
            <button class="cta" @click="confirmDeleteAccount">确认注销</button>
          </div>
        </div>
      </div>
    </Teleport>
  </main>
</template>
