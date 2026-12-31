<template>
  <div class="page">
    <div class="chats-toolbar">
      <strong style="font-size: 16px">会话监听</strong>
      <span class="muted small">开启的会话里，别人发的新消息会提醒你；关闭的会话不提醒</span>
      <div class="grow"></div>
      <input v-model="keyword" class="search-input" placeholder="搜索会话名称…" />
      <select v-model="typeFilter" class="select" style="width: 120px">
        <option value="all">全部类型</option>
        <option value="p2p">单聊</option>
        <option value="group">群聊</option>
      </select>
      <button class="btn btn-sm" :disabled="syncing" @click="sync">{{ syncing ? '同步中…' : '同步会话列表' }}</button>
      <button class="btn btn-sm" :disabled="bulkBusy" @click="bulk(true)">全部开启</button>
      <button class="btn btn-sm" :disabled="bulkBusy" @click="bulk(false)">全部关闭</button>
    </div>

    <div class="table-wrap">
      <table class="chat-table">
        <thead>
          <tr>
            <th style="width: 38%">会话</th>
            <th style="width: 12%">类型</th>
            <th style="width: 22%">最近消息时间</th>
            <th style="width: 14%">监听</th>
            <th style="width: 14%">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="filtered.length === 0">
            <td colspan="5"><div class="empty">没有会话数据，点击「同步会话列表」拉取 Lark 会话</div></td>
          </tr>
          <tr v-for="c in filtered" :key="c.chat_id">
            <td>
              <div class="chat-name">{{ c.name || '（未命名会话）' }}</div>
              <div class="chat-id">{{ c.chat_id }}</div>
            </td>
            <td><span class="badge type">{{ chatTypeLabel(c.chat_type) }}</span></td>
            <td>{{ c.last_message_at || '-' }}</td>
            <td>
              <label class="switch">
                <input type="checkbox" :checked="!!c.enabled" @change="toggle(c, $event.target.checked)" />
                <span class="slider"></span>
              </label>
            </td>
            <td>
              <button class="btn btn-sm" :disabled="updatingId === c.chat_id" @click="toggle(c, !c.enabled)">
                {{ c.enabled ? '关闭监听' : '开启监听' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, chatTypeLabel } from '../api'

const emit = defineEmits(['toast', 'changed'])

const chats = ref([])
const keyword = ref('')
const typeFilter = ref('all')
const syncing = ref(false)
const bulkBusy = ref(false)
const updatingId = ref('')

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return chats.value
    .filter((c) => {
      if (typeFilter.value !== 'all') {
        if (typeFilter.value === 'p2p' && c.chat_type !== 'p2p') return false
        if (typeFilter.value === 'group' && c.chat_type === 'p2p') return false
      }
      if (!kw) return true
      return (c.name || '').toLowerCase().includes(kw) || (c.chat_id || '').toLowerCase().includes(kw)
    })
    .slice()
    .sort((a, b) => (b.enabled ? 1 : 0) - (a.enabled ? 1 : 0) || (b.last_message_at || '').localeCompare(a.last_message_at || ''))
})

async function load() {
  try {
    const res = await api('/chats')
    chats.value = res.chats || []
  } catch (e) {
    emit('toast', e.message, 'error')
  }
}

async function sync() {
  syncing.value = true
  try {
    const res = await api('/chats/sync', { method: 'POST' })
    emit('toast', `已同步 ${res.count} 个会话`, 'success')
    await load()
    emit('changed')
  } catch (e) {
    emit('toast', '同步失败：' + e.message, 'error')
  } finally {
    syncing.value = false
  }
}

async function toggle(chat, enabled) {
  updatingId.value = chat.chat_id
  try {
    await api(`/chats/${chat.chat_id}`, { method: 'PUT', body: { enabled } })
    chat.enabled = enabled ? 1 : 0
    emit('toast', `${chat.name || '会话'}已${enabled ? '开启' : '关闭'}监听`, 'success')
    emit('changed')
  } catch (e) {
    emit('toast', e.message, 'error')
    await load()
  } finally {
    updatingId.value = ''
  }
}

async function bulk(enabled) {
  bulkBusy.value = true
  try {
    const res = await api('/chats/bulk', { method: 'POST', body: { enabled } })
    emit('toast', `已${enabled ? '开启' : '关闭'} ${res.updated} 个会话的监听`, 'success')
    await load()
    emit('changed')
  } catch (e) {
    emit('toast', e.message, 'error')
  } finally {
    bulkBusy.value = false
  }
}

onMounted(load)
</script>
