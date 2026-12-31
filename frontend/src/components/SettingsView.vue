<template>
  <div class="page">
    <div class="settings-grid" v-if="form">
      <!-- DeepSeek Harness -->
      <div class="panel">
        <div class="section-title">DeepSeek Harness（dsh）配置</div>
        <div class="form-col">
          <div class="field">
            <label>DeepSeek API Key</label>
            <input
              v-model="form.harness.api_key"
              class="input"
              type="password"
              :placeholder="form.harness.has_api_key ? `已配置（${form.harness.api_key_masked}），留空保持不变` : '一般留空即可（lark-headless 使用本机 dsh 已保存的账号登录）'"
              autocomplete="off"
            />
            <span class="desc">默认 profile 为 lark-headless，使用本机 dsh 已保存的账号授权，无需填写 API Key；仅当改用官方 headless profile 时才需要填写（以 DEEPSEEK_API_KEY 传给 dsh）</span>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Profile</label>
              <input v-model="form.harness.profile" class="input" placeholder="lark-headless" />
            </div>
            <div class="field">
              <label>超时（秒）</label>
              <input v-model.number="form.harness.timeout" class="input" type="number" min="30" max="3600" />
            </div>
            <div class="field">
              <label>权限模式 permission-mode</label>
              <select v-model="form.harness.permission_mode" class="select">
                <option value="workspace-write">workspace-write（可在工作目录内读写）</option>
                <option value="read-only">read-only（仅只读）</option>
              </select>
            </div>
            <div class="field">
              <label>审批策略 approval-policy</label>
              <select v-model="form.harness.approval_policy" class="select">
                <option value="never">never（非交互，拒绝需要人工审批的调用）</option>
                <option value="ask">ask</option>
              </select>
            </div>
          </div>
          <div class="field">
            <label>dsh 路径（可选）</label>
            <input v-model="form.harness.dsh_path" class="input" placeholder="留空自动查找已安装的 deepseek harness（dsh）" />
          </div>
          <div class="small muted">
            生成草稿时会把最近 20 条聊天记录、触发消息、工作目录和提示词交给 dsh headless，由它检索代码/查库并返回最终业务回复。
          </div>
          <div class="row">
            <button class="btn" :disabled="testing" @click="testHarness">{{ testing ? '测试中…（约 10 秒）' : '保存并测试 Harness 连接' }}</button>
            <span v-if="testText" class="small" :style="{ color: testResultOk ? 'var(--green)' : 'var(--red)' }">{{ testText }}</span>
          </div>
        </div>
      </div>

      <!-- 监听与提醒 -->
      <div class="panel">
        <div class="section-title">监听与提醒</div>
        <div class="form-col">
          <div class="form-grid">
            <div class="field">
              <label>轮询间隔（秒）</label>
              <input v-model.number="form.poll_interval" class="input" type="number" min="5" max="300" />
            </div>
            <div class="field">
              <label>启动时回溯（分钟）</label>
              <input v-model.number="form.catchup_minutes" class="input" type="number" min="0" max="1440" />
            </div>
          </div>
          <div class="field">
            <label>提醒范围</label>
            <select v-model="form.notify_scope" class="select">
              <option value="all">所有开启会话里别人发的消息都提醒</option>
              <option value="mention_or_p2p">仅单聊，或群里 @我 的消息</option>
            </select>
          </div>
          <label class="checkbox-row">
            <input v-model="form.notifications_enabled" type="checkbox" />
            启用消息提醒（关闭后只记录消息不发提醒）
          </label>
          <label class="checkbox-row">
            <input v-model="form.windows_notifications_enabled" type="checkbox" />
            同时弹出 Windows 系统通知（后台也能醒目提醒）
          </label>
          <div class="field">
            <label>lark-cli 路径（可选）</label>
            <input v-model="form.lark_cli_path" class="input" placeholder="留空自动查找已安装的 lark-cli" />
          </div>
        </div>
      </div>

      <!-- 自动介入回复 -->
      <div class="panel">
        <div class="section-title">自动介入回复（下班后 / 请假期间）</div>
        <div class="form-col">
          <label class="checkbox-row">
            <input v-model="form.auto_reply.enabled" type="checkbox" />
            开启自动介入回复（开启后，下班时段或请假期间抓到私聊 / @我 的消息会自动生成回复并直接发送）
          </label>
          <div class="form-grid">
            <div class="field">
              <label>下班开始时间（时）</label>
              <input v-model.number="form.auto_reply.start_hour" class="input" type="number" min="0" max="23" />
              <span class="desc">例如 18 表示 18:00 以后</span>
            </div>
            <div class="field">
              <label>次日上班时间（时）</label>
              <input v-model.number="form.auto_reply.end_hour" class="input" type="number" min="0" max="23" />
              <span class="desc">例如 9 表示到次日 09:00 前（与开始时间相同表示不启用夜间时段）</span>
            </div>
          </div>
          <div class="field">
            <label>请假 / 节假日日期（当天全天自动生效）</label>
            <div v-for="(r, idx) in form.auto_reply.leave_ranges" :key="idx" class="item-row">
              <input v-model="r.start" class="input" type="date" />
              <span class="small muted">至</span>
              <input v-model="r.end" class="input" type="date" />
              <input v-model="r.note" class="input" placeholder="备注（如元旦请假）" />
              <button class="btn btn-sm btn-danger" @click="removeLeave(idx)">删除</button>
            </div>
            <div>
              <button class="btn btn-sm" @click="addLeave">+ 添加请假日期</button>
            </div>
            <span class="desc">说明：仅对私聊或 @我 的消息自动介入；自动回复会在收件箱标记为已回复，并弹 Windows 通知告知结果。</span>
          </div>
          <div v-if="autoState" class="small" :style="{ color: autoState.active ? 'var(--green)' : 'var(--text-2)' }">
            当前状态：{{ autoState.enabled ? (autoState.active ? `自动介入生效中（${autoState.reason}）` : '已开启，当前不在下班/请假时段') : '已关闭' }}
          </div>
        </div>
      </div>

      <!-- 默认提示词 -->
      <div class="panel wide">
        <div class="section-title">默认提示词（生成回复草稿时预填，可在每次介入时修改）</div>
        <textarea v-model="form.default_prompt" class="textarea" rows="3"></textarea>
      </div>

      <!-- 工作目录 -->
      <div class="panel wide">
        <div class="section-title">工作目录（检索业务代码的范围）</div>
        <div v-for="(w, idx) in form.workdirs" :key="idx" class="item-row">
          <input v-model="w.id" class="input id" placeholder="标识" />
          <input v-model="w.name" class="input" placeholder="显示名称，如 EU 自研模块" />
          <input v-model="w.path" class="input" placeholder="绝对路径，如 d:\Projects\odoo17.0\Eu-Tenways" />
          <label class="row small" style="white-space: nowrap; cursor: pointer">
            <input type="radio" name="default-workdir" :value="w.id" v-model="form.default_workdir_id" />默认
          </label>
          <button class="btn btn-sm btn-danger" @click="removeItem('workdirs', idx)">删除</button>
        </div>
        <button class="btn btn-sm" @click="addWorkdir">+ 添加工作目录</button>
      </div>

      <!-- 数据库 -->
      <div class="panel wide">
        <div class="section-title">数据库数据源（只读查询，基于 odoo.conf 的数据库连接）</div>
        <div v-for="(d, idx) in form.databases" :key="idx" class="item-row">
          <input v-model="d.id" class="input id" placeholder="标识" />
          <input v-model="d.name" class="input" placeholder="显示名称，如 EU (odoo.conf)" />
          <input v-model="d.conf_path" class="input" placeholder="odoo.conf 绝对路径，如 d:\Projects\odoo17.0\odoo.conf" />
          <label class="row small" style="white-space: nowrap; cursor: pointer">
            <input type="radio" name="default-database" :value="d.id" v-model="form.default_database_id" />默认
          </label>
          <button class="btn btn-sm btn-danger" @click="removeItem('databases', idx)">删除</button>
        </div>
        <button class="btn btn-sm" @click="addDatabase">+ 添加数据源</button>
        <div class="small muted mt8">说明：解析 odoo.conf 得到数据库连接，仅在提示词中授权只读 SELECT 查询，并设置 PG* 环境变量供 dsh 调用。</div>
      </div>

      <div class="wide save-bar">
        <button class="btn btn-primary" :disabled="saving" @click="save(false)">{{ saving ? '保存中…' : '保存设置' }}</button>
        <button class="btn" :disabled="saving" @click="load">放弃修改</button>
        <span class="small muted">保存后立即生效，轮询间隔和提醒规则无需重启服务</span>
      </div>
    </div>
    <div v-else class="empty">正在加载设置…</div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps({
  settings: { type: Object, default: null },
  status: { type: Object, default: null },
})
const emit = defineEmits(['saved', 'toast'])

