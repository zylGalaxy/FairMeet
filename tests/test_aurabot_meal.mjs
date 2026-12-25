import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { attachMeal, createWorker } from '../scripts/aurabot-meal/index.mjs'

function fixture({ outcome = { handled: true, text: '1. 商圈甲\n2. 商圈乙', delivery_id: 'delivery' },
  rewrite = false, dryRun = false, wrongGroup = false, wrongSender = false, modelError = false,
  prepareResult } = {}) {
  const listeners = {}, calls = [], sent = [], logs = [], disposers = []
  const cfg = { enabled: true, botQQ: 'bot' }, settings = { enabled: true, historyLimit: 500 }
  const worker = {
    onReset(fn) { this.reset = fn },
    async request(op, args) {
      calls.push({ op, args })
      if (op === 'prepare') return prepareResult || { handled: true, turn_id: 'turn', model_input: { messages: args.messages }, system_prompt: 'meal' }
      if (op === 'advance') return outcome
      return { acknowledged: true }
    },
    dispose() { calls.push({ op: 'dispose' }) },
  }
  const api = {
    config: () => cfg, settings: () => settings,
    core: { mutes: { muted: () => false } },
    on: (event, fn) => { listeners[event] = fn }, route() {}, onDispose: fn => disposers.push(fn),
    log: { warn: text => logs.push(text) },
    async ask() { if (modelError) throw new Error('private model failure'); return JSON.stringify({ action: 'RESPOND' }) },
    async sendSegments(chatId, segments) {
      sent.push({ chatId, segments })
      return dryRun ? null : { message_id: 91 }
    },
    async onebot(action, args) {
      if (action === 'get_group_msg_history') return { messages: [] }
      assert.equal(action, 'get_msg')
      return { group_id: wrongGroup ? 'other' : 'g', sender: { user_id: wrongSender ? 'stranger' : 'bot' },
        message: [{ type: 'text', data: { text: rewrite ? '2. 商圈乙\n1. 商圈甲' : outcome.text } }] }
    },
  }
  const module = attachMeal(api, worker, 'unit-test-identity-secret')
  const msg = (mid = '1', text = '/吃什么') => ({ kind: 'group', groupId: 'g', chatId: 'group:g', userId: 'raw-qq', messageId: mid, text })
  return { listeners, calls, sent, logs, disposers, msg, module, api, settings, cfg, worker }
}

test('one message has one sender path; readback acknowledges exact text', async () => {
  const f = fixture()
  assert.equal(await f.listeners.message(f.msg()), true)
  assert.deepEqual(f.calls.map(c => c.op), ['prepare', 'advance', 'acknowledge'])
  assert.equal(f.sent.length, 1)
  assert.equal(f.sent[0].segments[1].data.text, '1. 商圈甲\n2. 商圈乙')
  assert.notEqual(f.calls[0].args.messages[0].sender_id, 'raw-qq')
  assert.equal(f.module.stats.acknowledged, 1)
})

for (const [name, changes] of Object.entries({ rewritten: { rewrite: true },
  dryRun: { dryRun: true }, crossGroup: { wrongGroup: true }, wrongSender: { wrongSender: true } })) {
  test(`${name}: never acknowledge uncertain delivery`, async () => {
    const f = fixture(changes)
    assert.equal(await f.listeners.message(f.msg()), true)
    assert.equal(f.calls.filter(c => c.op === 'acknowledge').length, 0)
  })
}

test('unrelated turn returns control to ordinary chat without sending', async () => {
  const f = fixture({ outcome: { handled: false } })
  assert.equal(await f.listeners.message(f.msg()), false)
  assert.equal(f.sent.length, 0)
})

test('idle ordinary message supplies history without running model', async () => {
  const f = fixture()
  const burst = await Promise.all(Array.from({ length: 25 }, (_, i) => f.listeners.message(f.msg(String(i + 1), '周五吃饭吗'))))
  assert.ok(burst.every(r => r === false))
  assert.equal(f.calls.length, 0)
  await f.listeners.message(f.msg('26'))
  assert.equal(f.calls[0].args.messages.length, 26)
})

