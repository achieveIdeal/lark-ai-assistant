<template>
  <div class="app">
    <header class="topbar">
      <div class="brand"><span class="brand-dot"></span>Lark 回复助手</div>
      <nav class="tabs">
        <button class="tab" :class="{ active: tab === 'inbox' }" @click="tab = 'inbox'">
          收件箱
          <span v-if="pendingCount > 0" class="count">{{ pendingCount }}</span>
        </button>
        <button class="tab" :class="{ active: tab === 'chats' }" @click="tab = 'chats'">会话监听</button>
        <button class="tab" :class="{ active: tab === 'settings' }" @click="tab = 'settings'">设置</button>
      </nav>
      <div class="top-right">
        <span v-if="status?.auto_reply?.enabled" class="pill" :title="autoReplyTitle">
          <span class="dot" :class="status.auto_reply.active ? '' : 'warn'"></span>
          {{ status.auto_reply.active ? '自动介入中' : '自动介入待命' }}
        </span>
        <span class="pill" :title="pollerTitle">
          <span class="dot" :class="pollerDot"></span>
          {{ identityText }}
        </span>
        <button v-if="notifyPerm !== 'granted'" class="top-btn" @click="requestNotify">开启浏览器通知</button>
        <button class="top-btn" :disabled="polling" @click="pollNow">{{ polling ? '检查中…' : '立即检查' }}</button>
      </div>
    </header>

    <div v-if="status && !status.harness_configured" class="banner">
      <span>
        {{ status.harness && !status.harness.dsh_available ? '未找到 DeepSeek Harness（dsh）命令：' + (status.harness.dsh_error || '') : 'DeepSeek Harness 尚未就绪，请检查设置。' }}
      </span>
      <button class="link" @click="tab = 'settings'">去设置</button>
    </div>
    <div v-if="status && status.identity && status.identity.error" class="banner">
      <span>Lark 身份不可用：{{ status.identity.error }}。请检查 lark-cli 登录状态。</span>
    </div>
    <div v-else-if="status && status.poller && status.poller.last_error" class="banner">
      <span>后台轮询异常：{{ status.poller.last_error }}</span>
    </div>

    <main class="main">
      <InboxView
        v-if="tab === 'inbox'"
        :settings="settings"
        :status="status"
        :refresh-key="refreshKey"
        :focus-message-id="focusMessageId"
        @updated="onChildUpdated"
        @toast="pushToast"
        @go-settings="tab = 'settings'"
      />
      <ChatsView v-else-if="tab === 'chats'" @toast="pushToast" @changed="onChildUpdated" />
      <SettingsView v-else :settings="settings" :status="status" @saved="onSettingsSaved" @toast="pushToast" />
    </main>

    <div class="toast-wrap">
      <div
        v-for="t in toasts"
        :key="t.id"
        class="toast"
        :class="t.kind"
        @click="removeToast(t.id)"
      >{{ t.text }}</div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { api } from './api'
import InboxView from './components/InboxView.vue'
import ChatsView from './components/ChatsView.vue'
import SettingsView from './components/SettingsView.vue'

const tab = ref('inbox')
const status = ref(null)
const settings = ref(null)
const refreshKey = ref(0)
const focusMessageId = ref('')
const toasts = ref([])
const polling = ref(false)
const notifyPerm = ref(typeof Notification !== 'undefined' ? Notification.permission : 'denied')

let statusTimer = null
let toastSeq = 1
let es = null
let blinkTimer = null
const baseTitle = 'Lark 回复助手'

function stopTitleBlink() {
  if (blinkTimer) {
    clearInterval(blinkTimer)
    blinkTimer = null
  }
  document.title = baseTitle
}
function startTitleBlink(sender) {
  if (blinkTimer) clearInterval(blinkTimer)
  let on = false
  document.title = `【新消息】${sender} - ${baseTitle}`
  blinkTimer = setInterval(() => {
    on = !on
    document.title = on ? `【新消息】${sender} - ${baseTitle}` : `（新消息）${baseTitle}`
  }, 800)
}

const pendingCount = computed(() => status.value?.counts?.pending || 0)
const identityText = computed(() => {
  const id = status.value?.identity
  if (!id) return '连接中…'
  if (id.error) return 'Lark 未连接'
  return id.userName ? `${id.userName}` : 'Lark 用户'
})
const pollerDot = computed(() => {
  if (!status.value) return 'warn'
  if (!status.value.poller?.running) return 'off'
  if (status.value.poller?.last_error) return 'warn'
  return ''
})
const pollerTitle = computed(() => {
  const p = status.value?.poller
  if (!p) return ''
  return `监听中：${p.running ? '运行中' : '未运行'}；最近检查：${p.last_poll_at || '尚未检查'}`
})
const autoReplyTitle = computed(() => {
  const a = status.value?.auto_reply
  if (!a) return ''
  if (a.active) return `自动介入生效中：${a.reason || ''}（${a.start_hour}:00 - 次日 ${a.end_hour}:00）`
  return `自动介入已开启但当前未生效（${a.start_hour}:00 - 次日 ${a.end_hour}:00）`
})

