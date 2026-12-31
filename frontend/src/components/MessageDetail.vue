<template>
  <div class="detail-card">
    <div class="detail-header">
      <div>
        <div class="detail-title">
          {{ chatName }}
          <span class="badge type">{{ chatTypeLabel(chatType) }}</span>
        </div>
        <div class="detail-sub">
          发送人：{{ message.sender_name || '未知' }} · {{ message.create_time }}
        </div>
      </div>
      <div class="detail-actions">
        <span class="badge" :class="localStatus">{{ statusLabel(localStatus) }}</span>
        <template v-if="localStatus === 'pending'">
          <button class="btn btn-primary" :disabled="generating" @click="intervene">需要我介入</button>
          <button class="btn" :disabled="busy" @click="setStatus('ignored')">忽略</button>
        </template>
        <template v-else-if="localStatus === 'ignored'">
          <button class="btn" :disabled="busy" @click="setStatus('pending')">恢复待处理</button>
        </template>
        <template v-else-if="localStatus === 'replied'">
          <button class="btn" :disabled="busy" @click="setStatus('pending')">重新打开</button>
        </template>
      </div>
    </div>

    <div class="panel">
      <div class="panel-title">对方的消息</div>
      <div class="trigger-msg">{{ message.content }}</div>
    </div>

    <div class="panel">
      <div class="panel-title">
        最近聊天记录（用于分析上下文）
        <span class="hint">最多 20 条</span>
        <button class="btn btn-sm btn-ghost" style="margin-left: auto" :disabled="contextLoading" @click="loadContext(true)">
          {{ contextLoading ? '刷新中…' : '刷新' }}
        </button>
      </div>
      <div v-if="contextError" class="muted small">历史记录拉取失败：{{ contextError }}（不影响生成草稿时重新获取）</div>
      <div v-if="contextLoading && contextMessages.length === 0" class="empty">正在读取最近消息…</div>
      <div v-else-if="contextMessages.length === 0" class="empty">暂无历史记录</div>
      <div v-else ref="bubbleBox" class="bubble-list">
        <div
          v-for="h in contextMessages"
          :key="h.message_id"
          class="bubble"
          :class="{ self: h.is_self, trigger: h.is_trigger }"
        >
          <div class="bubble-meta">
            <span>{{ h.is_self ? '我' : (h.sender_name || '未知') }}</span>
            <span>{{ fmtTime(h.create_time) }}</span>
            <span v-if="h.is_trigger" style="color:#b45309;font-weight:600">触发消息</span>
          </div>
          <div class="bubble-text">{{ h.content }}</div>
        </div>
      </div>
    </div>

    <div v-if="showComposer" class="panel">
      <div class="panel-title">生成回复草稿</div>
      <div class="form-col">
        <div class="form-grid">
          <div class="field">
            <label>工作目录 <span class="desc">检索业务代码的范围</span></label>
            <select v-model="form.workdir_id" class="select">
              <option v-for="w in workdirs" :key="w.id" :value="w.id">{{ w.name || w.path }} — {{ w.path }}</option>
            </select>
            <div v-if="workdirs.length === 0" class="small" style="color: var(--red)">
              未配置工作目录，请先到 <button class="btn btn-sm" @click="emit('go-settings')">设置</button> 添加
            </div>
          </div>
          <div class="field">
            <label>数据库 <span class="desc">只读查询（仅 SELECT）</span></label>
            <select v-model="form.database_id" class="select">
              <option value="none">不查询数据库（仅检索代码）</option>
              <option v-for="d in databases" :key="d.id" :value="d.id">{{ d.name }}</option>
            </select>
          </div>
        </div>
        <div class="field">
          <label>提示词 <span class="desc">告诉我要基于什么来回复、需要注意什么</span></label>
          <textarea v-model="form.prompt" class="textarea" rows="4" placeholder="例如：帮我确认下这个需求的实现逻辑，基于业务语言回复，不要提代码"></textarea>
        </div>
        <label class="checkbox-row">
          <input v-model="form.allow_code" type="checkbox" />
          允许回复中使用代码 / 技术细节（默认关闭，回复只讲业务语言）
        </label>
        <div class="row">
          <button
            class="btn btn-primary"
            :disabled="generating || workdirs.length === 0 || !form.prompt.trim()"
            @click="generate"
          >
            <span v-if="generating" class="spinner"></span>
            {{ generating ? `DeepSeek Harness 分析中… ${elapsed}s` : (currentDraft ? '重新生成草稿' : '生成回复草稿') }}
          </button>
          <span v-if="generating" class="small muted">已把最近 20 条聊天记录、工作目录和提示词交给 DeepSeek Harness，通常需要 1-3 分钟</span>
        </div>
        <div v-if="generating" class="loading-box">
          <span class="spinner"></span>
          DeepSeek Harness 正在阅读聊天记录、理解关键问题，并在所选工作目录中检索分析{{ form.database_id !== 'none' ? '（含只读查库）' : '' }}，请稍候…
        </div>
      </div>
    </div>

    <div v-if="currentDraft" class="panel">
      <div class="panel-title">
        {{ currentDraft.sent_at ? '已发送的回复' : '回复草稿（可编辑）' }}
        <span class="hint" v-if="currentDraft.workdir">目录：{{ shortPath(currentDraft.workdir) }}</span>
      </div>
      <textarea v-model="draftText" class="draft-text" :readonly="!!currentDraft.sent_at" placeholder="回复内容…"></textarea>
      <div v-if="!currentDraft.sent_at" class="small muted mt8">
        提示：回复里直接写 @姓名（如 @Toby Yang）即可，发送时系统会自动转换成真实的 @ 提醒；只有当前会话成员能被 @ 到。
      </div>
      <div class="draft-footer">
        <span class="meta">
          模型：{{ currentDraft.llm_model || '-' }} · {{ currentDraft.sent_at ? `发送于 ${fmtTime(currentDraft.sent_at)}` : '请检查内容后发送，将以你的 Lark 身份回复对方' }}
        </span>
        <template v-if="!currentDraft.sent_at">
          <button class="btn" :disabled="sending || generating" @click="generate">重新生成</button>
          <button class="btn btn-green" :disabled="sending || !draftText.trim()" @click="sendDraft">
            {{ sending ? '发送中…' : '确认并发送回复' }}
          </button>
        </template>
      </div>
      <details v-if="currentDraft.trace && currentDraft.trace.length" class="trace">
        <summary>查看检索过程（{{ currentDraft.trace.length }} 步）</summary>
        <div v-for="(t, i) in currentDraft.trace" :key="i" class="trace-item">
          <div class="trace-head">
            <span class="badge">{{ toolLabel(t.tool) }}</span>
            <strong>{{ t.tool }}</strong>
            <span class="muted">{{ t.duration_ms }} ms</span>
          </div>
          <div class="trace-args">{{ JSON.stringify(t.args) }}</div>
          <pre class="trace-result">{{ t.result_preview }}</pre>
        </div>
      </details>
      <div v-if="drafts.length > 1" class="mt8 small muted">
        历史草稿：{{ drafts.length }} 份
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api, chatTypeLabel, fmtTime } from '../api'