test('duplicate inbound event cannot send twice', async () => {
  const f = fixture()
  await Promise.all([f.listeners.message(f.msg()), f.listeners.message(f.msg())])
  assert.equal(f.sent.length, 1)
  assert.equal(f.calls.filter(c => c.op === 'prepare').length, 1)
})

test('group queue holds decision and ack before the next message', async () => {
  const f = fixture()
  await Promise.all([f.listeners.message(f.msg('1')), f.listeners.message(f.msg('2', '我也来'))])
  assert.deepEqual(f.calls.map(c => c.op), ['prepare', 'advance', 'acknowledge', 'prepare', 'advance', 'acknowledge'])
  assert.deepEqual(f.calls[0].args.messages.map(m => m.message_id), ['1'])
  assert.deepEqual(f.calls[3].args.messages.map(m => m.message_id), ['1', '91', '2'])
  assert.equal(f.calls[3].args.messages[1].author_role, 'assistant')
})

test('model failure sends one sanitized explanation without retrying the operation', async () => {
  const f = fixture({ modelError: true })
  assert.equal(await f.listeners.message(f.msg()), true)
  assert.equal(f.sent.length, 1)
  assert.ok(!JSON.stringify(f.sent).includes('private model failure'))
  assert.equal(f.calls.filter(c => c.op === 'advance').length, 0)
  assert.equal(f.module.stats.failed, 1)
  assert.deepEqual(f.module.stats.lastFailure, { stage: 'model', code: 'operation_failed' })
  assert.ok(!f.logs.join('').includes('private model failure'))
})

test('module disable, host disable, private messages, and dispose block the path', async () => {
  const f = fixture()
  f.settings.enabled = false
  assert.equal(await f.listeners.message(f.msg()), false)
  f.settings.enabled = true
  f.cfg.enabled = false
  assert.equal(await f.listeners.message(f.msg()), false)
  f.cfg.enabled = true
  assert.equal(await f.listeners.message({ ...f.msg(), kind: 'private' }), false)
  f.disposers[0]()
  assert.equal(await f.listeners.message(f.msg()), false)
  assert.equal(f.calls.filter(c => c.op === 'prepare').length, 0)
})

test('real stdio worker starts, returns isolated prompt, and advances without any provider calls', async () => {
  const root = resolve(import.meta.dirname, '..')
  const dir = mkdtempSync(join(tmpdir(), 'fairmeet-meal-'))
  const worker = createWorker({ root, python: join(root, '.venv', 'Scripts', 'python.exe') }, dir)
  try {
    const prepared = await worker.request('prepare', { group_id: 'synthetic-group', command: true,
      messages: [{ message_id: 'm1', sender_id: 'p_a', text: '/吃什么', timestamp: new Date().toISOString() }] })
    assert.equal(prepared.handled, true)
    assert.equal(prepared.model_input.messages.length, 1)
    assert.ok(!JSON.stringify(prepared.model_input).includes('synthetic-group'))
    const reply = await worker.request('advance', { turn_id: prepared.turn_id,
      decision: { action: 'RESPOND', reply_text: '你们从哪儿走喵？' } })
    assert.equal(reply.text, '你们从哪儿走喵？')
  } finally {
    worker.dispose()
    rmSync(dir, { recursive: true, force: true })
  }
})

