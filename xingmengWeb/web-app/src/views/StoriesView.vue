<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import StarMapModal from '../components/StarMapModal.vue'
import StoryBookModal from '../components/StoryBookModal.vue'
import { appStore, coverStyle, refreshSessions, resolveScene, showToast } from '../stores/app'

const router = useRouter()
const tab = ref<'active' | 'theater' | 'archived'>('active')

// Manage modal (ZERO window.prompt / confirm)
const manageSession = ref<any>(null)
const renameTitle = ref('')

// StarMap / StoryBook quick launch from Stories
const activeStarSession = ref<any>(null)
const activeStarCard = ref<any>(null)
const activeStarmap = ref<any>(null)
const activeStarTurns = ref<any[]>([])
const starMapOpen = ref(false)
const storyBookOpen = ref(false)

function findCard(cardId: string) {
  return appStore.mine.find(c=>c.id===cardId) || appStore.cards.find((c) => c.id === cardId) || null
}

function isTheater(cardId: string) {
  return findCard(cardId)?.card_mode === 'native_theater'
}

const activeSessions = computed(() => appStore.sessions.filter((s) => !s.is_archived))
const topSession = computed(() => activeSessions.value[0] || null)

const filtered = computed(() => {
  if (tab.value === 'archived') return appStore.sessions.filter((s) => !!s.is_archived)
  if (tab.value === 'theater') return activeSessions.value.filter((s) => isTheater(s.card_id))
  return activeSessions.value
})

function openManage(s: any) {
  manageSession.value = s
  renameTitle.value = s.title || ''
}

async function saveRename() {
  if (!manageSession.value || !renameTitle.value.trim()) return
  try {
    await api.patchSession(manageSession.value.id, { title: renameTitle.value.trim() })
    await refreshSessions()
    manageSession.value = null
    showToast('会话标题已更新')
  } catch (e: any) {
    showToast('重命名失败：' + e.message)
  }
}

async function toggleArchive() {
  if (!manageSession.value) return
  try {
    await api.patchSession(manageSession.value.id, { is_archived: !manageSession.value.is_archived })
    await refreshSessions()
    const was = manageSession.value.is_archived
    manageSession.value = null
    showToast(was ? '已恢复至最近游玩' : '已归档该会话')
  } catch (e: any) {
    showToast('操作失败：' + e.message)
  }
}

async function deleteSess() {
  if (!manageSession.value) return
  try {
    await api.deleteSession(manageSession.value.id)
    await refreshSessions()
    manageSession.value = null
    showToast('会话已删除')
  } catch (e: any) {
    showToast('删除失败：' + e.message)
  }
}

async function launchStarMap(s: any) {
  try {
    const [sm, t] = await Promise.all([
      api.fetchStarmap(s.id),
      api.listTurns(s.id, s.active_branch_id).catch(() => ({ items: [] })),
    ])
    activeStarSession.value = s
    activeStarCard.value = findCard(s.card_id)
    activeStarmap.value = sm
    activeStarTurns.value = t.items || []
    starMapOpen.value = true
  } catch (e: any) {
    showToast('加载星轨图失败：' + e.message)
  }
}

async function launchStoryBook(s: any) {
  try {
    const t = await api.listTurns(s.id, s.active_branch_id).catch(() => ({ items: [] }))
    activeStarSession.value = s
    activeStarCard.value = findCard(s.card_id)
    activeStarTurns.value = t.items || []
    storyBookOpen.value = true
  } catch (e: any) {
    showToast('加载对话记录失败：' + e.message)
  }
}
</script>

