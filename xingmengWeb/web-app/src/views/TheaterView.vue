<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { appStore, genreLabel, refreshSessions, resolveCover, resolveScene, showToast } from '../stores/app'

const router = useRouter()
const selectedMood = ref('全部')
const busyCardId = ref('')

const theaterCards = computed(() => {
  const native = appStore.cards.filter((c) => c.card_mode === 'native_theater')
  return native
})

const moods=computed(()=>['全部',...new Set(theaterCards.value.map(c=>genreLabel(c.card_genre)))])
const filteredCards = computed(() => {
  if (selectedMood.value === '全部') return theaterCards.value
  return theaterCards.value.filter(c=>genreLabel(c.card_genre)===selectedMood.value)
})

const heroCard = computed(() => theaterCards.value[0] || null)

function findSessionForCard(cardId: string) {
  return appStore.sessions.find((s) => s.card_id === cardId && !s.is_archived) || null
}

function stageBackdrop(card: any): string {
  if (!card) return '/theater-assets/summer.png'
  if(card.slug==='before-last-train')return '/theater-assets/night.png'
  if(card.cover_url)return resolveCover(card)
  return resolveScene(card)
}

async function enterStage(card: any) {
  if (!card || busyCardId.value) return
  if(!appStore.user)return router.push('/auth?redirect=/theater')
  const existing = findSessionForCard(card.id)
  if (existing) {
    router.push(`/stage/${existing.id}`)
    return
  }
  busyCardId.value = card.id
  try {
    const sess = await api.createSession({
      card_id: card.id,
      title: `${card.title} · 剧场主线`,
      opening_text: card.first_message || card.summary || `【剧场开场】${card.title}`,
    })
    await refreshSessions()
    router.push(`/stage/${sess.id}`)
  } catch (e: any) {
    showToast('进入剧场失败：' + e.message)
  } finally {
    busyCardId.value = ''
  }
}
</script>

<template>
  <main>
    <!-- 1:1 Web5 Theater Flagship Hero (.th-hero) -->
    <section
      v-if="heroCard"
      class="th-hero"
      :style="{ backgroundImage: `url(${stageBackdrop(heroCard)})` }"
    >
      <div class="th-hero-inner">
        <div class="th-meta-line">
          <span>✦ 星梦原生互动剧</span>
          <span>·</span>
          <span>{{ heroCard.subtitle || '单人沉浸演出' }}</span>
          <span>·</span>
          <span>游玩 {{ heroCard.stats_plays || 0 }}</span>
        </div>
        <h1>{{ heroCard.title }}</h1>
        <p>{{ heroCard.summary || heroCard.first_message }}</p>
        <div class="th-role-pill">
          形态：<b>原生视觉舞台 · 信息不对称道具揭示 · 定格 CG</b>
        </div>
        <div class="th-actions">
          <button class="cta" :disabled="busyCardId === heroCard.id" @click="enterStage(heroCard)">
            {{ findSessionForCard(heroCard.id) ? '继续剧场演出' : '进入剧场演出' }} →
          </button>
          <button
            v-if="findSessionForCard(heroCard.id)"
            class="soft"
            @click="router.push(`/chat/${findSessionForCard(heroCard.id).id}`)"
          >
            切换原文阅读
          </button>
          <button class="soft" @click="router.push(`/card/${heroCard.id}`)">查看作者详情页</button>
        </div>
      </div>
    </section>

    <div class="flex" style="margin-bottom: 14px">
      <h2 style="margin: 0; font-size: 22px">按题材挑选互动剧</h2>
      <div class="push"></div>
      <button class="soft" @click="router.push('/ai-studio')">＋ 用 AI 制作我的互动剧</button>
    </div>

    <div class="th-moods">
      <button
        v-for="m in moods"
        :key="m"
        :class="selectedMood === m ? 'on' : ''"
        @click="selectedMood = m"
      >
        {{ m }}
      </button>
    </div>

    <!-- 1:1 Web5 Theater Grid (.th-grid + .th-card) -->
    <section class="th-grid" v-if="filteredCards.length">
      <article v-for="c in filteredCards" :key="c.id" class="th-card">
        <div
          class="th-card-art"
          :style="{ backgroundImage: `url(${stageBackdrop(c) || resolveCover(c)})` }"
          @click="enterStage(c)"
        >
          <span class="th-pill">✦ {{ genreLabel(c.card_genre) }}</span>
          <div class="th-stat">
            <span>{{ c.title }}</span>
            <span>★ {{ c.stats_rating_avg ? Number(c.stats_rating_avg).toFixed(1) : '暂无评分' }}</span>
          </div>
        </div>
        <div class="th-card-body">
          <h3>{{ c.subtitle || c.title }}</h3>
          <p>{{ c.summary || c.first_message || '原生沉浸互动剧场体验' }}</p>
          <div class="th-card-foot">
            <button
              class="cta"
              style="flex: 1; justify-content: center"
              :disabled="busyCardId === c.id"
              @click="enterStage(c)"
            >
              {{ findSessionForCard(c.id) ? '继续演出' : '开始演出' }}
            </button>
            <button class="soft" @click="router.push(`/card/${c.id}`)">详情</button>
            <button
              v-if="findSessionForCard(c.id)"
              class="soft"
              @click="router.push(`/chat/${findSessionForCard(c.id).id}`)"
            >
              原文
            </button>
          </div>
        </div>
      </article>
    </section>
    <div v-else class="empty">✧ 暂无已上架的原生剧场作品</div>
  </main>
</template>
