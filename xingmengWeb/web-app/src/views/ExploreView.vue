<script setup lang="ts">
import { sessionPath } from "../stores/app"
import { useCatalog } from '../stores/catalog'
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { favorite, appStore, coverStyle, genreLabel, refreshCards, resolveCover, showToast } from '../stores/app'

const router = useRouter()

const slide = ref(0)
const selectedGenre = ref('全部')
const selectedTag = ref('')
const {rows:filteredCards,more,busy,failed,load}=useCatalog(()=>({
  q:appStore.searchQuery.trim()||undefined,genre:selectedGenre.value==='全部'?undefined:selectedGenre.value,tag:selectedTag.value||undefined
}))
const rankPeriod = ref<'day' | 'week' | 'month'>('day')
const rankedCards = ref<any[]>([])

const genres = computed(() => {
  const db = appStore.taxonomies.filter((t) => t.kind === 'genre').map((t) => t.name)
  return ['全部', ...new Set([...db.map(genreLabel),...appStore.cards.map(c=>genreLabel(c.card_genre))])]
})

const tags = computed(() => {
  const db = appStore.taxonomies.filter((t) => t.kind === 'tag').map((t) => t.name)
  return db.slice(0, 8)
})

const bannerList = computed(() => {
  if (appStore.banners.length) return appStore.banners
  return appStore.cards.slice(0, 3).map((c) => ({
    title: c.title,
    subtitle: c.summary || c.subtitle || '',
    image_url: resolveCover(c),
    target_value: c.slug,
    card: c,
  }))
})

const currentBanner = computed(() => {
  if (!bannerList.value.length) return null
  return bannerList.value[slide.value % bannerList.value.length]
})

const bannerTarget=ref<any>(null)
watch(currentBanner,async(b,_,cleanup)=>{
  bannerTarget.value=null
  if(!b?.target_value||bannerCard(b))return
  let stale=false
  cleanup(()=>{stale=true})
  const found=await api.listCards({target:b.target_value,limit:1}).catch(()=>null)
  if(!stale)bannerTarget.value=found?.items[0]||null
},{immediate:true})
function bannerCard(b: any) {
  if (!b) return null
  if (b.card) return b.card
  return appStore.cards.find((c) => c.slug === b.target_value || c.id === b.target_value) || bannerTarget.value || null
}

const recentSessions = computed(() => {
  return appStore.sessions.filter((s) => !s.is_archived).slice(0, 3)
})

function sessionCard(s: any) {
  return s.card || appStore.mine.find(c=>c.id===s.card_id) || appStore.cards.find((c) => c.id === s.card_id) || null
}

const displayRanking = computed(()=>rankedCards.value.slice(0,7))
const rankState=ref('loading')

async function loadRanking(p: 'day' | 'week' | 'month') {
  rankState.value='loading'
  rankPeriod.value = p
  try {
    const r = await api.cardRanking(p)
    rankedCards.value = r.items || []
    rankState.value='ok'
  } catch {
    rankedCards.value = []
    rankState.value='error'
  }
}

async function toggleFav(card: any, e: Event) {
  e.stopPropagation()
  try {
    await favorite(card.id)
  } catch (err: any) {
    showToast('操作失败：' + err.message)
  }
}

onMounted(() => {
  loadRanking('day')
})
</script>

