<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api/client'
import { showToast } from '../stores/app'

const props = defineProps<{
  session: any
  refreshKey?: number
}>()

const emit = defineEmits<{
  (e: 'settings-changed', managed: boolean): void
}>()

const loading = ref(false)
const data = ref<any>(null)
const expandedLongIds = ref<Set<string>>(new Set())
const showEras = ref(false)
const showAnchors = ref(false)

// Inline edit state
const editingId = ref<string | null>(null)
const editSummary = ref('')
const editRange = ref('')
const savingId = ref<string | null>(null)

// Manual add state
const addingTier = ref<'short' | 'long' | null>(null)
const newSummary = ref('')
const newRange = ref('')
const addingBusy = ref(false)
const togglingManaged = ref(false)

const managedDelta = computed(() => Boolean(props.session?.managed_memory_delta))
const longRows = computed(() => data.value?.long_rows || [])
const shortRows = computed(() => data.value?.active_short_rows || [])
const warmEras = computed(() => data.value?.warm_eras || [])
const anchors = computed(() => data.value?.immutable_anchors || [])

async function loadTable() {
  if (!props.session?.id) return
  loading.value = true
  try {
    data.value = await api.fetchStoryV3MemoryTable(props.session.id, props.session.active_branch_id)
  } catch (e: any) {
    showToast('加载记忆表失败：' + e.message)
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.session?.id, props.session?.active_branch_id, props.refreshKey],
  () => {
    void loadTable()
  },
)

onMounted(() => {
  void loadTable()
})

