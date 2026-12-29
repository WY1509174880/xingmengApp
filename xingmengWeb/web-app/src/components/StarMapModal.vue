<script setup lang="ts">
import { computed, ref } from 'vue'
import { api } from '../api/client'
import { appStore, showToast } from '../stores/app'

const props = defineProps<{
  show: boolean
  session: any
  card: any
  starmap: any
  turns: any[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'switched', branchId: string): void
}>()

const forkName = ref('')
const showForkForm = ref(false)
const busy = ref(false)

const W = 860

const palette = computed(() => {
  if (appStore.theme === 'sakura') {
    return {
      active: '#db4b7c',
      root: '#d97746',
      branch: '#b08398',
      textActive: '#361525',
      textDim: '#6f485a',
      turnLabel: '#8d6275',
      nodeStroke: '#ffffff',
    }
  }
  if (appStore.theme === 'light') {
    return {
      active: '#0284c7',
      root: '#d97706',
      branch: '#64748b',
      textActive: '#0f172a',
      textDim: '#475569',
      turnLabel: '#64748b',
      nodeStroke: '#ffffff',
    }
  }
  return {
    active: '#83dfff',
    root: '#ffdca8',
    branch: '#7b8fb8',
    textActive: '#ffffff',
    textDim: '#c6d4ee',
    turnLabel: '#9eb2d4',
    nodeStroke: '#0a1024',
  }
})

const nodes = computed(() => {
  const branches: any[] = props.starmap?.branches || []
  if (!branches.length) return []
  const maxTurns = Math.max(4, ...branches.map((b) => Number(b.turn_count ?? 0)))
  const xFor = (turn: number) => 84 + Math.min(1, turn / maxTurns) * (W - 190)
  const rowGap = branches.length > 3 ? 64 : 84

  return branches.map((b, idx) => {
    const turnCount = Number(b.turn_count ?? 0)
    const forkTurn = Number(b.fork_turn_index || 0)
    const y = 72 + idx * rowGap
    const startX = b.parent_branch_id ? xFor(forkTurn || 1) : 64
    const endX = Math.max(startX + 96, xFor(turnCount))
    return { b, idx, turnCount, forkTurn, y, startX, endX, isRoot: !b.parent_branch_id }
  })
})

const svgHeight = computed(() => Math.max(260, 96 + nodes.value.length * (nodes.value.length > 3 ? 64 : 84)))

function parentY(parentId: string | null) {
  if (!parentId) return 72
  const found = nodes.value.find((n) => n.b.id === parentId)
  return found ? found.y : 72
}

async function activate(branchId: string) {
  if (!props.session || branchId === props.session.active_branch_id) return
  try {
    await api.activateBranch(props.session.id, branchId)
    emit('switched', branchId)
    emit('close')
    showToast('已切换星轨分支')
  } catch (e: any) {
    showToast('切换分支失败：' + e.message)
  }
}

