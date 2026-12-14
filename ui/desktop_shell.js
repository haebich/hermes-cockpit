import * as React from 'react'
import { host } from '@hermes/plugin-sdk'

/*@@CORE@@*/

const STYLE_ID = 'cockpit-plugin-style'
const CSS = /*@@CSS@@*/

function ensureStyle() {
  if (typeof document === 'undefined') return
  let el = document.getElementById(STYLE_ID)
  if (!el) {
    el = document.createElement('style')
    el.id = STYLE_ID
    document.head.appendChild(el)
  }
  if (el.textContent !== CSS) el.textContent = CSS
}

function errorText(error) {
  return String((error && error.message) || error)
}

// The cockpit backend may live on a registered remote gateway rather than the active one, so the
// plugin finds every connection that serves it and talks to the chosen one directly.
const SOURCE_KEY = 'cockpit.source'
const PROBE_MS = 8000
let source = null
let sources = []
let discovery = null

function bridgeCall(connectionId, path, opts = {}) {
  return window.hermesDesktop.api({
    path: '/api/plugins/cockpit' + path, method: opts.method || 'GET', body: opts.body,
    connectionId, profile: 'default', timeoutMs: opts.timeoutMs
  })
}

function withTimeout(promise, ms) {
  return Promise.race([promise, new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), ms))])
}

async function discoverSources() {
  if (!window.hermesDesktop || !window.hermesDesktop.api || typeof host.connections !== 'function') return []
  let rows = []
  try { rows = await host.connections() } catch (error) { return [] }
  const found = await Promise.all(rows.map(async row => {
    try {
      await withTimeout(bridgeCall(row.id, '/agents', { timeoutMs: PROBE_MS }), PROBE_MS + 500)
      return { id: row.id, label: row.label || row.name || row.id }
    } catch (error) {
      return null
    }
  }))
  sources = found.filter(Boolean)
  let saved = null
  try { saved = window.localStorage.getItem(SOURCE_KEY) } catch (error) { /* private mode */ }
  source = sources.find(s => s.id === saved) || sources[0] || null
  return sources
}

function ready() {
  if (!discovery) discovery = discoverSources()
  return discovery
}

function selectSource(id) {
  const next = sources.find(s => s.id === id)
  if (!next) return
  source = next
  try { window.localStorage.setItem(SOURCE_KEY, id) } catch (error) { /* private mode */ }
}

async function activateSource() {
  if (!source || typeof host.ensureAgent !== 'function') return
  const active = typeof host.activeConnectionId === 'function' ? host.activeConnectionId() : null
  if (active !== source.id) await host.ensureAgent(source.id, 'default')
}

// Chat answers: gateway RPC first (session.resume -> prompt.submit, queued behind a running turn),
// then the visible composer, then the caller copies to the clipboard.
async function deliverChat(client) {
  const notes = []
  if (client.mode === 'rpc') {
    try {
      await activateSource()
      const params = { session_id: client.session_id, omit_messages: true }
      const active = String(host.state.profile.get() || 'default')
      if (client.profile && client.profile !== active) params.profile = client.profile
      const resumed = await host.request('session.resume', params, 60000)
      const runtimeId = resumed && resumed.session_id
      if (!runtimeId) throw new Error('session.resume returned no session_id')
      await host.request('prompt.submit', {
        session_id: runtimeId, text: client.text, queued: true, submission_id: client.submission_id
      }, 60000)
      return { status: 'delivered', detail: 'prompt.submit ' + runtimeId }
    } catch (error) {
      notes.push('rpc: ' + errorText(error))
    }
  }
  if (client.mode === 'rpc' || client.mode === 'composer') {
    try {
      if (typeof host.openSession === 'function') {
        await host.openSession(client.session_id, { profile: client.profile || null, awaitHydration: true })
      }
      if (host.composer && host.composer.submit(client.session_id, client.text)) {
        return { status: 'delivered', detail: notes.concat('composer').join('; ') }
      }
      if (host.composer && (await host.composer.setDraft(client.session_id, client.text))) {
        return { status: 'drafted', detail: notes.concat('composer draft').join('; ') }
      }
      notes.push('composer: no visible composer')
    } catch (error) {
      notes.push('composer: ' + errorText(error))
    }
  }
  return { status: 'failed', detail: notes.join('; ') || 'clipboard mode' }
}

export default {
  id: 'cockpit',
  name: 'Cockpit',
  register(ctx) {
    ensureStyle()
    const api = async (path, opts = {}) => {
      await ready()
      if (source) return bridgeCall(source.id, path, opts)
      return ctx.rest(path, { method: opts.method || 'GET', body: opts.body })
    }
    const listSources = () => ready().then(() => ({ list: sources.slice(), current: source ? source.id : null }))
    const copyText = value =>
      ctx.os && ctx.os.writeClipboard ? ctx.os.writeClipboard(value) : Promise.resolve(false)
    const openExternal = url => {
      if (ctx.os && ctx.os.openExternal) ctx.os.openExternal(url)
      else window.open(url, '_blank', 'noopener')
    }
    const cockpit = createCockpit({ React, api, deliverChat, copyText, openExternal, sources: listSources, selectSource })
    ctx.register({
      id: 'page', area: 'routes', title: 'Cockpit', data: { path: '/cockpit' },
      render: () => React.createElement(cockpit.App)
    })
    ctx.register({ id: 'nav', area: 'sidebar.nav', data: { path: '/cockpit', label: 'Cockpit', codicon: 'inbox' } })
    ctx.register({
      id: 'open-count', area: 'statusBar.right', order: 120,
      render: () => React.createElement(cockpit.OpenCount, { onClick: () => host.navigate('/cockpit') })
    })
  }
}