const props = defineProps({
  message: { type: Object, required: true },
  settings: { type: Object, default: null },
  refreshKey: { type: Number, default: 0 },
})
const emit = defineEmits(['changed', 'toast', 'go-settings'])

const localStatus = ref(props.message.status || 'pending')
const contextMessages = ref([])
const contextLoading = ref(false)
const contextError = ref('')
const bubbleBox = ref(null)
const showComposer = ref(false)

const workdirs = computed(() => props.settings?.workdirs || [])
const databases = computed(() => props.settings?.databases || [])
const chatName = computed(
  () => props.message.display_chat_name || props.message.chat_name || (chatType.value === 'p2p' ? '单聊' : '未命名会话')
)
const chatType = computed(() => props.message.chat_type || '')

const form = reactive({
  workdir_id: '',
  database_id: '',
  prompt: '',
  allow_code: false,
})

// 设置可能晚于详情组件加载完成
watch(
  () => props.settings,
  (s) => {
    if (!s) return
    if (!form.workdir_id) form.workdir_id = s.default_workdir_id || (s.workdirs && s.workdirs[0] ? s.workdirs[0].id : '')
    if (!form.database_id) form.database_id = s.default_database_id || 'none'
    if (!form.prompt) form.prompt = s.default_prompt || ''
  },
  { immediate: true }
)

const generating = ref(false)
const elapsed = ref(0)
const sending = ref(false)
const busy = ref(false)
let elapsedTimer = null

const drafts = ref([])
const currentDraft = ref(null)
const draftText = ref('')