<template>
  <main>
    <!-- Hero Banner (Real DB Ops Banners / Flagship Cards) -->
    <div
      v-if="currentBanner && !appStore.searchQuery"
      class="banner"
      :style="{
        backgroundImage: `url(${currentBanner.image_url || resolveCover(bannerCard(currentBanner))})`,
        backgroundPosition: 'center 32%',
      }"
    >
      <div class="copy">
        <div class="kicker">
          ✦ 运营推荐 / {{ genreLabel(bannerCard(currentBanner)?.card_genre) }} · ★
          {{ Number(bannerCard(currentBanner)?.stats_rating_avg || 0).toFixed(1) === '0.0' ? '暂无评分' : Number(bannerCard(currentBanner)?.stats_rating_avg).toFixed(1) }}
        </div>
        <h1>{{ currentBanner.title }}</h1>
        <p>{{ currentBanner.subtitle }}</p>
        <div class="flex">
          <button
            v-if="bannerCard(currentBanner)"
            class="cta"
            @click="router.push(`/card/${bannerCard(currentBanner).id}`)"
          >
            进入开局页 →
          </button>
        </div>
      </div>
      <div class="pager flex" v-if="bannerList.length>1">
        <span>0{{ (slide % bannerList.length) + 1 }} / 0{{ bannerList.length }}</span>
        <button class="circle" @click="slide = (slide + bannerList.length - 1) % bannerList.length">‹</button>
        <button class="circle" @click="slide = (slide + 1) % bannerList.length">›</button>
      </div>
    </div>

    <!-- Continue Playing Strip (Real DB Sessions Only) -->
    <div v-if="recentSessions.length && !appStore.searchQuery" class="continue-strip">
      <span class="continue-label">✦ 继续游玩</span>
      <div class="continue-items">
        <button
          v-for="s in recentSessions"
          :key="s.id"
          class="continue-chip"
          @click="router.push(sessionPath(s))"
        >
          <div class="avatar photo" :style="{ backgroundImage: `url(${resolveCover(sessionCard(s))})` }"></div>
          <div>
            <b>{{ s.title }}</b>
            <small>{{ sessionCard(s)?.title || '云端会话' }} · {{ s.turn_count ?? 0 }} 条</small>
          </div>
        </button>
      </div>
      <button class="soft" @click="router.push('/stories')">全部存档 →</button>
    </div>

    <section class="lib">
      <div>
        <!-- Primary Genre Bar -->
        <div class="bar flex">
          <h2>{{ appStore.searchQuery ? '搜索结果' : '角色精选' }}</h2>
          <button
            v-for="g in genres"
            :key="g"
            :class="selectedGenre === g ? 'on' : ''"
            @click="selectedGenre = g"
          >
            {{ g }}
          </button>
          <button class="push" :disabled="busy" @click="load(more)">{{ more ? "再看一批" : "刷新" }}</button>
        </div>

        <!-- Secondary Hairline Tag Pills -->
        <div class="tags flex" v-if="tags.length">
          <span class="tags-label">细分题材</span>
          <button
            v-for="t in tags"
            :key="t"
            :class="selectedTag === t ? 'on' : ''"
            @click="selectedTag = selectedTag === t ? '' : t"
          >
            {{ t }}
          </button>
          <button v-if="selectedTag" class="on" @click="selectedTag = ''">× 清除</button>
        </div>

        <!-- Cards Grid (100% Real Public DB Cards) -->
        <div class="grid" v-if="filteredCards.length">
          <div v-for="c in filteredCards" :key="c.id" class="tile">
            <button class="poster" @click="router.push(`/card/${c.id}`)">
              <div class="cover-img photo" :style="coverStyle(c)"></div>
              <span v-if="c.card_mode === 'native_theater' && c.has_custom_opening" class="badge-theater">✦ 剧场 · 定制页</span>
              <span v-else-if="c.card_mode === 'native_theater'" class="badge-theater">✦ 剧场</span>
              <span v-else-if="c.has_custom_opening" class="badge-custom">定制开局页</span>
              <strong>{{ c.title }}</strong>
              <div class="meta-row">
                <span>♥ {{ c.stats_likes || 0 }}</span>
                <span>★ {{ c.stats_rating_avg ? Number(c.stats_rating_avg).toFixed(1) : '暂无评分' }}</span>
              </div>
            </button>
            <button class="heart" aria-label="收藏" @click="toggleFav(c, $event)">{{ appStore.favorites.some(f=>f.id===c.id)?'♥':'♡' }}</button>
            <button class="tileTitle" @click="router.push(`/card/${c.id}`)">{{ c.subtitle || c.title }}</button>
            <small>{{ genreLabel(c.card_genre) }} · {{ c.stats_plays || 0 }} 游玩</small>
          </div>
        </div>
        <div v-else-if="busy" class="empty">正在寻找作品…</div>
        <div v-else class="empty">
          ✧ 没有找到匹配的已上架角色卡。
          <button class="soft" @click="selectedGenre = '全部'; selectedTag = ''; appStore.searchQuery = ''">清空筛选</button>
        </div>
        <button v-if="more || failed" class="soft" :disabled="busy" @click="load(!!filteredCards.length)">{{failed?'重新加载':busy?'载入中…':'查看更多作品'}}</button>
      </div>

      <!-- Right Ranking Column (Real DB Ranking) -->
      <div class="rank-col">
        <div class="rank">
          <div class="flex">
            <h3><i>♛</i> 人气榜</h3>
            <div class="push"></div>
            <small>累计总榜</small>
          </div>
          <template v-if="displayRanking.length">
            <button
              class="win"
              :style="{ backgroundImage: `url(${resolveCover(displayRanking[0])})`, backgroundPosition: 'center 28%' }"
              @click="router.push(`/card/${displayRanking[0].id}`)"
            >
              <span>NO. 1<b>{{ displayRanking[0].title }}</b></span>
            </button>
            <button
              v-for="(c, idx) in displayRanking.slice(1)"
              :key="c.id"
              class="r flex"
              @click="router.push(`/card/${c.id}`)"
            >
              <em>0{{ idx + 2 }}</em>
              <div class="avatar photo" :style="coverStyle(c)"></div>
              <div>
                <strong>{{ c.title }}</strong>
                <small>{{ c.subtitle || c.card_genre }}</small>
              </div>
              <span class="push">★ {{ c.stats_rating_avg ? Number(c.stats_rating_avg).toFixed(1) : '暂无评分' }}</span>
            </button>
          </template>
          <button v-else-if="rankState==='error'" class="soft" @click="loadRanking('day')">榜单加载失败 · 重试</button>
          <p v-else style="opacity:.8;padding:12px">{{rankState==='ok'?'暂时没有排名':'加载榜单中…'}}</p>
        </div>

        <div class="promo-card">
          <div class="eyeline">✦ 创作工坊</div>
          <h4>让你的角色走上舞台</h4>
          <p>从一张原画开始排练互动剧，或导入已有的酒馆卡。作品默认仅自己可见。</p>
          <div class="flex">
            <button class="gold-btn" @click="router.push('/ai-studio')">试演样例</button>
            <button class="soft" @click="router.push('/studio')">去创作</button>
          </div>
        </div>
      </div>
    </section>
  </main>
</template>
