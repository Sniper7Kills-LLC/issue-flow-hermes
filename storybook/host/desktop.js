// Mounts the desktop half of the plugin through `register(ctx)`, as the desktop app does.
import { createElement, useState } from 'react'

import plugin from '../../plugins/issue-flow-projects/desktop/plugin.js'
import { askBackend, startBackend } from './backend.js'
import { ROUTES_AREA } from './plugin-sdk.js'

function openPlugin() {
  const store = new Map()
  const areas = []
  let settings = null
  plugin.register({
    source: 'plugin:' + plugin.id,
    register: area => { areas.push(area) },
    registerMany: more => { areas.push(...more) },
    registerSettingsPage: page => { settings = page },
    rest: (path, { method, body }) => askBackend(method, path, body),
    addEventListener: (target, type, listener) => {
      target.addEventListener(type, listener)
      return () => target.removeEventListener(type, listener)
    },
    setTimeout: (run, ms) => {
      const timer = setTimeout(run, ms)
      return () => clearTimeout(timer)
    },
    storage: {
      get: (key, fallback) => (store.has(key) ? JSON.parse(store.get(key)) : fallback),
      set: (key, value) => { store.set(key, JSON.stringify(value)) }
    },
    os: { writeClipboard: async () => true }
  })
  return { page: areas.find(({ area }) => area === ROUTES_AREA), settings }
}

function Desktop({ answers, part }) {
  const [shown] = useState(() => {
    startBackend(answers)
    return openPlugin()[part]
  })
  return createElement('div', { className: 'host host-desktop' }, shown.render())
}

// The `render` of a story. `parameters.answers` differ from the normal ones, and `parameters.part` is `page` or `settings`.
export const showDesktop = (args, { id, parameters: { answers, part = 'page' } }) =>
  createElement(Desktop, { key: id, answers, part })
