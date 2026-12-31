export async function api(path, options = {}) {
  const { method = 'GET', body } = options
  const init = { method, headers: {} }
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch('/api' + path, init)
  } catch (e) {
    throw new Error('无法连接本地服务，请确认后端已启动')
  }
  let data = null
  try {
    data = await res.json()
  } catch (e) {
    data = null
  }
  if (!res.ok) {
    const detail = data && data.detail
    throw new Error(typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `请求失败 (${res.status})`)
  }
  return data
}

export function fmtTime(v) {
  if (!v) return ''
  const s = String(v)
  // "2026-12-31 15:00:00" -> "12-31 15:00"
  if (/^\d{4}-\d{2}-\d{2} /.test(s)) {
    const short = s.slice(5, 16)
    return short
  }
  return s
}

export function chatTypeLabel(type) {
  if (type === 'p2p') return '单聊'
  if (type === 'group') return '群聊'
  if (type === 'topic') return '话题'
  return '会话'
}