const form = ref(null)
const saving = ref(false)
const testing = ref(false)
const testText = ref('')
const testResultOk = ref(true)
const autoState = computed(() => props.status?.auto_reply || null)
let seq = 1

function normalize(data) {
  const h = data.harness || {}
  return {
    harness: {
      api_key: '',
      has_api_key: !!h.has_api_key,
      api_key_masked: h.api_key_masked || '',
      profile: h.profile || 'lark-headless',
      permission_mode: h.permission_mode || 'workspace-write',
      approval_policy: h.approval_policy || 'never',
      timeout: h.timeout ?? 900,
      dsh_path: h.dsh_path || '',
    },
    poll_interval: data.poll_interval ?? 15,
    catchup_minutes: data.catchup_minutes ?? 0,
    notify_scope: data.notify_scope || 'all',
    notifications_enabled: data.notifications_enabled !== false,
    windows_notifications_enabled: data.windows_notifications_enabled !== false,
    lark_cli_path: data.lark_cli_path || '',
    default_prompt: data.default_prompt || '',
    default_workdir_id: data.default_workdir_id || '',
    workdirs: (data.workdirs || []).map((w) => ({ ...w })),
    databases: (data.databases || []).map((d) => ({ ...d })),
    default_database_id: data.default_database_id || 'none',
    auto_reply: {
      enabled: !!data.auto_reply?.enabled,
      start_hour: data.auto_reply?.start_hour ?? 18,
      end_hour: data.auto_reply?.end_hour ?? 9,
      leave_ranges: (data.auto_reply?.leave_ranges || []).map((r) => ({
        start: r.start || '',
        end: r.end || r.start || '',
        note: r.note || '',
      })),
    },
  }
}

