// UI render tests for ui/core.js with React 19 + happy-dom.
// Needs COCKPIT_JS_DEPS=<dir with node_modules/{react,react-dom,happy-dom}>; see README "Tests".
import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import { createRequire } from 'node:module'
import path from 'node:path'
import test from 'node:test'

const deps = process.env.COCKPIT_JS_DEPS
if (!deps) {
  console.log('# skip: COCKPIT_JS_DEPS not set')
  process.exit(0)
}
const require = createRequire(path.join(deps, 'package.json'))
const { Window } = require('happy-dom')
const win = new Window({ url: 'http://localhost/' })
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'Node', 'MouseEvent', 'KeyboardEvent', 'Event']) {
  Object.defineProperty(globalThis, key, { value: key === 'window' ? win : win[key], configurable: true, writable: true })
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const React = require('react')
const { createRoot } = require('react-dom/client')
const { act } = React

const coreSource = readFileSync(new URL('../../ui/core.js', import.meta.url), 'utf8')
const createCockpit = new Function(`${coreSource}\nreturn createCockpit;`)()

const now = Date.now() / 1000
const SHA = '3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39'
const question = {
  id: 'F-1', title: 'Jira auf TESTING STAGING setzen?', topic: 'release', topic_title: 'Release 8.135',
  summary: 'Beide RCs laufen auf STAGING.', has_context: true, status: 'open', asked_at: now - 600, late: false,
  options: [
    { key: 'A', label: 'Ja, nach Release-Test', consequence: 'Jira bleibt bis dahin', recommended: true },
    { key: 'B', label: 'Nein', consequence: '', recommended: false }
  ],
  links: [], source: { type: 'chat', agent: 'lead', session_id: 's1', profile: 'lead' }, answer: null
}

function overview() {
  return {
    generated_at: now,
    config: {
      instance: 'Acme', agent: 'lead', language: 'de', refresh: 300, ui: { accent: '' }, errors: [],
      delivery: { chat: 'rpc', kanban: 'cli' },
      modules: [
        { id: 'inbox', kind: 'core', core: 'inbox', title: 'Wartet auf dich', column: 'left' },
        { id: 'topics', kind: 'core', core: 'topics', title: 'Themen', column: 'left' },
        { id: 'todo', kind: 'core', core: 'todo', title: 'Nur du kannst', column: 'right' },
        { id: 'agents', kind: 'core', core: 'agents', title: 'Agenten', column: 'right' },
        { id: 'score', kind: 'core', core: 'score', title: 'Bilanz', column: 'right' },
        { id: 'deployments', kind: 'data', view: 'matrix', title: 'Deployte Versionen', column: 'right' },
        { id: 'release', kind: 'data', view: 'steps', title: 'Release', column: 'right' },
        { id: 'broken', kind: 'data', view: 'table', title: 'Kaputt', column: 'right' },
        { id: 'module-9', kind: 'invalid', title: 'Falsch', column: 'right', error: 'view must be one of …' }
      ]
    },
    modules: {
      inbox: { ok: true, data: { open: [question], answered: [], open_count: 1 } },
      topics: { ok: true, data: { topics: [{ id: 'release', title: 'Release 8.135', status: 'warn', next: 'Release-Test', links: [], open_questions: 1 }] } },
      todo: { ok: true, data: { items: [{ id: 'T-1', text: 'Token widerrufen', note: 'seit 10.12.', done: false, topic: '' }] } },
      agents: { ok: true, data: { board: 'main', agents: [{ name: 'qa', status: 'ok', task: { id: 't_1', title: 'Release test API' }, counts: { running: 1, blocked: 0, review: 0, ready: 0 } }] } },
      score: { ok: true, data: { answered_today: 3, avg_response_seconds: 840, streak_days: 2, open: 1, blocked_agents: 0 } },
      deployments: { ok: true, data: { columns: ['DEV', 'STAGING', 'PROD'], meta: 'GitHub', sources: ['org/gitops@main', 'org/a', 'org/b', 'org/c'], rows: [{ label: 'Backend', cells: [{ text: SHA, status: 'ok' }, { text: 'v2.4.0-RC1', status: 'ok', highlight: true }, { text: 'v8.134.1', status: 'ok' }] }] } },
      release: { ok: true, data: { groups: [
        { label: 'Backend', version: 'v2.4.0', steps: [{ label: 'Scope', state: 'done' }, { label: 'Test', state: 'now', note: '0/12' }] },
        { label: 'Frontend', version: 'v1.9.0', steps: [{ label: 'Scope', state: 'now' }, { label: 'Test', state: 'todo' }] }
      ] } },
      broken: { ok: false, data: null, error: 'exit 1: boom' }
    }
  }
}

const detail = {
  question: {
    ...question,
    context_md: 'Beide RCs laufen auf **STAGING**.\n\n- 46 Tickets\n\n<script>alert(1)</script> [bad](javascript:alert(1)) [ok](https://example.com/x)'
  },
  excerpt: { kind: 'chat', error: null, messages: [{ role: 'user', text: 'Wie ist der Stand?', ts: now - 900 }, { role: 'assistant', text: 'RCs laufen.', ts: now - 800 }] }
}

function makeEnv(overrides = {}) {
  const calls = []
  const env = {
    React,
    calls,
    api: async (p, opts = {}) => {
      calls.push({ path: p, method: opts.method || 'GET', body: opts.body })
      if (p.startsWith('/config')) return overview().config
      if (p.startsWith('/modules/')) {
        const id = decodeURIComponent(p.slice('/modules/'.length).split('?')[0])
        return overview().modules[id] || { ok: false, data: null, error: 'unknown module ' + id }
      }
      if (p === '/questions/F-1') return detail
      if (p === '/answer') {
        return {
          question: { ...question, status: 'answered' },
          delivery: { status: 'client', channel: 'chat', detail: '', client: { mode: 'rpc', session_id: 's1', profile: 'lead', text: 'msg', submission_id: 'x' } }
        }
      }
      if (p === '/answers') {
        return {
          results: opts.body.answers.map(a => ({ id: a.id, ok: true, error: null })),
          deliveries: [{ ids: opts.body.answers.map(a => a.id), delivery: { status: 'client', channel: 'chat', detail: '', client: { mode: 'rpc', session_id: 's1', profile: 'lead', text: 'combined', submission_id: 'y' } } }]
        }
      }
      if (p === '/questions/F-1/delivery') return { question }
      if (p.startsWith('/todo/')) return { item: {} }
      throw new Error('unexpected ' + p)
    },
    ...overrides
  }
  return env
}

async function flush() {
  for (let i = 0; i < 5; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

async function mount(env, { keepStorage = false } = {}) {
  if (!keepStorage) win.localStorage.clear()
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const { App } = createCockpit(env)
  await act(async () => { root.render(React.createElement(App)) })
  await flush()
  return { container, root }
}

async function click(el) {
  await act(async () => { el.dispatchEvent(new win.MouseEvent('click', { bubbles: true })) })
  await flush()
}

test('renders every module and isolates broken ones', async () => {
  const { container, root } = await mount(makeEnv())
  const textContent = container.textContent
  for (const title of ['Wartet auf dich', 'Themen', 'Nur du kannst', 'Agenten', 'Bilanz', 'Deployte Versionen', 'Release']) {
    assert.ok(textContent.includes(title), `missing module ${title}`)
  }
  assert.ok(textContent.includes('Jira auf TESTING STAGING setzen?'))
  assert.ok(textContent.includes('1 offen'))
  assert.ok(textContent.includes('exit 1: boom'), 'broken module shows its error')
  assert.ok(textContent.includes('view must be one of'), 'invalid module shows its config error')
  assert.ok(textContent.includes('v2.4.0-RC1') && textContent.includes('v1.9.0'))
  assert.equal(container.querySelectorAll('.ck-group').length, 2, 'one step group per component')
  assert.ok(container.querySelector('.ck-ver.ck-new'), 'highlighted version cell')
  const deployments = container.querySelector('[data-module="deployments"]')
  const sha = deployments.querySelector('.ck-sha')
  assert.equal(sha.textContent, '3f2a9c1')
  assert.equal(sha.getAttribute('title'), SHA)
  assert.ok(!deployments.textContent.includes(SHA), 'no full SHA in the table')
  const meta = deployments.querySelector('.ck-meta')
  assert.match(meta.textContent, /^GitHub · 4 Quellen/)
  assert.ok(meta.getAttribute('title').includes('org/gitops@main'))
  assert.ok(deployments.querySelector('.ck-table-wrap table'), 'table sits in a scroll wrapper')
  const chips = [...container.querySelectorAll('.ck-chip')].map(c => c.textContent)
  assert.deepEqual(chips, ['Alle', 'Release 8.1351'])
  await act(async () => root.unmount())
})

test('question panel shows safe markdown, options and conversation excerpt', async () => {
  const { container, root } = await mount(makeEnv())
  await click(container.querySelector('.ck-q'))
  const drawer = document.querySelector('.ck-drawer')
  assert.ok(drawer, 'drawer opened')
  assert.ok(drawer.querySelector('.ck-md strong'), 'bold rendered')
  assert.equal(drawer.querySelector('script'), null, 'no raw HTML')
  assert.ok(drawer.textContent.includes('<script>alert(1)</script>'), 'html shown as text')
  const hrefs = [...drawer.querySelectorAll('a')].map(a => a.getAttribute('href'))
  assert.deepEqual(hrefs, ['https://example.com/x'])
  assert.ok(drawer.textContent.includes('Jira bleibt bis dahin'), 'option consequence')
  assert.ok(drawer.textContent.includes('Wie ist der Stand?') && drawer.textContent.includes('RCs laufen.'))
  await act(async () => root.unmount())
})

async function type(input, value) {
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set
    setter.call(input, value)
    input.dispatchEvent(new win.Event('input', { bubbles: true }))
  })
  await flush()
}

test('choosing an option drafts the answer; send all delivers through the client and reports back', async () => {
  const delivered = []
  const env = makeEnv({ deliverChat: async client => { delivered.push(client); return { status: 'delivered', detail: 'rpc' } } })
  const { container, root } = await mount(env)
  await click(container.querySelector('.ck-opt.ck-rec'))
  assert.equal(env.calls.filter(c => c.method === 'POST').length, 0, 'nothing is sent on choose')
  assert.equal(container.querySelector('.ck-opt.ck-rec').getAttribute('aria-pressed'), 'true')
  assert.match(container.querySelector('.ck-batch').textContent, /1 Antwort vorgemerkt/)
  await type(container.querySelector('.ck-reply input'), 'nach dem Test')
  await click(container.querySelector('.ck-batch .ck-send'))
  const batch = env.calls.find(c => c.path === '/answers')
  assert.deepEqual(batch.body, { answers: [{ id: 'F-1', option: 'A', text: 'nach dem Test' }] })
  assert.equal(delivered.length, 1)
  assert.equal(delivered[0].text, 'combined')
  const report = env.calls.find(c => c.path === '/questions/F-1/delivery')
  assert.equal(report.body.status, 'delivered')
  assert.ok(container.textContent.includes('F-1: zugestellt'))
  assert.equal(container.querySelector('.ck-batch'), null, 'drafts cleared after sending')
  await act(async () => root.unmount())
})

test('drafts survive a reload and can be discarded', async () => {
  const first = await mount(makeEnv())
  await click(first.container.querySelector('.ck-opt'))
  await act(async () => first.root.unmount())
  const env = makeEnv()
  const { container, root } = await mount(env, { keepStorage: true })
  assert.equal(container.querySelector('.ck-opt').getAttribute('aria-pressed'), 'true')
  await click([...container.querySelectorAll('.ck-batch .ck-ghost')][0])
  assert.equal(container.querySelector('.ck-batch'), null)
  assert.equal(env.calls.filter(c => c.method === 'POST').length, 0)
  await act(async () => root.unmount())
})

test('failed client delivery falls back to the clipboard', async () => {
  const copied = []
  const env = makeEnv({
    deliverChat: async () => ({ status: 'failed', detail: 'rpc: down' }),
    copyText: async value => { copied.push(value); return true }
  })
  const { container, root } = await mount(env)
  await click(container.querySelector('.ck-opt'))
  await click(container.querySelector('.ck-reply .ck-ghost'))
  assert.deepEqual(env.calls.find(c => c.path === '/answer').body, { id: 'F-1', option: 'A', text: '' })
  assert.deepEqual(copied, ['msg'])
  const report = env.calls.find(c => c.path === '/questions/F-1/delivery')
  assert.equal(report.body.status, 'copied')
  assert.match(report.body.detail, /rpc: down/)
  await act(async () => root.unmount())
})

test('todo items can be ignored without checking them off', async () => {
  const env = makeEnv()
  const { container, root } = await mount(env)
  const row = container.querySelector('.ck-todo li')
  assert.equal(row.children.length, 5, 'checkbox, text, tag slot, note, action share one grid row')
  await click(row.querySelector('.ck-todo-act'))
  const call = env.calls.find(c => c.path === '/todo/T-1')
  assert.deepEqual(call.body, { state: 'ignored' })
  await act(async () => root.unmount())
})

test('modules load independently: slow data modules show a skeleton, refresh keeps old data', async () => {
  const gates = []
  const base = makeEnv()
  const env = makeEnv({
    api: (p, opts = {}) => {
      if (p.startsWith('/modules/deployments')) {
        base.calls.push({ path: p, method: 'GET' })
        return new Promise(resolve => gates.push(() => resolve(overview().modules.deployments)))
      }
      return base.api(p, opts)
    }
  })
  const { container, root } = await mount(env)
  assert.ok(container.textContent.includes('Jira auf TESTING STAGING setzen?'), 'inbox is shown before slow modules finish')
  const slow = container.querySelector('[data-module="deployments"]')
  assert.ok(slow.querySelector('.ck-skeleton .ck-bone'), 'skeleton while loading')
  await act(async () => { gates.shift()() })
  await flush()
  assert.ok(container.querySelector('[data-module="deployments"] .ck-sha'), 'data replaces the skeleton')

  const refresh = [...container.querySelectorAll('.ck-top .ck-ghost')].find(b => b.textContent.includes('Aktualisieren'))
  await click(refresh)
  assert.ok(base.calls.some(c => c.path === '/modules/deployments?force=true'), 'refresh forces data modules')
  const pending = container.querySelector('[data-module="deployments"]')
  assert.ok(pending.querySelector('.ck-sha'), 'old data stays visible')
  assert.ok(pending.querySelector('header .ck-spin'), 'spinner while refreshing')
  await act(async () => { gates.shift()() })
  await flush()
  assert.equal(container.querySelector('[data-module="deployments"] header .ck-spin'), null)
  await act(async () => root.unmount())
})

async function loadDesktopPlugin(host) {
  const source = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
    .replace("import * as React from 'react'", 'const React = globalThis.__cockpitReact')
    .replace("import { host } from '@hermes/plugin-sdk'", 'const { host } = globalThis.__cockpitSdk')
  assert.ok(!/^import /m.test(source), 'only the two expected imports')
  globalThis.__cockpitReact = React
  globalThis.__cockpitSdk = { host }
  const dir = mkdtempSync(path.join(os.tmpdir(), 'cockpit-'))
  const file = path.join(dir, 'plugin.mjs')
  writeFileSync(file, source)
  try {
    const mod = await import(file)
    return mod.default
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
}

test('desktop plugin registers page, nav and status chip and answers chats over gateway RPC', async () => {
  const rpc = []
  const host = {
    state: { profile: { get: () => 'lead' } },
    request: async (method, params) => {
      rpc.push({ method, params })
      return method === 'session.resume' ? { session_id: 'rt-9' } : { ok: true }
    },
    navigate: () => {}
  }
  const plugin = await loadDesktopPlugin(host)
  assert.equal(plugin.id, 'cockpit')
  const env = makeEnv()
  const contributions = []
  const ctx = {
    rest: (p, opts) => env.api(p, opts),
    register: c => contributions.push(c),
    os: { writeClipboard: async () => true, openExternal: () => true }
  }
  plugin.register(ctx)
  assert.deepEqual(contributions.map(c => c.area), ['routes', 'sidebar.nav', 'statusBar.right'])
  assert.equal(contributions[0].data.path, '/cockpit')
  assert.ok(document.getElementById('cockpit-plugin-style').textContent.includes('.ck-root'))

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  await act(async () => { root.render(contributions[0].render()) })
  await flush()
  await click(container.querySelector('.ck-opt.ck-rec'))
  await click(container.querySelector('.ck-batch .ck-send'))
  assert.deepEqual(rpc.map(r => r.method), ['session.resume', 'prompt.submit'])
  assert.equal(rpc[1].params.text, 'combined')
  assert.deepEqual(rpc[0].params, { session_id: 's1', omit_messages: true })
  assert.equal(rpc[1].params.session_id, 'rt-9')
  assert.equal(rpc[1].params.queued, true)
  const report = env.calls.find(c => c.path === '/questions/F-1/delivery')
  assert.equal(report.body.status, 'delivered')
  await act(async () => root.unmount())
})

test('dashboard bundle registers the cockpit tab through the dashboard SDK', async () => {
  const registered = []
  const fetched = []
  win.__HERMES_PLUGIN_SDK__ = {
    React,
    fetchJSON: async (url, init) => { fetched.push({ url, init }); return makeEnv().api(url.replace('/api/plugins/cockpit', ''), {}) }
  }
  win.__HERMES_PLUGINS__ = { register: (name, component) => registered.push({ name, component }) }
  const bundle = readFileSync(new URL('../../dashboard/dist/index.js', import.meta.url), 'utf8')
  new Function('window', 'navigator', bundle)(win, win.navigator)
  assert.equal(registered.length, 1)
  assert.equal(registered[0].name, 'cockpit')
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  await act(async () => { root.render(React.createElement(registered[0].component)) })
  await flush()
  assert.equal(fetched[0].url, '/api/plugins/cockpit/config')
  assert.ok(container.textContent.includes('Wartet auf dich'))
  await act(async () => root.unmount())
})
