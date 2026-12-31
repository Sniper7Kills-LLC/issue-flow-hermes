// The stand-in for `@hermes/plugin-sdk`, with the names that desktop/plugin.js imports.
// It is not the look of Hermes: it draws plain, readable controls.
import { createElement, useEffect, useState } from 'react'

export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebarNav'
export const SETTINGS_PLUGINS_AREA = 'settings.plugins'

export const Button = props => createElement('button', { type: 'button', className: 'host-button', ...props })

export const SandboxedFrame = ({ src, title, className, style, ref }) =>
  createElement('iframe', { src, title, className, style, ref, sandbox: 'allow-scripts', referrerPolicy: 'no-referrer' })

function makeAtom(value) {
  return { get: () => value, listen: () => () => {} } // the stories stay on one host, so no value changes
}

export function useValue(atom) {
  const [value, setValue] = useState(atom.get())
  useEffect(() => atom.listen(setValue), [atom])
  return value
}

// Without `request`, the page asks the backend through `ctx.rest` (host/desktop.js).
export const host = {
  state: { connectionId: makeAtom('local'), gatewayProfile: makeAtom('default'), gateway: makeAtom('open') },
  newChat: async () => {},
  openSession: async () => {},
  composer: { setDraft: async () => true },
  notify: () => {}
}
