import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { readFileSync, existsSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createHmac, randomBytes } from 'node:crypto'

// Same UTF-8 frame budget in both directions, including JSON metadata.
const frameBytes = 256 * 1024

function encodeRequest(id, op, args) {
  const line = JSON.stringify({ id, op, args }) + '\n'
  let bytes = Buffer.byteLength(line)
  if (bytes <= frameBytes) return line
  if (op !== 'prepare') throw new Error('meal input too large')
  let start = 0
  while (bytes > frameBytes && start < args.messages.length - 1) {
    bytes -= Buffer.byteLength(JSON.stringify(args.messages[start++])) + 1
  }
  if (bytes > frameBytes) throw new Error('meal input too large')
  return JSON.stringify({ id, op, args: { ...args, messages: args.messages.slice(start) } }) + '\n'
}

// Each worker is private to this module instance. No listening socket or QQ API.
export function createWorker(runtime, dataDir) {
  let child, next = 0, onReset
  const pending = new Map()
  const fail = () => {
    const old = child
    child = null
    old?.kill()
    onReset?.()
    for (const p of pending.values()) { clearTimeout(p.timer); p.reject(new Error('meal worker stopped')) }
    pending.clear()
  }
  const start = () => {
    const env = { ...process.env, PYTHONUTF8: '1' }
    // Reuse only provider keys locally. Never copy DSH/personality/private memory.
    const dotenv = join(runtime.root, '.env')
    if (existsSync(dotenv)) {
      for (const line of readFileSync(dotenv, 'utf8').split(/\r?\n/)) {
        const m = /^(AMAP_WEB_KEY|AMAP_API_KEY)\s*=\s*(.*?)\s*$/.exec(line)
        if (m && !env[m[1]]) env[m[1]] = m[2].replace(/^(['"])(.*)\1$/, '$2')
      }
    }
    const proc = spawn(runtime.python, ['-m', 'fairmeet.aurabot_worker', '--root', runtime.root,
      '--data-dir', dataDir], { cwd: runtime.root, env, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] })
    child = proc
    const lines = createInterface({ input: proc.stdout })
    lines.on('line', line => {
      try {
        if (Buffer.byteLength(line) > frameBytes) throw new Error('oversized meal reply')
        const reply = JSON.parse(line)
        const request = pending.get(reply.id)
        if (!request) return
        pending.delete(reply.id)
        clearTimeout(request.timer)
        if (reply.ok) request.resolve(reply.result)
        else {
          const error = new Error('meal request failed')
          const codes = ['unknown_participant', 'invalid_message_time', 'invalid_message', 'missing_change_evidence',
            'invisible_evidence', 'unsupported_constraint', 'turn_expired', 'invalid_action', 'request_rejected']
          error.mealCode = codes.includes(reply.code) ? reply.code : 'request_rejected'
          error.mealSite = /^[\w.]+:\d+$/.test(reply.site || '') ? reply.site : 'unknown'
          request.reject(error)
        }
      } catch { if (child === proc) fail() }
    })
    proc.on('error', () => { if (child === proc) fail() })
    proc.on('exit', () => { if (child === proc) fail() })
    proc.stdin.on('error', () => { if (child === proc) fail() })
  }
  return {
    request(op, args) {
      if (!child) start()
      const id = ++next
      return new Promise((resolve, reject) => {
        const line = encodeRequest(id, op, args)
        const timer = setTimeout(fail, 40000)
        pending.set(id, { resolve, reject, timer })
        child.stdin.write(line)
      })
    },
    onReset(fn) { onReset = fn },
    dispose: fail,
  }
}

function decodeDecision(text) {
  if (typeof text !== 'string' || text.length > 24000) throw new Error('invalid meal decision')
  const cleaned = text.trim().replace(/^```(?:json)?\s*\n?/, '').replace(/\n?```$/, '')
  const value = JSON.parse(cleaned)
  if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error('invalid meal decision')
  return value
}

export function attachMeal(api, worker, identitySecret) {
  const buffers = new Map(), locks = new Map(), seen = new Map()
  const active = new Set()
  worker.onReset?.(() => active.clear())
  const isCommand = msg => /^\s*[/／]吃什么(?:\s|$)/u.test(msg.text)
  const historyLimit = () => Math.max(12, Math.min(500, Math.floor(Number(api.settings().historyLimit) || 500)))
  const stats = { processed: 0, acknowledged: 0, failed: 0 }
  let stopped = false
  const enabled = () => !stopped && api.settings().enabled === true && api.config().enabled === true
  const canSend = chatId => enabled() && !api.core.mutes?.muted(chatId)
  const remember = msg => {
    if (!msg.text?.trim() || !msg.messageId || msg.messageId === '0') return null
    const gid = String(msg.groupId), now = Date.now()
    const sender = 'p_' + createHmac('sha256', identitySecret).update(gid + ':' + String(msg.userId)).digest('hex').slice(0, 16)
    const message = { message_id: String(msg.messageId), sender_id: sender, text: msg.text.slice(0, 2000),
      timestamp: new Date(Number(msg.raw?.time) * 1000 || now).toISOString(), reply_to: msg.replyId ? String(msg.replyId) : null,
      author_role: msg.author_role === 'assistant' ? 'assistant' : 'user' }
    const buffer = (buffers.get(gid) || []).filter(m => now - Date.parse(m.timestamp) <= 7 * 86400000)
    if (!buffer.some(m => m.message_id === message.message_id)) buffer.push(message)
    const limit = historyLimit()
    let bounded = buffer.slice(-limit), chars = bounded.reduce((n, m) => n + m.text.length, 0)
    while (bounded.length > 1 && chars > 24000) chars -= bounded.shift().text.length
    if (!buffers.has(gid) && buffers.size >= 100) buffers.delete(buffers.keys().next().value)
    buffers.set(gid, bounded)
    return message
  }
  api.on('message', msg => {
    if (!enabled() || msg.kind !== 'group' || !canSend(msg.chatId)) return false
    const gid = String(msg.groupId)
    const eventKey = gid + ':' + msg.messageId
    if (seen.has(eventKey)) return true
    // No active meal and no queued start: ordinary chat never enters the worker queue.
    if (!active.has(gid) && !locks.has(gid) && !isCommand(msg)) {
      remember(msg)
      return false
    }
    return enqueue(gid, msg)
  })

  async function handle(msg, trace) {
    if (!canSend(msg.chatId)) return false
    const command = isCommand(msg)
    const eventKey = String(msg.groupId) + ':' + msg.messageId
    if (seen.has(eventKey)) return true
    const gid = String(msg.groupId)
    // Seed from the host gateway on first explicit start. Only this group and
    // only normalized text enter memory; the model still starts with 12 items.
    if (command && !msg.raw?.simulated && !active.has(gid)) {
      const previous = buffers.get(gid) || []
      try {
        const count = historyLimit()
        const history = await api.onebot('get_group_msg_history', { group_id: Number(gid), count }, { timeoutMs: 8000 })
        let items = (history?.messages || []).slice(-count)
        const index = items.findIndex(m => String(m.message_id) === String(msg.messageId))
        items = index >= 0 ? items.slice(0, index) : items.filter(m =>
          Number(m.time) < Number(msg.raw?.time || Math.floor(Date.now() / 1000)))
        buffers.set(gid, [])
        for (const item of items) {
          if (String(item.group_id) !== gid || item.message_type !== 'group' || !Array.isArray(item.message)) continue
          if (await api.core.hub?.titleFilter?.shouldIgnore(item)) continue
          const uid = String(item.user_id ?? item.sender?.user_id ?? '')
          if (!uid) continue
          const text = item.message.filter(s => s.type === 'text').map(s => s.data?.text || '').join('')
          const replyId = item.message.find(s => s.type === 'reply')?.data?.id
          remember({ kind: 'group', groupId: gid, userId: uid, text, messageId: String(item.message_id || ''),
            replyId, raw: { time: item.time }, author_role: uid === String(api.config().botQQ) ? 'assistant' : 'user' })
        }
        const merged = new Map([...(buffers.get(gid) || []), ...previous].map(m => [m.message_id, m]))
        buffers.set(gid, [...merged.values()].sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp)).slice(-count))
      } catch {
        buffers.set(gid, previous)
        api.log.warn('饭局历史读取不可用，使用当前已收集的本群文本')
      }
    }
    const message = remember(msg)
    if (!message) return false
    if (!command && !active.has(gid)) return false
    seen.set(eventKey, true)
    if (seen.size > 5000) seen.delete(seen.keys().next().value)
    const cfg = api.settings()
    // Passing a snapshot while holding the group lock excludes future messages.
    trace.stage = 'prepare'
    let result = await worker.request('prepare', { group_id: gid,
      messages: buffers.get(gid), command,
      history_limit: historyLimit(), memory_enabled: cfg.longTermMemory === true })
    if (!result.handled) {
      if (result.inactive) active.delete(gid)
      return false
    }
    active.add(gid)
    trace.claimed = true
    const deadline = Date.now() + 35000
    while (result.model_input) {
      const remaining = deadline - Date.now()
      if (remaining <= 0) throw new Error('meal decision deadline')
      let timer
      try {
        trace.stage = 'model'
        const text = await Promise.race([
          api.ask({ system: result.system_prompt, text: JSON.stringify(result.model_input), maxTokens: 4000 }),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('meal model timeout')), remaining) }),
        ])
        if (!canSend(msg.chatId)) return true
        trace.stage = 'decode'
        const decision = decodeDecision(text)
        trace.stage = 'advance'
        result = await worker.request('advance', { turn_id: result.turn_id, decision })
      } finally { clearTimeout(timer) }
    }
    if (result.ended) active.delete(gid)
    stats.processed++
    if (!result.handled || !result.text || !canSend(msg.chatId)) return Boolean(result.handled)
    // One exact text item: no second model may reorder the ranked facts.
    trace.stage = 'send'
    const receipt = await api.sendSegments(msg.chatId, [
      { type: 'reply', data: { id: message.message_id } },
      { type: 'text', data: { text: result.text } },
    ], '[饭局]')
    const mid = receipt?.message_id
    if (mid == null || String(mid).startsWith('sim-')) return true
    // Read back through the same gateway. A receipt alone does not prove that a
    // send hook preserved the ranking text/order actually displayed to users.
    trace.stage = 'readback'
    const actual = await api.onebot('get_msg', { message_id: mid }, { timeoutMs: 8000 })
    const text = Array.isArray(actual?.message)
      ? actual.message.filter(s => s.type === 'text').map(s => s.data?.text || '').join('') : null
    if (String(actual?.group_id) !== gid || String(actual?.sender?.user_id) !== String(api.config().botQQ)
        || text !== result.text) {
      api.log.warn('饭局回复未通过本群文本回读校验，排名仍待确认')
      return true
    }
    trace.stage = 'acknowledge'
    await worker.request('acknowledge', { group_id: gid, delivery_id: result.delivery_id,
      message_id: String(mid), text })
    remember({ groupId: gid, userId: api.config().botQQ, messageId: String(mid),
      text, replyId: message.message_id, author_role: 'assistant', raw: { time: actual.time } })
    stats.acknowledged++
    return true
  }
  function enqueue(gid, msg) {
    // Bounded group queues avoid overlapping semantic decisions or double sends.
    const lock = locks.get(gid) || { tail: Promise.resolve(), count: 0 }
    if (lock.count >= 20 || (!locks.has(gid) && locks.size >= 100)) {
      api.log.warn('饭局消息队列已满，本条由饭局入口静默接管')
      return true
    }
    lock.count++
    locks.set(gid, lock)
    const trace = { stage: 'receive' }
    const run = lock.tail.then(() => handle(msg, trace)).catch(async error => {
      stats.failed++
      stats.lastFailure = { stage: trace.stage, code: error.mealCode || 'operation_failed' }
      if (error.mealSite) stats.lastFailure.site = error.mealSite
      api.log.warn(`饭局本轮未完成（${stats.lastFailure.stage}/${stats.lastFailure.code}），未自动重试；已送达结果保留`)
      // A pre-send failure needs a visible answer. Once a send was attempted,
      // its outcome may be unknown: never send another reply or retry it.
      if ((trace.claimed || isCommand(msg))
          && ['prepare', 'model', 'decode', 'advance'].includes(trace.stage) && canSend(msg.chatId)) {
        try {
          await api.sendSegments(msg.chatId, [
            { type: 'reply', data: { id: String(msg.messageId) } },
            { type: 'text', data: { text: '这轮没处理好，可以再说一次刚才的要求，我接着看喵。' } },
          ], '[饭局]')
        } catch { api.log.warn('饭局失败提示未确认送达，未重试') }
      }
      return true
    })
    lock.tail = run.then(() => {
      lock.count--
      if (!lock.count) locks.delete(gid)
    })
    return run
  }
  api.route('/status', () => ({ ok: true, ...stats, bufferedGroups: buffers.size, queuedGroups: locks.size }))
  api.onDispose(() => { stopped = true; worker.dispose(); buffers.clear(); active.clear(); seen.clear() })
  return { stats }
}

export default {
  id: 'fairmeet-meal', name: '饭局', api: 1, version: '0.1.0',
  description: '用 /吃什么 开启本群饭局，之后自然续聊、比较商圈和选店。',
  defaults: { enabled: true, historyLimit: 500, longTermMemory: false },
  settings: [
    { key: 'enabled', label: '启用饭局', type: 'switch' },
    { key: 'historyLimit', label: '本群历史条数上限（内存，最长7天）', type: 'number', min: 12, max: 500 },
    { key: 'longTermMemory', label: '启用本人明确授权的长期偏好', type: 'switch' },
  ],
  setup(api) {
    const runtime = JSON.parse(readFileSync(join(api.dir, 'runtime.json'), 'utf8').replace(/^\uFEFF/, ''))
    const secretPath = api.dataDir('identity.key')
    if (!existsSync(secretPath)) writeFileSync(secretPath, randomBytes(32), { flag: 'wx' })
    const secret = readFileSync(secretPath)
    return attachMeal(api, createWorker(runtime, api.dataDir()), secret)
  },
}