async function createFork() {
  const lastTurn = props.turns[props.turns.length - 1]
  if (!props.session || !lastTurn) return showToast('当前暂无可分叉的回合')
  const name = forkName.value.trim() || `分支 · 第 ${lastTurn.turn_index || props.turns.length} 条`
  busy.value = true
  try {
    const br = await api.forkBranch(props.session.id, name, lastTurn.id)
    await api.activateBranch(props.session.id, br.id)
    forkName.value = ''
    showForkForm.value = false
    emit('switched', br.id)
    emit('close')
    showToast(`已创建并切换至平行分支《${name}》`)
  } catch (e: any) {
    showToast('创建分支失败：' + e.message)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="xm-modal-mask" @click.self="emit('close')">
      <div class="xm-modal-box wide-dlg" style="width: min(940px, 94vw)">
        <div class="flex dialoghead">
          <h2>{{ card?.title || session?.title || '星梦' }} · 星轨分叉图</h2>
          <button class="circle push" @click="emit('close')">✕</button>
        </div>

        <div class="starmap-modal" style="width: 100%">
          <div class="flex" style="margin-bottom: 10px; gap: 10px; flex-wrap: wrap">
            <div class="starmap-legend">
              <span><i :style="{ background: palette.active }"></i>当前星轨</span>
              <span><i :style="{ background: palette.root }"></i>主线轨道</span>
              <span><i :style="{ background: palette.branch }"></i>平行分支</span>
            </div>
            <div class="push flex" style="gap: 8px">
              <button class="cta" @click="showForkForm = !showForkForm">
                ＋ 从当前第 {{ turns.length }} 条分叉新线
              </button>
            </div>
          </div>

          <div
            v-if="showForkForm"
            class="flex"
            style="
              gap: 8px;
              margin-bottom: 12px;
              padding: 10px 12px;
              border-radius: 12px;
              border: 1px solid var(--line);
              background: rgba(131, 223, 255, 0.06);
            "
          >
            <input v-model="forkName" placeholder="输入新分支名称，例如：摊牌借款 · 冷战线" style="flex: 1" />
            <button class="cta" :disabled="busy" @click="createFork">{{ busy ? '创建中…' : '确认分叉' }}</button>
            <button class="soft" @click="showForkForm = false">取消</button>
          </div>

          <div class="starmap-canvas">
            <svg class="starmap-svg" :viewBox="`0 0 ${W} ${svgHeight}`">
              <g v-for="n in nodes" :key="n.b.id">
                <path
                  v-if="n.b.parent_branch_id"
                  :d="`M ${n.startX} ${parentY(n.b.parent_branch_id)} C ${n.startX} ${(parentY(n.b.parent_branch_id) + n.y) / 2}, ${n.startX + 26} ${n.y}, ${n.startX + 56} ${n.y}`"
                  fill="none"
                  :stroke="n.b.id === session?.active_branch_id ? palette.active : palette.branch"
                  stroke-width="2.2"
                  stroke-dasharray="4 4"
                  opacity="0.82"
                />
                <line
                  :x1="n.b.parent_branch_id ? n.startX + 56 : n.startX"
                  :y1="n.y"
                  :x2="n.endX"
                  :y2="n.y"
                  :stroke="n.b.id === session?.active_branch_id ? palette.active : n.isRoot ? palette.root : palette.branch"
                  :stroke-width="n.b.id === session?.active_branch_id ? 3.2 : 2.2"
                  :opacity="n.b.id === session?.active_branch_id ? 1 : 0.72"
                  stroke-linecap="round"
                />
                <g class="starmap-node" @click="activate(n.b.id)">
                  <circle
                    :cx="n.b.parent_branch_id ? n.startX + 56 : n.startX"
                    :cy="n.y"
                    r="5"
                    :fill="n.b.id === session?.active_branch_id ? palette.active : n.isRoot ? palette.root : palette.branch"
                    opacity="0.78"
                  />
                  <circle
                    :cx="n.endX"
                    :cy="n.y"
                    :r="n.b.id === session?.active_branch_id ? 16 : 11"
                    :fill="n.b.id === session?.active_branch_id ? palette.active : n.isRoot ? palette.root : palette.branch"
                    opacity="0.2"
                  />
                  <circle
                    class="core"
                    :cx="n.endX"
                    :cy="n.y"
                    :r="n.b.id === session?.active_branch_id ? 8 : 6.5"
                    :fill="n.b.id === session?.active_branch_id ? palette.active : n.isRoot ? palette.root : palette.branch"
                    :stroke="palette.nodeStroke"
                    stroke-width="2"
                  />
                  <text
                    :x="n.b.parent_branch_id ? n.startX + 56 : n.startX"
                    :y="n.y - 14"
                    :fill="n.b.id === session?.active_branch_id ? palette.textActive : palette.textDim"
                    font-size="13"
                    :font-weight="n.b.id === session?.active_branch_id ? '700' : '500'"
                  >
                    {{ n.b.name }} {{ n.b.id === session?.active_branch_id ? '（当前）' : '' }}
                  </text>
                  <text :x="n.endX + 14" :y="n.y + 4" :fill="palette.turnLabel" font-size="12">第 {{ n.turnCount }} 条</text>
                </g>
              </g>
            </svg>
          </div>

          <div class="starmap-list">
            <div
              v-for="n in nodes"
              :key="n.b.id"
              :class="['starmap-card', n.b.id === session?.active_branch_id ? 'cur' : '']"
            >
              <div>
                <b>{{ n.b.name }}</b>
                <small>{{ n.isRoot ? '主线开局' : `从第 ${n.forkTurn || 1} 条分叉` }} · {{ n.turnCount }} 条</small>
              </div>
              <div class="flex">
                <span v-if="n.b.id === session?.active_branch_id" class="rate-pill">当前</span>
                <button v-else class="soft" @click="activate(n.b.id)">切换</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