function toggleDrilldown(id: string) {
  const next = new Set(expandedLongIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedLongIds.value = next
}

function startEdit(row: any) {
  editingId.value = row.id
  editSummary.value = row.summary_text || ''
  editRange.value = row.turn_range || ''
}

function cancelEdit() {
  editingId.value = null
  editSummary.value = ''
  editRange.value = ''
}

async function saveEdit(rowId: string) {
  if (!props.session?.id || !editSummary.value.trim() || savingId.value) return
  savingId.value = rowId
  try {
    await api.patchStoryV3MemoryRow(props.session.id, rowId, {
      summary_text: editSummary.value.trim(),
      turn_range: editRange.value.trim(),
    })
    editingId.value = null
    showToast('已修正记忆条目（后续不会被 AI 覆盖）')
    await loadTable()
  } catch (e: any) {
    showToast('保存失败：' + e.message)
  } finally {
    savingId.value = null
  }
}

async function removeRow(rowId: string) {
  if (!props.session?.id || savingId.value) return
  savingId.value = rowId
  try {
    await api.deleteStoryV3MemoryRow(props.session.id, rowId)
    showToast('已删除该条记忆')
    await loadTable()
  } catch (e: any) {
    showToast('删除失败：' + e.message)
  } finally {
    savingId.value = null
  }
}

function openAdd(tier: 'short' | 'long') {
  addingTier.value = addingTier.value === tier ? null : tier
  newSummary.value = ''
  newRange.value = ''
}

async function submitAdd() {
  if (!props.session?.id || !addingTier.value || !newSummary.value.trim() || addingBusy.value) return
  addingBusy.value = true
  try {
    await api.addStoryV3MemoryRow(props.session.id, {
      branch_id: props.session.active_branch_id,
      tier: addingTier.value,
      turn_range: newRange.value.trim(),
      summary_text: newSummary.value.trim(),
    })
    addingTier.value = null
    newSummary.value = ''
    newRange.value = ''
    showToast('已手动记录到记忆表')
    await loadTable()
  } catch (e: any) {
    showToast('添加失败：' + e.message)
  } finally {
    addingBusy.value = false
  }
}

async function toggleManagedDelta() {
  if (!props.session?.id || togglingManaged.value) return
  togglingManaged.value = true
  const nextVal = !managedDelta.value
  try {
    await api.patchStoryV3Settings(props.session.id, nextVal)
    emit('settings-changed', nextVal)
    showToast(nextVal ? '已开启增量托管：AI 只写新增行，系统自动拼回全表展示' : '已切换为原卡标准输出模式')
  } catch (e: any) {
    showToast('切换失败：' + e.message)
  } finally {
    togglingManaged.value = false
  }
}
</script>

<template>
  <div class="mem-inspector v3-mem-drawer">
    <!-- Managed Incremental Delta Toggle Card -->
    <div class="v3-mem-banner" :class="{ 'is-rec': data?.recommend_managed_delta && !managedDelta }">
      <div class="v3-mem-banner-top">
        <b>长期记忆增量托管</b>
        <button
          class="v3-mini-btn"
          :class="{ on: managedDelta }"
          :disabled="togglingManaged"
          @click="toggleManagedDelta"
        >
          {{ managedDelta ? '已开启' : '未开启' }}
        </button>
      </div>
      <p class="v3-mem-hint">
        {{
          data?.managed_delta_tip ||
          (managedDelta
            ? 'AI 每轮仅输出新增 1 行，历史长期记忆由系统自动归档并拼回底部状态栏展示。'
            : '冷热分层已自动生效（热区常驻最近 6 条，更早记录按需精准召回）。')
        }}
      </p>
    </div>

    <!-- Short-Term Memory Section -->
    <div class="mem-section">
      <div class="mem-section-head">
        <b>短期记忆</b>
        <div class="v3-head-actions">
          <span class="mem-count">{{ shortRows.length }}</span>
          <button class="v3-link-btn" @click="openAdd('short')">{{ addingTier === 'short' ? '取消' : '+ 补充' }}</button>
        </div>
      </div>

      <div v-if="addingTier === 'short'" class="v3-add-box">
        <input v-model="newRange" class="v3-input" placeholder="轮次（可选，如 第12轮）" />
        <textarea v-model="newSummary" class="v3-textarea" rows="2" placeholder="输入需要记住的关键事件或细节..." />
        <button class="v3-mini-btn on" :disabled="addingBusy || !newSummary.trim()" @click="submitAdd">保存短期记忆</button>
      </div>

      <div v-if="shortRows.length" class="mem-card-list">
        <div v-for="r in shortRows" :key="r.id" class="mem-item-card">
          <div class="mem-item-top">
            <span class="mem-tag tone-info">#{{ r.seq_no }} {{ r.turn_range || '短期' }}</span>
            <span v-if="r.user_edited" class="mem-imp">手动</span>
            <div class="v3-row-ops">
              <button class="v3-op-btn" @click="startEdit(r)">编辑</button>
              <button class="v3-op-btn danger" :disabled="savingId === r.id" @click="removeRow(r.id)">删除</button>
            </div>
          </div>
          <div v-if="editingId === r.id" class="v3-edit-box">
            <input v-model="editRange" class="v3-input" placeholder="轮次标签" />
            <textarea v-model="editSummary" class="v3-textarea" rows="2" />
            <div class="v3-edit-actions">
              <button class="v3-mini-btn on" :disabled="savingId === r.id" @click="saveEdit(r.id)">保存</button>
              <button class="v3-mini-btn" @click="cancelEdit">取消</button>
            </div>
          </div>
          <div v-else class="mem-item-text">{{ r.summary_text }}</div>
        </div>
      </div>
      <p v-else-if="!loading" class="mem-empty">当前短期记忆为空（或已归档进长期记忆）</p>
    </div>

    <!-- Long-Term Memory Section (with Lossless Drill-Down!) -->
    <div class="mem-section">
      <div class="mem-section-head">
        <b>长期记忆</b>
        <div class="v3-head-actions">
          <span class="mem-count">{{ longRows.length }}</span>
          <button class="v3-link-btn" @click="openAdd('long')">{{ addingTier === 'long' ? '取消' : '+ 补充' }}</button>
        </div>
      </div>

      <div v-if="addingTier === 'long'" class="v3-add-box">
        <input v-model="newRange" class="v3-input" placeholder="阶段（可选，如 第1-10轮）" />
        <textarea v-model="newSummary" class="v3-textarea" rows="2" placeholder="输入长期记忆摘要..." />
        <button class="v3-mini-btn on" :disabled="addingBusy || !newSummary.trim()" @click="submitAdd">保存长期记忆</button>
      </div>

      <div v-if="longRows.length" class="mem-card-list">
        <div v-for="r in longRows" :key="r.id" class="mem-item-card">
          <div class="mem-item-top">
            <span :class="['mem-tag', r.is_archived_cold ? 'tone-muted' : 'tone-warm']">
              #{{ r.seq_no }} · {{ r.is_archived_cold ? '冷归档' : '热区' }}
            </span>
            <span v-if="r.turn_range" class="mem-kind">{{ r.turn_range }}</span>
            <span v-if="r.user_edited" class="mem-imp">手动</span>
            <div class="v3-row-ops">
              <button class="v3-op-btn" @click="startEdit(r)">编辑</button>
              <button class="v3-op-btn danger" :disabled="savingId === r.id" @click="removeRow(r.id)">删除</button>
            </div>
          </div>

          <div v-if="editingId === r.id" class="v3-edit-box">
            <input v-model="editRange" class="v3-input" placeholder="轮次标签" />
            <textarea v-model="editSummary" class="v3-textarea" rows="3" />
            <div class="v3-edit-actions">
              <button class="v3-mini-btn on" :disabled="savingId === r.id" @click="saveEdit(r.id)">保存</button>
              <button class="v3-mini-btn" @click="cancelEdit">取消</button>
            </div>
          </div>
          <div v-else class="mem-item-text">{{ r.summary_text }}</div>

          <div v-if="r.drill_down_short_rows?.length" class="v3-drill-wrap">
            <button class="v3-drill-btn" @click="toggleDrilldown(r.id)">
              {{
                expandedLongIds.has(r.id)
                  ? `收起压缩前原稿 (${r.drill_down_short_rows.length}条) ▴`
                  : `展开压缩前短期原稿 (${r.drill_down_short_rows.length}条) ▾`
              }}
            </button>
            <div v-if="expandedLongIds.has(r.id)" class="v3-drill-list">
              <div v-for="c in r.drill_down_short_rows" :key="c.id" class="v3-drill-item">
                <span class="v3-drill-tag">{{ c.turn_range || `第${c.source_turn_index}轮` }}</span>
                <span>{{ c.summary_text }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p v-else-if="!loading" class="mem-empty">尚无归档长期记忆，随着剧情推进会自动同步。</p>
    </div>

    <!-- Warm Era Index & Immutable Anchors -->
    <div v-if="warmEras.length" class="mem-section">
      <div class="mem-section-head">
        <b>早期卷纲目录（温区）</b>
        <button class="v3-link-btn" @click="showEras = !showEras">
          {{ showEras ? '收起' : `展开 (${warmEras.length})` }}
        </button>
      </div>
      <div v-if="showEras" class="mem-card-list">
        <div v-for="e in warmEras" :key="e.id" class="mem-item-card">
          <div class="mem-item-top"><span class="mem-tag tone-muted">{{ e.era_title }}</span></div>
          <div class="mem-item-text">{{ e.index_text }}</div>
        </div>
      </div>
    </div>

    <div v-if="anchors.length" class="mem-section">
      <div class="mem-section-head">
        <b>关键硬事实锚点</b>
        <button class="v3-link-btn" @click="showAnchors = !showAnchors">
          {{ showAnchors ? '收起' : `展开 (${anchors.length})` }}
        </button>
      </div>
      <div v-if="showAnchors" class="mem-card-list">
        <div v-for="(a, idx) in anchors" :key="idx" class="mem-item-card">
          <div class="mem-item-top">
            <span class="mem-tag tone-warm">{{ a.entity }}</span>
            <span v-if="a.first_turn" class="mem-kind">第{{ a.first_turn }}轮</span>
          </div>
          <div class="mem-item-text">{{ a.fact }}</div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.v3-mem-drawer {
  display: grid;
  gap: 14px;
}
.v3-mem-banner {
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.1);
}
.v3-mem-banner.is-rec {
  border-color: rgba(240, 185, 110, 0.55);
  background: rgba(240, 185, 110, 0.08);
}
.v3-mem-banner-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}
.v3-mem-hint {
  margin: 6px 0 0;
  font-size: 12px;
  opacity: 0.78;
  line-height: 1.45;
}
.v3-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.v3-link-btn {
  background: none;
  border: none;
  color: inherit;
  opacity: 0.78;
  font-size: 12px;
  cursor: pointer;
  padding: 2px 4px;
}
.v3-link-btn:hover {
  opacity: 1;
}
.v3-mini-btn {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.18);
  background: rgba(255, 255, 255, 0.06);
  color: inherit;
  font-size: 12px;
  cursor: pointer;
}
.v3-mini-btn.on {
  border-color: rgba(130, 195, 255, 0.65);
  background: rgba(130, 195, 255, 0.18);
}
.v3-row-ops {
  margin-left: auto;
  display: flex;
  gap: 6px;
}
.v3-op-btn {
  background: none;
  border: none;
  color: inherit;
  opacity: 0.62;
  font-size: 11.5px;
  cursor: pointer;
  padding: 0 2px;
}
.v3-op-btn:hover {
  opacity: 1;
}
.v3-op-btn.danger:hover {
  color: #f87171;
}
.v3-add-box,
.v3-edit-box {
  display: grid;
  gap: 6px;
  margin: 6px 0;
}
.v3-input,
.v3-textarea {
  width: 100%;
  box-sizing: border-box;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(0, 0, 0, 0.22);
  color: inherit;
  font-size: 12.5px;
  padding: 6px 8px;
}
.v3-edit-actions {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
}
.v3-drill-wrap {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed rgba(255, 255, 255, 0.1);
}
.v3-drill-btn {
  background: none;
  border: none;
  color: inherit;
  opacity: 0.72;
  font-size: 11.5px;
  cursor: pointer;
  padding: 0;
}
.v3-drill-btn:hover {
  opacity: 1;
}
.v3-drill-list {
  margin-top: 6px;
  display: grid;
  gap: 4px;
  padding-left: 8px;
  border-left: 2px solid rgba(255, 255, 255, 0.14);
}
.v3-drill-item {
  font-size: 12px;
  opacity: 0.85;
  line-height: 1.45;
  display: flex;
  gap: 6px;
}
.v3-drill-tag {
  flex: none;
  opacity: 0.65;
  font-size: 11px;
}
</style>
