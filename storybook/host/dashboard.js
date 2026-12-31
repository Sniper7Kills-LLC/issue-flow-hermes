// Mounts the page of the web dashboard that `register(name, component)` gives.
import { createElement, useState } from 'react'

import { registered } from './dashboard-sdk.js'
import '../../plugins/issue-flow-projects/dashboard/dist/index.js'
import '../../plugins/issue-flow-projects/dashboard/dist/style.css'
import { startBackend } from './backend.js'
import { note } from './drawn.js'

function Dashboard({ answers }) {
  useState(() => startBackend(answers)) // before the first request of the page
  return createElement('div', { className: 'host host-dashboard' }, createElement(note('dashboard', registered.get('issue-flow-projects'))))
}

// The `render` of a story. `parameters.answers` differ from the normal ones.
export const showDashboard = (args, { id, parameters: { answers } }) => createElement(Dashboard, { key: id, answers })