test('first command seeds this group text and quote metadata, excluding cross-group and future items', async () => {
  const f = fixture()
  const stamp = Math.floor(Date.now() / 1000)
  const item = (id, gid, user, text) => ({ message_id: id, group_id: gid, message_type: 'group',
    user_id: user, time: stamp - 1, message: [{ type: 'reply', data: { id: 'quoted' } }, { type: 'text', data: { text } }] })
  const normal = f.api.onebot
  f.api.core.hub = { titleFilter: { shouldIgnore: async item => item.user_id === 'ignored-bot' } }
  f.api.onebot = async (action, args) => action === 'get_group_msg_history' ? { messages: [
    item('old1', 'g', 'raw-other', '我从莘庄走'), item('foreign', 'other', 'private', '其他群秘密'),
    item('ignored', 'g', 'ignored-bot', '宿主忽略的消息'),
    item('old2', 'g', 'bot', '先看看商圈'), item('1', 'g', 'raw-qq', '/吃什么'),
    item('future', 'g', 'raw-other', '后到的话'),
  ] } : normal(action, args)
  await f.listeners.message(f.msg())
  const messages = f.calls[0].args.messages
  assert.deepEqual(messages.map(m => m.message_id), ['old1', 'old2', '1'])
  assert.equal(messages[1].author_role, 'assistant')
  assert.equal(messages[0].reply_to, 'quoted')
  assert.ok(!JSON.stringify(messages).includes('其他群秘密'))
})

test('muting during a model call prevents the pending reply from being sent', async () => {
  const f = fixture()
  let muted = false
  f.api.core.mutes.muted = () => muted
  f.api.ask = async () => { muted = true; return '{"action":"RESPOND"}' }
  assert.equal(await f.listeners.message(f.msg()), true)
  assert.equal(f.sent.length, 0)
  assert.equal(f.calls.filter(c => c.op === 'advance').length, 0)
})

for (const stage of ['send', 'readback', 'acknowledge']) {
  test(`${stage} failure never sends a second answer`, async () => {
    const f = fixture()
    if (stage === 'send') f.api.sendSegments = async (...args) => {
      f.sent.push(args); throw new Error('unknown delivery')
    }
    if (stage === 'readback') {
      const normal = f.api.onebot
      f.api.onebot = async (op, args) => {
        if (op === 'get_msg') throw new Error('readback unavailable')
        return normal(op, args)
      }
    }
    if (stage === 'acknowledge') {
      const normal = f.worker.request
      f.worker.request = async (op, args) => {
        if (op === 'acknowledge') throw new Error('ack unavailable')
        return normal(op, args)
      }
    }
    await f.listeners.message(f.msg())
    assert.equal(f.sent.length, 1)
    assert.equal(f.module.stats.failed, 1)
  })
}

for (const stage of ['decode', 'advance']) {
  test(`${stage} failure gives one explanation and duplicate event does not repeat it`, async () => {
    const f = fixture()
    if (stage === 'decode') f.api.ask = async () => 'invalid JSON'
    else {
      const normal = f.worker.request
      f.worker.request = async (op, args) => {
        if (op === 'advance') throw new Error('invalid constraints')
        return normal(op, args)
      }
    }
    await f.listeners.message(f.msg())
    await f.listeners.message(f.msg())
    assert.equal(f.sent.length, 1)
    assert.equal(f.module.stats.lastFailure.stage, stage)
  })
}

test('prepare failure during ordinary chat does not emit a meal error reply', async () => {
  const f = fixture()
  f.worker.request = async () => { throw new Error('worker stopped') }
  await f.listeners.message(f.msg('1', '今晚打游戏'))
  assert.equal(f.sent.length, 0)
})

test('acknowledged clarification is visible before a short user answer', async () => {
  const f = fixture({ outcome: { handled: true, text: '人均预算多少喵？', delivery_id: 'question' } })
  await f.listeners.message(f.msg())
  await f.listeners.message(f.msg('2', '150'))
  const messages = f.calls.filter(c => c.op === 'prepare')[1].args.messages
  assert.deepEqual(messages.map(m => m.text), ['/吃什么', '人均预算多少喵？', '150'])
  assert.equal(messages[1].author_role, 'assistant')
  assert.equal(messages[1].reply_to, '1')
})

