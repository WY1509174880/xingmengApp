<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import { appStore, openAuthModal, refreshCards, showToast } from '../stores/app'
import MembershipDialog from './MembershipDialog.vue'
import AuthPanel from './AuthPanel.vue'

const route = useRoute()
const router = useRouter()
const isTopToast = computed(() => route.name === 'chat' || route.name === 'stage' || route.name === 'card')

// ST Import Modal state
const stFile = ref<File | null>(null)
const stBusy = ref(false)
const stDragging = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

// Pro Storefront & Ledger state
const ledgerItems = ref<any[]>([])
const ledgerFilter = ref<'all' | 'in' | 'out'>('all')
const ledgerLoading = ref(false)
const stardust = computed(() => Math.round(Number(appStore.user?.wallet?.available_stardust ?? 0)))

// Keep backward compatibility if any view toggles accountModalOpen
watch(
  () => appStore.accountModalOpen,
  (open) => {
    if (open) {
      appStore.accountModalOpen = false
      openAuthModal('login')
    }
  },
)

watch(
  () => appStore.ledgerModalOpen,
  async (open) => {
    if (!open) return
    await loadLedger()
  },
)

const ENTRY_META: Record<string, { label: string; desc: string; kind: 'checkin' | 'cg' | 'chat' | 'order' | 'pro' | 'studio' | 'other' }> = {
  daily_checkin: { label: '每日签到奖励', desc: '连续签到赠礼', kind: 'checkin' },
  cg_deduct: { label: '定格剧照 CG', desc: '剧场 / 聊天定格画面', kind: 'cg' },
  chat_deduct: { label: '沉浸对话消耗', desc: '模型生成按量计费', kind: 'chat' },
  turn_deduct: { label: '沉浸对话消耗', desc: '模型生成按量计费', kind: 'chat' },
  llm_usage: { label: '模型对话消耗', desc: '上下文与输出结算', kind: 'chat' },
  order_recharge: { label: '星尘充值到账', desc: '套餐购买即时到账', kind: 'order' },
  recharge: { label: '星尘充值到账', desc: '套餐购买即时到账', kind: 'order' },
  topup: { label: '星尘充值到账', desc: '套餐购买即时到账', kind: 'order' },
  pro_bonus: { label: '星梦 Pro 会员赠礼', desc: '月度权益发放', kind: 'pro' },
  pro_grant: { label: '星梦 Pro 会员赠礼', desc: '月度权益发放', kind: 'pro' },
  pro_monthly: { label: '开通星梦 Pro 会员', desc: '月度会员与星尘礼包', kind: 'pro' },
  ai_studio_deduct: { label: 'AI 制卡工坊', desc: '原生剧场卡立绘生成', kind: 'studio' },
  ai_card_pack: { label: 'AI 制卡工坊', desc: '原生剧场卡素材包', kind: 'studio' },
  welcome_bonus: { label: '新旅人见面礼', desc: '注册赠送初始星尘', kind: 'checkin' },
  register_bonus: { label: '新旅人见面礼', desc: '注册赠送初始星尘', kind: 'checkin' },
  admin_adjust: { label: '星梦官方调账', desc: '活动补偿或人工调整', kind: 'other' },
  refund: { label: '异常退还星尘', desc: '生成中断自动返还', kind: 'order' },
}

function getEntryMeta(type?: string) {
  const key = String(type || '').toLowerCase()
  if (ENTRY_META[key]) return ENTRY_META[key]
  if (key.includes('checkin')) return ENTRY_META.daily_checkin
  if (key.includes('cg')) return ENTRY_META.cg_deduct
  if (key.includes('order') || key.includes('pay') || key.includes('recharge')) return ENTRY_META.order_recharge
  if (key.includes('pro')) return ENTRY_META.pro_bonus
  if (key.includes('chat') || key.includes('turn') || key.includes('llm')) return ENTRY_META.chat_deduct
  return { label: '星尘账户变动', desc: type || '系统结算', kind: 'other' as const }
}

const filteredLedger = computed(() =>
  ledgerItems.value.filter((it) => {
    const d = Number(it.delta_stardust ?? it.delta ?? 0)
    if (ledgerFilter.value === 'in') return d > 0
    if (ledgerFilter.value === 'out') return d < 0
    return true
  }),
)

