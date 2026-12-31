<script setup lang="ts">
import { sessionPath } from "../stores/app"
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, isLiteSession } from '../api/client'
import StarMapModal from '../components/StarMapModal.vue'
import StoryBookModal from '../components/StoryBookModal.vue'
import { appStore, coverStyle, genreLabel, resolveCover, resolveScene, showToast } from '../stores/app'

const route = useRoute()
const router = useRouter()

const sessionId = computed(() => String(route.params.id || ''))
const session = ref<any>(null)
const card = ref<any>(null)
const turns = ref<any[]>([])
const memory = ref<any>(null)
const starmap = ref<any>(null)
const summaryText = ref('')
const previewImg = ref<{ img: string; cap: string } | null>(null)
const starMapOpen = ref(false)
const storyBookOpen = ref(false)

function plain(t: any): string {
  return String(t.raw_content || t.narrative_text || t.content || '')
    .replace(/<style[\s\S]*?<\/style>/g, '')
    .replace(/<details[\s\S]*?<\/details>/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

const totalTokensEst = computed(() =>
  turns.value.reduce((acc, t) => acc + Number(t.token_count || Math.max(80, Math.round(plain(t).length * 1.4))), 0),
)
const ctxMax=computed(()=>Number(appStore.models.find(m=>m.model_key===session.value?.model_key)?.context_window||65536))
const ctxPct=computed(()=>Math.min(100, Math.round(totalTokensEst.value/ctxMax.value*100)))
const openThreads = computed(() => memory.value?.l3_threads || memory.value?.threads || [])
const resolvedThreads = computed(() => memory.value?.l3_resolved_threads || [])

function threadKindLabel(kind?: string): string {
  const k = String(kind || 'mystery').toLowerCase()
  if (k === 'agreement' || k === 'promise') return '约定'
  if (k === 'conflict') return '冲突'
  if (k === 'secret') return '秘密'
  return '悬念'
}

const sparkColors = computed(() => {
  if (appStore.theme === 'sakura') return { fill: 'rgba(219,75,124,.16)', stroke: '#db4b7c' }
  if (appStore.theme === 'light') return { fill: 'rgba(2,132,199,.14)', stroke: '#0284c7' }
  return { fill: 'rgba(131,223,255,.14)', stroke: '#83dfff' }
})

const sparkPoints = computed(() => {
  const n = Math.max(2, turns.value.length)
  const pts: string[] = []
  let acc = 0
  for (let i = 0; i < n; i++) {
    acc += Number(turns.value[i]?.token_count || 320)
    const x = (i / (n - 1)) * 200
    const y = 56 - Math.min(48, (acc / Math.max(1200, totalTokensEst.value)) * 48)
    pts.push(`${x.toFixed(1)},${y.toFixed(1)}`)
  }
  return pts.join(' ')
})

const jobs=ref<any[]>([])
const cgList=computed(()=>jobs.value.filter(j=>turns.value.some(t=>t.id===j.turn_id)))
const galleryWall=computed(()=>cgList.value.filter(j=>j.status==='succeeded'&&j.image_url).map(j=>({img:j.image_url,cap:'第 '+turns.value.find(t=>t.id===j.turn_id)?.turn_index+' 条 · 剧情定格'})))

async function loadArchive() {
  if (!sessionId.value) return
  try {
    const s = await api.getSession(sessionId.value)
    session.value = s
    summaryText.value = s.summary || ''
    const [c, t, m, sm] = await Promise.all([
      api.getCard(s.card_id).catch(() => null),
      api.listTurns(s.id, s.active_branch_id).catch(() => ({ items: [] })),
      isLiteSession(s) ? null : api.fetchMemory(s.id, s.active_branch_id).catch(() => null),
      api.fetchStarmap(s.id).catch(() => null),
    ])
    card.value = c
    turns.value = t.items || []
    memory.value = m
    starmap.value = sm
    jobs.value=(await api.listCg(s.id)).items
    const sums = m?.l4_summaries || []
    if (sums.length) {
      summaryText.value = sums[sums.length - 1]?.summary_text || ''
    }
  } catch (e: any) {
    showToast('加载故事档案失败：' + e.message)
  }
}

async function generateSummaryDraft() {
  if (!session.value) return
  try {
    const res = await api.autoGenerateMemorySummary(session.value.id)
    summaryText.value = res.summary_text || summaryText.value
    showToast('已由云端根据时间轴自动生成并保存阶段摘要')
  } catch (e: any) {
    showToast('生成摘要失败：' + e.message)
  }
}

async function saveSummary() {
  if (!session.value) return
  const txt = summaryText.value.trim()
  if (!txt) return showToast('请先输入阶段摘要内容')
  try {
    await api.saveMemorySummary(session.value.id, session.value.active_branch_id, txt)
    showToast('阶段摘要已同步入库')
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  }
}

async function switchBranch(bid: string) {
  if (!session.value) return
  try {
    await api.activateBranch(session.value.id, bid)
    await loadArchive()
    showToast('已切换分支')
  } catch (e: any) {
    showToast('切换失败：' + e.message)
  }
}

onMounted(loadArchive)
watch(sessionId, loadArchive)
</script>

<template>
  <main class="wide archive" v-if="session">
    <!-- 1:1 Web5 Archive Hero (.ar-hero) -->
    <section class="ar-hero" :style="{ '--bg': `url(${resolveScene(card)})` }">
      <div class="ar-hero-bg"></div>
      <div class="ar-cover photo" :style="coverStyle(card)"></div>
      <div class="ar-hero-copy">
        <div class="eyeline">✦ STORY ARCHIVE · {{ genreLabel(card?.card_genre) }}</div>
        <h1>{{ session.title }}</h1>
        <p>{{ card?.title || '角色卡' }} · {{ card?.subtitle || '云端真实存档' }}　|　共 {{ starmap?.branches?.length || 1 }} 条平行分支</p>
        <div class="flex ar-btns">
          <button class="cta" @click="router.push(sessionPath(session))">继续剧情 →</button>

          <button class="soft" @click="starMapOpen = true">星轨分叉图</button>
          <button class="soft" @click="storyBookOpen = true">星梦成书</button>
          <button class="soft" @click="router.push('/stories')">全部故事</button>
        </div>
      </div>
    </section>

    <!-- 1:1 Web5 5-Card KPI Strip (.ar-kpi) -->
    <section class="ar-kpi" :class="{'lite-stats':isLiteSession(session)}">
      <div class="kpi"><small>消息总数</small><b>{{ turns.length }}</b><em>其中 {{ turns.filter(t=>t.role==='assistant').length }} 条角色回复</em></div>
      <div v-if="!isLiteSession(session)" class="kpi"><small>活跃记忆事实</small><b>{{ (memory?.l2_facts || memory?.facts || []).length }}</b><em>L2 自动抽取事实</em></div>
      <div v-if="!isLiteSession(session)" class="kpi">
        <small>开放故事线索</small>
        <b>{{ openThreads.length }}</b>
        <em>{{ resolvedThreads.length ? `L3 未完伏笔 · 已回收 ${resolvedThreads.length} 条` : 'L3 未完伏笔追踪' }}</em>
      </div>
      <div class="kpi gold"><small>平行分支数</small><b>{{ starmap?.branches?.length || 1 }}</b><em>支持随时切换与分叉</em></div>
      <div class="kpi">
        <small>上下文占用估算</small>
        <b>{{ ctxPct }}%</b>
        <div class="kbar"><i :style="{ width: Math.max(4, ctxPct) + '%' }"></i></div>
        <em>{{ (totalTokensEst / 1024).toFixed(1) }}K / {{ Math.round(ctxMax/1024) }}K</em>
      </div>
    </section>

    <!-- 1:1 Web5 Two-Column Archive Grid (.ar-grid) -->
    <div class="ar-grid">
      <div class="ar-col">
        <section v-if="!isLiteSession(session)" class="ar-card">
          <div class="ar-h">
            <h3>阶段摘要</h3>
            <span class="ar-sub">压缩上下文 · 减少长篇失忆</span>
          </div>
          <textarea
            v-model="summaryText"
            class="ar-ta"
            placeholder="用几句话概括目前的剧情走向、人物关系与未解悬念……"
          ></textarea>
          <div class="flex" style="gap: 8px">
            <button class="cta" @click="saveSummary">保存摘要</button>
            <button class="soft" @click="generateSummaryDraft">根据时间轴生成草稿</button>
            <span class="push ar-sub">{{ summaryText.length }} 字</span>
          </div>
        </section>

        <section v-if="!isLiteSession(session)" class="ar-card">
          <div class="ar-h">
            <h3>伏笔收束回顾</h3>
            <span class="ar-sub">已自动回收 {{ resolvedThreads.length }} 条 · 开放中 {{ openThreads.length }} 条</span>
          </div>
          <div v-if="resolvedThreads.length" class="ar-resolved-list">
            <div v-for="th in resolvedThreads" :key="th.id" class="ar-resolved-item">
              <div class="ar-resolved-top">
                <span class="ar-resolved-pill">✓ 已回收</span>
                <span class="ar-resolved-kind">{{ threadKindLabel(th.kind) }}</span>
                <span class="ar-resolved-span push">
                  第 {{ Math.max(1, th.first_turn_index || 1) }} 条埋下 → 第 {{ Math.max(1, th.resolved_turn_index || th.first_turn_index || 1) }} 条收束
                </span>
              </div>
              <p class="ar-resolved-text">{{ th.one_liner }}</p>
            </div>
          </div>
          <p v-else class="ss-empty">
            本分支暂无已回收伏笔，随着剧情推进，被揭晓或兑现的线索会自动归档至此。
          </p>
          <div v-if="openThreads.length" class="ar-open-foot">
            <span>当前仍在进行中的线索：</span>
            <div class="ar-open-chips">
              <span v-for="ot in openThreads.slice(0, 4)" :key="ot.id" class="ar-open-chip">
                ✧ {{ ot.one_liner }}
              </span>
            </div>
          </div>
        </section>

        <section class="ar-card">
          <div class="ar-h">
            <h3>剧情时间轴</h3>
            <span class="ar-sub">{{ turns.length }} 个回合节点 · 点击回到现场</span>
          </div>
          <ol class="tl" v-if="turns.length">
            <li v-for="t in turns.slice(-10)" :key="t.id">
              <i :class="['tl-dot', t.is_bookmarked ? 'mk' : '']"></i>
              <div class="tl-body">
                <div class="tl-top">
                  <b>第 {{ t.turn_index }} 条</b>
                  <span class="tl-tag">{{ t.role === 'user' ? '玩家行动' : card?.title || '角色回应' }}</span>
                </div>
                <p class="tl-r">{{ plain(t).slice(0, 120) }}</p>
                <button class="ss-link" @click="router.push(sessionPath(session))">回到现场 →</button>
              </div>
            </li>
          </ol>
          <p v-else class="ss-empty">暂无对话记录</p>
        </section>
      </div>

      <div class="ar-col">
        <section class="ar-card">
          <div class="ar-h">
            <h3>平行分支关系</h3>
            <span class="ar-sub">{{ starmap?.branches?.length || 1 }} 条星轨</span>
          </div>
          <div class="br-tree">
            <div
              v-for="br in starmap?.branches || []"
              :key="br.id"
              :class="['br-node', br.id === session.active_branch_id ? 'cur' : '', br.parent_branch_id ? 'child' : '']"
            >
              <div class="br-top">
                <b>{{ br.name }}</b>
                <span v-if="br.id === session.active_branch_id" class="br-cur">当前</span>
              </div>
              <small>{{ br.parent_branch_id ? '平行分支' : '主线开局' }} · {{ br.turn_count ?? 0 }} 条</small>
              <div class="br-bar"><i :style="{ width: Math.min(100, Math.max(16, (br.turn_count ?? 0) * 18)) + '%' }"></i></div>
              <div class="flex br-act">
                <button v-if="br.id === session.active_branch_id" class="cta" @click="router.push(sessionPath(session))">继续</button>
                <button v-else class="soft" @click="switchBranch(br.id)">切换</button>
              </div>
            </div>
          </div>
        </section>

        <section class="ar-card">
          <div class="ar-h">
            <h3>上下文增长（估算）</h3>
            <span class="ar-sub">{{ session.model_key || '默认模型' }}</span>
          </div>
          <svg class="spark" viewBox="0 0 200 60" preserveAspectRatio="none">
            <polyline :points="`0,56 ${sparkPoints} 200,56`" :fill="sparkColors.fill" stroke="none" />
            <polyline :points="sparkPoints" fill="none" :stroke="sparkColors.stroke" stroke-width="1.8" vector-effect="non-scaling-stroke" />
          </svg>
          <div class="spark-x">
            <span>第 1 条</span>
            <span>第 {{ Math.max(1, turns.length) }} 条</span>
          </div>
        </section>

        <section class="ar-card">
          <div class="ar-h">
            <h3>CG 与场景画廊</h3>
            <span class="ar-sub">{{ galleryWall.length }} 张 · 点击放大</span>
          </div>
          <div v-if="!galleryWall.length" class="xm-empty"><b>还没有定格画面</b><p>从对话或舞台选择「定格此幕」，生成的画面会按存档保存在这里。</p></div>
          <div v-else class="wall">
            <button
              v-for="(g, idx) in galleryWall"
              :key="idx"
              :class="['wall-i', idx === 0 ? 'big' : '']"
              :style="{ backgroundImage: `url(${g.img})` }"
              @click="previewImg = g"
            >
              <span>{{ g.cap }}</span>
            </button>
          </div>
        </section>
      </div>
    </div>

    <div v-if="previewImg" class="xm-modal-mask" @click.self="previewImg = null">
      <div class="xm-modal-box" style="width: min(760px, 92vw)">
        <div class="flex dialoghead">
          <h2>{{ previewImg.cap }}</h2>
          <button class="circle push" @click="previewImg = null">✕</button>
        </div>
        <img :src="previewImg.img" style="width: 100%; border-radius: 14px; display: block" />
      </div>
    </div>

    <StarMapModal
      :show="starMapOpen"
      :session="session"
      :card="card"
      :starmap="starmap"
      :turns="turns"
      @close="starMapOpen = false"
      @switched="loadArchive"
    />
    <StoryBookModal
      :show="storyBookOpen"
      :session="session"
      :card="card"
      :turns="turns"
      @close="storyBookOpen = false"
    />
  </main>
<div v-if="cgList.some(j=>j.status!=='succeeded')" style="text-align:center;padding:18px"><p v-for="j in cgList.filter(x=>x.status!=='succeeded')" :key="j.id">定格任务 · {{j.status==='failed'?'生成失败':'处理中'}}</p><button class="soft" @click="loadArchive">刷新任务</button></div></template>
<style scoped>
@media(min-width:800px){.ar-kpi.lite-stats{grid-template-columns:repeat(3,minmax(0,1fr))!important}}
.br-cur{color:#fff!important;background:#78345d!important}
</style>
