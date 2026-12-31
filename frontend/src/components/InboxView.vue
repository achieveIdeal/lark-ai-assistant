<template>
  <div class="inbox">
    <aside class="inbox-list">
      <div class="list-toolbar">
        <div class="filter-tabs">
          <button
            v-for="f in filters"
            :key="f.key"
            class="filter-tab"
            :class="{ active: filterStatus === f.key }"
            @click="setFilter(f.key)"
          >{{ f.label }}</button>
        </div>
        <input v-model="search" class="search-input" placeholder="搜索消息 / 发送人 / 会话…" @input="onSearch" />
      </div>
      <div class="msg-list">
        <div v-if="loading && messages.length === 0" class="empty">加载中…</div>
        <div v-else-if="messages.length === 0" class="empty">{{ emptyText }}</div>
        <div
          v-for="m in messages"
          :key="m.message_id"
          class="msg-card"
          :class="{ active: selected && selected.message_id === m.message_id }"
          @click="selectMessage(m)"
        >
          <div class="avatar">{{ (m.sender_name || '?').slice(0, 1).toUpperCase() }}</div>
          <div class="msg-body">
            <div class="msg-line1">
              <span class="msg-sender">{{ m.sender_name || '未知' }}</span>
              <span class="badge" :class="m.status">{{ statusLabel(m.status) }}</span>
              <span class="msg-time">{{ fmtTime(m.create_time) }}</span>
            </div>
            <div class="msg-line2">{{ m.display_chat_name || m.chat_name || '未命名会话' }}</div>
            <div class="msg-preview">{{ m.content }}</div>
          </div>
        </div>
      </div>
    </aside>

    <section class="inbox-detail">
      <div v-if="!selected" class="detail-empty">
        <div style="font-size: 28px">💬</div>
        <div>从左侧选择一条消息，决定是否需要我介入回复</div>
      </div>
      <MessageDetail
        v-else
        :key="selected.message_id"
        :message="selected"
        :settings="settings"
        :refresh-key="refreshKey"
        @changed="onDetailChanged"
        @toast="(text, kind) => emit('toast', text, kind)"
        @go-settings="emit('go-settings')"
      />
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, fmtTime } from '../api'
import MessageDetail from './MessageDetail.vue'

const props = defineProps({
  settings: { type: Object, default: null },
  status: { type: Object, default: null },
  refreshKey: { type: Number, default: 0 },
  focusMessageId: { type: String, default: '' },
})
const emit = defineEmits(['updated', 'toast', 'go-settings'])

const filters = [
  { key: 'pending', label: '待处理' },
  { key: 'all', label: '全部' },
  { key: 'replied', label: '已回复' },
  { key: 'ignored', label: '已忽略' },
]
const filterStatus = ref('pending')
const search = ref('')
const messages = ref([])
const loading = ref(false)
const selected = ref(null)
let searchTimer = null

const emptyText = computed(() => {
  if (search.value.trim()) return '没有匹配的消息'
  if (filterStatus.value === 'pending') return '暂无待处理消息，新消息会实时提醒'
  return '暂无消息'
})

function statusLabel(s) {
  return { pending: '待处理', replied: '已回复', ignored: '已忽略' }[s] || s
}

async function loadMessages() {
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (filterStatus.value !== 'all') params.set('status', filterStatus.value)
    if (search.value.trim()) params.set('q', search.value.trim())
    params.set('limit', '200')
    const res = await api('/messages?' + params.toString())
    messages.value = res.messages || []
    // 同步已选中的消息（保持详情面板不闪回）
    if (selected.value) {
      const fresh = messages.value.find((m) => m.message_id === selected.value.message_id)
      if (fresh) selected.value = { ...selected.value, ...fresh }
    }
  } catch (e) {
    emit('toast', e.message, 'error')
  } finally {
    loading.value = false
  }
}

function setFilter(key) {
  filterStatus.value = key
  loadMessages()
}

function onSearch() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(loadMessages, 300)
}

function selectMessage(m) {
  selected.value = { ...m }
}

function onDetailChanged(messageId, patch) {
  if (selected.value && selected.value.message_id === messageId && patch) {
    selected.value = { ...selected.value, ...patch }
  }
  loadMessages()
  emit('updated')
}

async function applyFocus(messageId) {
  if (!messageId) return
  try {
    // 在全部消息里找到目标消息
    const res = await api('/messages?limit=200')
    const target = (res.messages || []).find((m) => m.message_id === messageId)
    if (target) {
      if (filterStatus.value === 'pending' && target.status !== 'pending') {
        filterStatus.value = 'all'
        await loadMessages()
      }
      selected.value = { ...target }
    } else {
      await loadMessages()
    }
  } catch (e) {
    // 忽略定位失败
  }
}

watch(
  () => props.refreshKey,
  async () => {
    await loadMessages()
    if (props.focusMessageId) applyFocus(props.focusMessageId)
  }
)
watch(
  () => props.focusMessageId,
  (id) => { if (id) applyFocus(id) }
)

onMounted(async () => {
  await loadMessages()
  if (props.focusMessageId) applyFocus(props.focusMessageId)
})
</script>