async function load() {
  try {
    const data = await api('/settings')
    form.value = reactive(normalize(data))
  } catch (e) {
    emit('toast', e.message, 'error')
  }
}

function addWorkdir() {
  form.value.workdirs.push({ id: `dir${Date.now()}${seq++}`, name: '', path: '' })
}
function addDatabase() {
  form.value.databases.push({ id: `db${Date.now()}${seq++}`, name: '', conf_path: '' })
}
function addLeave() {
  const today = new Date()
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
  const list = form.value.auto_reply.leave_ranges
  list.push({ start: iso, end: iso, note: '' })
}
function removeLeave(idx) {
  form.value.auto_reply.leave_ranges.splice(idx, 1)
}
function removeItem(key, idx) {
  const removed = form.value[key].splice(idx, 1)[0]
  if (key === 'workdirs' && form.value.default_workdir_id === removed.id) {
    form.value.default_workdir_id = form.value.workdirs[0]?.id || ''
  }
  if (key === 'databases' && form.value.default_database_id === removed.id) {
    form.value.default_database_id = form.value.databases[0]?.id || 'none'
  }
}

function buildPayload() {
  const f = form.value
  return {
    harness: {
      profile: f.harness.profile.trim() || 'lark-headless',
      permission_mode: f.harness.permission_mode,
      approval_policy: f.harness.approval_policy,
      timeout: Number(f.harness.timeout),
      dsh_path: f.harness.dsh_path.trim(),
      ...(f.harness.api_key.trim() ? { api_key: f.harness.api_key.trim() } : {}),
    },
    poll_interval: Number(f.poll_interval),
    catchup_minutes: Number(f.catchup_minutes),
    notify_scope: f.notify_scope,
    notifications_enabled: f.notifications_enabled,
    windows_notifications_enabled: f.windows_notifications_enabled,
    lark_cli_path: f.lark_cli_path.trim(),
    default_prompt: f.default_prompt,
    default_workdir_id: f.default_workdir_id,
    workdirs: f.workdirs.filter((w) => (w.path || '').trim()),
    databases: f.databases.filter((d) => (d.conf_path || '').trim()),
    default_database_id: f.default_database_id === 'none' ? '' : f.default_database_id,
    auto_reply: {
      enabled: !!f.auto_reply.enabled,
      start_hour: Number(f.auto_reply.start_hour),
      end_hour: Number(f.auto_reply.end_hour),
      leave_ranges: (f.auto_reply.leave_ranges || []).filter((r) => r.start && r.end),
    },
  }
}

async function save(silent = false) {
  saving.value = true
  try {
    const saved = await api('/settings', { method: 'PUT', body: buildPayload() })
    form.value = reactive(normalize(saved))
    emit('saved', saved)
    if (!silent) emit('toast', '设置已保存', 'success')
    return true
  } catch (e) {
    emit('toast', '保存失败：' + e.message, 'error')
    return false
  } finally {
    saving.value = false
  }
}

async function testHarness() {
  testing.value = true
  testText.value = ''
  try {
    const ok = await save(true)
    if (!ok) return
    const res = await api('/harness/test', { method: 'POST', body: { workdir_id: form.value.default_workdir_id } })
    testResultOk.value = true
    testText.value = `连接成功：${res.reply || res.model}`
    emit('toast', 'DeepSeek Harness 连接成功', 'success')
  } catch (e) {
    testResultOk.value = false
    testText.value = e.message
    emit('toast', 'DeepSeek Harness 连接失败：' + e.message, 'error')
  } finally {
    testing.value = false
  }
}

watch(
  () => props.settings,
  (val) => {
    if (val && !form.value) form.value = reactive(normalize(val))
  },
  { immediate: true }
)
onMounted(() => {
  if (!form.value) load()
})
</script>
