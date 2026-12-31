// The stand-in for `window.__HERMES_PLUGIN_SDK__` and `window.__HERMES_PLUGINS__` of the web dashboard.
// It is not the look of Hermes: it draws plain, readable controls.
// dashboard/dist/index.js reads both when it loads, so host/dashboard.js imports this file first.
import * as React from 'react'

import { askBackend } from './backend.js'
import { note } from './drawn.js'

const PREFIX = '/api/plugins/issue-flow-projects'

const plain = (tag, name) => ({ className = '', ...props }) => React.createElement(tag, { ...props, className: (name + ' ' + className).trim() })

window.__HERMES_PLUGIN_SDK__ = {
  React: { ...React, createElement: (type, ...rest) => React.createElement(note('dashboard', type), ...rest) },
  hooks: { useState: React.useState, useEffect: React.useEffect, useCallback: React.useCallback },
  components: {
    Card: plain('section', 'host-card'),
    CardHeader: plain('header', 'host-card-header'),
    CardTitle: plain('h2', 'host-card-title'),
    CardContent: plain('div', 'host-card-content'),
    Badge: plain('span', 'host-badge'),
    Button: plain('button', 'host-button'),
    Input: plain('input', 'host-input'),
    Label: plain('label', 'host-label')
  },
  fetchJSON: (address, { method = 'GET', body } = {}) =>
    askBackend(method, address.slice(PREFIX.length), body === undefined ? undefined : JSON.parse(body))
}

export const registered = new Map() // the name of a plugin -> its page
window.__HERMES_PLUGINS__ = { register: (name, component) => { registered.set(name, component) } }