function pushToast(text, kind = '') {
  const id = toastSeq++
  toasts.value.push({ id, text, kind })
  setTimeout(() => removeToast(id), 5000)
}
function removeToast(id) {
  toasts.value = toasts.value.filter((t) => t.id !== id)
}

async function loadStatus() {
  try {
    status.value = await api('/status')
  } catch (e) {
    // 后端暂时不可达时保留状态，不刷错误
  }
}
async function loadSettings() {
  try {
    settings.value = await api('/settings')
  } catch (e) {
    pushToast(e.message, 'error')
  }
}

function playBeep() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!Ctx) return
    const ctx = new Ctx()
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.type = 'sine'
    osc.frequency.value = 880
    osc.connect(gain)
    gain.connect(ctx.destination)
    gain.gain.setValueAtTime(0.0001, ctx.currentTime)
    gain.gain.exponentialRampToValueAtTime(0.15, ctx.currentTime + 0.02)
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.35)
    osc.start()
    osc.stop(ctx.currentTime + 0.4)
    setTimeout(() => { try { ctx.close() } catch (e) {} }, 900)
  } catch (e) {}
}

function notifyNewMessage(msg) {
  const sender = msg.sender_name || '有人'
  const chat = msg.display_chat_name || msg.chat_name || (msg.chat_type === 'p2p' ? '单聊' : '群聊')
  const preview = (msg.content || '').replace(/\s+/g, ' ').slice(0, 80)
  pushToast(`${sender}（${chat}）：${preview}`, 'warn')
  playBeep()
  if (typeof document !== 'undefined' && (document.hidden || !document.hasFocus())) {
    startTitleBlink(sender)
  }
  if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
    try {
      const n = new Notification(`${sender} · ${chat}`, { body: preview, tag: msg.message_id })
      n.onclick = () => {
        window.focus()
        tab.value = 'inbox'
        focusMessageId.value = msg.message_id
        refreshKey.value++
        n.close()
      }
    } catch (e) {}
  }
}

async function requestNotify() {
  if (typeof Notification === 'undefined') {
    pushToast('当前浏览器不支持桌面通知', 'warn')
    return
  }
  const perm = await Notification.requestPermission()
  notifyPerm.value = perm
  if (perm === 'granted') pushToast('已开启浏览器通知', 'success')
}

async function pollNow() {
  polling.value = true
  try {
    const res = await api('/poll-now', { method: 'POST' })
    pushToast(`检查完成：拉取 ${res.fetched} 条，新待处理 ${res.new} 条`, 'success')
    await loadStatus()
    refreshKey.value++
  } catch (e) {
    pushToast(e.message, 'error')
  } finally {
    polling.value = false
  }
}

function onChildUpdated() {
  loadStatus()
}
function onSettingsSaved(saved) {
  if (saved) settings.value = saved
  loadStatus()
}

function connectSSE() {
  if (es) es.close()
  es = new EventSource('/api/events')
  es.onmessage = (evt) => {
    let payload
    try {
      payload = JSON.parse(evt.data)
    } catch (e) {
      return
    }
    const { event, data } = payload || {}
    if (event === 'new_message') {
      focusMessageId.value = ''
      refreshKey.value++
      notifyNewMessage(data || {})
      loadStatus()
    } else if (event === 'auto_replied') {
      refreshKey.value++
      loadStatus()
      const d = data || {}
      const preview = (d.text || '').replace(/\s+/g, ' ').slice(0, 60)
      pushToast(`已自动回复 ${d.sender_name || '对方'}（${d.display_chat_name || ''}）：${preview}`, 'success')
    } else if (event === 'auto_reply_failed') {
      refreshKey.value++
      loadStatus()
      const d = data || {}
      pushToast(`自动回复失败 ${d.sender_name || '对方'}：${d.error || '未知错误'}`, 'error')
    } else if (event === 'inbox_updated' || event === 'chats_updated') {
      refreshKey.value++
      loadStatus()
    }
  }
  es.onerror = () => {
    // EventSource 会自动重连
  }
}

function onVisible() {
  if (!document.hidden) stopTitleBlink()
}

onMounted(async () => {
  await Promise.all([loadStatus(), loadSettings()])
  statusTimer = setInterval(loadStatus, 15000)
  connectSSE()
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener('focus', stopTitleBlink)
})
onBeforeUnmount(() => {
  if (statusTimer) clearInterval(statusTimer)
  if (es) es.close()
  stopTitleBlink()
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('focus', stopTitleBlink)
})
</script>