for (const changes of [{ dryRun: true }, { rewrite: true }, { wrongGroup: true }, { wrongSender: true }]) {
  test(`unverified reply is not added to assistant history ${JSON.stringify(changes)}`, async () => {
    const f = fixture(changes)
    await f.listeners.message(f.msg())
    await f.listeners.message(f.msg('2', '150'))
    const messages = f.calls.filter(c => c.op === 'prepare')[1].args.messages
    assert.ok(messages.every(m => m.author_role === 'user'))
  })
}

test('500 Chinese messages page through real stdio, retaining the trigger', async () => {
  const root = resolve(import.meta.dirname, '..')
  const dir = mkdtempSync(join(tmpdir(), 'fairmeet-paging-'))
  const worker = createWorker({ root, python: join(root, '.venv', 'Scripts', 'python.exe') }, dir)
  try {
    const messages = Array.from({ length: 500 }, (_, i) => ({
      message_id: String(1000000000 + i), sender_id: 'p_0123456789abcdef', text: '中'.repeat(48),
      timestamp: new Date().toISOString(), reply_to: null, author_role: 'user',
    }))
    let result = await worker.request('prepare', { group_id: 'synthetic', command: true, messages })
    const sizes = []
    for (;;) {
      sizes.push(result.model_input.messages.length)
      assert.equal(result.model_input.messages.at(-1).message_id, messages.at(-1).message_id)
      if (!result.model_input.more_history_available) break
      result = await worker.request('advance', { turn_id: result.turn_id, decision: { action: 'READ_MORE' } })
    }
    assert.deepEqual(sizes, [12, 62, 112, 162, 212, 262, 312, 362, 412, 462, 500])
  } finally {
    worker.dispose()
    rmSync(dir, { recursive: true, force: true })
  }
})

test('END and worker reset release ordinary chat, IGNORE keeps an active meal', async () => {
  for (const end of [true, false]) {
    const f = fixture({ outcome: { handled: end, ended: end } })
    await f.listeners.message(f.msg())
    if (!end) {
      await f.listeners.message(f.msg('2', '继续'))
      assert.equal(f.calls.length, 4)
      f.worker.reset()
    }
    const count = f.calls.length
    assert.equal(await f.listeners.message(f.msg('3', '普通聊天')), false)
    assert.equal(f.calls.length, count)
  }
})

test('new meal bridges gateway history and local preview through real paging without a provider', async () => {
  const root = resolve(import.meta.dirname, '..')
  const dir = mkdtempSync(join(tmpdir(), 'fairmeet-history-'))
  const worker = createWorker({ root, python: join(root, '.venv', 'Scripts', 'python.exe') }, dir)
  const f = fixture()
  const pages = []
  let historyCalls = 0
  f.api.onebot = async action => {
    assert.equal(action, 'get_group_msg_history')
    historyCalls++
    return { messages: Array.from({ length: 56 }, (_, i) => ({
      message_id: 100 + i, group_id: 'g', user_id: 'alice', message_type: 'group',
      time: Math.floor(Date.now() / 1000) - 80 + i,
      message: [{ type: 'text', data: { text: i ? '电影讨论' : '我从虹口足球场走' } }],
    })) }
  }
  f.api.ask = async ({ text }) => {
    const input = JSON.parse(text)
    pages.push(input.messages)
    return JSON.stringify({ action: input.more_history_available ? 'READ_MORE' : 'IGNORE' })
  }
  attachMeal(f.api, worker, 'fixture')
  try {
    for (let i = 1; i <= 12; i++) await f.listeners.message(f.msg(String(i), '闲聊'))
    assert.equal(await f.listeners.message(f.msg('13')), false)
    assert.deepEqual(pages.map(p => p.length), [12, 62, 69])
    assert.equal(pages.at(-1)[0].text, '我从虹口足球场走')
    assert.ok(pages.every(p => p.at(-1).message_id === '13'))
    assert.equal(historyCalls, 1)
    assert.equal(f.sent.length, 0)
  } finally {
    worker.dispose()
    rmSync(dir, { recursive: true, force: true })
  }
})
