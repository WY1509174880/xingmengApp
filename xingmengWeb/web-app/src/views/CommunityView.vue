<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useCatalog } from '../stores/catalog'
import { api } from '../api/client'
import { appStore, coverStyle, showToast, openAuthModal } from '../stores/app'

const router = useRouter()

const posts = ref<any[]>([])
const loading = ref(true)
const topic = ref('')
const sortBy = ref<'latest' | 'hot'>('latest')

const topics = [
  { key: '', label: '全部话题' },
  { key: '星梦成书', label: '星梦成书' },
  { key: '开局分享', label: '开局分享' },
  { key: '剧情分享', label: '剧情分享' },
  { key: '制作心得', label: '制作心得' },
]

// New Post Modal
const showNew = ref(false)
const postBusy=ref(false)
const loadFailed=ref(false)
let loadId=0
function startPost(){
  if(!appStore.user) return openAuthModal('login')
  if(topic.value && !form.value.body && !form.value.title) form.value.topic=topic.value
  showNew.value=true
}
const form = ref({ title: '', topic: '开局分享', body: '', excerpt_quote: '', card_id: '' })

// Thread & Comments Slide-over Drawer
const activePost = ref<any>(null)
const postComments = ref<any[]>([])
const commentText = ref('')
const commentBusy = ref(false)

// Styled Report Modal (ZERO window.prompt)
const reportTarget = ref<any>(null)
const reportReason = ref('疑似违规或广告内容')

const sortedPosts = computed(() => {
  const list = posts.value.filter((p) => !topic.value || p.topic === topic.value)
  if (sortBy.value === 'hot') {
    return [...list].sort((a, b) => (b.stats_likes || 0) - (a.stats_likes || 0))
  }
  return list
})

const hotCards = computed(() => appStore.cards.slice(0, 4))

const linkSearch = ref('')
const {rows: linkOptions, more: linkMore, busy: linkBusy, load: loadLinks} = useCatalog(() => ({q: linkSearch.value.trim() || undefined}))
function linkedCard(p: any) {
  if ('card' in p) return p.card
  if (p.card_id) {
    const found = appStore.cards.find((c) => c.id === p.card_id)
    if (found) return found
  }
  return null
}

async function loadPosts() {
  const current=++loadId
  loading.value = true
  loadFailed.value=false
  try {
    const r = await api.listCommunityPosts(topic.value || undefined)
    if(current!==loadId)return
    posts.value = r.items || []
  } catch (e: any) {
    if(current!==loadId)return
    loadFailed.value=true
    showToast('加载社区失败：' + e.message)
  } finally {
    if(current===loadId) loading.value = false
  }
}

async function createPost() {
  if (!form.value.title.trim() || !form.value.body.trim()) return showToast('请填写标题与正文')
  try {
    if(postBusy.value)return
    postBusy.value=true
    await api.createCommunityPost({
      title: form.value.title.trim(),
      topic: form.value.topic,
      body: form.value.body.trim(),
      excerpt_quote: form.value.excerpt_quote.trim() || undefined,
      card_id: form.value.card_id || undefined,
    })
    if(topic.value)topic.value=form.value.topic
    sortBy.value='latest'
    form.value = { title: '', topic: '开局分享', body: '', excerpt_quote: '', card_id: '' }
    showNew.value = false
    await loadPosts()
    showToast('动态已发布至云端社区广场')
  } catch (e: any) {
    showToast('发布失败：' + e.message)
  } finally { postBusy.value=false }
}

async function likePost(p: any) {
  if(!appStore.user)return openAuthModal('login')
  if(p._busy)return
  p._busy=true
  try {
    const res = await api.likeCommunityPost(p.id)
    if (typeof res?.stats_likes === 'number') {
      p.stats_likes = res.stats_likes
    } else {
      p.stats_likes = Math.max(0, (p.stats_likes || 0) + (res?.active === false ? -1 : 1))
    }
    p._liked = res?.active !== false
  } catch (e: any) {
    showToast('点赞失败：' + e.message)
  } finally {p._busy=false}
}

async function openThread(p: any) {
  commentText.value=''
  activePost.value = p
  postComments.value = []
  try {
    const r = await api.listPostComments(p.id)
    if(activePost.value?.id!==p.id)return
    postComments.value = r.items || []
  } catch (e: any) {
    showToast('加载评论失败：' + e.message)
  }
}

async function submitPostComment() {
  if(!appStore.user)return openAuthModal('login')
  if (!activePost.value || !commentText.value.trim() || commentBusy.value) return
  commentBusy.value = true
  try {
    const post=activePost.value
    await api.addPostComment(post.id, commentText.value.trim())
    if(activePost.value!==post)return
    commentText.value = ''
    const r = await api.listPostComments(post.id)
    if(activePost.value!==post)return
    postComments.value = r.items || []
    activePost.value.stats_comments = postComments.value.length
    showToast('评论已发表')
  } catch (e: any) {
    showToast('发表失败：' + e.message)
  } finally {
    commentBusy.value = false
  }
}