const ledgerTotals = computed(() => {
  let totalIn = 0
  let totalOut = 0
  for (const it of ledgerItems.value) {
    const d = Number(it.delta_stardust ?? it.delta ?? 0)
    if (d >= 0) totalIn += d
    else totalOut += Math.abs(d)
  }
  return { totalIn, totalOut }
})

function formatTime(iso?: string) {
  if (!iso) return ''
  const s = iso.replace('T', ' ').slice(0, 16)
  return s
}

function onPickStFile(e: Event) {
  const input = e.target as HTMLInputElement
  stFile.value = input.files?.[0] || null
}

function onDropStFile(e: DragEvent) {
  stDragging.value = false
  const f = e.dataTransfer?.files?.[0]
  if (f && (f.name.endsWith('.png') || f.name.endsWith('.json'))) {
    stFile.value = f
  } else if (f) {
    showToast('仅支持 .png 或 .json 格式的角色卡文件')
  }
}

async function uploadStCard() {
  if (!stFile.value) return showToast('请先选择 .png 或 .json 角色卡文件')
  stBusy.value = true
  try {
    const res = await api.importStCard(stFile.value)
    await refreshCards()
    stFile.value = null
    appStore.stImportModalOpen = false
    showToast(`已导入私人草稿《${res.title}》（世界书 ${res.imported_worldbook_count || 0} 条）`)
    router.push(`/card/${res.id}`)
  } catch (e: any) {
    showToast('导入失败：' + e.message)
  } finally {
    stBusy.value = false
  }
}

async function loadLedger() {
  ledgerLoading.value = true
  try {
    const r: any = await api.walletLedger()
    ledgerItems.value = r.ledger || r.items || []
  } catch (e: any) {
    showToast('获取账单失败：' + e.message)
  } finally {
    ledgerLoading.value = false
  }
}

</script>