function statusLabel(s) {
  return { pending: '待处理', replied: '已回复', ignored: '已忽略' }[s] || s
}
function shortPath(p) {
  if (!p) return ''
  const parts = p.replace(/\//g, '\\').split('\\')
  return parts.length > 2 ? '…\\' + parts.slice(-2).join('\\') : p
}
function toolLabel(name) {
  const map = {
    search_code: '检索代码',
    read_file: '读取文件',
    list_dir: '目录',
    find_files: '查找文件',
    sql_query: '查库',
    shell: '执行命令',
    bash: '执行命令',
    read: '读取文件',
    grep: '搜索',
    glob: '查找文件',
    ls: '列目录',
    web_search: '联网搜索',
    web_fetch: '读取网页',
  }
  return map[name] || '工具'
}

async function loadContext(refresh = false) {
  contextLoading.value = true
  contextError.value = ''
  try {
    const res = await api(`/messages/${props.message.message_id}/context?limit=20&refresh=${refresh ? 'true' : 'false'}`)
    contextMessages.value = res.messages || []
    if (res.error) contextError.value = res.error
    await nextTick()
    if (bubbleBox.value) bubbleBox.value.scrollTop = bubbleBox.value.scrollHeight
  } catch (e) {
    contextError.value = e.message
  } finally {
    contextLoading.value = false
  }
}

async function loadDrafts() {
  try {
    const res = await api(`/messages/${props.message.message_id}/drafts`)
    drafts.value = res.drafts || []
    if (drafts.value.length > 0) {
      currentDraft.value = drafts.value[0]
      draftText.value = drafts.value[0].text || ''
      showComposer.value = true
      if (drafts.value[0].sent_at) localStatus.value = 'replied'
    }
  } catch (e) {
    // 忽略草稿加载失败
  }
}

function intervene() {
  showComposer.value = true
  if (!form.workdir_id && workdirs.value.length) form.workdir_id = workdirs.value[0].id
  // 点击「需要我介入」后立即把最近聊天记录和提示词交给 DeepSeek Harness 分析
  generate()
}

async function setStatus(status) {
  busy.value = true
  try {
    await api(`/messages/${props.message.message_id}`, { method: 'PATCH', body: { status } })
    localStatus.value = status
    emit('changed', props.message.message_id, { status })
    emit('toast', status === 'ignored' ? '已忽略该消息' : '已恢复为待处理', 'success')
  } catch (e) {
    emit('toast', e.message, 'error')
  } finally {
    busy.value = false
  }
}

async function generate() {
  if (generating.value) return
  if (!form.prompt.trim()) {
    emit('toast', '请填写提示词', 'warn')
    return
  }
  generating.value = true
  showComposer.value = true
  elapsed.value = 0
  elapsedTimer = setInterval(() => elapsed.value++, 1000)
  try {
    const payload = {
      workdir_id: form.workdir_id,
      prompt: form.prompt,
      database_id: form.database_id,
      allow_db: form.database_id !== 'none',
      allow_code: form.allow_code,
    }
    const draft = await api(`/messages/${props.message.message_id}/draft`, { method: 'POST', body: payload })
    currentDraft.value = draft
    draftText.value = draft.text || ''
    drafts.value = [draft, ...drafts.value]
    emit('toast', '回复草稿已生成，请检查后发送', 'success')
  } catch (e) {
    emit('toast', '生成失败：' + e.message, 'error')
  } finally {
    generating.value = false
    clearInterval(elapsedTimer)
  }
}

async function sendDraft() {
  if (!currentDraft.value || sending.value) return
  const text = draftText.value.trim()
  if (!text) {
    emit('toast', '回复内容为空', 'warn')
    return
  }
  sending.value = true
  try {
    const res = await api(`/drafts/${currentDraft.value.id}/send`, { method: 'POST', body: { text } })
    currentDraft.value = { ...currentDraft.value, text, sent_at: new Date().toISOString() }
    localStatus.value = 'replied'
    const mentions = res.mentions || []
    const unresolved = res.unresolved_mentions || []
    const suffix = mentions.length ? `（已 @ ${mentions.map((m) => m.name).join('、')}）` : ''
    emit('toast', `已用你的 Lark 身份发送回复${suffix}`, 'success')
    if (unresolved.length) {
      emit('toast', `这些 @ 未能匹配到会话成员，发送后是纯文本：${unresolved.map((n) => '@' + n).join('、')}`, 'warn')
    }
    emit('changed', props.message.message_id, { status: 'replied' })
  } catch (e) {
    emit('toast', '发送失败：' + e.message, 'error')
  } finally {
    sending.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadContext(false), loadDrafts()])
})
onBeforeUnmount(() => {
  if (elapsedTimer) clearInterval(elapsedTimer)
})
</script>