async function submitReport() {
  if (!reportTarget.value) return
  try {
    await api.submitReport({
      target_type: 'post',
      target_id: reportTarget.value.id,
      reason_code: 'inappropriate',
      detail: reportReason.value.trim() || reportTarget.value.title,
    })
    reportTarget.value = null
    showToast('举报已提交至后台风控队列')
  } catch (e: any) {
    showToast('举报失败：' + e.message)
  }
}

onMounted(async()=>{
 await loadPosts()
 const id=router.currentRoute.value.query.post
 if(typeof id==='string'){
 try{const p=(await api.postById(id)).items[0]; if(p)await openThread(p);else showToast('帖子已移除或不可见')}catch{showToast('帖子加载失败，请重试')}
 }
})
</script>

<template>
  <main class="narrow">
    <!-- 1:1 Web5 Event Banner (.event) -->
    <div class="event">
      <div class="eyeline">✦ 玩家与创作者广场</div>
      <h1>分享你的神仙开局</h1>
      <p>交流开局表单写法、剧情高光切片与各卡推荐预设 MOD。</p>
      <button class="cta" @click="startPost()">＋ 发布动态</button>
    </div>

    <!-- 1:1 Web5 Two-Column Community Layout (.feed = left stream + right .sideList) -->
    <div class="feed">
      <section>
        <div class="flex subhead" style="margin-top: 0">
          <button :class="sortBy === 'latest' ? 'on' : 'dim'" @click="sortBy = 'latest'">最新</button>
          <button :class="sortBy === 'hot' ? 'on' : 'dim'" @click="sortBy = 'hot'">热门</button>
        </div>

        <div v-if="loading" style="opacity: 0.65; padding: 24px">加载社区动态中…</div>
        <template v-else-if="sortedPosts.length">
          <article v-for="p in sortedPosts" :key="p.id" class="post">
            <div class="flex">
              <div class="xm-initial">{{ (p.author_nickname || "旅").slice(0,1) }}</div>
              <b>{{ p.author_nickname || '星梦旅人' }}</b>
              <small># {{ p.topic || '剧情分享' }}</small>
              <button
                v-if="linkedCard(p)"
                class="push soft"
                @click="router.push(`/card/${linkedCard(p).id}`)"
              >
                {{ linkedCard(p).title }} ↗
              </button>
            </div>

            <button class="postlink" @click="openThread(p)">
              <h2>{{ p.title }}</h2>
              <p>{{ p.body }}</p>
              <div v-if="p.excerpt_quote" class="slice-quote">{{ p.excerpt_quote }}</div>
            </button>

            <div class="flex">
              <button :class="p._liked ? 'on' : 'dim'" @click="likePost(p)">♥ {{ p.stats_likes || 0 }}</button>
              <button class="dim" @click="openThread(p)">💬 评论 {{ p.stats_comments || 0 }}</button>
              <button class="push dim" @click="appStore.user ? reportTarget = p : openAuthModal()">举报</button>
            </div>
          </article>
        </template>
        <div v-else-if="loadFailed" class="xm-empty xm-feed-empty">
          <b>动态加载失败</b><p>暂时无法获取社区内容。</p><button class="soft" @click="loadPosts">重新加载</button>
        </div>
        <div v-else class="xm-empty xm-feed-empty">
          <b>{{ topic ? '「'+topic+'」还没有动态' : '写下你的第一篇故事' }}</b>
          <p>摘一段喜欢的对白，或聊聊让你意外的剧情走向。</p>
          <div class="flex"><button class="soft" @click="startPost">＋ 分享片段</button>
          <button v-if="topic" class="soft" @click="topic='';loadPosts()">查看全部</button></div>
        </div>
      </section>

      <!-- Right Sidebar (.sideList 1:1 Web5) -->
      <section class="sideList">
        <h3 style="margin-bottom: 10px">话题广场</h3>
        <button
          v-for="t in topics"
          :key="t.key"
          :class="['row', topic === t.key ? 'on' : '']"
          @click="topic = t.key; loadPosts()"
        >
          # {{ t.label }}
        </button>

        <hr />
        <h3 style="margin: 0 0 10px; font-size: 15px">发现角色卡</h3>
        <button
          v-for="c in hotCards"
          :key="c.id"
          class="row flex"
          @click="router.push(`/card/${c.id}`)"
        >
          <div class="avatar photo" :style="coverStyle(c)"></div>
          <div>
            <b>{{ c.title }}</b>
            <small style="display: block">★ {{ c.stats_rating_avg ? Number(c.stats_rating_avg).toFixed(1) : '暂无评分' }} · {{ c.stats_likes || 0 }} 喜欢</small>
          </div>
        </button>
      </section>
    </div>

    <!-- New Post Modal -->
    <Teleport to="body">
      <div v-if="showNew" class="xm-modal-mask" @click.self="showNew = false">
        <div class="xm-modal-box">
          <div class="flex dialoghead">
            <h2>发布社区动态</h2>
            <button class="circle push" @click="showNew = false">✕</button>
          </div>
          <label class="field">标题<input v-model="form.title" placeholder="例如：沈知遥开局表单高能写法" /></label>
          <div class="two">
            <label class="field">
              话题
              <select v-model="form.topic">
                <option v-for="t in topics.slice(1)" :key="t.key" :value="t.key">{{ t.label }}</option>
              </select>
            </label>
            <label class="field">
              关联角色卡（可选）
              <input v-model="linkSearch" type="search" placeholder="搜索公开角色卡" aria-label="搜索公开角色卡" @input="form.card_id = ''" />
              <select v-model="form.card_id" aria-label="选择关联角色卡">
                <option value="">不指定</option>
                <option v-for="c in linkOptions" :key="c.id" :value="c.id">{{ c.title }}</option>
              </select>
              <button v-if="linkMore" class="soft" type="button" :disabled="linkBusy" @click="loadLinks(true)">加载更多角色卡</button>
            </label>
          </div>
          <label class="field">正文<textarea v-model="form.body" rows="4" placeholder="分享你的玩法、攻略或高光感受…"></textarea></label>
          <label class="field">引用精彩剧情片段（可选）<textarea v-model="form.excerpt_quote" rows="2" placeholder="可选引用一句角色台词"></textarea></label>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="showNew = false">取消</button>
            <button class="cta" :disabled="postBusy" @click="createPost">{{ postBusy ? '发布中…' : '发布到社区' }}</button>
          </div>
        </div>
      </div>

      <!-- Post Thread & Comments Slide-over Drawer -->
      <div
        v-if="activePost"
        class="xm-modal-mask"
        style="justify-content: flex-end; padding: 0"
        @click.self="activePost = null"
      >
        <div class="xm-modal-box" style="width: min(480px, 94vw); height: 100vh; max-height: 100vh; border-radius: 18px 0 0 18px">
          <div class="flex dialoghead">
            <h2>{{ activePost.title }}</h2>
            <button class="circle push" @click="activePost = null">✕</button>
          </div>
          <div style="font-size: 13px; opacity: 0.72; margin-bottom: 10px">
            {{ activePost.author_nickname || '星梦旅人' }} · # {{ activePost.topic || '剧情分享' }}
          </div>
          <p style="line-height: 1.75; margin: 0 0 12px">{{ activePost.body }}</p>
          <div v-if="activePost.excerpt_quote" class="slice-quote" style="margin-bottom: 14px">
            {{ activePost.excerpt_quote }}
          </div>
          <hr style="border: 0; border-top: 1px solid var(--line); margin: 14px 0" />
          <b style="display: block; margin-bottom: 10px">评论 · {{ postComments.length }}</b>
          <div style="display: grid; gap: 8px; margin-bottom: 14px">
            <textarea v-model="commentText" rows="2" placeholder="写下你的评论…"></textarea>
            <div class="flex" style="justify-content: flex-end">
              <button class="cta" :disabled="commentBusy" @click="submitPostComment">
                {{ commentBusy ? '发表中…' : '发表评论' }}
              </button>
            </div>
          </div>
          <div style="display: grid; gap: 8px">
            <div
              v-for="cm in postComments"
              :key="cm.id"
              style="padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; font-size: 13.5px"
            >
              <div class="flex" style="justify-content: space-between; margin-bottom: 4px">
                <b>{{ cm.author_nickname || '星梦旅人' }}</b>
                <small style="opacity: 0.6">{{ (cm.created_at || '').slice(0, 16).replace('T', ' ') }}</small>
              </div>
              <div style="opacity: 0.88">{{ cm.content }}</div>
            </div>
            <p v-if="!postComments.length" style="opacity: 0.6; font-size: 13px">暂无评论，来写下第一条回复吧。</p>
          </div>
        </div>
      </div>

      <!-- Styled Report Modal -->
      <div v-if="reportTarget" class="xm-modal-mask" @click.self="reportTarget = null">
        <div class="xm-modal-box" style="width: min(440px, 92vw)">
          <div class="flex dialoghead">
            <h2>举报内容</h2>
            <button class="circle push" @click="reportTarget = null">✕</button>
          </div>
          <label class="field">举报原因说明<textarea v-model="reportReason" rows="3"></textarea></label>
          <div class="flex" style="justify-content: flex-end; gap: 8px; margin-top: 12px">
            <button class="soft" @click="reportTarget = null">取消</button>
            <button class="cta" @click="submitReport">提交举报</button>
          </div>
        </div>
      </div>
    </Teleport>
  </main>
</template>