<template>
  <main class="narrow">
    <div class="pagehead flex">
      <div>
        <div class="eyeline">✦ LIBRARY</div>
        <h1>故事手记</h1>
        <p>从上一次停下的地方继续，或进入故事档案查看记忆时间轴与平行分支。</p>
      </div>
      <div class="push flex">
        <button class="cta" @click="router.push('/')">发现新角色 ↗</button>
      </div>
    </div>

    <!-- 1:1 Web5 Featured Hero Resume Card (.hero-resume) -->
    <div v-if="topSession && tab === 'active'" class="hero-resume">
      <div
        class="hero-resume-cover"
        :style="{ backgroundImage: `url(${resolveScene(findCard(topSession.card_id))})` }"
      ></div>
      <div>
        <div class="eyeline">✦ 最近停留 · {{ findCard(topSession.card_id)?.title || '角色卡' }}</div>
        <h2>{{ topSession.title }}</h2>
        <small>
          {{ topSession.turn_count ?? 0 }} 条消息 · 模型 {{ topSession.model_key || '默认' }}
          <template v-if="topSession.last_active_at || topSession.updated_at || topSession.created_at">
            · {{ (topSession.last_active_at || topSession.updated_at || topSession.created_at).slice(0, 16).replace('T', ' ') }}
          </template>
        </small>
        <p class="excerpt">
          {{ findCard(topSession.card_id)?.summary || findCard(topSession.card_id)?.first_message || '继续你的云端剧情存档。' }}
        </p>
        <div class="flex" style="gap: 8px; flex-wrap: wrap">
          <button class="cta" @click="router.push(`/chat/${topSession.id}`)">继续剧情 →</button>
          <button v-if="isTheater(topSession.card_id)" class="gold-btn" @click="router.push(`/stage/${topSession.id}`)">
            进入剧场
          </button>
          <button class="soft" @click="launchStarMap(topSession)">星轨图</button>
          <button class="soft" @click="launchStoryBook(topSession)">星梦成书</button>
          <button class="soft" @click="router.push(`/archive/${topSession.id}`)">故事档案</button>
        </div>
      </div>
    </div>

    <!-- Subhead Tabs (1:1 Web5) -->
    <div class="flex subhead">
      <button :class="tab === 'active' ? 'on' : 'dim'" @click="tab = 'active'">
        最近游玩 ({{ activeSessions.length }})
      </button>
      <button :class="tab === 'theater' ? 'on' : 'dim'" @click="tab = 'theater'">
        剧场存档 ({{ activeSessions.filter((s) => isTheater(s.card_id)).length }})
      </button>
      <button :class="tab === 'archived' ? 'on' : 'dim'" @click="tab = 'archived'">
        已归档 ({{ appStore.sessions.filter((s) => !!s.is_archived).length }})
      </button>
    </div>

    <!-- 1:1 Web5 Landscape Session Cards (.stories + .session12 + .land) -->
    <section class="stories" v-if="filtered.length">
      <article v-for="s in filtered" :key="s.id" class="session12">
        <button
          class="land"
          :style="{
            backgroundImage: `linear-gradient(0deg,#11172d,transparent),url(${resolveScene(findCard(s.card_id))})`,
            backgroundPosition: 'center 42%',
          }"
          @click="router.push(`/chat/${s.id}`)"
        >
          <div class="avatar photo" :style="coverStyle(findCard(s.card_id))"></div>
          <b>{{ s.title }}</b>
        </button>
        <div class="pad">
          <small>
            {{ findCard(s.card_id)?.title || '云端角色卡' }} · {{ s.turn_count ?? 0 }} 条消息 · {{ s.model_key || '默认模型' }}
          </small>
          <div class="flex" style="margin-top: 14px; gap: 6px">
            <button class="cta" @click="router.push(`/chat/${s.id}`)">继续</button>
            <button v-if="isTheater(s.card_id)" class="soft" @click="router.push(`/stage/${s.id}`)">剧场</button>
            <button class="soft" @click="router.push(`/archive/${s.id}`)">档案</button>
            <button class="soft" @click="launchStoryBook(s)">成书</button>
            <button class="push soft" @click="openManage(s)">•••</button>
          </div>
        </div>
      </article>
    </section>
    <div v-else class="xm-empty xm-feed-empty">
      <b>{{ tab==='archived' ? '还没有归档的故事' : tab==='theater' ? '还未进入剧场' : '你的第一段故事，从这里开始' }}</b>
      <p>{{ tab==='archived' ? '从最近游玩的存档菜单选择归档，随时可以恢复。' : '选一位角色，写下旅程的第一句话。' }}</p>
      <button v-if="tab==='archived'" class="soft" @click="tab='active'">最近游玩</button>
      <button v-else class="cta" @click="router.push(tab==='theater'?'/theater':'/')">{{ tab==='theater'?'进入剧场':'前往探索' }}</button>
    </div>

    <!-- Styled Session Management Modal -->
    <div v-if="manageSession" class="xm-modal-mask" @click.self="manageSession = null">
      <div class="xm-modal-box" style="width: min(440px, 92vw)">
        <div class="flex dialoghead">
          <h2>管理存档</h2>
          <button class="circle push" @click="manageSession = null">✕</button>
        </div>
        <label class="field">会话标题<input v-model="renameTitle" /></label>
        <div class="flex" style="gap: 8px; flex-wrap: wrap; margin-top: 14px">
          <button class="cta" @click="saveRename">保存标题</button>
          <button class="soft" @click="toggleArchive">{{ manageSession.is_archived ? '取消归档' : '归档存档' }}</button>
          <button class="soft" style="color: #f87171" @click="deleteSess">删除会话</button>
        </div>
      </div>
    </div>

    <StarMapModal
      :show="starMapOpen"
      :session="activeStarSession"
      :card="activeStarCard"
      :starmap="activeStarmap"
      :turns="activeStarTurns"
      @close="starMapOpen = false"
      @switched="(bid) => activeStarSession && router.push(`/chat/${activeStarSession.id}`)"
    />
    <StoryBookModal
      :show="storyBookOpen"
      :session="activeStarSession"
      :card="activeStarCard"
      :turns="activeStarTurns"
      @close="storyBookOpen = false"
    />
  </main>
</template>