<template>
  <Teleport to="body">
    <!-- 1. Commercial Split-Canvas Auth Modal -->
    <div v-if="appStore.authModalOpen" class="xm-modal-mask xm-auth-mask" @click.self="appStore.authModalOpen = false">
      <AuthPanel
        :initial-tab="appStore.authModalTab"
        :show-close="true"
        @close="appStore.authModalOpen = false"
        @success="appStore.authModalOpen = false"
      />
    </div>

    <!-- 2. Dedicated ST Role Card Importer Modal -->
    <div v-if="appStore.stImportModalOpen" class="xm-modal-mask" @click.self="appStore.stImportModalOpen = false">
      <div class="xm-modal-box xm-com-modal" style="width: min(520px, 94vw)">
        <div class="com-modal-head">
          <div>
            <h2>导入 SillyTavern 角色卡</h2>
            <p>支持 V2 / V3 角色卡，完整保留世界书、正则规则与创作者自定义 HTML 开局页</p>
          </div>
          <button class="com-close" type="button" aria-label="关闭" @click="appStore.stImportModalOpen = false">✕</button>
        </div>

        <input ref="fileInput" type="file" accept=".png,.json" style="display: none" @change="onPickStFile" />
        <button
          type="button"
          class="st-dropzone"
          :class="{ dragging: stDragging, picked: !!stFile }"
          @click="fileInput?.click()"
          @dragover.prevent="stDragging = true"
          @dragleave="stDragging = false"
          @drop.prevent="onDropStFile"
        >
          <div class="st-drop-ic">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" width="26" height="26">
              <path d="M12 16V4m0 0-4 4m4-4 4 4" stroke-linecap="round" stroke-linejoin="round" />
              <path d="M4 16.5V18a2.5 2.5 0 0 0 2.5 2.5h11A2.5 2.5 0 0 0 20 18v-1.5" stroke-linecap="round" />
            </svg>
          </div>
          <b class="st-drop-title">{{ stFile ? stFile.name : '拖拽或点击选择 .png / .json 文件' }}</b>
          <span class="st-drop-sub">
            {{ stFile ? `文件大小 ${(stFile.size / 1024).toFixed(1)} KB · 点击可重新选择` : '导入后自动解析角色设定、开场白与角色立绘封面' }}
          </span>
        </button>

        <div class="com-modal-foot">
          <button class="com-btn-ghost" type="button" @click="appStore.stImportModalOpen = false">取消</button>
          <button class="com-btn-primary" type="button" :disabled="stBusy || !stFile" @click="uploadStCard">
            {{ stBusy ? '正在解析导入…' : '开始导入角色卡' }}
          </button>
        </div>
      </div>
    </div>

    <MembershipDialog v-if="appStore.proModalOpen && appStore.user" />

    <!-- 4. Commercial Stardust Wallet Ledger Modal -->
    <div v-if="appStore.ledgerModalOpen" class="xm-modal-mask" @click.self="appStore.ledgerModalOpen = false">
      <div class="xm-modal-box xm-com-modal ledger-modal">
        <div class="com-modal-head">
          <div>
            <h2>星尘消费与充值流水</h2>
            <p>每一笔算力消耗、签到奖励与充值到账清晰可查</p>
          </div>
          <button class="com-close" type="button" aria-label="关闭" @click="appStore.ledgerModalOpen = false">✕</button>
        </div>

        <div class="ledger-summary">
          <div class="ledger-stat">
            <span>当前余额</span>
            <strong>{{ stardust.toLocaleString() }}</strong>
          </div>
          <div class="ledger-stat">
            <span>近期获得</span>
            <strong class="pos">+{{ ledgerTotals.totalIn.toFixed(0) }}</strong>
          </div>
          <div class="ledger-stat">
            <span>近期消耗</span>
            <strong class="neg">-{{ ledgerTotals.totalOut.toFixed(0) }}</strong>
          </div>
        </div>

        <div class="ledger-bar">
          <div class="ledger-seg">
            <button :class="{ on: ledgerFilter === 'all' }" @click="ledgerFilter = 'all'">全部</button>
            <button :class="{ on: ledgerFilter === 'in' }" @click="ledgerFilter = 'in'">收入</button>
            <button :class="{ on: ledgerFilter === 'out' }" @click="ledgerFilter = 'out'">支出</button>
          </div>
          <button class="pro-sub-link" type="button" @click="appStore.ledgerModalOpen = false; appStore.proModalOpen = true">
            会员与余额 →
          </button>
        </div>

        <div v-if="ledgerLoading" class="ledger-empty">正在加载流水记录…</div>
        <div v-else-if="filteredLedger.length" class="ledger-list">
          <div v-for="it in filteredLedger" :key="it.id" class="ledger-row">
            <div class="ledger-ic" :class="getEntryMeta(it.entry_type).kind">
              <span v-if="getEntryMeta(it.entry_type).kind === 'checkin'">✦</span>
              <span v-else-if="getEntryMeta(it.entry_type).kind === 'cg'">◈</span>
              <span v-else-if="getEntryMeta(it.entry_type).kind === 'order'">＋</span>
              <span v-else-if="getEntryMeta(it.entry_type).kind === 'pro'">♛</span>
              <span v-else>◌</span>
            </div>
            <div class="ledger-info">
              <b>{{ getEntryMeta(it.entry_type).label }}</b>
              <small>{{ formatTime(it.created_at) }} · {{ getEntryMeta(it.entry_type).desc }}</small>
            </div>
            <div class="ledger-amt">
              <strong :class="Number(it.delta_stardust ?? it.delta ?? 0) >= 0 ? 'pos' : 'neg'">
                {{ Number(it.delta_stardust ?? it.delta ?? 0) >= 0 ? '+' : '' }}{{ Number(it.delta_stardust ?? it.delta ?? 0).toFixed(2) }}
              </strong>
              <small>余额 {{ Number(it.balance_after ?? 0).toFixed(2) }}</small>
            </div>
          </div>
        </div>
        <div v-else class="ledger-empty">当前筛选条件下暂无账单流水</div>
      </div>
    </div>

    <!-- Global Toast (moves below topbar in immersive chat/stage to avoid blocking input) -->
    <div id="toast" :class="{ 'toast-top': isTopToast }" v-show="appStore.toastVisible">{{ appStore.toastMsg }}</div>
  </Teleport>
</template>
