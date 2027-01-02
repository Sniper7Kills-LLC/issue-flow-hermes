// Test driver for plugins/issue-flow-projects/desktop/plugin.js (tests/test_projects_plugin.py).
// Imports the plugin against stub SDK modules, calls register() with a stub ctx that records every
// member the plugin touches, mounts the registered pages in a tiny renderer (hooks, effects, state;
// no DOM) and drives them through the scenarios below. Prints one JSON object on stdout.
//   node driver.mjs <path of plugin.mjs> <version answers> <move answers>
const moveAnswers = JSON.parse(process.argv[4])

const rt = { cur: null, store: new Map(), effects: [], dirty: false, seen: new Set() }
globalThis.__rt = rt
globalThis.__hostTouched = new Set()
globalThis.__ctxTouched = new Set()
globalThis.__host = { newChats: [], drafts: [], draftAnswers: [], newChatFails: false, opened: [], toasts: [], openFails: false, draftThrows: false }
globalThis.window = { name: 'the-app-window' }

function slot() {
  const key = rt.cur.path + '#' + rt.cur.i++
  rt.seen.add(key)
  let s = rt.store.get(key)
  if (!s) { s = {}; rt.store.set(key, s) }
  return s
}
rt.useState = init => {
  const s = slot()
  if (!('v' in s)) {
    s.v = typeof init === 'function' ? init() : init
    s.set = next => {
      const nv = typeof next === 'function' ? next(s.v) : next
      if (!Object.is(nv, s.v)) { s.v = nv; rt.dirty = true }
    }
  }
  return [s.v, s.set]
}
rt.useRef = init => { const s = slot(); if (!s.ref) s.ref = { current: init }; return s.ref }
const changed = (s, deps) => !s.deps || !deps || deps.length !== s.deps.length || deps.some((d, i) => !Object.is(d, s.deps[i]))
rt.useEffect = (fn, deps) => {
  const s = slot()
  if (changed(s, deps)) {
    s.deps = deps
    rt.effects.push(() => { if (s.cleanup) s.cleanup(); const c = fn(); s.cleanup = typeof c === 'function' ? c : null })
  }
}
rt.useCallback = (fn, deps) => { const s = slot(); if (changed(s, deps)) { s.deps = deps; s.fn = fn } return s.fn }
rt.useMemo = (fn, deps) => { const s = slot(); if (changed(s, deps)) { s.deps = deps; s.v = fn() } return s.v }

// ---- renderer: a function component is called, a string type is a host node -------------------
function expand(node, path, index) {
  if (node === null || node === undefined || typeof node === 'boolean') return null
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map((n, i) => expand(n, path + '[' + index + ']', i)).filter(n => n !== null)
  const here = path + '/' + (node.key !== null && node.key !== undefined ? node.key : index) + ':' + (typeof node.type === 'function' ? node.type.name : node.type)
  if (typeof node.type === 'function') {
    const saved = rt.cur
    rt.cur = { path: here, i: 0 }
    let out
    try { out = node.type(node.props) } finally { rt.cur = saved }
    return expand(out, here, 0)
  }
  const { children, ...props } = node.props
  // As React: one child and a list with one child are the same place, so a list that shrinks to one row keeps it.
  const kids = Array.isArray(children) ? children : [children]
  return { tag: node.type, props, path: here, kids: kids.map((kid, i) => expand(kid, here, i)).flat(Infinity).filter(kid => kid !== null) }
}
// ---- the focus (contract 12.101): an element for each host node, as much of the DOM as the page uses -------------
// `rt.focus` is the place of the element with the focus, or null. As in a browser, the focus is lost when its element goes away
// or gets disabled, and `focus()` on a disabled element or on one that cannot take the focus does nothing.
const CONTROL_TAGS = ['input', 'select', 'textarea', 'button', 'Button']
let nodes = new Map() // place -> the node of the newest drawing
const elements = new Map() // place -> its element, the same object in each drawing
let attached = [] // the object refs that the last drawing set
const canFocus = n => !n.props.disabled && (CONTROL_TAGS.includes(n.tag) || n.props.tabIndex !== undefined)
// One part of a selector: `tag`, `tag:not([disabled])` or `[attribute="value"]`.
function matches(node, part) {
  const attribute = /^\[([a-z-]+)="(.*)"\]$/.exec(part)
  if (attribute) return String(node.props[attribute[1]]) === attribute[2]
  const [, tag, enabled] = /^([a-z]+)(:not\(\[disabled\]\))?$/.exec(part)
  return node.tag.toLowerCase() === tag && !(enabled && node.props.disabled)
}
function elementAt(path) {
  if (!elements.has(path)) {
    elements.set(path, {
      // As a DOM element: a control says whether it is disabled, and another element has no such property.
      get disabled() { const n = nodes.get(path); return n && CONTROL_TAGS.includes(n.tag) ? !!n.props.disabled : undefined },
      // As the DOM: the element with the focus, or the body; and whether `other` is in this element.
      get ownerDocument() { const body = elementAt(''); return { body, activeElement: rt.focus ? elementAt(rt.focus) : body } },
      contains: other => { let found = false; const n = nodes.get(path); const visit = x => { if (x && typeof x === 'object') { if (elements.get(x.path) === other) found = true; x.kids.forEach(visit) } }; visit(n); return found },
      focus: () => { const n = nodes.get(path); if (n && canFocus(n)) rt.focus = path },
      scrollIntoView: options => { rt.revealed = { path, options } },
      querySelector: selector => {
        const parts = selector.split(', ')
        const find = n => {
          for (const kid of n.kids) {
            if (!kid || typeof kid !== 'object') continue
            if (parts.some(part => matches(kid, part))) return elementAt(kid.path)
            const inner = find(kid)
            if (inner) return inner
          }
          return null
        }
        const n = nodes.get(path)
        return n ? find(n) : null
      }
    })
  }
  return elements.get(path)
}
function attach() {
  nodes = new Map()
  const all = []
  const visit = n => {
    if (Array.isArray(n)) return n.forEach(visit)
    if (!n || typeof n !== 'object') return
    nodes.set(n.path, n)
    if (n.props.ref && typeof n.props.ref === 'object') all.push(n)
    n.kids.forEach(visit)
  }
  visit(tree)
  attached.forEach(ref => { ref.current = null })
  attached = all.map(n => { n.props.ref.current = elementAt(n.path); return n.props.ref })
  if (rt.focus && !(nodes.has(rt.focus) && canFocus(nodes.get(rt.focus)))) rt.focus = null
}
const focused = () => (rt.focus ? nodes.get(rt.focus) : null)
let root = null
let tree = null
function render() {
  for (let n = 0; n < 50; n++) {
    rt.dirty = false
    rt.seen = new Set()
    tree = expand(root, '', 0)
    attach()
    // a component that is no longer in the tree is unmounted: its effects are cleaned up and its state is gone
    for (const [key, s] of [...rt.store]) if (!rt.seen.has(key)) { if (s.cleanup) s.cleanup(); rt.store.delete(key) }
    const run = rt.effects.splice(0)
    run.forEach(f => f())
    if (!rt.dirty && !rt.effects.length) return checkControlNames(), checkFieldRows()
  }
  throw new Error('render does not settle')
}
const tick = () => new Promise(r => setImmediate(r))
async function settle() {
  for (let n = 0; n < 12; n++) { await tick(); if (rt.dirty || rt.effects.length) render() }
}
// What the operator sees: a node with display: none (a tab panel that is not shown) and everything under it is skipped.
// `walkAll` sees the hidden parts too (the tests of the tabs use it to show that the panels stay mounted).
const isHidden = n => !!(n && n.props && n.props.style && n.props.style.display === 'none')
const walk = (node, f) => { if (node && typeof node === 'object' && !isHidden(node)) { f(node); node.kids.forEach(k => walk(k, f)) } }
const walkAll = (node, f) => { if (node && typeof node === 'object') { f(node); node.kids.forEach(k => walkAll(k, f)) } }
const textOf = node => typeof node === 'string' ? node : node && !isHidden(node) ? node.kids.map(textOf).join(' ') : ''
const pageText = () => textOf(tree).replace(/\s+/g, ' ')
const reasonLines = () => {
  const parts = findAll('details', n => n.kids[0]?.tag === 'summary' && textOf(n.kids[0]) === 'Reasons')
  if (parts.length !== 1 || parts[0].props.open) throw new Error('Expected one closed Reasons disclosure.')
  return parts[0].kids.slice(1)
}
const sourceReasons = () => reasonLines().map(line => textOf(line.kids.at(-1)))
function findAll(tag, pred = () => true) { const out = []; walk(tree, n => { if (n.tag === tag && pred(n)) out.push(n) }); return out }
const byId = id => { const out = []; walk(tree, n => { if (n.props && n.props.id === id) out.push(n) }); if (!out[0]) throw new Error('no element ' + id + ' in: ' + pageText()); return out[0] }
const has = id => { let found = false; walk(tree, n => { if (n.props && n.props.id === id) found = true }); return found }
const val = id => byId(id).props.value
// A primary action is the kit's Button, a secondary or destructive one a plain button.
const isButton = n => n.tag === 'Button' || n.tag === 'button'
// The flex basis of a field is a width. In a column it is a height, and it leaves a gap below the field (12.192).
function checkFieldRows() {
  walk(tree, n => {
    if (n.props?.style?.flexDirection !== 'column') return
    for (const kid of n.kids) {
      const style = kid.props?.style
      assert.ok(style?.flexDirection !== 'column' || !/px$/.test(style.flex || ''), `A field is directly in a column: ${kid.path}`)
    }
  })
}
function checkControlNames() {
  const labels = findAll('label', n => textOf(n).trim())
  const wrapped = new Set()
  for (const label of labels) if (!label.props.htmlFor) walk(label, n => wrapped.add(n))
  walk(tree, n => {
    const field = ['select', 'input', 'textarea'].includes(n.tag)
    if (!field && !isButton(n) && !['a', 'summary'].includes(n.tag)) return
    if (!field && textOf(n).trim()) return
    const p = n.props
    if (p['aria-label']?.trim() || p['aria-labelledby']?.split(/\s+/).some(id => textOf(byId(id)).trim())) return
    assert.ok(wrapped.has(n) || (p.id && labels.some(l => l.props.htmlFor === p.id)),
      `Unnamed ${n.tag}: ${p.id || p.placeholder || n.path}`)
  })
}
function findButtons(pred) { const out = []; walk(tree, n => { if (isButton(n) && pred(n)) out.push(n) }); return out }
const kindOf = label => { const b = findButtons(n => textOf(n).trim() === label)[0]; return b ? b.tag : null }
function button(label, nth = 0) {
  const all = findButtons(n => textOf(n).trim() === label)
  if (!all[nth]) throw new Error('no button ' + label + ' #' + nth + ' in: ' + pageText())
  return all[nth]
}
const hasButton = label => findButtons(n => textOf(n).trim() === label).length > 0
const buttonDisabled = (label, nth = 0) => !!button(label, nth).props.disabled
async function click(label, nth = 0) {
  const b = button(label, nth)
  if (b.props.disabled) throw new Error('button ' + label + ' is disabled')
  b.props.onClick()
  render()
  await settle()
}
async function type(id, value) { byId(id).props.onChange({ target: { value } }); render() }
async function check(id, checked) { byId(id).props.onChange({ target: { checked } }); render() }
async function choose(id) { byId(id).props.onChange({ target: { checked: true } }); render(); await settle() }
const options = id => byId(id).kids.map(o => ({ value: o.props.value, label: textOf(o).trim(), disabled: !!o.props.disabled }))

// ---- the stub ctx ----------------------------------------------------------------------------
function makeCtx(mode = 'pending', opts = {}) {
  const polls = new Set()
  const store = opts.store || new Map()
  const touched = new Set()
  const registered = []
  const settingsPages = []
  const calls = []
  const clipboard = []
  const listeners = []
  const real = {
    addEventListener: (target, type, fn) => { const rec = { target, type, fn, active: true }; listeners.push(rec); return () => { rec.active = false } },
    source: 'plugin:issue-flow-projects',
    register: c => { registered.push(c); return () => {} },
    registerMany: cs => { cs.forEach(c => registered.push(c)); return () => {} },
    rest: (path, options) => {
      if (mode === 'throw') throw new Error('desktop bridge unavailable')
      const call = { path, options: options || {}, done: false }
      call.promise = new Promise((resolve, reject) => { call.resolve = v => { call.done = true; resolve(v) }; call.reject = e => { call.done = true; reject(e) } })
      calls.push(call)
      return call.promise
    },
    // As the storage of the SDK: values are JSON, and a value that is no JSON gives the fallback.
    storage: {
      get: (key, fallback) => {
        if (opts.storageFails) throw new Error('no storage')
        if (!store.has(key)) return fallback
        try { return JSON.parse(store.get(key)) } catch { return fallback }
      },
      set: (key, value) => { if (opts.storageFails) throw new Error('no storage'); store.set(key, JSON.stringify(value)) }
    },
    os: { writeClipboard: async text => { clipboard.push(text); return opts.clipboardFails ? false : true } },
    setTimeout: (fn, ms) => {
      if (ms === 3000) { polls.add(fn); return () => polls.delete(fn) }
      const t = setImmediate(fn); return () => clearImmediate(t)
    }
  }
  if (!opts.noSettingsApi) real.registerSettingsPage = page => { settingsPages.push(page); return () => {} }
  const ctx = new Proxy(real, {
    get(t, k) { if (typeof k === 'string') { touched.add(k); globalThis.__ctxTouched.add(k) } return k in t ? t[k] : undefined }
  })
  return { ctx, touched, registered, settingsPages, calls, clipboard, listeners, polls }
}

const [pluginPath] = process.argv.slice(2)
const plugin = (await import(pluginPath)).default
const sdk = await import('@hermes/plugin-sdk')
const out = { id: plugin.id, name: plugin.name, keys: Object.keys(plugin).sort(), scenarios: {} }

// A null startTab leaves the first tab to the registry.
const digestDetails = () => findAll('details', d => textOf(d).startsWith('PM digest'))[0]
let startTab = 'projects'
const tabLabel = { ideas: 'Ideas', projects: 'Projects', clients: 'Clients' }
function mountRoot(h, which = 'page') {
  rt.store = new Map()
  rt.effects = []
  plugin.register(h.ctx)
  if (which === 'page') root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render()
  else root = h.settingsPages[0].render()
  render()
  if (which === 'page' && startTab) { button(tabLabel[startTab]).props.onClick(); render() }
}
// The same app, a new page element (the user left the page and came back): register() is not run again, so the view is kept.
function remount(h) {
  h.calls.forEach(c => { c.done = true })
  rt.store = new Map(); rt.effects = []
  root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render()
  render()
}
const w = (slug, client, extra = {}) => ({
  slug, client, path: '/src/' + slug, board: 'if-' + slug, key: 'key-' + slug, forge: { type: 'github', owner: client, repo: slug },
  discordChannel: null, state: { exists: true, configured: false, spec: false, openCards: null }, ...extra
})
const REGISTRY = [
  w('widgets', 'acme', { discordChannel: '123456789012345678', openCards: [] }),
  w('gadgets', 'acme', { openCards: [], state: { exists: true, configured: false, spec: true, openCards: null } }),
  w('zed', 'zeta', { openCards: [], state: { exists: true, configured: true, spec: true, openCards: null } })
]
const SETTINGS = { dataDir: '~/src', pmProfile: 'if-pm', boardPrefix: 'if-', github: { owner: null, visibility: 'private' }, discord: { guildId: null, freeResponse: true }, ideas: { notifyChannel: null, notifyUser: null } }
const CLIENTS = [
  { slug: 'acme', name: 'Acme Corp', githubOwner: 'acme-org', discordCategory: null, dataDir: null, projects: 2 },
  { slug: 'empty', name: 'empty', githubOwner: null, discordCategory: null, dataDir: null, projects: 0 },
  { slug: 'zeta', name: 'zeta', githubOwner: null, discordCategory: '700000000000000001', dataDir: '/data/zeta', projects: 1 }
]
const OWNERS = { login: 'me', orgs: ['acme-org', 'second-org'], default: 'acme-org' }
const CHANNELS = {
  guild: { id: '800000000000000001', name: 'Acme HQ' },
  categories: [{ id: '700000000000000001', name: 'Acme' }],
  channels: [
    { id: '600000000000000001', name: 'lobby', category: null, boundTo: null },
    { id: '600000000000000002', name: 'widgets', category: '700000000000000001', boundTo: 'widgets' },
    { id: '600000000000000003', name: 'free', category: '700000000000000001', boundTo: null }
  ]
}
const summary = (h, from = 0, to = undefined) => h.calls.slice(from, to).map(c => [c.options.method, c.path, c.options.body === undefined ? null : c.options.body, c.options.timeoutMs])
const pending = (h, path) => h.calls.find(c => !c.done && c.path === path)
async function reply(h, path, value) {
  const call = pending(h, path)
  if (!call) throw new Error('no pending request ' + path + '; pending: ' + h.calls.filter(c => !c.done).map(c => c.path).join(', '))
  call.resolve(value)
  await settle()
  return call
}
async function fail(h, path, error) {
  const call = pending(h, path)
  if (!call) throw new Error('no pending request ' + path)
  call.reject(error)
  await settle()
}
async function loaded(projects = REGISTRY, clients = CLIENTS, settings = SETTINGS, channels = CHANNELS) {
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/clients/full', { clients })
  await reply(h, '/settings', { settings, file: {} })
  await reply(h, '/projects?cards=true&open=true', { projects: projects.map(p => ({ ...p, cards: { todo: 1 }, state: p.state ? { ...p.state, openCards: 1 } : undefined })) })
  if (channels) await reply(h, '/discord/channels', channels) // the page's own lookup of the channel names
  // The page asks for the machines at once. The cases of the Projects tab answer that themselves.
  if (startTab !== 'projects') await reply(h, '/machines', { machines: [] })
  return h
}
// The clock of the page. A case moves it, so no case waits.
const realNow = Date.now
process.env.TZ = 'America/New_York'
let ahead = 0
Date.now = () => realNow() + ahead
const later = (ms = 31000) => { ahead += ms }

// register: one page, one nav entry, one settings page, only listed ctx members
{
  const h = makeCtx()
  plugin.register(h.ctx)
  const h2 = makeCtx('pending', { noSettingsApi: true })
  plugin.register(h2.ctx)
  out.scenarios.register = {
    registered: h.registered.map(c => ({ id: c.id, area: c.area, data: c.data, hasRender: typeof c.render === 'function' })),
    settingsPages: h.settingsPages.map(p => ({ id: p.id, title: p.title, icon: p.icon, hasRender: typeof p.render === 'function', keys: Object.keys(p).sort() })),
    touched: [...h.touched].sort(), restCalls: h.calls.length,
    areas: { routes: sdk.ROUTES_AREA, nav: sdk.SIDEBAR_NAV_AREA, settings: sdk.SETTINGS_PLUGINS_AREA },
    fallback: h2.registered.filter(c => c.area === sdk.SETTINGS_PLUGINS_AREA).map(c => ({ id: c.id, title: c.title, data: c.data, hasRender: typeof c.render === 'function' })),
    fallbackOthers: h2.registered.filter(c => c.area !== sdk.SETTINGS_PLUGINS_AREA).length
  }
}

import assert from 'node:assert/strict'
const projectButton = slug => findButtons(n => n.props['aria-label'] === slug + ', open project')[0]
const rowDescription = row => row.props['aria-describedby']?.split(' ').map(id => textOf(byId(id)).trim())
async function openProject(slug) {
  const row = projectButton(slug)
  assert.ok(row, 'The list has a button for ' + slug)
  row.props.onClick()
  render(); await settle()
}

async function visitProject(slug, check) {
  await openProject(slug)
  await check()
  await click('Back to projects')
}

// A hold belongs to the owner. Both machines show it (12.192).
{
  const h = await loaded([REGISTRY[0]])
  const path = '/projects/widgets/hold', id = 'ifp-hold-widgets'
  const { hold } = moveAnswers.hold.project
  await openProject('widgets')
  await click('Hold the project')
  assert.equal(focused(), byId(id))
  assert.equal(textOf(findAll('label', n => n.props.htmlFor === id)[0]), 'Reason')
  assert.ok(pageText().includes('The pinned message of the channel shows the reason.'))
  for (const bad of ['', ' ', 'a\nb', 'x'.repeat(301)]) {
    await type(id, bad); assert.ok(buttonDisabled('Hold'))
  }
  await type(id, hold.reason)
  await click('Back to projects'); await openProject('widgets')
  assert.equal(byId(id).props.value, hold.reason)
  await click('Hold')
  const writes = () => summary(h).filter(c => c[1] === path)
  assert.deepEqual(writes(), [['POST', path, { reason: hold.reason }, 620000]])
  await reply(h, path, moveAnswers.hold)
  await reply(h, '/projects?cards=true&open=true', { projects: [{ ...REGISTRY[0], hold }] })
  const held = 'On hold: Wait for Jo. Released by: Jo. Since noon.'
  assert.ok(pageText().includes(held))
  assert.ok(findAll('span', n => textOf(n) === 'On hold').length)
  await click('Release the hold')
  assert.equal(textOf(focused()), 'Confirm')
  assert.ok(pageText().includes('Release the hold? The PM can start cards again. Confirm Cancel'))
  await click('Cancel'); assert.equal(writes().length, 1)
  await click('Release the hold'); await click('Confirm')
  assert.deepEqual(writes()[1], ['POST', path, { release: true }, 620000])
  await fail(h, path, new Error('409: {"detail":"projects.py: not the owner"}'))
  assert.ok(pageText().includes('projects.py: not the owner'))
  const remote = await loaded([{ ...REGISTRY[0], owner: 'lab', hold }])
  assert.ok(rowDescription(projectButton('widgets')).includes('On hold'))
  await openProject('widgets')
  assert.ok(pageText().includes(held))
  assert.ok(!findButtons(n => ['Release the hold', 'Hold the project'].includes(textOf(n))).length)
  await reply(remote, '/projects/widgets/remote?digest=false', { ok: true, cards: [], counts: {}, hold: { ...hold, reason: 'Review' } })
  assert.ok(pageText().includes('On hold: Review. Released by: Jo. Since noon.'))
  assert.ok(!pageText().includes(held))
}

// The list asks origin only on request (12.192).
{
  const path = '/projects/widgets/leftovers', label = 'What is still here'
  const h = await loaded([{ ...REGISTRY[0], owner: 'lab' }])
  await openProject('widgets')
  const requests = () => summary(h).filter(c => c[1].includes('leftovers'))
  assert.deepEqual(requests(), [])
  // A box around the button alone says that there is something to see.
  const boxes = () => findAll('div', n => n.props.style?.border && n.kids.some(k => k.kids?.some(b => textOf(b) === label)))
  assert.equal(boxes().length, 0, 'no box before a list is read')
  const empty = { ...moveAnswers.leftovers, clone: null, worktrees: [], boards: [], branches: [] }
  const warnings = ['an earlier clear stopped, and the rest of a folder is at /one',
    'an earlier clear stopped, and the rest of a folder is at /two']
  const command = ' To remove it, run this on this machine: python3 ~/.hermes/issue-flow/projects.py leftovers --slug widgets --clear'
  async function checkList(answer, expected) {
    await click(label)
    assert.ok(pageText().includes('Reading. This can take a minute.'))
    assert.equal(boxes().length, 1, 'a box for the wait')
    await reply(h, path, answer)
    assert.equal(boxes().length, 1, 'a box for the list')
    const view = findAll('div', n => n.props.role === 'status' && textOf(n).includes('this machine'))
    assert.deepEqual(view.map(n => textOf(n).trim()), [expected])
  }
  await checkList(empty, 'Nothing of this project is left on this machine.')
  await checkList({ ...empty, warnings }, warnings.join(' ') + ' Only on this machine Nothing here would be lost.' + command)
  for (const [bytes, size] of [[5, '5 B'], [1200, '1.2 KB'], [72000000, '72 MB'], [5100000000, '5.1 GB']]) {
    const only = bytes === 5 ? ['a stash'] : []
    await checkList({ ...moveAnswers.leftovers, clone: { path: '/src', bytes }, only },
      `Clone: /src (${size}) Worktree: /tree (dev) Old board: /old (2 cards) Only on this machine `
      + (only[0] || 'Nothing here would be lost.') + command)
  }
  await click(label); await fail(h, path, new Error('400: {"detail":"projects.py: unknown command leftovers"}'))
  assert.ok(pageText().includes('projects.py: unknown command leftovers'))
  assert.equal(boxes().length, 1, 'a box for the error')
  assert.deepEqual(requests(), Array(7).fill(['GET', path, null, 320000]))
  assert.ok(!findButtons(n => /clear|accept-loss/i.test(textOf(n))).length)
}

// Only a blocked WILL card adds a question to the row (12.112).
{
  const cards = ['OPS', 'WILL', 'AIBOX', 'WILL'].map((parked, i) => ({
    id: 't_' + i, title: parked + ': Choose', parked, status: i === 3 ? 'review' : 'blocked'
  }))
  const projects = [{ ...REGISTRY[0], openCards: cards }, { ...REGISTRY[1], owner: 'lab' }]
  const h = await loaded(projects)
  const rows = () => ['widgets', 'gadgets'].map(slug => textOf(projectButton(slug)).trim())
  const path = '/projects/gadgets/remote?digest=false'
  assert.deepEqual(rows(), ['widgets Runs on this machine todo 1 1 question', 'gadgets Runs on lab loading…'])
  assert.deepEqual(rowDescription(projectButton('widgets')), ['Runs on this machine', 'todo 1', '1 question'])
  assert.deepEqual(rowDescription(projectButton('gadgets')), ['Runs on lab', 'loading…'])
  assert.deepEqual(findAll('div', n => n.props['data-ifp-row']).map(n => n.props.style.padding), [0, 0])
  assert.equal(projectButton('widgets').props.style.padding, '15px 10px')
  await fail(h, path, new Error('offline'))
  assert.equal(rows()[1], 'gadgets Runs on lab unavailable')
  await click('Retry')
  await reply(h, path, { ok: true, cards: [], counts: {} })
  assert.equal(rows()[1], 'gadgets Runs on lab no cards')
  await click('Refresh')
  await reply(h, path, { ok: true, cards: [...cards, { ...cards[1], id: 'extra' }], counts: { review: 1, blocked: 4 } })
  await reply(h, '/projects?cards=true&open=true', { projects })
  assert.equal(rows()[1], 'gadgets Runs on lab blocked 4 · review 1 2 questions')
  assert.deepEqual(findAll('div', n => n.props['data-ifp-row']).map(n => textOf(n).trim()), rows())
  await click('Refresh')
  await fail(h, path, new Error('offline'))
  assert.equal(rows()[1], 'gadgets Runs on lab Last known: blocked 4 · review 1 2 questions')
}

// A visit elsewhere keeps the project. Back restores the row (12.112).
{
  const h = await loaded()
  const before = h.calls.length
  const scroller = () => elementAt(findAll('div', n => n.props.style?.overflow === 'auto' && n.props.style.height === '100%')[0].path)
  scroller().scrollTop = 320
  await openProject('widgets')
  assert.equal(scroller().scrollTop, 0)
  assert.equal(h.calls.length, before)
  assert.equal(focused().tag, 'h2')
  assert.equal(textOf(focused()), 'widgets')
  assert.ok(pageText().trim().startsWith('Back to projects Refresh widgets Runs on this machine'), pageText())
  await click('Refresh')
  const reads = summary(h).slice(before)
  assert.ok(reads.some(c => c[1] === '/projects?cards=true&open=true'))
  await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY })
  assert.ok(pageText().includes('/src/widgets'))
  assert.doesNotMatch(pageText(), /gadgets|zed|Needs you|Running \(/)
  assert.equal(findButtons(n => n.props.role === 'tab').length, 0)
  remount(h); await settle()
  assert.ok(hasButton('Back to projects'))
  assert.equal(textOf(focused()), 'widgets')
  scroller().scrollTop = 80
  await click('Back to projects')
  assert.equal(scroller().scrollTop, 320)
  assert.equal(focused(), projectButton('widgets'))
  assert.deepEqual(rt.revealed, { path: rt.focus, options: { block: 'nearest' } })
  assert.ok(projectButton('gadgets'))
}

// loading: one request for the registry with its counts, beside the machines and the channel names (contract 12.99)
{
  const h = makeCtx(); mountRoot(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText(), calls: h.calls.map(c => [c.options.method, c.path, c.options.timeoutMs]) })
  snap('mounted')
  await reply(h, '/clients/full', { clients: CLIENTS })
  await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=true&open=true', { projects: [
    { ...REGISTRY[0], cards: { todo: 2, done: 1 } }, { ...REGISTRY[1], cards: {} }, { ...REGISTRY[2], cards: null }] }); snap('counts')
  await visitProject('widgets', () => { s.details = pageText() })
  out.scenarios.loading = s
}

// the request with the counts fails: the registry is read without them, the error is text, counts are unavailable only then
{
  const h = makeCtx(); mountRoot(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText(), calls: h.calls.filter(c => c.path.startsWith('/projects?')).map(c => c.path) })
  await fail(h, '/projects?cards=true&open=true', new Error('504: {"detail":"projects.py did not finish in 180 seconds"}'))
  snap('before'); await reply(h, '/projects?cards=false', { projects: REGISTRY }); snap('after')
  out.scenarios.countsFail = { ...s, reasons: sourceReasons() }
}

// every kind of backend failure is text in the page; clients and settings fail beside their own part
const failures = {
  http: new Error('503: {"detail":"projects.py is not installed at /h/issue-flow/projects.py; run install.sh --dashboard-plugin"}'),
  notMounted: new Error('404: {"detail":"Plugin not found"}'),
  plain: new Error('Hermes API returned HTML for /api/plugins/issue-flow-projects/projects'),
  aborted: Object.assign(new Error('signal is aborted without reason'), { name: 'AbortError' }),
  string: 'just a string'
}
out.scenarios.failures = {}
for (const [name, error] of Object.entries(failures)) {
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/machines', { machines: [] }); await reply(h, '/discord/channels', CHANNELS)
  await fail(h, '/projects?cards=true&open=true', error); await fail(h, '/projects?cards=false', error)
  out.scenarios.failures[name] = { text: pageText(), reasons: sourceReasons(), calls: h.calls.length }
}
{
  const h = makeCtx('throw'); mountRoot(h); await settle()
  out.scenarios.failures.syncThrow = { text: pageText(), reasons: sourceReasons() }
}
{
  const h = makeCtx(); mountRoot(h)
  await fail(h, '/clients/full', new Error('500: {"detail":"clients are broken"}'))
  await fail(h, '/settings', new Error('500: {"detail":"settings are broken"}'))
  await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY })
  const projectsText = pageText(), reasons = sourceReasons(); await click('Clients')
  out.scenarios.partial = { text: projectsText + ' ' + pageText(), reasons }
}

// remove with a confirm step
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await openProject('widgets')
  await click('Remove', 0)
  s.confirmShown = pageText(); s.callsAfterRemoveClick = h.calls.length - n
  await click('Cancel', 0); s.afterCancel = pageText().includes('Confirm remove'); s.callsAfterCancel = h.calls.length - n
  await click('Remove', 0)
  const [box] = findAll('input', x => x.props.type === 'checkbox' && x.props.checked === false); box.props.onChange({ target: { checked: true } }); render()
  await click('Confirm remove', 0)
  s.deleteCall = summary(h, n)
  s.disabledWhileBusy = buttonDisabled('Confirm remove', 0)
  await reply(h, '/projects/widgets?archive_board=true', { removed: 'widgets', boardArchived: true })
  s.reloadCalls = summary(h, n + 1).map(c => c[1])
  out.scenarios.remove = s
}
{
  // the channel editor: lookup, taken channels, create, unbind
  const h = await loaded(); const n = h.calls.length; const s = {}
  await openProject('gadgets'); await click('Edit channel')
  s.lookup = summary(h, n)
  s.loadingText = pageText().includes('Loading the channels')
  assert.equal(focused().props['aria-label'], 'Discord channel of gadgets')
  await reply(h, '/discord/channels', CHANNELS)
  const [sel] = findAll('select', x => x.kids.some(o => textOf(o).includes('taken by')))
  assert.equal(sel.props.id, 'ifp-channel-key-gadgets')
  assert.deepEqual(findAll('label', n => n.props.htmlFor === sel.props.id).map(textOf), ['Discord channel'])
  s.options = sel.kids.map(o => ({ value: o.props.value, label: textOf(o).trim(), disabled: !!o.props.disabled }))
  s.useDisabledAtFirst = buttonDisabled('Use this channel')
  sel.props.onChange({ target: { value: '600000000000000003' } }); render()
  await click('Use this channel'); s.patch = summary(h, n + 1, n + 2)
  await fail(h, '/projects/gadgets', new Error('400: {"detail":"discord channel \'1\' is not valid"}')); s.patchError = pageText()
  await click('Create channel "gadgets"'); s.create = summary(h, n + 2, n + 3)
  await reply(h, '/discord/channels', { channel: { id: '600000000000000004', name: 'gadgets', category: null }, created: { category: false, channel: true } })
  s.thenPatch = summary(h, n + 3, n + 4)
  await reply(h, '/projects/gadgets', { project: REGISTRY[1], gateway: { restartNeeded: true } })
  s.afterCreate = pageText()
  await click('Back to projects'); await openProject('widgets')
  await click('Edit channel', 0); await reply(h, '/discord/channels', CHANNELS)
  const m = h.calls.length
  await click('Unbind the channel'); s.unbind = summary(h, m, m + 1)
  out.scenarios.channel = s
}
{
  // a failing lookup leaves a typed id
  const h = await loaded(); const n = h.calls.length; const s = {}
  await openProject('gadgets'); await click('Edit channel')
  await fail(h, '/discord/channels', new Error('502: {"detail":"the bot may not read this server\'s channels (HTTP 403)"}'))
  s.error = pageText()
  s.typedDisabled = buttonDisabled('Use this id')
  const [input] = findAll('input', x => x.props.placeholder === 'channel id')
  input.props.onChange({ target: { value: '12ab' } }); render()
  await click('Use this id'); s.invalid = pageText(); s.callsAfterInvalid = h.calls.length - n - 1
  const [again] = findAll('input', x => x.props.placeholder === 'channel id')
  again.props.onChange({ target: { value: '987654321098765432' } }); render()
  await click('Use this id'); s.patch = summary(h, n + 1)
  await reply(h, '/projects/gadgets', { project: REGISTRY[1] }) // a form with a running request stays for the next mount
  out.scenarios.channelFallback = s
}
{
  // contract 12.174: the warnings of a change of the channel, and a refused `Create channel`
  const h = await loaded(); const s = {}
  const rowNotes = () => findAll('span', x => textOf(x).startsWith('Channel changed.')).map(textOf)
  // The page reads the channel names again after a change, so more than one read can wait.
  const edit = async () => {
    await click('Edit channel', 0)
    while (pending(h, '/discord/channels')) await reply(h, '/discord/channels', CHANNELS)
  }
  const use = async answer => {
    await edit()
    const [sel] = findAll('select', x => x.kids.some(o => textOf(o).includes('taken by')))
    sel.props.onChange({ target: { value: '600000000000000003' } }); render()
    await click('Use this channel'); await reply(h, '/projects/gadgets', answer)
  }
  await openProject('gadgets')
  if (hasButton('Cancel')) await click('Cancel') // the form of an earlier case stays for the next mount of the page
  await use({ project: REGISTRY[1], warnings: ['the first one', 'the second one'] }); s.two = rowNotes()
  await use({ project: REGISTRY[1] }); s.none = rowNotes()
  await use({ project: REGISTRY[1], gateway: { restartNeeded: true, command: 'hermes -p default gateway restart' } }); s.gateway = rowNotes()
  await edit(); await click('Create channel "gadgets"')
  await reply(h, '/discord/channels', { channel: { id: '600000000000000004', name: 'gadgets', category: null }, created: { category: false, channel: true } })
  await reply(h, '/projects/gadgets', { project: REGISTRY[1], warnings: ['the third one'] }); s.created = rowNotes()
  await edit()
  const n = h.calls.length
  await click('Create channel "gadgets"')
  await fail(h, '/discord/channels', new Error('500: {"detail":"projects.py: the channel gadgets says that it belongs to another project; choose another channel, or make one with another name"}'))
  s.refusal = textOf(byId('ifp-channel-error-gadgets')).trim()
  s.refusedCalls = summary(h, n).map(c => [c[0], c[1]])
  out.scenarios.channelWarnings = s
}
{
  // contract 12.175: the warnings of a removal, and of a change of a client
  const s = {}
  const h = await loaded()
  const notices = () => findAll('div', x => x.props.role === 'status' && textOf(x).includes(' was removed.')).map(textOf)
  const without = slug => ({ projects: REGISTRY.filter(p => p.slug !== slug) })
  const remove = async (slug, answer) => {
    await openProject(slug)
    if (hasButton('Cancel')) await click('Cancel') // the form of an earlier case stays for the next mount of the page
    await click('Remove'); await click('Confirm remove'); await reply(h, '/projects/' + slug, answer)
    await reply(h, '/projects?cards=true&open=true', without(slug))
  }
  await remove('widgets', { removed: 'widgets', warnings: ['the first one', 'the second one'] })
  s.two = notices()
  s.above = pageText().indexOf('widgets was removed.') < pageText().indexOf('gadgets')
  s.row = !!projectButton('widgets')
  remount(h); await settle(); s.again = notices()     // the list is fresh, so the new page asks for no list
  await click('Close'); s.closed = notices()
  await remove('gadgets', { removed: 'gadgets' })
  s.none = notices()
  await click('Clients')
  const notes = () => findAll('div', x => x.props.role === 'status' && textOf(x).startsWith('Client changed.')).map(textOf)
  const row = () => textOf(findAll('div', x => x.props.tabIndex === -1 && textOf(x).includes('acme') && textOf(x).includes('GitHub owner: '))[0])
  const drain = async () => { while (pending(h, '/clients/full')) await reply(h, '/clients/full', { clients: CLIENTS }) }
  const save = async (name, answer) => {
    await drain() // the reload after an earlier write also reads the clients
    await click('Edit', 0); await type('ifp-c-name-acme', name); await click('Save client')
    await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/clients/acme', answer)
    await drain()
  }
  s.before = row()
  await save('Acme Inc', { client: CLIENTS[0] }); s.quiet = notes(); s.after = row()
  await save('Acme Inc', { client: CLIENTS[0], warnings: ['the third one'] }); s.changed = notes()
  s.inRow = row().includes('Client changed. Warning: the third one')
  await click('Edit', 0); s.editing = notes()
  await click('Cancel', 0); s.cancelled = notes()
  out.scenarios.writeWarnings = s
}
{
  // contract 12.180: after a removal, the line on the restart comes only from `gateway` in the answer
  const h = await loaded(); const s = {}
  await openProject('widgets')
  if (hasButton('Cancel')) await click('Cancel')
  await click('Remove'); await click('Confirm remove')
  await reply(h, '/projects/widgets', { removed: 'widgets', gateway: { restartNeeded: true, command: 'hermes -p default gateway restart' } })
  await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY.filter(p => p.slug !== 'widgets') })
  const notices = () => findAll('div', x => x.props.role === 'status' && textOf(x).includes(' was removed.')).map(textOf)
  s.gateway = notices()
  out.scenarios.removeRestart = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await openProject('widgets'); await click('Usage', 0)
  s.loading = pageText().includes('Loading usage'); s.call = summary(h, n)
  await reply(h, '/projects/widgets/usage', { board: 'if-widgets', total: { runs: 3, requests: 9, inputTokens: 100, outputTokens: 50, costUsd: 0.5 },
    byRole: { 'if-worker': { runs: 3, requests: 9, inputTokens: 100, outputTokens: 50, costUsd: 0.5 } } })
  s.report = pageText(); await click('Close'); s.closed = pageText().includes('Usage of')
  out.scenarios.usage = s
}

// the add form (while it is open, the only "Add project" button is its submit button)
async function openForm(h) { await click('Add project', 0) }
{
  // new GitHub repository, existing client, defaults that follow the project name, a new Discord channel
  const h = await loaded(); const n = h.calls.length; const s = {}
  await openForm(h)
  s.formShown = has('ifp-slug')
  s.order = ['ifp-client', 'ifp-slug', 'ifp-source-repo', 'ifp-folder', 'ifp-discord-none'].map(id => has(id))
  s.ownersCall = summary(h, n)
  s.sourceDefault = byId('ifp-source-repo').props.checked
  s.clientOptions = options('ifp-client')
  await type('ifp-client', 'acme'); await type('ifp-slug', 'Bad Slug')
  s.slugProblem = pageText()
  await type('ifp-slug', 'newone')
  await reply(h, '/github/owners', OWNERS)
  s.owners = options('ifp-owner').map(o => o.value)
  s.owner = val('ifp-owner'); s.repoName = val('ifp-repo-name'); s.visibility = val('ifp-visibility'); s.folder = val('ifp-folder')
  s.boardHint = pageText().includes('Board: if-newone.')
  await type('ifp-slug', 'newer'); s.repoNameFollows = val('ifp-repo-name'); s.folderFollows = val('ifp-folder')
  await type('ifp-repo-name', 'custom-name'); await type('ifp-slug', 'newest'); s.repoNameKept = val('ifp-repo-name'); s.folderStillFollows = val('ifp-folder')
  await type('ifp-folder', '/mine/newest'); await type('ifp-slug', 'x1'); s.folderKept = val('ifp-folder')
  await type('ifp-slug', 'newone'); await type('ifp-folder', '/src/acme/newone')
  s.discordFirst = byId('ifp-discord-new').props.checked
  s.channelName = val('ifp-channel-name')
  await type('ifp-visibility', 'public')
  const m = h.calls.length
  await click('Add project', 0); s.post = summary(h, m)
  s.busy = pageText().includes('Sending… Creating the repository, cloning and creating the board can take a minute.') && buttonDisabled('Add project', 0) && buttonDisabled('Cancel')
  s.noSecondRequest = await click('Add project', 0).then(() => 'clicked', e => String(e.message).slice(0, 40))
  await reply(h, '/projects', { project: w('newone', 'acme'), created: { repo: true }, gateway: { restartNeeded: true, command: 'hermes -p default gateway restart' }, warnings: ['a warning'],
    handedOver: { slug: 'newone', machine: 'local', board: 'if-newone', channel: '600000000000000003', pm: { state: 'waits for a restart of the gateway', step: 'Plan this project.' } } })
  s.afterAdd = pageText()
  s.handedOver = findAll('div', x => x.props['data-ifp-handed-over']).map(textOf)
  s.reload = summary(h, m + 1).map(c => c[1]).filter(p => p.startsWith('/projects'))
  out.scenarios.addRepo = s
}
{
  // Contract 12.168: "None", and a name of its own for the new channel.
  const s = out.scenarios.addChannel = {}
  for (const [name, choice] of [['none', () => choose('ifp-discord-none')], ['named', () => type('ifp-channel-name', 'widget-talk')]]) {
    const h = await loaded()
    await openForm(h)
    await type('ifp-client', 'acme'); await type('ifp-slug', 'newone')
    await choose('ifp-source-path'); await type('ifp-folder', '/home/me/newone')
    await choice()
    const m = h.calls.length
    await click('Add project', 0); s[name] = summary(h, m)
  }
}
{
  // a new client with a name, clone source, existing channel (a bound one is taken)
  const h = await loaded(); const s = {}
  await openForm(h)
  await type('ifp-client', '__new__'); await type('ifp-new-client', 'Bad Client'); s.clientProblem = pageText()
  await type('ifp-new-client', 'fresh'); await type('ifp-new-name', 'Fresh Ltd'); await type('ifp-slug', 'cloned')
  await choose('ifp-source-clone')
  s.folder = val('ifp-folder')
  await type('ifp-clone', 'git@example.org:fresh/cloned.git')
  await choose('ifp-discord-existing')
  s.channelsCall = pending(h, '/discord/channels') ? 'pending' : 'none'
  await reply(h, '/discord/channels', CHANNELS)
  s.channelOptions = options('ifp-channel')
  const m = h.calls.length
  await click('Add project', 0)
  s.problemShown = pageText().includes('Choose a channel')
  s.callsAfterInvalid = h.calls.length - m
  await type('ifp-channel', '600000000000000003')
  await click('Add project', 0); s.first = summary(h, m)
  await reply(h, '/clients', { client: { slug: 'fresh' } })
  s.then = summary(h, m + 1)
  await fail(h, '/projects', new Error('409: {"detail":"project \'cloned\' already exists"}'))
  s.error = pageText()
  s.stillOpen = has('ifp-clone'); s.enabledAgain = !buttonDisabled('Add project', 0)
  s.ownerLookups = h.calls.filter(c => c.path === '/github/owners').length
  out.scenarios.addClone = s
}
{
  // an existing folder; a client with its own data directory; lookups that fail leave the form usable
  const h = await loaded(); const s = {}
  await openForm(h)
  await type('ifp-client', 'zeta'); await type('ifp-slug', 'old')
  await fail(h, '/github/owners', new Error('503: {"detail":"gh is not installed or not on PATH"}'))
  s.ownersError = pageText()
  s.formUsable = !byId('ifp-slug').props.disabled
  await choose('ifp-source-path')
  s.folder = val('ifp-folder')
  await type('ifp-folder', '/home/me/old')
  await choose('ifp-discord-existing')
  await fail(h, '/discord/channels', new Error('503: {"detail":"DISCORD_BOT_TOKEN is not set in this process: the gateway process must have it"}'))
  s.channelsError = pageText()
  await type('ifp-channel-id', '987654321098765432')
  const m = h.calls.length
  await click('Add project', 0); s.post = summary(h, m)
  out.scenarios.addPath = s
}
{
  // problems are shown beside the field, nothing is sent
  const h = await loaded(); const s = {}
  await openForm(h)
  await reply(h, '/github/owners', OWNERS)
  const m = h.calls.length
  await click('Add project', 0)
  s.text = pageText(); s.calls = h.calls.length - m
  out.scenarios.addInvalid = s
}
{
  // a failing settings request: the folder is not guessed and the rest of the form works
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/clients/full', { clients: CLIENTS })
  await fail(h, '/settings', new Error('500: {"detail":"settings are broken"}'))
  await reply(h, '/projects?cards=true&open=true', { projects: [] })
  await click('Add project', 0)
  await type('ifp-client', 'acme'); await type('ifp-slug', 'abc')
  const m = h.calls.length
  await reply(h, '/github/owners', OWNERS)
  await click('Add project', 0)
  out.scenarios.noSettings = { folder: val('ifp-folder'), error: sourceReasons().includes('settings are broken'), post: summary(h, m).filter(c => c[0] === 'POST') }
}
{
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/clients/full', { clients: [] })
  await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=true&open=true', { projects: [] })
  const projectsText = pageText(); await click('Clients')
  out.scenarios.empty = { text: projectsText, clientsText: pageText() }
}

// next step for each state
{
  const states = [
    w('plan', 'acme', { discordChannel: '123456789012345678' }),
    w('pm', 'acme', { state: { exists: true, configured: false, spec: true, openCards: null } }),
    w('done', 'acme', { state: { exists: true, configured: true, spec: false, openCards: null } }),
    w('gone', 'acme', { state: { exists: false, configured: false, spec: false, openCards: null } }),
    w('legacy', 'acme', { state: undefined })
  ]
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: { ...SETTINGS, pmProfile: 'boss' }, file: {} })
  await fail(h, '/projects?cards=true&open=true', new Error('No counts.'))
  await reply(h, '/projects?cards=false', { projects: states })
  const s = {}
  await click('Refresh')
  s.loadingCounts = pageText()
  await reply(h, '/projects?cards=true&open=true', { projects: states.map(p => ({ ...p, cards: {}, state: p.state ? { ...p.state, openCards: p.state.configured ? 4 : 0 } : undefined })) })
  s.all = ''
  for (const project of states) {
    await openProject(project.slug)
    s.all += ' ' + pageText()
    await click('Back to projects')
  }
  await openProject('plan')
  await click('Copy the text', 0); s.clip1 = [...h.clipboard]
  await click('Repository is empty', 0); s.afterEmpty = pageText()
  await click('Copy the text', 0); s.clip2 = [...h.clipboard]
  await click('Back to projects'); await openProject('pm')
  await click('Copy the command', 0); s.clip3 = [...h.clipboard]
  s.copyNote = pageText().includes('Copied.')
  await click('Back to projects'); await openProject('plan')
  await click('Open a new chat with this text', 0)
  s.chat = JSON.parse(JSON.stringify({ newChats: globalThis.__host.newChats, drafts: globalThis.__host.drafts }))
  s.chatNote = pageText().includes('The text is in the input of a new chat (profile boss)')
  out.scenarios.nextStep = s
}
{
  // no channel: the command; the copy control can fail; the chat control can fail
  const h = makeCtx('pending', { clipboardFails: true }); mountRoot(h)
  await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=true&open=true', { projects: [w('solo', 'acme', { path: '/src/acme/solo' })] })
  await openProject('solo')
  const s = { text: pageText() }
  await click('Copy the command', 0); s.clip = [...h.clipboard]; s.copyFailed = pageText().includes('Could not copy')
  globalThis.__host.draftAnswers = [false, false, false]
  await click('Open a new chat with this text', 0); s.chatFailed = pageText().includes('did not take the text')
  globalThis.__host.newChatFails = true
  await click('Open a new chat with this text', 0); s.chatThrew = pageText().includes('Could not open a chat: no chat')
  out.scenarios.nextStepNoChannel = s
}
{
  // a new repository is known to be empty: the planner wording comes first, and the just-added box shows it
  const h = await loaded(); const s = {}
  await openForm(h)
  await type('ifp-client', 'acme'); await type('ifp-slug', 'brand')
  await reply(h, '/github/owners', OWNERS)
  await click('Add project', 0)
  const fresh = w('brand', 'acme')
  await reply(h, '/projects', { project: fresh, created: { repo: true } })
  await reply(h, '/projects?cards=true&open=true', { projects: [...REGISTRY, fresh].map(p => ({ ...p, cards: {} })) })
  assert.equal(textOf(focused()), 'brand')
  assert.ok(hasButton('Back to projects'))
  s.text = pageText()
  s.nextStepPanels = (s.text.match(/Next step/g) || []).length
  s.promptCount = (s.text.match(/Repository: \/src\/brand/g) || []).length
  let banner = null
  walk(tree, n => { if (n.props.style && n.props.style.border && n.kids[0] && textOf(n.kids[0]).includes('Project brand was added.')) banner = textOf(n) })
  s.banner = banner.replace(/\s+/g, ' ')
  assert.equal(s.nextStepPanels, 1)
  for (const project of REGISTRY) {
    await click('Back to projects'); await openProject(project.slug)
    s.nextStepPanels += (pageText().match(/Next step/g) || []).length
  }
  out.scenarios.freshRepo = s
}

// the settings page
{
  const h = makeCtx(); mountRoot(h, 'settings')
  const s = { call: summary(h) }
  s.loading = pageText().includes('Loading the settings')
  await reply(h, '/settings', { settings: { ...SETTINGS, dataDir: '~/code', github: { owner: 'acme-org', visibility: 'internal' }, discord: { guildId: '800000000000000001', freeResponse: false }, ideas: { notifyChannel: '900000000000000002', notifyUser: '900000000000000003' } }, file: {} })
  s.values = ['ifs-dataDir', 'ifs-pmProfile', 'ifs-boardPrefix', 'ifs-owner', 'ifs-visibility', 'ifs-guildId', 'ifs-notifyChannel', 'ifs-notifyUser'].map(id => val(id))
  s.free = byId('ifs-freeResponse').props.checked
  await type('ifs-pmProfile', 'Bad Name'); await type('ifs-guildId', '12'); await type('ifs-notifyChannel', '7'); await type('ifs-notifyUser', 'abc')
  s.problems = pageText(); s.saveDisabled = buttonDisabled('Save settings')
  const n = h.calls.length
  await type('ifs-pmProfile', 'boss'); await type('ifs-guildId', ''); await type('ifs-notifyChannel', '900000000000000009'); await type('ifs-notifyUser', ''); await type('ifs-owner', ''); await type('ifs-boardPrefix', 'pm-')
  await check('ifs-freeResponse', true); await type('ifs-visibility', 'public')
  await click('Save settings'); s.put = summary(h, n)
  s.busy = buttonDisabled('Save settings')
  await reply(h, '/settings', { settings: { ...SETTINGS, pmProfile: 'boss', boardPrefix: 'pm-', github: { owner: null, visibility: 'public' } }, file: {} })
  s.saved = pageText().includes('Saved.'); s.afterSave = [val('ifs-pmProfile'), val('ifs-owner'), val('ifs-visibility')]
  await click('Save settings'); await fail(h, '/settings', new Error('400: {"detail":"pmProfile \'x\' is not valid"}'))
  s.error = pageText()
  out.scenarios.settings = s
}
{
  const h = makeCtx(); mountRoot(h, 'settings')
  await fail(h, '/settings', new Error('503: {"detail":"projects.py is not installed at /h/issue-flow/projects.py"}'))
  const s = { text: pageText(), saveDisabled: buttonDisabled('Save settings') }
  await click('Retry'); s.retry = summary(h)
  out.scenarios.settingsFail = s
}

// the clients section: one compact read-only row per client; Edit opens its fields
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Clients')
  s.text = pageText()
  s.inputsBefore = ['name', 'owner', 'category', 'dir'].some(k => has('ifp-c-' + k + '-acme'))
  s.editButtons = findButtons(x => textOf(x).trim() === 'Edit').length
  s.saveButtonsBefore = findButtons(x => textOf(x).trim() === 'Save client').length
  s.removeButtons = findButtons(x => textOf(x).trim() === 'Remove client').length
  await click('Edit', 0)
  s.inputsAfter = ['name', 'owner', 'category', 'dir'].every(k => has('ifp-c-' + k + '-acme'))
  s.saveButtonsEditing = findButtons(x => textOf(x).trim() === 'Save client').length
  s.saveDisabledAtFirst = buttonDisabled('Save client', 0)
  await type('ifp-c-name-acme', 'Acme Inc'); await type('ifp-c-owner-acme', ''); await type('ifp-c-dir-acme', '/data/acme')
  await click('Save client', 0); await reply(h, '/clients/full', { clients: CLIENTS }); s.patch = summary(h, n)
  s.busy = buttonDisabled('Save client', 0)
  await fail(h, '/clients/acme', new Error('400: {"detail":"name is not valid"}')); s.error = pageText(); s.stillEditing = has('ifp-c-name-acme')
  await click('Edit', 0)   // the next client: empty
  await type('ifp-c-category-empty', '12'); s.badCategory = pageText().includes('Discord category: an id of 17 to 20 digits.')
  s.saveBlocked = buttonDisabled('Save client', 1)
  await type('ifp-c-category-empty', '')
  await click('Cancel', 1); s.cancelClosesEmpty = !has('ifp-c-name-empty')
  await click('Cancel', 0); s.cancelClosesAcme = !has('ifp-c-name-acme')
  s.afterCancel = pageText()
  const m = h.calls.length
  await click('Remove client', 0); s.confirmShown = pageText().includes('Remove client empty?'); s.afterClick = h.calls.length - m
  await click('Confirm remove client'); s.delete = summary(h, m)
  await reply(h, '/clients/empty', { removed: 'empty' }); s.reload = summary(h, m + 1).map(c => c[1]).filter(p => p === '/clients/full')
  await click('Add client'); await type('ifp-nc-slug', 'Bad'); s.addProblem = pageText().includes('Slug: lowercase')
  await type('ifp-nc-slug', 'newco'); await type('ifp-nc-name', 'New Co'); await type('ifp-nc-owner', 'newco-org'); await type('ifp-nc-category', '700000000000000009')
  const k = h.calls.length
  await click('Save new client'); s.post = summary(h, k)
  out.scenarios.clients = s
}

// the Discord channel names: a lookup beside the registry, on the first load and on Refresh; neither waits for the other
{
  const named = [
    w('widgets', 'acme', { discordChannel: '600000000000000002' }),
    w('gadgets', 'acme', { discordChannel: '123456789012345678', state: { exists: true, configured: false, spec: true, openCards: null } })
  ]
  const h = makeCtx(); mountRoot(h); const s = {}
  await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: SETTINGS, file: {} })
  s.lookupsBeforeRegistry = h.calls.filter(c => c.path === '/discord/channels').length
  await reply(h, '/projects?cards=true&open=true', { projects: named.map(p => ({ ...p, cards: {} })) })   // the list does not wait for the names
  s.afterRegistry = summary(h).filter(c => c[1] === '/discord/channels' || c[1].startsWith('/projects'))
  s.listDone = pageText().includes('no cards') && !pageText().includes('#widgets')
  await openProject('widgets')
  s.idsWhileLoading = pageText().includes('600000000000000002') && !pageText().includes('#widgets')
  await reply(h, '/discord/channels', CHANNELS)
  s.titled = findAll('span', x => x.props.title === '600000000000000002').map(x => [textOf(x).trim(), x.props.title])
  s.text = pageText()
  await click('Back to projects'); await openProject('gadgets')
  s.unknown = findAll('span', x => x.props.title === '123456789012345678').map(x => [textOf(x).trim(), x.props.title])
  s.text += ' ' + pageText()
  await click('Back to projects')
  s.lookups = h.calls.filter(c => c.path === '/discord/channels').length
  await click('Refresh', 0)
  await reply(h, '/projects?cards=true&open=true', { projects: named.map(p => ({ ...p, cards: {} })) })
  s.lookupsAfterRefresh = h.calls.filter(c => c.path === '/discord/channels').length
  await openProject('widgets')
  s.stillNamed = pageText().includes('#widgets')
  out.scenarios.channelNames = s
}
{
  const h = makeCtx(); mountRoot(h); const s = {}
  const named = [w('widgets', 'acme', { discordChannel: '600000000000000002' })]
  await fail(h, '/discord/channels', new Error('503: {"detail":"DISCORD_BOT_TOKEN is not set"}'))
  await reply(h, '/projects?cards=true&open=true', { projects: named.map(p => ({ ...p, cards: {} })) })
  s.text = pageText()
  const reasons = sourceReasons()
  await openProject('widgets')
  out.scenarios.channelNamesFail = { text: s.text + ' ' + pageText(), reasons }
}

// the kind of each button: Button for the one primary action of an area, plain buttons for the rest
{
  const h = await loaded(); const s = { kinds: {}, styles: {} }
  const note = label => { s.kinds[label] = kindOf(label) }
  const plain = label => findButtons(x => textOf(x).trim() === label)[0].props.style
  ;['Refresh', 'Add project'].forEach(note)
  await openProject('widgets')
  ;['Edit channel', 'Usage', 'Remove', 'Copy the text', 'Repository is empty'].forEach(note)
  s.styles.remove = plain('Remove')
  await click('Remove', 0); note('Confirm remove'); s.styles.confirm = plain('Confirm remove')
  await click('Back to projects')
  await click('Add project', 0)       // opens the form: its submit is the only Add project
  note('Add project'); s.kinds.formCancel = kindOf('Cancel')
  await click('Clients')
  ;['Add client', 'Edit'].forEach(note)
  s.styles.edit = plain('Edit')
  await click('Edit', 0); note('Save client')
  s.kinds.clientCancel = kindOf('Cancel')
  out.scenarios.buttonKinds = s
  const hs = makeCtx(); mountRoot(hs, 'settings'); await reply(hs, '/settings', { settings: SETTINGS, file: {} })
  s.settings = { save: kindOf('Save settings'), reload: kindOf('Reload') }
  await click('Reload'); s.reloadDisabledWhileBusy = buttonDisabled('Reload')
  s.reloadDisabledStyle = findButtons(x => textOf(x).trim() === 'Reload')[0].props.style.opacity
}

// the add form: three titled groups, wrap layout, label above control, top-aligned
{
  const h = await loaded(); const s = {}
  await click('Add project', 0)
  await type('ifp-client', '__new__')
  const holds = (node, id) => { let f = false; walk(node, x => { if (x.props && x.props.id === id) f = true }); return f }
  const groups = []
  walk(tree, n => {
    const t = n.kids[0] && typeof n.kids[0] === 'object' && n.kids[0].tag === 'span' ? textOf(n.kids[0]).trim() : ''
    if (['Project', 'Code', 'Discord'].includes(t) && n.props.style && n.props.style.border) groups.push({ title: t, style: n.props.style, ids: ['ifp-client', 'ifp-new-client', 'ifp-new-name', 'ifp-slug', 'ifp-source-repo', 'ifp-folder', 'ifp-owner', 'ifp-discord-none'].filter(id => holds(n, id)) })
  })
  s.groups = groups.map(g => [g.title, g.ids])
  s.groupShrink = groups.map(g => g.style.flexShrink)
  s.formShrink = null
  walk(tree, n => { if (n.props.style && n.props.style.border && n.kids.some(k => k && k.tag === 'span' && textOf(k).trim() === 'Add project')) s.formShrink = n.props.style.flexShrink })
  // every field: label first, control second, wrapper top-aligned; every wrap row top-aligned
  const fields = []
  walk(tree, n => { if (n.tag === 'div' && n.kids[0] && n.kids[0].tag === 'label' && n.kids[1] && ['input', 'select'].includes(n.kids[1].tag)) fields.push({ id: n.kids[1].props.id, style: n.props.style }) })
  s.fieldCount = fields.length
  s.fieldAligns = [...new Set(fields.map(f => f.style.alignItems))]
  s.fieldGrows = [...new Set(fields.map(f => String(f.style.flex)))]
  const rows = []
  walk(tree, n => { if (n.props.style && n.props.style.flexWrap === 'wrap' && fields.some(f => holds(n, f.id)) && !n.kids.some(k => k && k.tag === 'div' && k.kids[0] && k.kids[0].tag === 'label' && false)) rows.push(n.props.style.alignItems) })
  s.rowAligns = [...new Set(rows)]
  s.firstRow = null
  walk(tree, n => { if (!s.firstRow && n.props.style && n.props.style.flexWrap === 'wrap' && holds(n, 'ifp-client') && holds(n, 'ifp-slug') && !holds(n, 'ifp-source-repo')) s.firstRow = { ids: ['ifp-client', 'ifp-new-client', 'ifp-new-name', 'ifp-slug'].filter(id => holds(n, id)), alignItems: n.props.style.alignItems } })
  s.hintUnderField = null
  walk(tree, n => { if (n.tag === 'div' && n.kids[1] && n.kids[1].props && n.kids[1].props.id === 'ifp-slug') s.hintUnderField = [n.kids.length, textOf(n.kids[2]).trim()] })
  s.text = pageText()
  out.scenarios.addLayout = s
}


// ---- spec review (contract 11.7) -------------------------------------------------------------
const PLAN_PAGE = 'html/page-plan.html'
const sec = (...names) => [{ id: 'page-title', title: 'Title' }, ...names.map(n => ({ id: n, title: n.toUpperCase() }))]
const pg = (path, id, title, kind, sections, rendered = true) => ({ path, id, title, kind, sections, rendered })
const SPEC = {
  exists: true, status: 'review', title: 'Gadgets', rendered: true, stale: false, commentsError: null, warnings: [],
  pages: [
    pg('spec.html', 'index', 'Gadgets', 'index', sec('overview')),
    pg('html/feature-a.html', 'feature-a', 'Alpha', 'feature', sec('a-purpose', 'a-flows')),
    pg(PLAN_PAGE, 'page-plan', 'Plan', 'page', sec('order')),
    pg('mockups/m.html', null, 'm.html', 'mockup', [])
  ],
  comments: [
    { id: 'c-aaaaaaaaaa', page: 'index', section: 'overview', status: 'open', date: '2026-12-02', body: 'Old open comment', removable: false },
    { id: 'c-bbbbbbbbbb', page: 'feature-a', section: 'a-purpose', status: 'resolved', date: '2026-12-01', body: 'Done one', removable: false }
  ],
  open: 1
}
const showPath = '/projects/gadgets/spec'
const gadgetsSection = 'ifp-spec-project-key-gadgets-section'
const gadgetsComment = 'ifp-spec-project-key-gadgets-text'
const pagePath = p => showPath + '/page?path=' + encodeURIComponent(p)
const decodeUrl = url => { const m = /^data:text\/html;charset=utf-8;base64,(.*)$/.exec(url); return m ? Buffer.from(m[1], 'base64').toString('utf8') : null }
const frameInfo = () => { const f = findAll('iframe'); return f.length ? { src: decodeUrl(f[0].props.src), title: f[0].props.title, sandbox: f[0].props.sandbox } : null }
const guestWindow = () => globalThis.__frames && globalThis.__frames.last && globalThis.__frames.last.contentWindow
async function post(h, event) {
  h.listeners.filter(l => l.active && l.type === 'message' && l.target === globalThis.window).forEach(l => l.fn(event))
  render(); await settle()
}
async function clickLast(label) { // the spec view comes after the rows: its buttons are the last of their label
  const all = findButtons(n => textOf(n).trim() === label)
  await click(label, all.length - 1)
}
async function openSpec(spec = SPEC, firstPage = 'spec.html', pageHtml = '<p>index page</p>') {
  const h = await loaded(); const n = h.calls.length
  await openProject('gadgets'); await click('Spec')
  await reply(h, showPath, spec)
  if (firstPage) await reply(h, pagePath(firstPage), { path: firstPage, html: pageHtml, warnings: [] })
  return { h, n }
}
// Hidden forms still participate in label and description lookup.
{
  const { h } = await openSpec()
  await click('Back to projects'); await openProject('zed'); await click('Spec')
  await reply(h, '/projects/zed/spec', SPEC)
  await reply(h, '/projects/zed/spec/page?path=spec.html', { path: 'spec.html', html: '<p>Zed</p>', warnings: [] })
  const labels = []
  walkAll(tree, n => { if (n.tag === 'label' && textOf(n).trim() === 'Comment') labels.push(n.props.htmlFor) })
  assert.equal(labels.length, 2)
  const target = id => {
    const matches = []
    walkAll(tree, n => { if (n.props?.id === id) matches.push(n) })
    assert.equal(matches.length, 1, id)
    assert.equal(matches[0], byId(id))
    return matches[0]
  }
  const field = label => target(findAll('label', n => textOf(n).trim() === label)[0].props.htmlFor)
  assert.equal(field('Section').tag, 'select')
  assert.equal(field('Comment').tag, 'textarea')
  const note = () => textOf(target(field('Comment').props['aria-describedby'])).trim()
  assert.equal(note(), 'Written to docs/specs/review-comments.md; the PM reads it on the next round.')
  await type(field('Comment').props.id, '## sneaky')
  assert.equal(note(), 'No line of a comment may start with "##", "status:" or "date:": the comment file would read it as another block.')
}
// A board answer replaces one card with two. The forms below the cards keep their place.
{
  const card = id => ({ id, title: id, status: 'running' })
  const project = { ...REGISTRY[1], openCards: [card('old')] }
  const h = await loaded([project])
  await click('Refresh'); await reply(h, '/discord/channels', CHANNELS)
  await openProject('gadgets')
  await click('Spec'); await reply(h, showPath, SPEC)
  await reply(h, pagePath('spec.html'), { path: 'spec.html', html: '<p>index page</p>', warnings: [] })
  await click('Edit channel'); await fail(h, '/discord/channels', new Error('offline'))
  const field = () => findAll('input', n => n.props.placeholder === 'channel id')[0]
  field().props.onChange({ target: { value: '987654' } }); render()
  rt.focus = field().path
  const frame = findAll('iframe')[0].path
  await reply(h, '/projects?cards=true&open=true', { projects: [{ ...project, openCards: [card('first'), card('second')] }] })
  assert.equal(focused(), field())
  assert.equal(field().props.value, '987654')
  assert.equal(findAll('iframe')[0].path, frame)
  assert.doesNotMatch(pageText(), /old running/)
  assert.match(pageText(), /Work in progress first running · age unknown second running · age unknown/)
  assert.match(pageText(), /Project details Repository/)
}
{
  // the control: only a project with a spec has it
  const s = {}
  const count = async state => {
    await loaded([w('solo', 'acme', state === undefined ? { state: undefined } : { state })])
    await openProject('solo')
    return findButtons(x => textOf(x).trim() === 'Spec').length
  }
  s.withSpec = await count({ exists: true, configured: false, spec: true, openCards: null })
  s.configuredWithSpec = await count({ exists: true, configured: true, spec: true, openCards: null })
  s.withoutSpec = await count({ exists: true, configured: false, spec: false, openCards: null })
  s.noState = await count(undefined)
  await loaded(); s.count = 0
  for (const project of REGISTRY) {
    await openProject(project.slug)
    s.count += findButtons(x => textOf(x).trim() === 'Spec').length
    if (hasButton('Spec')) s.kind = kindOf('Spec')
    await click('Back to projects')
  }
  out.scenarios.specControl = s
}
{
  // open, list, first page, navigation by the list, by a message of the frame
  const h = await loaded(); const n = h.calls.length; const s = {}
  globalThis.__frames = { renders: [], warnings: [], problems: [], last: null }
  await openProject('gadgets'); await click('Spec')
  s.showCall = summary(h, n); s.loadingText = pageText().includes('Loading the spec…'); s.controlDisabled = buttonDisabled('Spec', 0)
  s.listenersAfterOpen = h.listeners.filter(l => l.active).map(l => [l.type, l.target === globalThis.window])
  await reply(h, showPath, SPEC)
  s.pageCall = summary(h, n + 1); s.loadingPage = pageText().includes('Loading the page…'); s.listDisabledWhileLoading = buttonDisabled('Alpha'); s.noFrameYet = findAll('iframe').length
  await reply(h, pagePath('spec.html'), { path: 'spec.html', html: '<p>index \u00e9 \u65e5\u672c page</p>', warnings: ['assets/x.js: left out (boom)'] })
  s.text = pageText(); s.frame = frameInfo(); s.frames = globalThis.__frames.renders.length
  s.frameProps = globalThis.__frames.renders[0].props; s.problems = globalThis.__frames.problems.slice(); s.warnings = globalThis.__frames.warnings.slice()
  s.groups = ['Index', 'Features', 'Pages', 'Mockups'].map(t => s.text.indexOf(t))
  s.listEnabled = !buttonDisabled('Alpha')
  s.kinds = { reload: kindOf('Reload'), close: kindOf('Close'), list: kindOf('Alpha'), copy: findButtons(x => textOf(x).trim() === 'Copy the text').slice(-1)[0].tag }
  s.optionsIndex = options(gadgetsSection).map(o => [o.value, o.label])
  s.commentsHere = s.text.includes('Old open comment') && !s.text.includes('Done one')
  // navigation by the list
  const m = h.calls.length
  await click('Alpha'); s.navCall = summary(h, m); s.secondClickDisabled = buttonDisabled('Plan')
  s.stillOld = frameInfo().src
  await reply(h, pagePath('html/feature-a.html'), { path: 'html/feature-a.html', html: '<p>alpha</p>', warnings: [] })
  s.alpha = { frame: frameInfo(), text: pageText(), options: options(gadgetsSection).map(o => o.value), same: globalThis.__frames.renders.length }
  const guest = guestWindow(); s.guestStays = globalThis.__frames.last.contentWindow === guest
  // navigation by a message
  const k = h.calls.length
  const nav = path => ({ type: 'ifp-spec-nav', path })
  await post(h, { source: guest, data: nav(PLAN_PAGE) }); s.msgCall = summary(h, k)
  await post(h, { source: guest, data: nav('spec.html') }); s.msgWhileLoading = h.calls.length - k    // ignored: a page is loading
  await reply(h, pagePath(PLAN_PAGE), { path: PLAN_PAGE, html: '<p>plan</p>', warnings: [] })
  s.plan = frameInfo().src
  const j = h.calls.length
  const rejected = {}
  await post(h, { source: {}, data: nav('spec.html') }); rejected.otherSource = h.calls.length - j
  await post(h, { source: undefined, data: nav('spec.html') }); rejected.noSource = h.calls.length - j
  await post(h, { source: globalThis.window, data: nav('spec.html') }); rejected.appWindow = h.calls.length - j
  await post(h, { source: guest, data: { type: 'hermes-guest-loaded' } }); rejected.loadedMessage = h.calls.length - j
  await post(h, { source: guest, data: { type: 'other', path: 'spec.html' } }); rejected.otherType = h.calls.length - j
  await post(h, { source: guest, data: { type: 'ifp-spec-nav', path: 5 } }); rejected.pathNotText = h.calls.length - j
  await post(h, { source: guest, data: { type: 'ifp-spec-nav' } }); rejected.noPath = h.calls.length - j
  await post(h, { source: guest, data: 'ifp-spec-nav' }); rejected.text = h.calls.length - j
  await post(h, { source: guest, data: null }); rejected.nothing = h.calls.length - j
  await post(h, { source: guest }); rejected.noData = h.calls.length - j
  await post(h, null); rejected.noEvent = h.calls.length - j
  s.rejected = rejected; s.noteBefore = pageText().includes('is not a page of this spec')
  await post(h, { source: guest, data: nav('../secret.html') }); s.unknownCalls = h.calls.length - j; s.unknownNote = pageText().includes('The link points to ../secret.html, which is not a page of this spec.')
  await post(h, { source: guest, data: nav('features/a.md') }); s.mdCalls = h.calls.length - j
  s.stillPlan = frameInfo().src
  // a mockup: no comments of its own
  await post(h, { source: guest, data: nav('mockups/m.html') }); await reply(h, pagePath('mockups/m.html'), { path: 'mockups/m.html', html: '<p>mockup</p>', warnings: [] })
  s.mockup = { text: pageText(), form: has(gadgetsComment), frame: frameInfo().src }
  // a failing page request leaves the frame and the chosen page
  await click('Alpha'); await fail(h, pagePath('html/feature-a.html'), new Error('404: {"detail":"projects.py: no such file in docs/specs: html/feature-a.html"}'))
  s.pageFail = { text: pageText(), frame: frameInfo().src, chosen: pageText().includes('Comments on m.html'), enabled: !buttonDisabled('Alpha') }
  // reload keeps the page; the listener goes with the view
  const r = h.calls.length
  await click('Reload'); s.reloadFirst = summary(h, r).filter(c => !c[1].endsWith('/pm-session')); s.reloadAsksPm = summary(h, r).filter(c => c[1].endsWith('/pm-session')).length; s.reloadDisabled = buttonDisabled('Loading')
  await reply(h, showPath, SPEC); s.reloadThen = summary(h, r + 1).filter(c => !c[1].endsWith('/pm-session'))
  await reply(h, pagePath('mockups/m.html'), { path: 'mockups/m.html', html: '<p>mockup again</p>', warnings: [] })
  await click('Close'); s.stillOpen = pageText().includes('Spec of gadgets'); s.listenersAfterClose = h.listeners.filter(l => l.active).length
  const c = h.calls.length
  await post(h, { source: guest, data: nav('spec.html') }); s.afterClose = h.calls.length - c
  await click('Spec'); s.reopen = summary(h, c)
  out.scenarios.specView = s
}
{
  // the comment form and list, one request in flight, errors as text
  const { h } = await openSpec(); const s = {}
  await click('Alpha'); await reply(h, pagePath('html/feature-a.html'), { path: 'html/feature-a.html', html: '<p>alpha</p>', warnings: [] })
  s.addDisabledAtFirst = buttonDisabled('Add comment'); s.kind = kindOf('Add comment')
  await type(gadgetsComment, '## sneaky'); s.problem = pageText().includes('No line of a comment may start with'); s.problemDisabled = buttonDisabled('Add comment')
  await type(gadgetsComment, 'status: x'); s.problem2 = pageText().includes('No line of a comment may start with')
  await type(gadgetsComment, 'x'.repeat(8001)); s.tooLong = pageText().includes('at most 8000 characters'); s.tooLongDisabled = buttonDisabled('Add comment')
  await type(gadgetsComment, 'bell\u0007'); s.control = pageText().includes('no control characters')
  await type(gadgetsComment, '   '); s.blankDisabled = buttonDisabled('Add comment')
  const n = h.calls.length
  await type(gadgetsSection, 'a-flows'); await type(gadgetsComment, '  Explain the flows.\nTwo lines.  ')
  await click('Add comment'); s.post = summary(h, n); s.busy = { add: buttonDisabled('Add comment'), text: !!byId(gadgetsComment).props.disabled, section: byId(gadgetsSection).props.disabled, saving: pageText().includes('Saving the comment…') }
  await fail(h, showPath + '/comments', new Error('409: {"detail":"projects.py: review-comments.md is not UTF-8 text; it is not rewritten"}'))
  s.error = pageText(); s.textKept = val(gadgetsComment); s.enabledAgain = !buttonDisabled('Add comment')
  await click('Add comment'); s.again = summary(h, n + 1)
  const mine = { id: 'c-cccccccccc', page: 'feature-a', section: 'a-flows', status: 'open', date: '2026-12-02', body: 'Explain the flows.\nTwo lines.', removable: true, author: 'Ana' }
  await reply(h, showPath + '/comments', { comment: mine, open: 2 })
  s.after = pageText(); s.textCleared = val(gadgetsComment); s.sectionKept = val(gadgetsSection); s.errorGone = !pageText().includes('not rewritten')
  s.removeButtons = findButtons(x => textOf(x).trim() === 'Remove comment').length
  const m = h.calls.length
  await click('Remove comment'); s.del = summary(h, m); s.delBusy = { remove: buttonDisabled('Remove comment'), add: buttonDisabled('Add comment') }
  await fail(h, showPath + '/comments/c-cccccccccc', new Error('409: {"detail":"projects.py: comment c-cccccccccc cannot be removed: it is resolved, only an open comment can be"}'))
  s.delError = pageText().includes('it is resolved'); s.stillThere = pageText().includes('Explain the flows.')
  await click('Remove comment'); await reply(h, showPath + '/comments/c-cccccccccc', { removed: 'c-cccccccccc', open: 1 })
  s.removed = !pageText().includes('Explain the flows.'); s.handOffAfter = pageText().includes('I left 1 review comment on the spec. Revise.')
  // the whole page, no section: the body has no `section`
  await type(gadgetsSection, ''); await type(gadgetsComment, 'Whole page.')
  const q = h.calls.length
  await click('Add comment'); s.wholePage = summary(h, q)
  out.scenarios.specComments = s
}
{
  // notices, and the text for the PM
  const s = {}
  let r = await openSpec({ ...SPEC, stale: true })
  s.stale = pageText()
  r = await openSpec({ ...SPEC, rendered: false, pages: SPEC.pages.map(p => ({ ...p, rendered: false })) }, null)
  s.missing = { text: pageText(), pageCalls: r.h.calls.filter(c => c.path.includes('/spec/page')).length, frame: findAll('iframe').length }
  await click('Alpha'); s.missingChoose = { text: pageText(), pageCalls: r.h.calls.filter(c => c.path.includes('/spec/page')).length, form: has(gadgetsComment), options: options(gadgetsSection).map(o => o.value) }
  r = await openSpec({ ...SPEC, exists: false, pages: [], comments: [], open: 0 }, null)
  s.none = { text: pageText(), frame: findAll('iframe').length, calls: r.h.calls.filter(c => c.path.includes('/spec')).length }
  r = await openSpec({ ...SPEC, comments: [{ ...SPEC.comments[0], status: 'resolved' }], open: 0, warnings: ['features: features/x.md skipped: boom'] })
  s.approved = pageText(); s.approvedClip = null
  await clickLast('Copy the text'); s.approvedClip = r.h.clipboard.slice(); s.copied = pageText().includes('Copied.')
  r = await openSpec({ ...SPEC, comments: [{ ...SPEC.comments[0] }, { ...SPEC.comments[0], id: 'c-dddddddddd' }, { ...SPEC.comments[1], status: 'open', id: 'c-eeeeeeeeee' }], open: 3 })
  s.three = pageText(); await clickLast('Copy the text'); s.threeClip = r.h.clipboard.slice()
  const failing = makeCtx('pending', { clipboardFails: true }); mountRoot(failing)
  for (const [path, value] of [['/clients/full', { clients: CLIENTS }], ['/settings', { settings: SETTINGS, file: {} }], ['/projects?cards=true&open=true', { projects: REGISTRY }], ['/discord/channels', CHANNELS]]) await reply(failing, path, value)
  await openProject('gadgets'); await click('Spec'); await reply(failing, showPath, SPEC); await reply(failing, pagePath('spec.html'), { path: 'spec.html', html: '<p>x</p>', warnings: [] })
  await clickLast('Copy the text'); s.copyFailed = pageText().includes('Could not copy. Select the text and copy it by hand.')
  r = await openSpec({ ...SPEC, commentsError: 'review-comments.md is not UTF-8 text; it is not rewritten', comments: [], open: 0 })
  s.commentsError = pageText()
  // where to give the text
  const withChannel = [{ ...REGISTRY[1], discordChannel: '123456789012345678' }]
  const hc = makeCtx(); mountRoot(hc)
  for (const [path, value] of [['/clients/full', { clients: CLIENTS }], ['/settings', { settings: { ...SETTINGS, pmProfile: 'boss' }, file: {} }], ['/projects?cards=true&open=true', { projects: withChannel }], ['/discord/channels', CHANNELS]]) await reply(hc, path, value)
  await openProject('gadgets'); await click('Spec'); await reply(hc, showPath, SPEC); s.whereChannel = pageText().includes('Give it to the PM in the Discord channel of this project.')
  const hp = makeCtx(); mountRoot(hp)
  for (const [path, value] of [['/clients/full', { clients: CLIENTS }], ['/settings', { settings: { ...SETTINGS, pmProfile: 'boss' }, file: {} }], ['/projects?cards=true&open=true', { projects: [REGISTRY[1]] }], ['/discord/channels', CHANNELS]]) await reply(hp, path, value)
  await openProject('gadgets'); await click('Spec'); await reply(hp, showPath, SPEC); s.whereChat = pageText().includes('Give it to the PM in a chat: cd /src/gadgets && hermes -p boss')
  out.scenarios.specNotices = s
}
{
  // a failing spec request is text, Reload asks again, one request in flight
  const h = await loaded(); const s = {}
  await openProject('gadgets'); await click('Spec')
  s.reloadDisabledWhileLoading = buttonDisabled('Loading')
  await fail(h, showPath, new Error('404: {"detail":"projects.py: no project with slug \'gadgets\'"}'))
  s.error = pageText(); s.reloadEnabled = !buttonDisabled('Reload')
  const n = h.calls.length
  await click('Reload'); s.reload = summary(h, n).filter(c => !c[1].endsWith('/pm-session')); s.disabled = buttonDisabled('Loading')
  await reply(h, showPath, SPEC)
  await fail(h, pagePath('spec.html'), new Error('500: {"detail":"projects.py: spec path \'spec.html\' is not valid: larger than 8 MiB"}'))
  s.pageError = pageText(); s.noFrame = findAll('iframe').length; s.listStillThere = hasButton('Alpha')
  await click('Alpha'); s.afterError = h.calls.filter(c => c.path.includes('/spec/page')).map(c => c.path)
  out.scenarios.specFailure = s
}
{
  // the document of several megabytes is one text through dataUrl(): same bytes after decoding
  const big = ('<p>' + '\u00e9x</p>\n'.repeat(1000)).repeat(500) + '</body>'
  const { h } = await openSpec(SPEC, 'spec.html', big)
  const f = frameInfo()
  out.scenarios.specBig = { chars: big.length, bytes: Buffer.byteLength(big), urlChars: findAll('iframe')[0].props.src.length, same: f.src === big }
}
{
  // SandboxedFrame itself, as the reference describes it
  const sdk = await import('@hermes/plugin-sdk')
  const ref = { current: null }
  const run = props => { const before = globalThis.__frames.problems.length; const el = sdk.SandboxedFrame(props); return { el, newProblems: globalThis.__frames.problems.slice(before) } }
  const s = {}
  const a = run({ src: 'data:text/html;base64,AA==', title: 't', sandbox: 'allow-same-origin ALLOW-FORMS allow-popups allow-modals nope', ref })
  s.sandbox = a.el.props.sandbox; s.fixed = [a.el.props.loading, a.el.props.referrerPolicy]; s.ref = !!ref.current && !!ref.current.contentWindow
  s.default = run({ src: 'https://example.org/x', title: 't', sandbox: 'allow-same-origin' }).el.props.sandbox
  s.refused = ['file:///etc/passwd', 'javascript:alert(1)', 'blob:x', '/relative', 'ftp://x', ''].map(src => run({ src, title: 't' }).el)
  s.unknown = run({ src: 'https://example.org/', title: 't', srcdoc: '<b>', allow: 'camera', name: 'x' }).newProblems
  s.untitled = run({ src: 'https://example.org/' }).newProblems
  s.warnings = globalThis.__frames.warnings.length
  out.scenarios.frameStub = s
}

{
  // the PM conversation (contract 11.8): controls, where they appear, what they do and what they never do
  const SESSION = { id: '20261202_133109_2420660f', title: 'Planning gadgets', source: 'discord', lastActivityAt: 1764700000.5, profile: 'if-pm' }
  const host = () => globalThis.__host
  const resetHost = () => Object.assign(host(), { newChats: [], drafts: [], draftAnswers: [], newChatFails: false, opened: [], toasts: [], openFails: false, draftThrows: false })
  const pmPaths = h => h.calls.filter(c => c.path.endsWith('/pm-session')).map(c => c.path)
  const count = label => findButtons(x => textOf(x).trim() === label).length
  const PM_LABELS = ['Approve the spec', 'Ask for a revision', 'Open the PM conversation', 'Copy the text', 'Open a new chat with this text']
  let widgets
  const counts = () => Object.fromEntries(PM_LABELS.map(l => [l, widgets[l] + count(l)]))
  const snapshot = h => ({ opened: JSON.parse(JSON.stringify(host().opened)), drafts: JSON.parse(JSON.stringify(host().drafts)), toasts: JSON.parse(JSON.stringify(host().toasts)), clip: h.clipboard.slice(), newChats: host().newChats.length })
  // a loaded page whose pm-session requests are answered: gadgets (spec) and widgets (plan) with `sessions`
  async function withPm(sessions = { gadgets: SESSION, widgets: SESSION }, spec = SPEC, ctxOpts = {}, gadgets = {}) {
    resetHost()
    const projects = REGISTRY.map(p => p.slug === 'gadgets' ? { ...p, ...gadgets } : p)
    const h = makeCtx('pending', ctxOpts); mountRoot(h)
    await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: SETTINGS, file: {} })
    await reply(h, '/projects?cards=true&open=true', { projects: projects.map(p => ({ ...p, cards: { todo: 1 }, state: p.state ? { ...p.state, openCards: 1 } : undefined })) })
    await reply(h, '/discord/channels', CHANNELS)
    for (const slug of ['widgets', 'gadgets', 'zed']) {
      if (!h.calls.some(c => !c.done && c.path === '/projects/' + slug + '/pm-session')) continue
      const s = sessions[slug]
      if (s === 'pending') continue
      if (s instanceof Error) await fail(h, '/projects/' + slug + '/pm-session', s)
      else await reply(h, '/projects/' + slug + '/pm-session', { session: s === undefined ? null : s })
    }
    await openProject('widgets')
    widgets = Object.fromEntries(PM_LABELS.map(l => [l, count(l)]))
    await click('Back to projects'); await openProject('gadgets'); await click('Spec')
    await reply(h, showPath, spec)
    await reply(h, pagePath('spec.html'), { path: 'spec.html', html: '<p>x</p>', warnings: [] })
    return h
  }
  const more = async () => { for (let i = 0; i < 6; i++) await settle() }
  const s = {}

  // which projects ask, and what the request is
  {
    resetHost()
    const h = makeCtx(); mountRoot(h)
    const projects = [w('plan', 'acme'), w('hasspec', 'acme', { state: { exists: true, configured: false, spec: true, openCards: null, specStatus: 'draft' } }),
      w('done', 'acme', { state: { exists: true, configured: true, spec: false, openCards: null } }), w('gone', 'acme', { state: { exists: false, configured: false, spec: false, openCards: null } }),
      w('legacy', 'acme', { state: undefined }), w('zed', 'zeta', { state: { exists: true, configured: true, spec: true, openCards: null } })]
    await reply(h, '/projects?cards=true&open=true', { projects })
    s.asked = h.calls.filter(c => c.path.endsWith('/pm-session')).map(c => [c.options.method, c.path, c.options.body === undefined ? null : c.options.body])
  }

  s.pending = []
  for (const open of [0, 1]) {
    for (const failed of [false, true]) {
      const h = await withPm({ gadgets: 'pending' }, open ? SPEC : { ...SPEC, open, comments: [] })
      const label = open ? 'Ask for a revision' : 'Approve the spec'
      const disabled = buttonDisabled(label)
      button(label).props.onClick(); render(); await more()
      const before = [disabled, host().newChats.length, host().opened.length]
      if (failed) await fail(h, '/projects/gadgets/pm-session', new Error('Unavailable.'))
      else await reply(h, '/projects/gadgets/pm-session', { session: SESSION })
      await clickLast(label)
      s.pending.push([before, host().newChats.length, host().drafts.map(d => d[0])])
    }
  }
  {
    const h = await loaded([w('early', 'acme', { state: { exists: true, spec: false, planning: { stage: 'interview', openQuestions: 1 } } })])
    if (pmPaths(h).includes('/projects/early/pm-session')) await reply(h, '/projects/early/pm-session', { session: SESSION })
    await openProject('early')
    s.early = [pmPaths(h), count('Open the PM conversation')]
  }
  s.fresh = []
  for (const discordChannel of [null, '123456789012345678']) {
    for (const open of [0, 1]) {
      const h = await withPm({}, open ? SPEC : { ...SPEC, open, comments: [] }, {}, { discordChannel })
      const before = h.calls.length
      await clickLast(open ? 'Ask for a revision' : 'Approve the spec')
      s.fresh.push({ ...snapshot(h), profiles: host().newChats.slice(), requests: h.calls.length - before })
    }
  }
  s.resume = []
  for (const waitingFor of ['answers', 'approval', null]) {
    const planning = { skill: 'project-inherit', stage: waitingFor === 'answers' ? 'interview' : waitingFor ? 'review' : 'approved', waitingFor, openQuestions: 2 }
    const h = await withPm({}, SPEC, {}, { state: { ...REGISTRY[1].state, configured: true, planning } })
    const label = 'Go on with the plan'
    if (waitingFor) {
      await clickLast(label)
      await clickLast('Ask for a revision')
    }
    s.resume.push({ count: count(label), messages: findAll('span', n => /^(Planning is at|The spec waits)/.test(textOf(n))).map(textOf),
      profiles: host().newChats, drafts: host().drafts, clip: h.clipboard })
  }
  // Contract 12.52: "Approve the spec" is there only when the plan is ready for it.
  s.ready = {}
  for (const [name, status, planning, session] of [
    ['review', 'review', null], ['waits', 'draft', ['review', 'approval']], ['reviewSession', 'review', null, SESSION],
    ['draft', 'draft', null], ['noStatus', null, null], ['draftSession', 'draft', null, SESSION],
    ['seed', 'draft', ['survey', null]], ['writing', 'review', ['writing', null]], ['answers', 'review', ['interview', 'answers']],
    ['finished', 'review', ['approved', null]], ['approved', 'approved', null, SESSION]
  ]) {
    const state = { ...REGISTRY[1].state, configured: true,
      planning: planning && { skill: 'project-planner', stage: planning[0], waitingFor: planning[1], openQuestions: 0 } }
    const h = await withPm({ gadgets: session }, { ...SPEC, status, open: 0, comments: [] }, {}, { state })
    const t = s.ready[name] = { approve: count('Approve the spec'), goOn: count('Go on with the plan'), conversation: count('Open the PM conversation'),
      sentence: findAll('span', n => textOf(n) === 'The plan is not ready for your approval yet.').length,
      text: findAll('div', n => textOf(n) === 'I have no comments. The spec is approved.').length }
    if (t.sentence) await clickLast('Go on with the plan')
    t.drafts = snapshot(h).drafts
  }
  {
    // The plan gets ready while the Spec view is open. "Reload" reads the state of the plan again.
    const at = (stage, waitingFor) => ({ ...REGISTRY[1].state, configured: true, planning: { skill: 'project-planner', stage, waitingFor, openQuestions: 0 } })
    const none = { ...SPEC, open: 0, comments: [] }
    const h = await withPm({}, none, {}, { state: at('writing', null) })
    const before = count('Approve the spec')
    await clickLast('Reload')
    await reply(h, showPath, none)
    await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY.map(p => p.slug === 'gadgets' ? { ...p, state: at('review', 'approval') } : p) })
    await reply(h, '/projects/gadgets/pm-session', { session: null })
    s.ready.reload = [before, count('Approve the spec')]
  }
  {
    // The texts to copy, when no chat opens.
    const h = await withPm({}, { ...SPEC, status: 'draft', open: 0, comments: [] })
    host().newChatFails = true
    await clickLast('Go on with the plan')
    await clickLast('Copy the text')
    await clickLast('Copy the command')
    s.ready.copied = h.clipboard
  }
  s.fallback = []
  for (const missing of [true, false]) {
    const saved = sdk.host.newChat
    if (missing) sdk.host.newChat = undefined
    const h = await withPm({}, SPEC, {}, { discordChannel: '123456789012345678' })
    sdk.host.newChat = saved
    host().newChatFails = true
    await clickLast('Ask for a revision')
    await clickLast('Copy the text')
    await clickLast('Copy the command')
    s.fallback.push({ clip: h.clipboard, visible: h.clipboard.map(value => findAll('div', n => textOf(n) === value).length),
      drafts: host().drafts, failed: pageText().includes('Could not open a chat: no chat') })
  }
  // A failed lookup also counts as no session.
  {
    const h = await withPm({ gadgets: null, widgets: null })
    s.noSession = { counts: counts(), text: pageText().includes('puts the text in its message box'), snap: snapshot(h), handOff: pageText().includes('I left 1 review comment on the spec. Revise.') }
    const failing = await withPm({ gadgets: new Error('500: {"detail":"projects.py: boom"}'), widgets: new Error('404: {"detail":"Plugin not found"}') })
    s.failedLookup = { counts: counts(), quiet: !pageText().includes('boom') && !pageText().includes('Plugin not found') }
    const old = await withPm({ gadgets: undefined, widgets: undefined })
    await clickLast('Copy the text'); s.copyClip = old.clipboard.slice()
    await click('Open a new chat with this text', 0); s.newChatStill = { newChats: host().newChats.slice(), drafts: JSON.parse(JSON.stringify(host().drafts)), opened: host().opened.length }
  }

  // a session, one open comment: Ask for a revision, never Approve; the draft is set; nothing is sent
  {
    const h = await withPm()
    s.withComment = { counts: counts(), text: pageText().includes('Planning gadgets') }
    const restBefore = h.calls.length
    await clickLast('Ask for a revision')
    s.revision = { snap: snapshot(h), note: pageText().includes('The text is in the message box of the PM conversation. Read it, then send it.'), rest: h.calls.length - restBefore, copied: h.clipboard.length }
  }
  // two comments, three comments (wording), and no comment: Approve the spec
  {
    const one = { ...SPEC.comments[0] }
    const mk = (n) => ({ ...SPEC, comments: Array.from({ length: n }, (_, i) => ({ ...one, id: 'c-' + String(i).padStart(10, 'a') })), open: n })
    const three = await withPm(undefined, mk(3)); await clickLast('Ask for a revision'); s.three = { drafts: JSON.parse(JSON.stringify(host().drafts)), counts: counts() }
    const zero = await withPm(undefined, mk(0)); s.zeroCounts = counts()
    await clickLast('Approve the spec'); s.zero = { snap: snapshot(zero) }
    const resolved = await withPm(undefined, { ...SPEC, comments: [{ ...SPEC.comments[0], status: 'resolved' }], open: 0 }); s.resolvedCounts = counts()
    const withError = await withPm(undefined, { ...SPEC, commentsError: 'review-comments.md is not UTF-8 text; it is not rewritten', comments: [], open: 0 }); s.errorCounts = counts()
  }
  // the PM conversation, with no text: opened, nothing drafted, nothing copied
  {
    const h = await withPm({ gadgets: { ...SESSION, profile: 'boss' }, widgets: SESSION })
    await clickLast('Open the PM conversation')
    s.plainOpen = { snap: snapshot(h), note: pageText().includes('The PM conversation is open.') }
    // the next step of a row: the session of that row, no text
    const n = host().opened.length
    await click('Back to projects'); await openProject('widgets')
    await click('Open the PM conversation')
    await click('Back to projects'); await openProject('gadgets')
    s.rowOpen = { opened: JSON.parse(JSON.stringify(host().opened.slice(n))), drafts: host().drafts.length, counts: counts() }
  }
  // the draft cannot be set: asked again, then the clipboard, and the page says so
  {
    const h = await withPm(); host().draftAnswers = [false, false, true]
    await clickLast('Ask for a revision'); await more()
    s.lateDraft = { drafts: JSON.parse(JSON.stringify(host().drafts)), clip: h.clipboard.slice(), note: pageText().includes('The text is in the message box'), toasts: host().toasts.length }
    const g = await withPm(); host().draftAnswers = Array(50).fill(false)
    await clickLast('Ask for a revision'); await more()
    s.neverDraft = { tries: host().drafts.length, ids: [...new Set(host().drafts.map(d => d[0]))], clip: g.clipboard.slice(), toasts: JSON.parse(JSON.stringify(host().toasts)), note: pageText().includes('The message box of the PM conversation did not take the text. The text is copied: paste it into the message box and send it.'), opened: host().opened.length }
    const t = await withPm(); host().draftThrows = true
    await clickLast('Ask for a revision'); await more()
    s.draftThrows = { clip: t.clipboard.slice(), note: pageText().includes('did not take the text. The text is copied') }
    const c = await withPm(undefined, SPEC, { clipboardFails: true }); host().draftAnswers = Array(50).fill(false)
    await clickLast('Ask for a revision'); await more()
    s.noClipboard = { note: pageText().includes('The text could not be copied either: select it on the page and copy it by hand.'), toasts: host().toasts.length }
    const o = await withPm(); host().openFails = true
    await clickLast('Ask for a revision'); await more()
    s.openFails = { clip: o.clipboard.slice(), drafts: host().drafts.length, note: pageText().includes('Could not open the PM conversation: no such session. The text is copied'), toasts: host().toasts.length }
    const p = await withPm(); host().openFails = true
    await clickLast('Open the PM conversation'); await more()
    s.openFailsPlain = { clip: p.clipboard.slice(), note: pageText().includes('Could not open the PM conversation: no such session.'), toasts: host().toasts.length }
  }
  // Reload of the spec asks for the conversation again; a conversation that appears later is found
  {
    const h = await withPm({ gadgets: null, widgets: null })
    s.beforeReload = counts()['Open the PM conversation']
    const n = h.calls.length
    await clickLast('Reload'); s.reloadAsks = pmPaths({ calls: h.calls.slice(n) })
    await reply(h, '/projects/gadgets/pm-session', { session: SESSION })
    s.afterReload = counts()
  }
  out.scenarios.pmConversation = s
}

// ---- ideas and planning rooms (contract 12.5, 12.9): the Ideas tab ------------------------------------
startTab = 'ideas'
const idea = (slug, client, extra = {}) => ({
  slug, client, name: slug[0].toUpperCase() + slug.slice(1) + ' system', path: '/data/' + client + '/_planning/' + slug, room: 'ifp-idea-' + client + '-' + slug,
  members: ['if-pm', 'if-product', 'if-architect'], status: 'planning', projects: [], createdAt: '2026-12-05T20:00:00Z', ...extra
})
const FOLDER_NONE = { exists: true, spec: false, specStatus: null, repositories: null }
const roomState = (extra = {}) => ({ working: false, blocked: false, pendingActions: 0, latestSeq: 9, messages: 4, lastActivity: 'settled', waitingForOperator: false, lastMessageAt: '2026-12-05T20:10:00Z', ...extra })
const rowEl = slug => findAll('div', x => x.props['data-ifp-idea-row'] === slug)[0]
const flat = node => textOf(node).replace(/\s+/g, ' ')
const inRow = (row, tag, pred = () => true) => { const o = []; walk(row, n => { if (n.tag === tag && pred(n)) o.push(n) }); return o }
// the list: `answers` are the replies of the rows' state reads
async function ideasLoaded(list, answers = {}) {
  const h = await loaded()
  await reply(h, '/ideas', { ideas: list })
  for (const i of list) if (i.slug in answers) await reply(h, '/ideas/' + i.slug, answers[i.slug])
  return h
}
// the row's control (the first button of the row; the quiet Remove is the last), then the view's own state read
async function openIdeaView(h, slug, answer) {
  const bs = inRow(rowEl(slug), 'button'); bs[0].props.onClick(); render(); await settle()
  if (answer) await reply(h, '/ideas/' + slug, answer)
}
async function viewLoaded(i, entry) {
  const h = await ideasLoaded([i], { [i.slug]: entry })
  await openIdeaView(h, i.slug, entry)
  return h
}
const visibleButtons = () => findButtons(b => b.props.role !== 'tab').map(b => textOf(b).trim())
{
  const s = {}
  // no idea, no form: the buttons and no row
  {
    const h = await loaded(); await reply(h, '/ideas', { ideas: [] })
    s.empty = { ideasTitle: findAll('span', n => textOf(n).trim() === 'Ideas').length, button: hasButton('Plan an idea with the team'), kind: kindOf('Plan an idea with the team'),
      refresh: hasButton('Refresh'), ideasCall: summary(h).filter(c => c[1].startsWith('/ideas')), form: has('ifp-idea-text'), text: pageText() }
  }
  // the list failing is text on the Ideas tab; the Projects tab stays
  {
    const h = await loaded(); await fail(h, '/ideas', new Error('404: {"detail":"Not Found"}'))
    const text = pageText(); await click('Projects')
    s.listFails = { text, projects: pageText().includes('widgets') }
  }
  // the form
  {
    const h = await loaded(); await reply(h, '/ideas', { ideas: [] })
    const n = h.calls.length
    await click('Plan an idea with the team')
    s.noCallOnOpen = h.calls.length - n
    s.order = ['ifp-idea-mode-interview', 'ifp-idea-client', 'ifp-idea-name', 'ifp-idea-slug', 'ifp-idea-role-pm', 'ifp-idea-text'].map(has)
    const ids = []; walk(tree, x => { if (x.props && typeof x.props.id === 'string' && x.props.id.startsWith('ifp-idea-') && x.tag !== 'span') ids.push(x.props.id) })
    s.ids = ids
    s.modes = ['interview', 'team'].map(k => [byId('ifp-idea-mode-' + k).props.type, byId('ifp-idea-mode-' + k).props.name, byId('ifp-idea-mode-' + k).props.checked])
    s.interviewView = { label: pageText().includes('First words (optional)'), submit: hasButton('Create and open the idea'), noStart: !hasButton('Start planning'), hint: pageText().includes('One agent asks you about the idea and you answer at length. Best for a large idea.'), noDescribe: !pageText().includes('Describe your idea') }
    s.clientOptions = options('ifp-idea-client').map(o => o.value)
    s.roles = ['pm', 'product', 'architect', 'architect2', 'challenger', 'ux', 'qa'].map(k => [k, byId('ifp-idea-role-' + k).props.checked, !!byId('ifp-idea-role-' + k).props.disabled])
    // interview mode: the text is optional, nothing but the client is missing
    await click('Create and open the idea'); s.interviewEmpty = pageText()
    await choose('ifp-idea-mode-team')
    s.modesAfter = ['interview', 'team'].map(k => byId('ifp-idea-mode-' + k).props.checked)
    s.teamView = { label: pageText().includes('Describe your idea'), noOptional: !pageText().includes('First words'), submit: hasButton('Start planning'), noCreate: !hasButton('Create and open the idea'), hint: pageText().includes('The team starts from the text below.') }
    s.roleText = pageText()
    s.placeholder = byId('ifp-idea-text').props.placeholder
    s.textTag = byId('ifp-idea-text').tag
    s.count0 = pageText().includes('0 / 8000')
    await type('ifp-idea-name', 'Inventory system, v2!  ')
    s.slugFollows = val('ifp-idea-slug')
    await type('ifp-idea-name', '--Ünï  Ünï ' + 'x'.repeat(60))
    s.slugLong = val('ifp-idea-slug')
    await type('ifp-idea-name', '')
    s.slugEmpty = val('ifp-idea-slug')
    await type('ifp-idea-name', 'Second thing'); await type('ifp-idea-slug', 'Bad Slug')
    s.slugProblem = pageText().includes('Slug: lowercase letters, digits and -, at most 41 characters.')
    await type('ifp-idea-name', 'Third thing'); s.slugKept = val('ifp-idea-slug')
    await type('ifp-idea-slug', 'third')
    await type('ifp-idea-name', 'x'.repeat(81)); s.nameProblem = pageText().includes('At most 80 characters.')
    // nothing is sent while the form is invalid
    const m = h.calls.length
    await click('Start planning'); s.invalidText = pageText(); s.invalidCalls = h.calls.length - m
    await type('ifp-idea-text', 'é'.repeat(8001)); s.tooLong = pageText().includes('At most 8000 characters.'); s.tooLongCount = pageText().includes('8001 / 8000')
    await type('ifp-idea-text', 'ok\u0007'); s.control = pageText().includes('The text has a control character.')
    await type('ifp-idea-text', '  \n '); s.blank = pageText().includes('Describe the idea')
    await type('ifp-idea-text', '😀'.repeat(8000)); s.emojiOk = !pageText().includes('At most 8000') && pageText().includes('8000 / 8000')
    // the interview mode: the same limits on the text that is given
    await choose('ifp-idea-mode-interview')
    await type('ifp-idea-text', '  \n '); s.interviewBlankOk = !pageText().includes('Describe the idea')
    await type('ifp-idea-text', 'é'.repeat(8001)); s.interviewTooLong = pageText().includes('At most 8000 characters.')
    out.scenarios.ideaForm = s
  }
  // submit "Start the team now": default team, then the other teams
  {
    const h = await loaded(); await reply(h, '/ideas', { ideas: [] })
    await click('Plan an idea with the team'); await choose('ifp-idea-mode-team')
    const t = {}
    await type('ifp-idea-client', 'acme'); await type('ifp-idea-name', '  Inventory system '); await type('ifp-idea-text', '  A system for stock.\nTwo lines.  ')
    const m = h.calls.length
    await click('Start planning'); t.post = summary(h, m)
    t.busy = { text: pageText().includes('The room is being created. This takes a few seconds.'), button: buttonDisabled('Start planning'), cancel: buttonDisabled('Cancel'), fields: byId('ifp-idea-text').props.disabled, modes: byId('ifp-idea-mode-team').props.disabled }
    t.second = await click('Start planning').then(() => 'clicked', e => String(e.message).slice(0, 40))
    await reply(h, '/ideas', { idea: idea('inventory', 'acme', { name: 'Inventory system' }), created: { folder: true, room: true, kickoff: true }, open: 'Webapp > Bots > Acme Corp / Inventory system planning' })
    t.after = pageText(); t.formClosed = !has('ifp-idea-text')
    t.reload = summary(h, m + 1).map(c => c[1])
    t.noHostCalls = { navigated: [...globalThis.__hostTouched].includes('host.navigate'), openedWorkspace: [...globalThis.__hostTouched].includes('host.openWorkspace') }
    await reply(h, '/ideas', { ideas: [idea('inventory', 'acme', { name: 'Inventory system' })] })
    t.row = pageText().includes('Inventory system') && !!rowEl('inventory')
    t.rowCalls = summary(h, m + 2).map(c => c[1])
    t.stillList = !hasButton('All ideas')
    await click('Close'); t.noticeClosed = !pageText().includes('has started on the idea')
    out.scenarios.ideaSubmit = t
  }
  // submit with the interview: the idea's view at once
  {
    const t = {}
    const h = await loaded(); await reply(h, '/ideas', { ideas: [] })
    await click('Plan an idea with the team')
    await type('ifp-idea-client', 'acme'); await type('ifp-idea-name', 'Big idea')
    let m = h.calls.length
    await click('Create and open the idea'); t.noText = summary(h, m)
    t.busy = { text: pageText().includes('The room is being created. This takes a few seconds.'), button: buttonDisabled('Create and open the idea') }
    await fail(h, '/ideas', new Error('503: {"detail":"no profile directory under /h/profiles for if-interviewer"}'))
    t.error = pageText().includes('no profile directory under /h/profiles for if-interviewer'); t.stillForm = has('ifp-idea-text'); t.noView = !hasButton('All ideas')
    await type('ifp-idea-text', '  Many words.\nTwo lines.  ')
    await check('ifp-idea-role-ux', true)
    m = h.calls.length
    await click('Create and open the idea'); t.withText = summary(h, m)
    const big = idea('big-idea', 'acme', { name: 'Big idea', stage: 'interview' })
    await reply(h, '/ideas', { idea: big, interview: { profile: 'if-interviewer', prompt: 'p', ideaFile: true, brief: false }, created: { folder: true, room: true } })
    t.view = { heading: findAll('h2').map(x => textOf(x).trim()), back: hasButton('All ideas'), formClosed: !has('ifp-idea-text'), noNotice: !pageText().includes('has started on the idea'), list: !!rowEl('big-idea') }
    t.reload = summary(h, m + 1).map(c => [c[0], c[1]])
    out.scenarios.ideaInterviewSubmit = t
  }
  {
    const t = {}
    const h = await loaded(undefined, undefined, { ...SETTINGS, pmProfile: 'boss' }); await reply(h, '/ideas', { ideas: [] })
    await click('Plan an idea with the team'); await choose('ifp-idea-mode-team')
    await type('ifp-idea-client', 'acme'); await type('ifp-idea-slug', 'inv'); await type('ifp-idea-text', 'x')
    t.defaults = ['pm', 'product', 'architect', 'architect2', 'challenger', 'ux', 'qa'].map(k => byId('ifp-idea-role-' + k).props.checked)
    let m = h.calls.length; await click('Start planning'); t.defaultTeam0 = summary(h, m)
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    // every role checked: 7 members, a room seats 6: the text shows and the submit control is disabled
    await check('ifp-idea-role-ux', true); await check('ifp-idea-role-qa', true)
    t.limitText = pageText().includes('A room seats at most 6 members: uncheck one role.'); t.limitDisabled = buttonDisabled('Start planning')
    m = h.calls.length; try { await click('Start planning') } catch (e) { t.limitRefused = String(e.message) } t.limitCalls = h.calls.length - m
    await check('ifp-idea-role-challenger', false)
    t.sixText = !pageText().includes('A room seats at most'); t.sixDisabled = buttonDisabled('Start planning')
    t.pmLocked = byId('ifp-idea-role-pm').props.disabled
    m = h.calls.length; await click('Start planning'); t.all = summary(h, m)
    await fail(h, '/ideas', new Error('503: {"detail":"the gateway does not serve the profile(s) if-ux"}'))
    t.error = pageText(); t.stillOpen = has('ifp-idea-text'); t.textKept = val('ifp-idea-text'); t.enabledAgain = !buttonDisabled('Start planning'); t.noNotice = !pageText().includes('has started on the idea')
    await check('ifp-idea-role-challenger', true); await check('ifp-idea-role-ux', false); await check('ifp-idea-role-qa', false)
    m = h.calls.length; await click('Start planning'); t.defaultTeam = summary(h, m)
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    await check('ifp-idea-role-product', false)
    m = h.calls.length; await click('Start planning'); t.noProduct = summary(h, m)
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    await check('ifp-idea-role-product', true); await check('ifp-idea-role-architect2', false)
    m = h.calls.length; await click('Start planning'); t.noArchitect2 = summary(h, m)
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    await check('ifp-idea-role-architect2', true); await check('ifp-idea-role-challenger', false)
    m = h.calls.length; await click('Start planning'); t.noChallenger = summary(h, m)
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    await check('ifp-idea-role-challenger', true)
    // a new client is named in the body; the idea add makes it, so the page makes none
    await type('ifp-idea-client', '__new__'); await type('ifp-idea-new-client', 'Bad Client'); t.newClientProblem = pageText().includes('Client: lowercase letters')
    await type('ifp-idea-new-client', 'fresh')
    m = h.calls.length; await click('Start planning'); t.newClient = summary(h, m)
    t.clientsPosts = h.calls.filter(c => c.path === '/clients' && c.options.method === 'POST').length
    await fail(h, '/ideas', new Error('500: {"detail":"x"}'))
    await click('Cancel'); t.cancelled = !has('ifp-idea-text')
    out.scenarios.ideaTeams = t
  }
  // list rows: no process (an older backend): the five wordings, the open control, refresh, a failing read
  {
    const list = [idea('one', 'acme'), idea('two', 'acme'), idea('three', 'zeta'), idea('four', 'acme'), idea('five', 'acme'), idea('six', 'acme', { members: ['if-pm', 'if-ux', 'boss'] })]
    const h = await loaded(); const n = h.calls.length
    await reply(h, '/ideas', { ideas: list })
    const t = {}
    t.calls = summary(h, n).map(c => [c[0], c[1], c[3]])
    t.loading = pageText().split('loading…').length - 1
    t.refreshWhileLoading = hasButton('Refresh')
    const show = (slug, room, folder = FOLDER_NONE, extra = {}) => reply(h, '/ideas/' + slug, { idea: list.find(i => i.slug === slug), state: { folder, room }, ...extra })
    await show('one', roomState({ working: true, waitingForOperator: true, lastActivity: 'bounded', messages: 0 }))
    t.stillLoading = pageText().split('loading…').length - 1
    await show('two', roomState({ waitingForOperator: true, lastActivity: 'bounded', messages: 0 }), { exists: true, spec: true, specStatus: 'draft', repositories: 1 })
    await show('three', roomState({ lastActivity: 'bounded', messages: 0 }), { exists: true, spec: true, specStatus: 'approved', repositories: 3 })
    await show('four', roomState({ messages: 0, lastActivity: null }), { exists: true, spec: true, specStatus: null, repositories: null })
    await show('five', roomState())
    await show('six', null, FOLDER_NONE, { warning: 'idea six: the planning room could not be read: gateway down' })
    t.rows = Object.fromEntries(list.map(i => [i.slug, flat(rowEl(i.slug))]))
    t.rowButtons = Object.fromEntries(list.map(i => [i.slug, inRow(rowEl(i.slug), 'button').map(b => textOf(b).trim())]))
    t.noList = { ol: findAll('ol').length, remove: hasButton('Remove idea'), form: has('ifp-q-one-note'), copy: hasButton('Copy the path') }
    t.refreshCount = findButtons(x => textOf(x).trim() === 'Refresh').length
    // the list's Refresh: the list and each row's state, once
    let m = h.calls.length
    await click('Refresh'); t.refresh = summary(h, m).map(c => [c[0], c[1]])
    t.refreshBusy = hasButton('Loading') && buttonDisabled('Loading', 0)
    m = h.calls.length
    await reply(h, '/ideas', { ideas: list })
    t.afterListRefresh = h.calls.length - m
    await show('three', roomState({ working: true }))
    t.afterRefresh = flat(rowEl('three')).includes('the team is working')
    // a failing state read is text beside that row, the row stays and can be opened
    await fail(h, '/ideas/one', new Error('504: {"detail":"projects.py did not finish in 120 seconds"}'))
    t.stateFails = flat(rowEl('one')); t.failedOpen = inRow(rowEl('one'), 'button').map(b => textOf(b).trim())
    out.scenarios.ideaRows = t
  }
  // the idea view (no process): its entry, the quiet block, the plan
  {
    const list = [idea('two', 'acme'), idea('six', 'acme', { members: ['if-pm', 'if-ux', 'boss'] }), idea('three', 'zeta')]
    const answers = {
      two: { idea: list[0], state: { folder: { exists: true, spec: true, specStatus: 'draft', repositories: 1 }, room: roomState({ waitingForOperator: true }) } },
      six: { idea: list[1], state: { folder: FOLDER_NONE, room: null }, warning: 'idea six: the planning room could not be read: gateway down' },
      three: { idea: list[2], state: { folder: { exists: true, spec: true, specStatus: 'approved', repositories: 3 }, room: roomState({ lastActivity: 'bounded', messages: 0 }) } }
    }
    const h = await ideasLoaded(list, answers)
    const t = {}
    t.views = {}
    for (const i of list) {
      const hh = await ideasLoaded([i], { [i.slug]: answers[i.slug] })
      let m = hh.calls.length
      const bs = inRow(rowEl(i.slug), 'button'); bs[0].props.onClick(); render(); await settle()
      t.views[i.slug] = { read: summary(hh, m).map(c => [c[0], c[1], c[3]]), loading: pageText().includes('Team and plan: loading…'), heading: findAll('h2').map(x => textOf(x).trim()), noRow: !rowEl(i.slug) }
      await reply(hh, '/ideas/' + i.slug, answers[i.slug])
      t.views[i.slug].text = pageText(); t.views[i.slug].buttons = visibleButtons(); t.views[i.slug].kinds = [kindOf('All ideas'), kindOf('Remove idea'), kindOf('Copy the path'), kindOf('Refresh')]
      t.views[i.slug].noStepper = findAll('ol').length
    }
    // Refresh asks again for this idea only; Copy the path; a failing read; All ideas goes back
    const hh = await ideasLoaded([list[0]], { two: answers.two }); await openIdeaView(hh, 'two', answers.two)
    let m = hh.calls.length
    await click('Refresh'); t.refresh = summary(hh, m); t.refreshBusy = hasButton('Loading') && buttonDisabled('Loading', 0)
    await reply(hh, '/ideas/two', answers.two)
    await click('Copy the path'); t.clip = hh.clipboard.slice(); t.copied = pageText().includes('Copied.')
    await click('Refresh'); await fail(hh, '/ideas/two', new Error('504: {"detail":"projects.py did not finish in 120 seconds"}'))
    t.stateFails = pageText()
    m = hh.calls.length
    await click('All ideas'); t.back = { row: !!rowEl('two'), noView: !hasButton('All ideas'), form: hasButton('Plan an idea with the team') }
    out.scenarios.ideaView = t
  }
  // remove (in the idea view): ask first, a check box for the room, with and without --disband
  {
    const list = [idea('one', 'acme'), idea('two', 'acme')]
    const entryOf = i => ({ idea: i, state: { folder: FOLDER_NONE, room: roomState() } })
    const h = await ideasLoaded(list, { one: entryOf(list[0]), two: entryOf(list[1]) })
    await openIdeaView(h, 'one', entryOf(list[0]))
    const t = {}; let n = h.calls.length
    t.noRemoveInList = !rowEl('two') ? null : null
    await click('Remove idea', 0)
    t.confirm = pageText(); t.callsAfterClick = h.calls.length - n
    const box = () => findAll('input', x => x.props.type === 'checkbox' && x.props.checked !== undefined && !x.props.id)
    t.disband = box().map(b => b.props.checked)
    await click('Cancel', 0); t.afterCancel = pageText().includes('Confirm remove idea'); t.callsAfterCancel = h.calls.length - n
    await click('Remove idea', 0); t.disbandReset = box().map(b => b.props.checked)
    box()[0].props.onChange({ target: { checked: false } }); render()
    await click('Confirm remove idea', 0); t.plain = summary(h, n)
    t.busy = buttonDisabled('Confirm remove idea', 0) && buttonDisabled('Cancel', 0)
    await fail(h, '/ideas/one', new Error('500: {"detail":"groups.disband: boom"}'))
    t.error = pageText().includes('groups.disband: boom'); t.viewStays = pageText().includes('One system') && hasButton('All ideas'); t.stillAsking = hasButton('Confirm remove idea')
    box()[0].props.onChange({ target: { checked: true } }); render()
    n = h.calls.length
    await click('Confirm remove idea', 0); t.withDisband = summary(h, n)
    await reply(h, '/ideas/one?disband=true', { removed: 'one', disbanded: true, folder: '/data/acme/_planning/one' })
    t.reload = summary(h, n + 1).map(c => c[1])
    t.backToList = !hasButton('All ideas') && hasButton('Plan an idea with the team')
    t.removedAtOnce = { one: !rowEl('one'), two: !!rowEl('two') }
    await reply(h, '/ideas', { ideas: [list[1]] })
    t.after = { one: pageText().includes('One system'), two: pageText().includes('Two system') }
    out.scenarios.ideaRemove = t
  }
  // restart and wake (contract 12.11.10): the heading row, the confirm box, the two stage panels, the list row, Remove from the list
  {
    const t = {}
    const proc = (extra = {}) => ({ stage: 'review', round: 1, waitingOn: 'you', action: 'restart', openQuestions: 0, blockingOpen: 0, queueProblem: null, ...extra })
    const i = idea('inv', 'acme', { roomName: 'Acme / Inventory planning' })
    const gone = { idea: i, state: { folder: FOLDER_NONE, room: null, roomGone: true }, process: proc() }
    const woke = { idea: i, state: { folder: FOLDER_NONE, roomGone: false, room: roomState({ unwoken: ['product', 'architect'] }) }, process: proc({ action: 'wake' }) }
    const plain = { idea: i, state: { folder: FOLDER_NONE, roomGone: false, room: roomState({ unwoken: [] }) }, process: proc({ action: 'wait', waitingOn: 'team' }) }
    // the heading row and the confirm box
    {
      const h = await viewLoaded(i, plain)
      t.heading = visibleButtons()
      t.kinds = [kindOf('Restart the room'), kindOf('Remove idea')]
      let n = h.calls.length
      await click('Restart the room'); t.confirm = pageText(); t.confirmButtons = [hasButton('Confirm restart'), hasButton('Cancel')]; t.callsAfterClick = h.calls.length - n
      await click('Cancel'); t.afterCancel = pageText().includes('Confirm restart'); t.callsAfterCancel = h.calls.length - n
      await click('Restart the room'); await click('Confirm restart'); t.request = summary(h, n)
      t.busy = buttonDisabled('Confirm restart') && buttonDisabled('Cancel')
      await fail(h, '/ideas/inv/restart', new Error('500: {"detail":"groups.disband: boom"}'))
      t.error = pageText().includes('groups.disband: boom'); t.stillAsking = hasButton('Confirm restart')
      n = h.calls.length
      await click('Confirm restart')
      await reply(h, '/ideas/inv/restart', { slug: 'inv', room: 'ifp-idea-acme-inv-r2', stage: 'interview' })
      t.note = pageText().includes('A new room is ready. Start the team when you are ready.'); t.closed = !hasButton('Confirm restart')
      t.reload = summary(h, n + 1)
    }
    // the end of the question goes by `amending` of the entry, the note by the stage of the answer (contract 12.52)
    t.amending = {}
    const cases = {
      withText: [{ commit: 'a'.repeat(40), handedOff: false, text: 'Add a login.' }, 'plan'],
      withoutText: [{ commit: 'a'.repeat(40), handedOff: false }, 'interview'],
      none: [undefined, 'interview']
    }
    for (const [name, [amending, stage]] of Object.entries(cases)) {
      const j = idea('inv', 'acme', { roomName: 'Acme / Inventory planning', ...(amending ? { amending } : {}) })
      const h = await viewLoaded(j, { ...plain, idea: j })
      await click('Restart the room')
      const question = findAll('span').map(x => textOf(x).trim()).filter(x => x.startsWith('Disband the room '))
      await click('Confirm restart')
      await reply(h, '/ideas/inv/restart', { slug: 'inv', room: 'ifp-idea-acme-inv-r2', stage })
      t.amending[name] = { question, note: findAll('span').map(x => textOf(x).trim()).filter(x => x.startsWith('A new room is ready.')) }
    }
    // the room is gone: the stage panel
    {
      const h = await viewLoaded(i, gone)
      t.gone = { text: pageText(), buttons: visibleButtons(), steps: findAll('ol').length }
      let n = h.calls.length
      await click('Restart the room', 1); t.goneConfirm = pageText().includes('Disband the room Acme / Inventory planning and create a new room with the same members?'); t.goneCalls = h.calls.length - n
    }
    // the lead named members that the room did not wake
    {
      const h = await viewLoaded(i, woke)
      t.wake = { text: pageText(), buttons: visibleButtons() }
      const n = h.calls.length
      await click('Wake the team'); t.wakeRequest = summary(h, n); t.wakeBusy = buttonDisabled('Wake the team')
      await fail(h, '/ideas/inv/wake', new Error('409: {"detail":"the planning room is working"}')); t.wakeError = pageText().includes('the planning room is working')
      const m = h.calls.length
      await click('Wake the team')
      await reply(h, '/ideas/inv/wake', { slug: 'inv', woken: ['product', 'architect'], seq: 11 })
      t.wakeNote = pageText().includes('Sent. The named members answer now.'); t.wakeReload = summary(h, m + 1)
    }
    // the list row: the control opens the view and does not act; Remove opens the view with the remove box
    {
      const j = idea('two', 'acme'), k = idea('three', 'acme')
      const answers = { inv: woke, two: { ...gone, idea: j }, three: { ...plain, idea: k } }
      const h = await ideasLoaded([i, j, k], answers)
      t.rows = Object.fromEntries(['inv', 'two', 'three'].map(slug => [slug, [inRow(rowEl(slug), 'button').map(b => textOf(b).trim()), flat(rowEl(slug))]]))
      let n = h.calls.length
      const bs = inRow(rowEl('two'), 'button'); bs[0].props.onClick(); render(); await settle()
      t.rowOpens = { view: hasButton('All ideas'), heading: findAll('h2').map(x => textOf(x).trim()), posts: summary(h, n).filter(c => c[0] === 'POST').length, remove: pageText().includes('Confirm remove idea') }
      await reply(h, '/ideas/two', answers.two)
      await click('All ideas')
      n = h.calls.length
      const rs = inRow(rowEl('inv'), 'button'); rs[0].props.onClick(); render(); await settle()
      t.wakeRowOpens = { view: hasButton('All ideas'), posts: summary(h, n).filter(c => c[0] === 'POST').length }
      await reply(h, '/ideas/inv', answers.inv)
      await click('All ideas')
      const ms = inRow(rowEl('three'), 'button'); ms[1].props.onClick(); render(); await settle()
      await reply(h, '/ideas/three', answers.three)
      const box = findAll('input', x => x.props.type === 'checkbox' && x.props.checked !== undefined && !x.props.id)
      t.removeFromList = { view: hasButton('All ideas'), confirm: hasButton('Confirm remove idea'), disband: box.map(b => b.props.checked), calls: summary(h, n).filter(c => c[0] !== 'GET').length }
    }
    out.scenarios.ideaRestartWake = t
  }
  // 'Add the challenger' (contract 12.14.5): shown for a planning idea without it, hidden otherwise, the request, the note, the reload
  {
    const t = {}
    const proc = { stage: 'review', round: 1, waitingOn: 'team', action: 'wait', openQuestions: 0, blockingOpen: 0, queueProblem: null }
    const entry = i => ({ idea: i, state: { folder: FOLDER_NONE, roomGone: false, room: roomState() }, process: proc })
    const without = idea('inv', 'acme')
    const withIt = idea('inv', 'acme', { members: ['if-pm', 'if-product', 'if-architect', 'if-challenger'] })
    const approved = idea('inv', 'acme', { status: 'approved' })
    {
      const h = await viewLoaded(without, entry(without))
      t.shown = hasButton('Add the challenger'); t.kind = kindOf('Add the challenger'); t.members = pageText().includes('Members: @pm @product @architect')
      t.noRequestOnOpen = summary(h).filter(c => c[0] === 'POST').length
      const n = h.calls.length
      await click('Add the challenger'); t.request = summary(h, n)
      t.busy = buttonDisabled('Add the challenger'); t.noNoteYet = !pageText().includes('The challenger joined the room.')
      await fail(h, '/ideas/inv/members', new Error('409: {"detail":"the team is still working"}'))
      t.error = pageText().includes('the team is still working'); t.enabledAgain = !buttonDisabled('Add the challenger'); t.stillShown = hasButton('Add the challenger')
      await reply(h, '/ideas/inv', entry(without)) // the read after the write that failed (12.116)
      const m = h.calls.length
      await click('Add the challenger')
      await reply(h, '/ideas/inv/members', { slug: 'inv', members: withIt.members, added: ['if-challenger'], removed: [], changed: true, contextChanged: true })
      t.note = pageText().includes('The challenger joined the room. It speaks from the next stage message on.')
      t.reload = summary(h, m + 1).map(c => [c[0], c[1]])
      t.errorGone = !pageText().includes('the team is still working')
      await reply(h, '/ideas/inv', entry(withIt))
      t.hiddenAfter = !hasButton('Add the challenger'); t.membersAfter = pageText().includes('@challenger')
    }
    {
      await viewLoaded(withIt, entry(withIt)); t.hiddenWith = !hasButton('Add the challenger')
      await viewLoaded(approved, entry(approved)); t.hiddenApproved = !hasButton('Add the challenger')
    }
    out.scenarios.ideaChallenger = t
  }
  // the tabs
  {
    const t = {}
    const list = [idea('one', 'acme'), idea('two', 'acme')]
    const entryOf = i => ({ idea: i, state: { folder: FOLDER_NONE, room: roomState() } })
    const answers = { one: entryOf(list[0]), two: entryOf(list[1]) }
    const tabsOf = () => findAll('button', x => x.props.role === 'tab').map(x => [textOf(x).trim(), x.props['aria-selected']])
    const parts = () => ({ plan: hasButton('Plan an idea with the team'), addProject: hasButton('Add project'), addClient: hasButton('Add client'), tables: pageText().includes('acme (2)'), settingsLine: pageText().includes('Settings > Plugins > Projects'), rows: findAll('div', x => x.props['data-ifp-idea-row']).length })
    const h = await ideasLoaded(list, answers)
    t.tablists = findAll('div', x => x.props.role === 'tablist').length
    t.tabs = tabsOf()
    t.tabKinds = findAll('button', x => x.props.role === 'tab').map(x => x.tag)
    t.tabControls = findAll('button', x => x.props.role === 'tab').map(x => [x.props.id, x.props['aria-controls']])
    t.panels = []; walkAll(tree, n => { if (n.props && n.props.role === 'tabpanel') t.panels.push([n.props.id, n.props['aria-labelledby'], n.props.style.display || 'shown']) })
    t.first = parts()
    let n = h.calls.length
    await click('Projects'); t.projects = parts(); t.projectsTabs = tabsOf(); t.toProjects = h.calls.length - n
    t.panelsProjects = []; walkAll(tree, x => { if (x.props && x.props.role === 'tabpanel') t.panelsProjects.push([x.props.id, x.props.style.display || 'shown']) })
    n = h.calls.length
    await click('Clients'); t.clients = parts(); t.clientsTabs = tabsOf(); t.toClients = h.calls.length - n
    n = h.calls.length
    await click('Ideas'); t.ideasAgain = parts(); t.toIdeas = summary(h, n).map(c => [c[0], c[1]])
    // the Projects tab asks nothing more when it is shown again
    n = h.calls.length
    await click('Projects'); t.toProjectsAgain = h.calls.length - n
    // The rows share the pending reads of Needs you.
    startTab = 'projects'
    const h2 = await loaded(); await reply(h2, '/ideas', { ideas: list })
    t.readsWhileHidden = h2.calls.filter(c => /^\/ideas\/[a-z]/.test(c.path)).length
    t.hiddenRowsMounted = (() => { let k = 0; walkAll(tree, x => { if (x.props && x.props['data-ifp-idea-row']) k++ }); return k })()
    await click('Ideas'); t.readsAfterShown = h2.calls.filter(c => /^\/ideas\/[a-z]/.test(c.path)).map(c => c.path)
    startTab = 'ideas'
    out.scenarios.tabs = t
  }
  // the view is kept for the life of the app page; an idea that is gone falls back to the list
  {
    const t = {}
    const list = [idea('one', 'acme'), idea('two', 'acme')]
    const entryOf = i => ({ idea: i, state: { folder: FOLDER_NONE, room: roomState() } })
    const selected = () => findAll('button', x => x.props.role === 'tab' && x.props['aria-selected'] === true).map(x => textOf(x).trim())
    const h = await ideasLoaded(list, { one: entryOf(list[0]), two: entryOf(list[1]) })
    await openIdeaView(h, 'two', entryOf(list[1]))
    t.opened = findAll('h2').map(x => textOf(x).trim())
    await click('Projects')
    remount(h)                                              // leaving for a conversation and coming back
    t.backOnProjects = selected()
    await reply(h, '/ideas', { ideas: list })
    t.readsOnProjects = h.calls.filter(c => !c.done && /^\/ideas\/[a-z]/.test(c.path)).length
    await click('Ideas')
    t.viewKept = { heading: findAll('h2').map(x => textOf(x).trim()), back: hasButton('All ideas'), tab: selected() }
    remount(h)                                              // on the Ideas tab with the idea open
    t.whileLoading = pageText().includes('Loading the idea…')
    await reply(h, '/ideas', { ideas: list })
    t.viewAfterRemount = { heading: findAll('h2').map(x => textOf(x).trim()), tab: selected() }
    // the idea is not in the list any more
    remount(h)
    await reply(h, '/ideas', { ideas: [list[0]] })
    t.fallback = { list: hasButton('Plan an idea with the team'), noView: !hasButton('All ideas'), rows: findAll('div', x => x.props['data-ifp-idea-row']).length }
    remount(h); await reply(h, '/ideas', { ideas: list })
    t.fallbackCleared = { list: hasButton('Plan an idea with the team'), noView: !hasButton('All ideas') }
    // All ideas goes back and the list is kept as the view
    await openIdeaView(h, 'one', entryOf(list[0])); await click('All ideas')
    remount(h); await reply(h, '/ideas', { ideas: list })
    t.backKept = { list: hasButton('Plan an idea with the team'), noView: !hasButton('All ideas') }
    // a list that cannot be read: the list view, with the error
    await openIdeaView(h, 'one', entryOf(list[0]))
    remount(h); await fail(h, '/ideas', new Error('503: {"detail":"projects.py is not installed"}'))
    t.listFailed = { list: hasButton('Plan an idea with the team'), error: pageText().includes('Ideas: projects.py is not installed') }
    // The Ideas tab of a new app starts in the list.
    const g = makeCtx(); mountRoot(g)
    t.freshApp = { tab: selected(), list: hasButton('Plan an idea with the team') }
    out.scenarios.ideaTabKept = t
  }
}

// ---- the planning process (contract 12.8): stepper, sentence, question form, plan, approve, queue ----
{
  const proc = (extra = {}) => ({ stage: 'clarifications', round: 1, waitingOn: 'you', action: 'answer', openQuestions: 5, blockingOpen: 3, queueProblem: null, ...extra })
  const entry = (i, process, room = roomState()) => ({ idea: i, state: { folder: FOLDER_NONE, room }, ...(process === undefined ? {} : { process }) })
  const Q = [
    { id: 'Q12', subject: 'Tenancy', text: 'Who is the first buyer?', why: 'It decides whether tenants nest under an MSP.', blocking: true,
      options: [{ key: 'a', text: 'An MSP with several customers', recommended: true, because: 'One design covers both' }, { key: 'b', text: 'A single business' }], status: 'open' },
    { id: 'Q14', subject: 'Billing', text: 'Which currency?', why: '', blocking: true, options: [{ key: 'a', text: 'USD' }, { key: 'b', text: 'EUR' }], status: 'open' },
    { id: 'Q13', subject: 'Tenancy', text: 'Is there a trial?', why: 'Pricing.', blocking: false, options: [], status: 'open' },
    { id: 'Q20', subject: 'Billing', text: 'Invoice language?', why: 'Legal.', blocking: false,
      options: [{ key: 'a', text: 'English' }, { key: 'b', text: 'Local', recommended: true, because: 'Customers read it' }], status: 'open' }
  ]
  const questionsReply = (slug, questions = Q, extra = {}) => ({ slug, process: proc({ openQuestions: questions.length }), questions, answered: 0, problem: null, ...extra })

  // Contract 12.34: the owner checks the plan before a write.
  const approved = idea('stock', 'acme', { status: 'approved' })
  const ready = proc({ stage: 'approved', action: 'hand-off' })
  const path = '/ideas/stock/hand-off'
  const preview = states => ({ clients: [{ slug: 'acme', new: true }], repositories: states.map((item, i) => {
    const [state, sendTo = null] = [].concat(item) // ['project', id]: a project that waits for its transfer
    return { repository: 'acme/tool-' + i, client: 'acme', visibility: 'private', state, reason: state === 'refused' ? 'Wrong owner.' : null, sendTo }
  }) })
  const hand = out.scenarios.handOff = {}
  const made = { ...approved, status: 'handed-off', projects: ['widgets', 'gadgets'] }
  const finished = { ...ready, action: 'none', waitingOn: 'nobody' }
  const half = { ...approved, projects: ['widgets'] }
  const stoppedRun = reason => new Error('500: {"detail":"' + reason + ' 1 of 2 repositories are done; run the same command again to continue"}')
  {
    const h = await viewLoaded(approved, entry(approved, ready))
    const n = h.calls.length
    await click('Show what will be made')
    hand.preview = summary(h, n)
    await reply(h, path, preview(['create', 'empty', 'project', 'refused']))
    hand.rows = findAll('tr').map(row => inRow(row, 'td').map(cell => textOf(cell).trim())).filter(row => row.length)
    hand.blocked = pageText()
    hand.create = visibleButtons().filter(b => b.startsWith('Create the projects'))
  }
  {
    const h = await viewLoaded(approved, entry(approved, ready))
    await click('Show what will be made')
    await reply(h, path, preview(['create', 'empty']))
    hand.initial = byId('ifp-hand-discord').props.checked
    await check('ifp-hand-discord', true)
    const n = h.calls.length
    await click('Create the projects (2)')
    hand.confirm = [pageText(), summary(h, n)]
    const send = button('Confirm').props.onClick
    send(); send(); render(); await settle()
    hand.running = [pageText(), summary(h, n), buttonDisabled('Confirm')]
    await fail(h, path, stoppedRun('Push failed.'))
    hand.reading = [pageText(), buttonDisabled('Continue')]
    await reply(h, '/ideas/stock', entry(half, ready))
    hand.failure = pageText()
    await click('Continue')
    hand.again = pageText()
    await fail(h, path, stoppedRun('Quota reached.'))
    await reply(h, '/ideas/stock', entry(half, ready))
    hand.secondFailure = pageText()
    await click('Continue')
    await reply(h, path, { projects: ['widgets', 'gadgets'], status: 'handed-off' })
    hand.retry = summary(h, n + 1)
    hand.finishing = pageText()
    await reply(h, '/ideas/stock', entry(made, finished))
    hand.done = [pageText(), findAll('li')[4].props['aria-current'] || null, flat(findAll('li')[4])]
  }
  // A view with a run that stopped. The idea is read again and gives `after`.
  const stopped = async (after, process) => {
    const h = await viewLoaded(approved, entry(approved, ready))
    await type('ifp-amend', 'Keep this text.')
    await click('Show what will be made')
    await reply(h, path, preview(['create', 'empty']))
    await check('ifp-hand-discord', true)
    await click('Create the projects (2)')
    await click('Confirm')
    await fail(h, path, stoppedRun('Push failed.'))
    await reply(h, '/ideas/stock', entry(after, process))
    return h
  }
  {
    const h = await stopped(half, ready)
    await click('Cancel')
    hand.dropped = { text: pageText(), rows: findAll('tr').length, choice: has('ifp-hand-discord'), amend: val('ifp-amend') }
    const n = h.calls.length
    await click('Show what will be made')
    await fail(h, path, new Error('Plan not readable.'))
    hand.previewFailed = { text: pageText(), calls: summary(h, n) }
    await click('Show what will be made')
    await reply(h, path, preview(['project', 'create']))
    hand.newChoice = byId('ifp-hand-discord').props.checked
    await click('Create the projects (1)')
    hand.newCount = pageText()
  }
  {
    const h = await stopped(half, ready)
    const n = h.calls.length
    await click('Show what will be made')
    await fail(h, path, new Error('Plan not readable.'))
    await click('Send to the team')
    await fail(h, '/ideas/stock/amend', new Error('Team busy.'))
    hand.stays = { text: pageText(), amend: val('ifp-amend'), calls: summary(h, n), disabled: buttonDisabled('Continue') }
    await click('Show what will be made')
    await reply(h, path, preview(['project', 'create']))
    hand.replaced = { text: pageText(), create: hasButton('Create the projects (1)') }
  }
  {
    // The answer of the route is lost, but the hand-off is complete.
    await stopped(made, finished)
    hand.lost = { text: pageText(), amend: val('ifp-amend'), more: hasButton('Continue') }
  }
  hand.links = []
  for (const slug of made.projects) {
    const h = await viewLoaded(made, entry(made, finished))
    await click('Show project ' + slug)
    await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY })
    const panel = flat(byId('ifp-panel-projects'))
    assert.equal(textOf(focused()), slug)
    hand.links.push([hasButton('Back to projects'), made.projects.filter(p => panel.includes(p))])
    await click('Back to projects')
    hand.links.push(made.projects.filter(p => flat(byId('ifp-panel-projects')).includes(p)))
  }

  // Contract 12.35: the choice of the machine that gets the projects.
  const MACHINES = [{ id: 'thebeast', label: 'The Beast', host: '10.0.0.2' }, { id: 'aibox', label: 'AI box', host: '10.0.0.3' }]
  const withMachines = async (i, answer, states) => {
    const h = await viewLoaded(i, entry(i, ready))
    const call = pending(h, '/machines')
    const asked = [call.options.method, call.path]
    if (answer instanceof Error) await fail(h, '/machines', answer)
    else await reply(h, '/machines', { machines: answer })
    await click('Show what will be made')
    await reply(h, path, preview(states))
    return { h, asked }
  }
  const both = ['create', 'empty']
  hand.machine = {}
  {
    const { asked } = await withMachines(approved, [], both)
    hand.machine.none = { asked, choice: has('ifp-hand-machine'), create: hasButton('Create the projects (2)') }
  }
  {
    await withMachines(approved, new Error('No machine list.'), both)
    hand.machine.failed = { text: pageText(), choice: has('ifp-hand-machine') }
  }
  {
    const { h } = await withMachines(approved, MACHINES, both)
    hand.machine.options = options('ifp-hand-machine')
    hand.machine.first = byId('ifp-hand-machine').props.value
    await type('ifp-hand-machine', 'thebeast')
    await click('Create the projects (2)')
    hand.machine.confirm = pageText()
    const n = h.calls.length
    await click('Confirm')
    hand.machine.call = summary(h, n)
  }
  {
    const { h } = await withMachines(approved, MACHINES, both)
    await click('Create the projects (2)')
    hand.machine.local = pageText()
    await check('ifp-hand-discord', false)
    const n = h.calls.length
    await click('Confirm')
    hand.machine.localCall = summary(h, n)
  }
  {
    const retired = { ...approved, projects: ['widgets', 'gadgets'], handedOffCommit: 'a'.repeat(40) }
    const { h } = await withMachines(retired, [], ['retired', 'retired'])
    await click('Update the projects')
    hand.machine.retired = pageText()
    const n = h.calls.length
    await click('Confirm')
    hand.machine.retiredCall = summary(h, n)
  }

  // Contract 12.50: a project that waits for its transfer.
  const waiting = { ...approved, projects: ['widgets', 'gadgets'] }
  const cells = () => findAll('tr').map(row => inRow(row, 'td').map(cell => textOf(cell).trim())).filter(row => row.length).map(row => row[3])
  const chosen = () => byId('ifp-hand-machine').props.value
  hand.waits = {}
  {
    const { h } = await withMachines(waiting, MACHINES, ['project', ['project', 'thebeast']])
    const t = hand.waits.one = { cells: cells(), choice: chosen() }
    await type('ifp-hand-machine', 'local')
    await click('Update the projects')
    t.local = pageText()
    await click('Cancel')
    t.kept = chosen()
    await click('Show what will be made')
    await reply(h, path, preview(['project', ['project', 'thebeast']]))
    t.again = chosen()
    await click('Update the projects')
    t.confirm = pageText()
    const n = h.calls.length
    await click('Confirm')
    t.call = summary(h, n)
  }
  for (const [name, i, states, pick, control] of [
    ['new', waiting, [['project', 'thebeast'], 'create'], null, 'Create the projects (1)'],
    ['none', { ...waiting, handedOffCommit: 'a'.repeat(40) }, ['project', 'project'], 'thebeast', 'Update the projects'],
    ['other', waiting, [['project', 'thebeast'], 'project'], 'aibox', 'Update the projects'],
    ['unsaved', waiting, [['project', 'gone'], 'project'], null, 'Update the projects'],
    ['two', waiting, [['project', 'thebeast'], ['project', 'aibox']], null, 'Update the projects']
  ]) {
    await withMachines(i, MACHINES, states)
    const t = hand.waits[name] = { cells: cells(), choice: chosen() }
    if (pick) await type('ifp-hand-machine', pick)
    await click(control)
    t.confirm = pageText()
  }
  {
    // The list of the machines comes after the preview.
    const h = await viewLoaded(waiting, entry(waiting, ready))
    await click('Show what will be made')
    await reply(h, path, preview(['project', ['project', 'thebeast']]))
    const before = cells()
    await reply(h, '/machines', { machines: MACHINES })
    hand.waits.late = { before, cells: cells(), choice: chosen() }
  }
  {
    // The list comes while the question is there: the choice of the question stays.
    const h = await viewLoaded(waiting, entry(waiting, ready))
    await click('Show what will be made')
    await reply(h, path, preview(['project', ['project', 'thebeast']]))
    await click('Update the projects')
    await reply(h, '/machines', { machines: MACHINES })
    const n = h.calls.length
    const confirm = pageText()
    await click('Confirm')
    hand.waits.asked = { confirm, call: summary(h, n) }
  }

  // Contract 12.54: a repository without the main plan. A row is [state, visibility, copy, sendTo].
  hand.readers = {}
  for (const [name, i, states, control, pick] of [
    ['first', waiting, [['create', 'private', true], ['create', 'public', false], ['empty', 'public', false], ['empty', 'internal', false],
      ['project', 'public', false], ['project', 'private', false, 'thebeast'], ['empty', 'public', true]], 'Create the projects (5)', 'thebeast'],
    ['update', { ...waiting, handedOffCommit: 'a'.repeat(40) }, [['project', 'public', false], ['project', 'private', true], ['retired', 'public', null],
      ['create', 'public', false]], 'Update the projects', null],
    ['closed', approved, [['create', 'internal', false], ['create', 'private', true]], 'Create the projects (2)', null],
    ['refused', approved, [['refused', 'public', false]], null, null]
  ]) {
    const h = await viewLoaded(i, entry(i, ready))
    await reply(h, '/machines', { machines: MACHINES })
    await click('Show what will be made')
    await reply(h, path, { clients: [], repositories: states.map(([state, visibility, copy, sendTo = null], n) => (
      { name: 'kit-' + n, repository: 'acme/kit-' + n, client: 'acme', visibility, state, copy, sendTo, reason: state === 'refused' ? 'No answer.' : null })) })
    const t = hand.readers[name] = { cells: cells() }
    if (pick) await type('ifp-hand-machine', pick)
    if (control) await click(control)
    t.confirm = pageText()
  }

  // Contract 12.52: the warnings of the dry run are above the table. An older backend gives none.
  {
    const lines = ['the plan has 2 open review comments; a hand-off does not use them; send them to the team with "Change the spec"', 'a <b>second</b> one']
    const h = await viewLoaded(approved, entry(approved, ready))
    const see = async more => {
      await click('Show what will be made')
      await reply(h, path, { ...preview(['create']), ...more })
      const order = []
      walk(tree, n => { if (n.props['data-ifp-plan-warning']) order.push(textOf(n)); else if (n.tag === 'table') order.push('table') })
      return order
    }
    hand.planWarnings = [await see({ warnings: lines }), await see({ warnings: [] }), await see({}), findAll('b').length]
  }
  // The plan of an idea in the Spec view is as before (contract 12.12).
  {
    const i = idea('stock', 'acme')
    const h = await viewLoaded(i, { ...entry(i, proc({ stage: 'plan' })), state: { folder: { ...FOLDER_NONE, spec: true, specStatus: 'draft' }, room: roomState() } })
    await click('Read the plan')
    await reply(h, '/ideas/stock/spec', { ...SPEC, status: 'draft', rendered: false, pages: [], open: 0, comments: [] })
    out.scenarios.pmConversation.ready.idea = ['The plan is not ready for your approval yet.', 'Go on with the plan', 'I have no comments. The spec is approved.']
      .map(text => pageText().split(text).length - 1)
  }

  // Contract 12.50: the warnings of a run that ended well.
  {
    const lines = ['tool-0: source: restart <b>now</b>', 'tool-1: no channel']
    const title = 'The run is done. Read this:'
    const shown = () => findAll('div', x => x.props['data-ifp-run-warnings']).map(box => [textOf(box).includes(title),
      [...lines, 'tool-1: later'].filter(line => inRow(box, 'div').some(x => textOf(x) === line))])
    const runWith = async (h, warnings, after, process) => {
      await click('Show what will be made')
      await reply(h, path, preview(['project']))
      await click('Update the projects')
      await click('Confirm')
      await reply(h, path, { status: after.status, warnings })
      const atOnce = shown()
      await reply(h, '/ideas/stock', entry(after, process))
      return atOnce
    }
    const t = hand.warnings = {}
    let h = await viewLoaded(waiting, entry(waiting, ready))
    t.none = [await runWith(h, [], waiting, ready), shown(), pageText().includes(title)]
    t.first = [await runWith(h, lines, waiting, ready), shown()]
    t.second = [await runWith(h, [lines[1], 'tool-1: later'], made, finished), shown()]
    t.status = pageText().includes('The projects are made.')
    t.bold = findAll('b').length
    await click('Refresh')
    await reply(h, '/ideas/stock', entry(made, finished))
    t.refreshed = shown()
    await click('Close')
    t.closed = [shown(), pageText().includes(title)]
    h = await viewLoaded(waiting, entry(waiting, ready))
    await runWith(h, lines, made, finished)
    await click('All ideas')
    await openIdeaView(h, 'stock', entry(made, finished))
    t.left = shown()
  }

  // Contract 12.168: who has each new project, with the name of the channel and the label of the machine, until "Close".
  {
    const h = await viewLoaded(approved, entry(approved, ready))
    await reply(h, '/machines', { machines: MACHINES })
    await click('Show what will be made')
    await reply(h, path, preview(['create', 'create']))
    await click('Create the projects (2)')
    await click('Confirm')
    await reply(h, path, { status: 'handed-off', warnings: ['tool-1: no channel'], handedOver: [
      { slug: 'widgets', machine: 'thebeast', board: 'if-widgets', channel: '600000000000000003', pm: { state: 'waits for the first message', step: 'Go on with the plan.' } },
      { slug: 'gadgets', machine: 'local', board: 'if-gadgets', channel: null, pm: { state: 'has no channel', step: 'Go on with the plan.' } }] })
    await reply(h, '/discord/channels', CHANNELS)
    await reply(h, '/ideas/stock', entry(made, finished))
    const box = () => findAll('div', x => x.props['data-ifp-run-warnings']).map(n => flat(textOf(n)))
    hand.handedOver = [box()]
    await click('Close')
    hand.handedOver.push(box())
  }

  const partial = { ...approved, projects: ['widgets'] }
  const amended = { ...partial, handedOffCommit: 'a'.repeat(40) }
  for (const [name, revised, states, control] of [
    ['partial', partial, ['project', 'create', 'empty'], 'Create the projects (2)'],
    ['expanded', amended, ['project', 'create', 'retired'], 'Update the projects'],
    ['update', amended, ['project', 'retired'], 'Update the projects'],
    ['existing', partial, ['project'], 'Update the projects']
  ]) {
    const h = await viewLoaded(revised, entry(revised, ready))
    await click('Show what will be made')
    await reply(h, path, preview(states))
    await click(control)
    hand[name] = pageText()
    if (name !== 'update') continue
    const n = h.calls.length
    await click('Confirm')
    hand.updateCall = summary(h, n)
  }
  hand.amend = []
  for (const i of [approved, made]) {
    const h = await viewLoaded(i, entry(i, i === made ? finished : ready))
    const send = 'Send to the team'
    const disabled = []
    for (const text of ['', 'a', 'x'.repeat(4000), 'x'.repeat(4001), '  Keep the API.\n']) {
      await type('ifp-amend', text)
      disabled.push(buttonDisabled(send))
    }
    const n = h.calls.length
    await click(send)
    await fail(h, '/ideas/stock/amend', new Error('Team busy.'))
    const failed = [val('ifp-amend'), pageText()]
    await reply(h, '/ideas/stock', entry(i, i === made ? finished : ready)) // the read after the write that failed (12.116)
    await click(send)
    await reply(h, '/ideas/stock/amend', {})
    await reply(h, '/ideas/stock', entry({ ...i, status: 'planning' }, proc({ stage: 'plan', action: 'wait', waitingOn: 'team' })))
    hand.amend.push({ disabled, failed, calls: summary(h, n), after: [pageText().includes('The team is working.'), has('ifp-amend')] })
  }

  // the list row and the idea view for each case: stage with the round, the sentence, the control; the stepper
  {
    const t = {}
    const cases = {
      wait: proc({ stage: 'review', round: 2, waitingOn: 'team', action: 'wait' }),
      answer: proc(),
      answerNoBlock: proc({ openQuestions: 1, blockingOpen: 0, canPlan: true }),
      plan: proc({ stage: 'review', openQuestions: 0, blockingOpen: 0, action: 'plan' }),
      approve: proc({ stage: 'plan', round: 2, openQuestions: 0, blockingOpen: 0, action: 'approve' }),
      handoff: proc({ stage: 'approved', round: 2, action: 'hand-off', openQuestions: 0, blockingOpen: 0 }),
      publish: proc({ stage: 'idea', round: 0, action: 'publish', openQuestions: 0, blockingOpen: 0, queueProblem: 'questions.json is not valid JSON.' }),
      stuck: proc({ stage: 'plan', waitingOn: 'nobody', action: 'none', openQuestions: 0, blockingOpen: 0 }),
      publishPlan: proc({ stage: 'plan', round: 8, action: 'publish', openQuestions: 0, blockingOpen: 0, queueProblem: 'questions.json is not valid JSON.' }),
      paused: proc({ stage: 'review', round: 3, action: 'plan', openQuestions: 0, blockingOpen: 0, paused: true }),
      interview: proc({ stage: 'interview', round: 0, action: 'interview', openQuestions: 0, blockingOpen: 0 })
    }
    t.rows = {}
    for (const k of Object.keys(cases)) {
      const i = idea('s' + k.toLowerCase(), 'acme')
      const e = entry(i, cases[k])
      const h = await ideasLoaded([i], { [i.slug]: e })
      const row = rowEl(i.slug)
      const r = { row: flat(row), rowButtons: inRow(row, 'button').map(b => textOf(b).trim()), rowChip: inRow(row, 'span', x => x.props.style && x.props.style.borderRadius === '999px').map(x => textOf(x).trim()), listOl: findAll('ol').length, listQuestionCalls: h.calls.filter(c => c.path.endsWith('/questions')).length }
      await openIdeaView(h, i.slug, e)
      const lis = findAll('li')
      r.view = { sentence: pageText(), steps: lis.map(l => textOf(l.kids[0]).trim()), current: lis.map((l, n) => [l.props['aria-current'], n]).filter(x => x[0] === 'step').map(x => x[1]), flat: lis.map(flat), buttons: visibleButtons(), questionCalls: h.calls.filter(c => c.path.endsWith('/questions')).map(c => c.path) }
      t.rows[k] = r
    }
    // no process: the present wording, no stepper, no stage control
    const old = idea('older', 'acme')
    const h2 = await ideasLoaded([old], { older: { idea: old, state: { folder: FOLDER_NONE, room: roomState() } } })
    const listText = flat(rowEl('older'))
    await openIdeaView(h2, 'older', { idea: old, state: { folder: FOLDER_NONE, room: roomState() } })
    t.older = { listText, text: pageText(), lists: findAll('ol').length, controls: ['Write the plan now', 'Approve the plan', 'Ask the lead for the question queue', 'Send answers', 'Start the team'].map(hasButton), calls: summary(h2).map(c => c[1]).filter(p => p !== '/clients/full') }
    out.scenarios.ideaProcess = t
  }

  // the form: grouping, order, nothing selected, choose all recommended, the body, a failure, a success
  {
    const t = {}
    const i = idea('inv', 'acme')
    const h = await viewLoaded(i, entry(i, proc({ openQuestions: 4, blockingOpen: 2 })))
    t.request = summary(h).filter(c => c[1].endsWith('/questions'))
    t.loadingText = pageText().includes('Loading the questions')
    await reply(h, '/ideas/inv/questions', questionsReply('inv'))
    t.text = pageText()
    const formBox = () => findAll('div', x => x.props.style && x.props.style.padding === '12px' && textOf(x).trim().startsWith('Questions')).pop()
    t.ids = []; walk(tree, x => { if (x.props && typeof x.props.id === 'string' && x.props.id.startsWith('ifp-q-inv-')) t.ids.push([x.tag, x.props.id, x.props.type || null]) })
    t.order = findAll('span', x => /^Q\d+$/.test(textOf(x).trim())).map(x => textOf(x).trim())
    t.subjects = findAll('span', x => ['Tenancy', 'Billing'].includes(textOf(x).trim()) && x.props.style && x.props.style.fontWeight === 600).map(x => textOf(x).trim())
    t.needed = findAll('span', x => textOf(x).trim() === 'needed for the plan').length
    t.recommended = findAll('span', x => textOf(x).trim() === 'Recommended').length
    t.radios = findAll('input', x => x.props.type === 'radio').map(x => [x.props.id, x.props.name, x.props.checked, !!x.props.disabled])
    t.labels = findAll('label', x => x.props.htmlFor && x.props.htmlFor.startsWith('ifp-q-inv-')).map(x => [x.props.htmlFor, flat(x)])
    t.legends = findAll('legend').map(flat)
    t.textareas = findAll('textarea').map(x => [x.props.id, x.props.value])
    t.sendDisabled0 = buttonDisabled('Send answers')
    t.sendKind = kindOf('Send answers')
    // a text-only answer, then one option, then choose all recommended (keeps what is answered)
    await type('ifp-q-inv-Q13-text', '  Yes, 14 days  ')
    t.sendEnabled = !buttonDisabled('Send answers')
    t.count = pageText().includes('1 of 4 answered')
    await choose('ifp-q-inv-Q20-a')
    await click('Choose all recommended')
    t.afterAll = findAll('input', x => x.props.type === 'radio').filter(x => x.props.checked).map(x => x.props.id)
    t.chooseDisabledAfter = buttonDisabled('Choose all recommended')
    await type('ifp-q-inv-note', '  Please be quick.  ')
    let m = h.calls.length
    await click('Send answers'); t.body = summary(h, m)
    t.busy = { send: buttonDisabled('Send answers'), choose: buttonDisabled('Choose all recommended'), radios: findAll('input', x => x.props.type === 'radio').every(x => x.props.disabled), text: pageText().includes('Sending…') }
    t.second = await click('Send answers').then(() => 'clicked', e => String(e.message).slice(0, 30))
    await fail(h, '/ideas/inv/answers', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.fail = { text: pageText().includes('the team is still working'), kept: findAll('input', x => x.props.type === 'radio').filter(x => x.props.checked).map(x => x.props.id), textKept: val('ifp-q-inv-Q13-text'), noteKept: val('ifp-q-inv-note'), enabled: !buttonDisabled('Send answers'), noSent: !pageText().includes('Sent.') }
    await reply(h, '/ideas/inv', entry(i, proc({ openQuestions: 4, blockingOpen: 2 }))) // the read after the write that failed (12.116)
    // a failed request leaves the radio group usable; clear one answer, send again without a note
    await click('Clear this answer', 2); // Q13 is the second of Tenancy: order Q12, Q13, Q14, Q20 -> answered Q12, Q13, Q20 -> clear buttons for Q12, Q13, Q20
    await type('ifp-q-inv-note', '   ')
    m = h.calls.length; await click('Send answers'); t.body2 = summary(h, m)
    await reply(h, '/ideas/inv/answers', { slug: 'inv', round: 2, answered: 2, commit: 'abc', seq: 12 })
    t.sent = pageText().includes('Sent. The team reviews your answers now.')
    t.reload = summary(h, m + 1).map(c => [c[0], c[1], c[3]])
    await reply(h, '/ideas/inv', entry(i, proc({ stage: 'review', round: 2, waitingOn: 'team', action: 'wait' })))
    t.after = { form: has('ifp-q-inv-note'), sentKept: pageText().includes('Sent. The team reviews your answers now.'), sentence: pageText().includes('The team is working.') }
    out.scenarios.ideaQuestions = t
  }
  // a form with only text answers and an over-long one; an empty queue with a problem
  {
    const t = {}
    const i = idea('inv', 'acme')
    const h = await viewLoaded(i, entry(i, proc({ openQuestions: 4, blockingOpen: 2 })))
    await reply(h, '/ideas/inv/questions', questionsReply('inv'))
    await type('ifp-q-inv-Q12-text', 'x'.repeat(2001)); t.long = { text: pageText().includes('At most 2000 characters.'), send: buttonDisabled('Send answers') }
    await type('ifp-q-inv-Q12-text', '😀'.repeat(2000)); t.emoji = { text: pageText().includes('At most 2000 characters.'), send: buttonDisabled('Send answers') }
    await type('ifp-q-inv-Q12-text', ''); await type('ifp-q-inv-note', 'n'.repeat(4001)); await choose('ifp-q-inv-Q14-b'); t.note = { text: pageText().includes('At most 4000 characters.'), send: buttonDisabled('Send answers') }
    await type('ifp-q-inv-note', ''); const m = h.calls.length
    await click('Send answers'); t.optionOnly = summary(h, m)
    await fail(h, '/ideas/inv/answers', new Error('500: {"detail":"x"}'))
    // Reload the questions asks again and keeps the answers of the questions that are still open
    const n = h.calls.length
    await click('Reload the questions'); t.reloadAsk = summary(h, n)
    await reply(h, '/ideas/inv/questions', questionsReply('inv', Q.slice(1)))
    t.afterReload = { radios: findAll('input', x => x.props.type === 'radio').filter(x => x.props.checked).map(x => x.props.id), ids: findAll('textarea').map(x => x.props.id) }
    out.scenarios.ideaQuestions2 = t
  }
  {
    const t = {}
    const i = idea('inv', 'acme')
    const h = await viewLoaded(i, entry(i, proc()))
    await reply(h, '/ideas/inv/questions', questionsReply('inv', [], { problem: 'questions.json: question Q3 has no text' }))
    t.problem = pageText().includes('questions.json: question Q3 has no text'); t.noSend = !hasButton('Send answers')
    const h2 = await viewLoaded(i, entry(i, proc()))
    await fail(h2, '/ideas/inv/questions', new Error('404: {"detail":"Not Found"}'))
    t.fails = pageText().includes('Not Found'); t.noSend2 = !hasButton('Send answers'); t.reloadBtn = hasButton('Reload the questions')
    out.scenarios.ideaQuestions3 = t
  }

  // Write the plan now
  {
    const t = {}
    const i = idea('inv', 'acme')
    // no open question: no question, one request, {force: false}
    let h = await viewLoaded(i, entry(i, proc({ stage: 'review', openQuestions: 0, blockingOpen: 0, action: 'plan' })))
    t.noAsk = hasButton('Write the plan now'); let m = h.calls.length
    await click('Write the plan now'); t.direct = summary(h, m)
    t.busy = buttonDisabled('Write the plan now')
    await fail(h, '/ideas/inv/plan', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.error = pageText().includes('the team is still working'); t.enabled = !buttonDisabled('Write the plan now')
    m = h.calls.length; await click('Write the plan now'); await reply(h, '/ideas/inv/plan', { slug: 'inv', assumed: 0, seq: 3 })
    t.reload = summary(h, m + 1).map(c => c[1]); t.sent = pageText().includes('Sent. The team writes the plan now.')
    // other questions open, none blocking: asks first
    h = await viewLoaded(i, entry(i, proc({ openQuestions: 2, blockingOpen: 0, canPlan: true })))
    await reply(h, '/ideas/inv/questions', questionsReply('inv', Q.slice(2)))
    t.formAlso = has('ifp-q-inv-note')
    m = h.calls.length; await click('Write the plan now'); t.asked = { calls: h.calls.length - m, text: pageText().includes('2 open questions become assumptions with the recommended choice') }
    await click('Cancel'); t.cancelled = { calls: h.calls.length - m, button: hasButton('Write the plan now') }
    await click('Write the plan now'); m = h.calls.length; await click('Yes, write the plan now'); t.confirmed = summary(h, m)
    await fail(h, '/ideas/inv/plan', new Error('500: {"detail":"boom"}')); t.errorAfterConfirm = pageText().includes('boom') && hasButton('Yes, write the plan now')
    // blocking open: no control
    h = await viewLoaded(i, entry(i, proc({ openQuestions: 3, blockingOpen: 1 })))
    t.blockedHidden = !hasButton('Write the plan now')
    h = await viewLoaded(i, entry(i, proc({ openQuestions: 3, blockingOpen: 1, canPlan: true })))
    t.blockedHiddenEvenIfCan = !hasButton('Write the plan now')
    out.scenarios.ideaPlan = t
  }
  // Approve the plan
  {
    const t = {}
    const i = idea('inv', 'acme', { planCommit: 'a'.repeat(40) })
    const h = await viewLoaded(i, entry(i, proc({ stage: 'plan', openQuestions: 0, blockingOpen: 0, action: 'approve' })))
    t.text = pageText(); t.kinds = [kindOf('Approve the plan'), kindOf('Copy the spec path')]
    await click('Copy the spec path'); t.clip = h.clipboard.slice()
    let m = h.calls.length
    await click('Approve the plan'); t.asked = { calls: h.calls.length - m, confirm: hasButton('Yes, approve the plan') }
    await click('Cancel'); t.cancelled = { calls: h.calls.length - m, button: hasButton('Approve the plan') }
    await click('Approve the plan'); await click('Yes, approve the plan'); t.post = summary(h, m)
    t.busy = buttonDisabled('Yes, approve the plan') && buttonDisabled('Cancel')
    await fail(h, '/ideas/inv/approve', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.error = pageText().includes('the team is still working'); t.stillAsking = hasButton('Yes, approve the plan')
    await reply(h, '/ideas/inv', entry(i, proc({ stage: 'plan', openQuestions: 0, blockingOpen: 0, action: 'approve' }))) // the read after the write that failed (12.116)
    m = h.calls.length; await click('Yes, approve the plan'); await reply(h, '/ideas/inv/approve', { slug: 'inv', commit: 'abc', seq: 4 })
    t.reload = summary(h, m + 1).map(c => c[1]); t.sent = pageText().includes('Approved.')
    await reply(h, '/ideas/inv', entry(i, proc({ stage: 'approved', openQuestions: 0, blockingOpen: 0, action: 'hand-off' })))
    t.after = { sentence: pageText().includes('The plan is approved. Create its projects.'), button: hasButton('Approve the plan') }
    out.scenarios.ideaApprove = t
  }
  // The commit that the operator read (contract 12.58)
  {
    const t = {}
    const A = 'a'.repeat(40), B = 'b'.repeat(40), C = 'c'.repeat(40)
    const CHANGED = 'The plan changed since you opened it. Read it again before you approve it.'
    const ready = proc({ stage: 'plan', openQuestions: 0, blockingOpen: 0, action: 'approve' })
    const seen = (commit, slug = 'seen', process = ready) => entry(idea(slug, 'acme', commit === undefined ? {} : { planCommit: commit }), process)
    const first = idea('seen', 'acme', { planCommit: A })
    const h = await viewLoaded(first, seen(A))
    const look = () => ({ changed: pageText().includes(CHANGED), readIt: hasButton('I have read it'), asking: hasButton('Yes, approve the plan'), disabled: hasButton('Approve the plan') ? buttonDisabled('Approve the plan') : null })
    const refresh = async answer => { await click('Refresh'); await reply(h, '/ideas/' + answer.idea.slug, answer) }
    const approve = async () => { const m = h.calls.length; await click('Approve the plan'); await click('Yes, approve the plan'); const sent = summary(h, m); await fail(h, '/ideas/seen/approve', new Error('409: {"detail":"projects.py: refused"}')); await click('Cancel'); return sent }
    t.first = look(); t.firstPost = await approve()
    await click('Approve the plan')
    await refresh(seen(B)); t.newCommit = look()
    await refresh(seen(C)); t.thirdCommit = look()
    await refresh(seen(A)); t.back = look()
    await refresh(seen(B))
    // the view and the page are built again: the commit of before is still the one that was shown
    await click('All ideas'); await reply(h, '/ideas/seen', seen(B)); await openIdeaView(h, 'seen', seen(B)); t.reopened = look()
    let m = h.calls.length; await click('I have read it'); t.read = { ...look(), calls: h.calls.length - m }
    t.readPost = await approve()
    // the team works in the stage `plan`: the commit stays
    await refresh(seen(B, 'seen', proc({ stage: 'plan', openQuestions: 0, blockingOpen: 0, waitingOn: 'team', action: 'wait' })))
    await refresh(seen(C)); t.afterWork = look()
    // the idea leaves the stage: the page forgets the commit
    await refresh(seen(C, 'seen', proc({ stage: 'review', openQuestions: 0, blockingOpen: 0, action: 'plan' })))
    await refresh(seen(C)); t.forgotten = look(); t.forgottenPost = await approve()
    for (const [name, commit] of [['older', undefined], ['none', null]]) {
      const slug = name + '-script'
      await viewLoaded(idea(slug, 'acme'), seen(commit, slug))
      t[name] = { ...look(), text: pageText() }
    }
    out.scenarios.ideaSeen = t
  }
  // publish
  {
    const t = {}
    const i = idea('inv', 'acme')
    const h = await viewLoaded(i, entry(i, proc({ stage: 'idea', round: 0, openQuestions: 0, blockingOpen: 0, action: 'publish', queueProblem: 'questions.json does not exist yet.' })))
    t.text = pageText(); let m = h.calls.length
    await click('Ask the lead for the question queue'); t.post = summary(h, m)
    t.busy = buttonDisabled('Ask the lead for the question queue')
    await fail(h, '/ideas/inv/questions/request', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.error = pageText().includes('the team is still working'); t.enabled = !buttonDisabled('Ask the lead for the question queue')
    m = h.calls.length; await click('Ask the lead for the question queue'); await reply(h, '/ideas/inv/questions/request', { slug: 'inv', seq: 5 })
    t.reload = summary(h, m + 1).map(c => c[1]); t.sent = pageText().includes('Asked.')
    out.scenarios.ideaPublish = t
  }
  // paused at the discussion limit: the continue control, beside the stage's own controls
  {
    const t = {}
    const i = idea('inv', 'acme')
    const h = await viewLoaded(i, entry(i, proc({ stage: 'review', round: 2, openQuestions: 0, blockingOpen: 0, action: 'plan', paused: true })))
    t.sentence = pageText().includes('The team stopped at its discussion limit.'); t.planAlso = hasButton('Write the plan now')
    let m = h.calls.length
    await click('Let the team continue'); t.post = summary(h, m)
    t.busy = buttonDisabled('Let the team continue')
    await fail(h, '/ideas/inv/continue', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.error = pageText().includes('the team is still working'); t.enabled = !buttonDisabled('Let the team continue')
    m = h.calls.length; await click('Let the team continue'); await reply(h, '/ideas/inv/continue', { slug: 'inv', continued: true })
    t.reload = summary(h, m + 1).map(c => c[1]); t.sent = pageText().includes('The team continues its discussion.')
    out.scenarios.ideaContinue = t
    const h2 = await viewLoaded(i, entry(i, proc({ stage: 'review', round: 2, openQuestions: 0, blockingOpen: 0, action: 'plan' })))
    out.scenarios.ideaContinue.absent = !hasButton('Let the team continue') && !pageText().includes('discussion limit')
  }
}


// ---- the interview (contract 12.9): the controls of stage `interview` ---------------------------------
{
  const PROMPT = '[Planning interview: Inv system]\nLoad the skill project-planner and follow its section "Interview: before the team".\nPlanning folder: /data/acme/_planning/inv\nInterview me about this idea. Write what I say and the brief to idea.md in that folder. Do not plan, do not write a spec, do not build.'
  const IP = { stage: 'interview', round: 0, waitingOn: 'you', action: 'interview', openQuestions: 0, blockingOpen: 0, queueProblem: null }
  const iv = (extra = {}) => ({ profile: 'if-interviewer', prompt: PROMPT, ideaFile: true, brief: true, ...extra })
  const i = idea('inv', 'acme', { stage: 'interview' })
  const entryI = (interview = iv(), process = IP) => ({ idea: i, state: { folder: FOLDER_NONE, room: roomState({ messages: 0 }) }, process, ...(interview === null ? {} : { interview }) })
  const host = () => globalThis.__host
  const resetHost = () => Object.assign(host(), { newChats: [], drafts: [], draftAnswers: [], newChatFails: false, opened: [], toasts: [], openFails: false, draftThrows: false })
  const t = {}
  resetHost()
  // controls: open in a new chat (the text only goes into the input), copy, the saved-as-it-goes line
  {
    const h = await viewLoaded(i, entryI())
    t.text = pageText()
    t.buttons = visibleButtons()
    t.kinds = [kindOf('Open the interview in a new chat'), kindOf('Copy the interview text'), kindOf('Start the team')]
    t.stepper = { steps: findAll('li').map(l => textOf(l.kids[0]).trim()), current: findAll('li').map((l, n) => [l.props['aria-current'], n]).filter(x => x[0] === 'step').map(x => x[1]) }
    t.noQuestions = !hasButton('Send answers') && !hasButton('Write the plan now')
    t.noQuestionCalls = h.calls.filter(c => c.path.endsWith('/questions')).length
    t.noPlanLine = !pageText().includes('Plan: no spec yet')
    let m = h.calls.length
    await click('Open the interview in a new chat')
    t.chat = { newChats: host().newChats.slice(), drafts: JSON.parse(JSON.stringify(host().drafts)), note: pageText().includes('The text is in the input of a new chat (profile if-interviewer). Read it, then send it.'), calls: h.calls.length - m, clip: h.clipboard.slice() }
    await click('Copy the interview text'); t.copy = { clip: h.clipboard.slice(), note: pageText().includes('Copied.'), calls: h.calls.length - m }
    host().newChatFails = true
    await click('Open the interview in a new chat'); t.chatFails = pageText().includes('Could not open a chat: no chat surface')
    host().newChatFails = false
    host().draftAnswers = [false, false, false]
    await click('Open the interview in a new chat'); t.draftRefused = pageText().includes('did not take the text')
    t.opened = host().opened.length
  }
  // an app that cannot open a chat: only the copy control
  {
    const saved = sdk.host.newChat
    sdk.host.newChat = undefined
    resetHost()
    const h = await viewLoaded(i, entryI())
    t.noChat = { open: hasButton('Open the interview in a new chat'), copy: hasButton('Copy the interview text') }
    await click('Copy the interview text'); t.noChat.clip = h.clipboard.slice()
    sdk.host.newChat = saved
    const f = makeCtx('pending', { clipboardFails: true }); mountRoot(f)
    await reply(f, '/ideas', { ideas: [i] }); await reply(f, '/ideas/inv', entryI()); await openIdeaView(f, 'inv', entryI())
    await click('Copy the interview text'); t.copyFails = pageText().includes('Could not copy')
  }
  // Start the team: disabled without idea.md, with the reason
  {
    const h = await viewLoaded(i, entryI(iv({ ideaFile: false, brief: false })))
    t.noFile = { disabled: buttonDisabled('Start the team'), reason: pageText().includes('idea.md is empty: hold the interview first, or write the idea into it.') }
    // a backend answer without `interview`: no chat control, and no start
    const g = await viewLoaded(i, entryI(null))
    t.noInterviewObject = { buttons: visibleButtons(), disabled: buttonDisabled('Start the team'), text: pageText().includes('The interview text is not available') }
  }
  // with a brief: no question, one request, no body
  {
    const h = await viewLoaded(i, entryI())
    t.briefEnabled = !buttonDisabled('Start the team'); t.noReason = !pageText().includes('idea.md is empty')
    let m = h.calls.length
    await click('Start the team'); t.post = summary(h, m); t.noAsk = !pageText().includes('has not written a brief')
    t.busy = buttonDisabled('Start the team'); t.second = await click('Start the team').then(() => 'clicked', e => String(e.message).slice(0, 40))
    await fail(h, '/ideas/inv/start', new Error('409: {"detail":"projects.py: the team is still working"}'))
    t.error = pageText().includes('the team is still working'); t.enabled = !buttonDisabled('Start the team'); t.noSent = !pageText().includes('Started.')
    await reply(h, '/ideas/inv', entryI()) // the read after the write that failed (12.116)
    m = h.calls.length
    await click('Start the team'); await reply(h, '/ideas/inv/start', { slug: 'inv', commit: 'abc', seq: 7 })
    t.sent = pageText().includes('Started. The team reads idea.md and collects its questions.')
    t.reload = summary(h, m + 1).map(c => [c[0], c[1], c[3]])
    await reply(h, '/ideas/inv', entryI(null, { stage: 'idea', round: 0, waitingOn: 'team', action: 'wait', openQuestions: 0, blockingOpen: 0, queueProblem: null }))
    t.after = { sentence: pageText().includes('The team is working.'), noStart: !hasButton('Start the team'), kept: pageText().includes('Started. The team reads idea.md and collects its questions.') }
  }
  // without a brief: asks first
  {
    const h = await viewLoaded(i, entryI(iv({ brief: false })))
    let m = h.calls.length
    await click('Start the team')
    t.asked = { calls: h.calls.length - m, text: pageText().includes('The interview has not written a brief yet. Start the team with what is in idea.md?'), noStartButton: !hasButton('Start the team') }
    await click('Cancel'); t.cancelled = { calls: h.calls.length - m, button: hasButton('Start the team'), noText: !pageText().includes('has not written a brief') }
    await click('Start the team'); m = h.calls.length
    await click('Yes, start the team'); t.confirmed = summary(h, m)
    t.busy = buttonDisabled('Yes, start the team') && buttonDisabled('Cancel')
    await fail(h, '/ideas/inv/start', new Error('409: {"detail":"projects.py: idea.md is empty: hold the interview first, or write the idea into it"}'))
    t.errorAfterConfirm = pageText().includes('idea.md is empty: hold the interview first') && hasButton('Yes, start the team')
  }
  // the controls are locked while the state is read
  {
    const h = await viewLoaded(i, entryI())
    await click('Refresh'); t.lockedWhileReading = buttonDisabled('Start the team') && buttonDisabled('Open the interview in a new chat') === false
    await reply(h, '/ideas/inv', entryI())
  }
  out.scenarios.ideaInterview = t
  resetHost()
}

// ---- contract 12.15: the routes over plugin JSON-RPC (host.request), ctx.rest as the fallback -------------------
{
  const t = {}
  const log = globalThis.__host
  const CALL = 'plugin.issue-flow-projects.call'
  const WAIT = 'plugin.issue-flow-projects.wait'
  const start = () => {
    log.rpc = true; log.requests = []
    const h = makeCtx(); plugin.register(h.ctx)
    return { h, api: h.registered.find(c => c.area === sdk.ROUTES_AREA).render().props.api }
  }
  const seen = () => log.requests.map(r => [r.method, r.params, r.timeoutMs])
  const answer = async value => { const r = log.requests.find(c => !c.done); if (!r) throw new Error('no pending RPC'); r.resolve(value); await settle() }
  const refuse = async error => { const r = log.requests.find(c => !c.done); if (!r) throw new Error('no pending RPC'); r.reject(error); await settle() }
  const outcome = promise => { const o = { state: 'pending' }; promise.then(v => { o.state = 'ok'; o.value = v }, e => { o.state = 'error'; o.message = String(e && e.message); o.name = e && e.name }); return o }
  // a quick route: one RPC, no HTTP request
  {
    const { h, api } = start()
    const got = outcome(api.call('GET', '/settings', undefined, 60000))
    await settle()
    t.quickSent = seen()
    await answer({ done: true, status: 200, body: { settings: { dataDir: '~/src' }, file: {} } })
    t.quick = { got, rest: h.calls.length }
  }
  // a body goes as it is; a route that still runs is asked for again with its job
  {
    const { h, api } = start()
    const got = outcome(api.call('POST', '/projects', { slug: 'widgets' }, 620000))
    await settle()
    await answer({ done: false, job: 'a'.repeat(32) })
    t.slowPending = got.state
    await answer({ done: false, job: 'a'.repeat(32) })
    await answer({ done: true, status: 200, body: { project: { slug: 'widgets' } } })
    t.slow = { got, sent: seen(), rest: h.calls.length }
  }
  // an error of the route reads like the HTTP one
  {
    const { h, api } = start()
    const got = outcome(api.call('GET', '/projects/nope', undefined, 60000))
    await settle()
    await answer({ done: true, status: 404, body: { detail: "projects.py: no project with slug 'nope'" } })
    t.routeError = { got, rest: h.calls.length }
  }
  // the time allowed for the request has passed while the route still runs: an abort, and no more RPC
  {
    const { h, api } = start()
    const got = outcome(api.call('GET', '/projects?cards=true&open=true', undefined, -1))
    await settle()
    await answer({ done: false, job: 'b'.repeat(32) })
    t.late = { got, sent: seen().length, rest: h.calls.length }
  }
  // an answer the page cannot read
  {
    const { api } = start()
    const got = outcome(api.call('GET', '/settings', undefined, 60000))
    await settle()
    await answer({ nothing: true })
    t.unreadable = got
  }
  // a backend without the methods: the HTTP route is asked, now and from then on
  {
    const { h, api } = start()
    const got = outcome(api.call('PUT', '/settings', { set: { dataDir: '/data' } }, 620000))
    await settle()
    await refuse(Object.assign(new Error('unknown method: plugin.issue-flow-projects.call'), { code: -32601 }))
    t.fallbackRest = summary(h)
    h.calls[0].resolve({ settings: {} }); await settle()
    const again = outcome(api.call('GET', '/settings', undefined, 60000))
    await settle()
    t.fallback = { got, again: again.state, rpcCalls: log.requests.length, rest: summary(h) }
  }
  // any other failure of the RPC is the error of the request: a write is never sent twice
  {
    const { h, api } = start()
    const got = outcome(api.call('POST', '/projects', { slug: 'widgets' }, 620000))
    await settle()
    await refuse(new Error('Hermes gateway unavailable'))
    t.otherFailure = { got, rest: h.calls.length }
  }
  // the whole page over RPC: what it shows comes from the RPC answers
  {
    log.rpc = true; log.requests = []
    const h = makeCtx(); startTab = 'projects'; mountRoot(h)
    const bodies = {
      '/clients/full': { clients: CLIENTS }, '/settings': { settings: SETTINGS, file: {} }, '/machines': { machines: [] },
      '/projects?cards=true&open=true': { projects: REGISTRY }, '/discord/channels': CHANNELS, '/ideas': { ideas: [] }
    }
    for (let round = 0; round < 12; round++) {
      const open = log.requests.filter(r => !r.done)
      if (!open.length) break
      for (const r of open) r.resolve({ done: true, status: 200, body: bodies[r.params.path] || {} })
      await settle()
    }
    t.page = { rest: h.calls.length, paths: [...new Set(log.requests.map(r => r.params.path))].sort(), methods: [...new Set(log.requests.map(r => r.method))], shows: pageText().includes('widgets') && pageText().includes('zed') }
  }
  log.rpc = false; log.requests = []
  out.scenarios.transport = t
}

{
  startTab = 'projects'
  const remote = { ...REGISTRY[1], owner: 'thebeast' }
  const local = { ...REGISTRY[1], owner: 'local' }
  const controls = () => ({ buttons: findButtons(isButton).map(textOf).filter(x => ['Edit channel', 'Remove', 'Usage', 'Spec'].includes(x)),
    next: pageText().includes('Next step'), owner: findAll('span', n => textOf(n).startsWith('Runs on ')).map(textOf) })
  await loaded([local]); await openProject('gadgets')
  const rows = out.scenarios.ownership = { local: controls() }
  await loaded([remote]); await openProject('gadgets')
  rows.remote = controls()

  const { default: assert } = await import('node:assert/strict')
  const path = '/projects/gadgets/remote?digest=false', digestPath = '/projects/gadgets/digest'
  const projects = [REGISTRY[0], remote]
  startTab = 'ideas'
  const h = await loaded(projects)
  const reads = (where = path) => summary(h).filter(c => c[1] === where).map(c => c.slice(0, 3))
  assert.deepEqual(reads(), [['GET', path, null]], 'Needs you reads the board on Ideas')
  await click('Projects')
  assert.deepEqual(reads(), [['GET', path, null]])
  await openProject('widgets')
  assert.ok(pageText().includes('widgets') && hasButton('Edit channel'))
  await click('Back to projects')
  assert.equal(textOf(byId('ifp-sources')), 'Board gadgets: loading…')
  const failed = { ok: false, error: 'offline', cards: [], counts: null, fetchedAt: '2026-12-25T12:00:00Z' }
  const html = '<img src=x onerror=...>'
  const digest = { text: 'Digest ' + html, url: 'https://github.com/acme/gadgets/issues/8', updatedAt: '2026-12-25T10:00:00Z' }
  const toggle = async open => { digestDetails().props.onToggle({ currentTarget: { open } }); render(); await settle() }
  await reply(h, path, failed)
  assert.deepEqual(sourceReasons(), ['thebeast did not answer: offline'])
  const retry = button('Retry').props.onClick
  retry(); retry(); render()
  assert.deepEqual(reads(), [['GET', path, null], ['GET', path, null]])
  const now = Date.now
  Date.now = () => 10000000
  const status = { ok: true, digest: null, digestError: null, fetchedAt: failed.fetchedAt, counts: { running: 1, review: 1, blocked: 1 }, cards: [
    { id: 't_aaaa', title: 'Build', status: 'running', startedAt: 9880, createdAt: 9000 },
    { id: 't_bbbb', title: 'Check', status: 'review', startedAt: null, createdAt: 6400 },
    { id: 't_cccc', title: 'Wait', status: 'blocked', createdAt: null }
  ] }
  await reply(h, path, status)
  // The board is there, and nothing has asked for the digest. Only opening it does (contract 12.99).
  await openProject('gadgets')
  assert.deepEqual([digestDetails().props.open, textOf(digestDetails()), reads(digestPath)], [false, 'PM digest', []])
  await toggle(true); await toggle(true)
  assert.equal(textOf(digestDetails()), 'PM digest loading…')
  await click('Back to projects')
  assert.deepEqual([textOf(byId('ifp-sources')), reads(digestPath)], ['PM digest gadgets: loading…', [['GET', digestPath, null]]])
  await openProject('gadgets')
  assert.ok(pageText().includes('Build running'))
  await reply(h, digestPath, { slug: 'gadgets', digest })
  assert.equal(textOf(digestDetails()), 'PM digest ' + digest.updatedAt + ' Open issue ' + digest.text)
  assert.equal(findAll('a')[0].props.href, digest.url)
  assert.equal(findAll('img').length, 0)
  await toggle(false)
  for (const line of ['blocked 1 review 1 running 1', 'Build running · 2 min', 'Check review · 1 h', 'Wait blocked · age unknown', 'Read at 2026-12-25 07:00']) {
    assert.ok(pageText().includes(line), line)
  }
  Date.now = now

  const cards = ['OPS', 'WILL', 'AIBOX'].map((parked, i) => ({ id: 't_123' + i, parked, status: 'blocked', title: parked + ': Choose ' + html }))
  let board = { ...status, cards: [...status.cards, ...cards], counts: { ...status.counts, blocked: 4 } }
  async function refresh() {
    await click('Back to projects')
    await click('Refresh')
    await openProject('gadgets')
    assert.ok(pending(h, path) && !pending(h, digestPath), 'no source waits for another one, and a closed digest is not read')
    await reply(h, path, board)
    await reply(h, '/projects?cards=true&open=true', { projects })
  }
  await refresh()
  const projectText = textOf(findAll('div', n => n.props['data-ifp-row'] === 'gadgets')[0])
  assert.ok(projectText.includes('Waiting for you') && projectText.indexOf('Waiting for you') < projectText.indexOf('Build'))
  for (const card of cards) {
    const show = '/projects/gadgets/parked/' + card.id
    const open = button(card.title).props.onClick
    const before = h.calls.length
    open(); open(); render()
    assert.deepEqual(summary(h, before).map(c => c.slice(0, 3)), [['GET', show, null]])
    await reply(h, show, { body: 'Body ' + html, comments: [{ author: 'PM', body: 'Comment ' + html }] })
    for (const text of ['Body ', 'Comment ']) assert.ok(pageText().includes(text + html))
    assert.equal(findAll('img').length, 0)
    const id = findAll('textarea')[0].props.id
    assert.equal(findAll('label', n => n.props.htmlFor === id).map(textOf).join(''), 'Your answer')
    assert.equal(button(card.title).props.style.overflowWrap, 'anywhere')
    assert.equal(textOf(byId(byId(id).props['aria-describedby'])), '0 / 2000')
    assert.ok(buttonDisabled('Send answer'))
    await type(id, '😀'.repeat(2000))
    assert.ok(!buttonDisabled('Send answer'))
    await type(id, 'a'.repeat(2001))
    assert.ok(buttonDisabled('Send answer') && pageText().includes('2001 / 2000'))
    const text = '  Go ahead.\nThanks.  '
    await type(id, text)
    if (card === cards[0]) {
      await refresh()
      assert.equal(val(id), text)
      await click('Send answer')
      await fail(h, show + '/answer', new Error('Cannot send.'))
      assert.equal(val(id), text)
      assert.equal(textOf(findAll('div', n => n.props.role === 'alert')[0]), 'Cannot send.')
      await reply(h, path, board) // the page looks whether the card is still there
      assert.deepEqual([val(id), textOf(findAll('div', n => n.props.role === 'alert')[0])], [text, 'Cannot send.'])
    }
    const send = button('Send answer').props.onClick
    const start = h.calls.length
    send(); send(); render()
    assert.ok(!pageText().includes('Answer sent to thebeast.'))
    assert.ok(buttonDisabled('Send answer'))
    assert.deepEqual(summary(h, start).map(c => c.slice(0, 3)), [['POST', show + '/answer', { text }]])
    await reply(h, show + '/answer', { card: card.id, status: 'done' })
    assert.ok(!pageText().includes(card.title))
    assert.equal(textOf(findAll('div', n => n.props.role === 'status')[0]), 'Answer sent to thebeast.')
    assert.ok(!pageText().includes('This card is not open any more.'))
    // The answer changed the board, so the page reads it again.
    board = { ...board, cards: board.cards.filter(c => c.id !== card.id) }
    await reply(h, path, board)
    assert.equal(textOf(findAll('div', n => n.props.role === 'status')[0]), 'Answer sent to thebeast.')
  }
  assert.ok(!pageText().includes('Waiting for you'))
  await click('Spec')
  await reply(h, showPath, { ...SPEC, comments: [{ ...SPEC.comments[0], removable: true }] })
  await reply(h, pagePath('spec.html'), { path: 'spec.html', html: '<p>Read only</p>', warnings: [] })
  assert.equal(frameInfo().src, '<p>Read only</p>')
  assert.ok(pageText().includes('Old open comment'))
  assert.deepEqual([has(gadgetsSection), has(gadgetsComment), hasButton('Add comment'), hasButton('Remove comment')],
    [false, false, false, false])
  assert.equal(findAll('span', n => textOf(n) === 'This project runs on thebeast. Add comments there. You read the copy on this machine. It can be older than the one on thebeast.').length, 1)
}
{
  const { default: assert } = await import('node:assert/strict')
  await loaded([{ ...REGISTRY[1], owner: 'local' }])
  await click('Projects')
  await openProject('gadgets')
  await click('Spec')
  assert.ok(pageText().includes('Spec of '))
  assert.ok(!pageText().includes('Add comments there.') && !pageText().includes('You read the copy on this machine.'))
}

// The version line and the notices (contract 12.68). argv[3] is a JSON list of answers of GET /version, null for a 404. The page
// is mounted once, and Refresh loads it again for each later answer.
{
  startTab = 'projects'
  const h = makeCtx(); mountRoot(h)
  const loads = out.scenarios.version = []
  for (const answer of JSON.parse(process.argv[3])) {
    const from = loads.length ? h.calls.length : 0
    if (loads.length) await click('Refresh')
    await reply(h, '/projects?cards=true&open=true', { projects: [{ ...REGISTRY[2], cards: {} }] })
    const blocks = () => byId('ifp-panel-projects').kids.map(n => ({ tag: n.tag, props: n.props, text: textOf(n).replace(/\s+/g, ' ').trim() }))
    const before = blocks()
    if (answer) await reply(h, '/version', answer)
    else await fail(h, '/version', new Error('404: {"detail":"Not Found"}'))
    await settle()
    loads.push({ asked: h.calls.slice(from).filter(c => c.path === '/version').map(c => c.options.method), before, blocks: blocks() })
  }
}

// Contract 12.92. The driver answers each request separately, including a move that outlives the page.
{
  const { default: assert } = await import('node:assert/strict')
  const path = '/projects/widgets/transfer'
  const machines = [{ id: 'box', label: 'Box' }, { id: 'lab', label: 'Lab' }]
  const none = { slug: 'widgets', state: 'none' }
  const row = async (owner = 'local', saved = machines, status = none) => {
    const h = await loaded([w('widgets', 'acme', { owner })])
    await reply(h, '/machines', { machines: saved })
    if (saved.length && (owner === 'local' || saved.some(m => m.id === owner))) await reply(h, path, status)
    await openProject('widgets')
    return h
  }
  const lines = () => findAll('div', n => n.kids.length === 1 && typeof n.kids[0] === 'string').map(textOf)
  const line = text => assert.ok(lines().includes(text), text)
  const move = 'Move to another machine', bring = 'Bring to this machine'
  const parent = child => findAll('div', n => n.kids.includes(child))[0]
  const inRow = child => {
    const style = parent(child).props.style
    return style.display === 'flex' && (style.flexDirection || 'row') === 'row'
  }
  const show = 'Show what will happen', again = 'Check again', ask = 'Move the project'
  const posts = h => summary(h).filter(c => c[0] === 'POST').map(c => c.slice(0, 3))
  const empty = { slug: 'widgets', from: 'local', to: 'lab', dryRun: true, pushed: [], warnings: [],
    left: { dirty: [], detached: [], cards: [] } }
  const note = 'The new machine gets a new board, or it keeps the board that it has. A file such as .env is not copied.'
  const { preview: plan, status } = moveAnswers
  for (const board of [null, { ...plan.board, open: [] }, { ...plan.board, leftOnOldBoard: ['c'] }]) {
    const host = await row()
    await click(move); await type('ifp-move-widgets', 'lab'); await click(show)
    await reply(host, path, { ...plan, board })
    const end = !board ? [note] : ['The board moves with its cards. A file such as .env is not copied.',
      ...(!board.open.length ? ['No open card moves.'] : ['Open cards that move: 2', 'First', 'review on lab',
        'Second', 'triage on lab', 'lab has no profile ops. The card waits there.'])]
    assert.equal(textOf(findAll('details', n => textOf(n).startsWith('What will happen'))[0]).trim(),
      ['What will happen', 'widgets moves from this machine to lab.', 'No branch has to be pushed.', ...end].join(' '))
  }
  await row('local', [])
  assert.ok(!hasButton(move) && !hasButton(bring))
  await row('desk')
  assert.ok(!hasButton(move) && !hasButton(bring))
  line('This machine cannot reach desk, so the move must start there.')
  await row('lab')
  const bringInRow = inRow(button(bring))
  const h = await row()
  await click(move)
  assert.deepEqual({ bringInRow, machineInRow: inRow(parent(byId('ifp-move-widgets'))) },
    { bringInRow: true, machineInRow: true })
  assert.equal(findAll('label', n => n.props.htmlFor === 'ifp-move-widgets').map(textOf).join(''), 'Destination machine')
  await type('ifp-move-widgets', 'lab')
  await click(show)
  const preview = ['POST', path, { to: 'lab', dryRun: true }]
  assert.deepEqual(posts(h), [preview])
  const refuse = (host, detail, prefix = '') => fail(host, path, new Error(prefix + '409: ' + JSON.stringify({ detail })))
  const aborted = 'projects.py: branch issue/5-aborted and origin/issue/5-aborted have diverged; merge them first'
  for (const [refusal, prefix] of [['Two branches differ. Check both machines.'], [aborted],
    [aborted, "Error invoking remote method 'hermes:api': Error: "]]) {
    await refuse(h, refusal, prefix)
    line(refusal)
    assert.ok(!hasButton(ask))
    await click(again)
  }
  const warning = '<img src=x> stays here.'
  await reply(h, path, { ...empty, pushed: ['one', 'two'], warnings: [warning], left: { cards: ['a', 'b'],
    dirty: [{ worktree: '/a', files: ['x', 'y'] }, { worktree: '/b', files: ['z'] }], detached: [{ worktree: '/c', commit: 'abc' }] } })
  assert.equal(button(ask).props['aria-description'], 'Opens the confirmation question.')
  const full = ['widgets moves from this machine to lab.', 'Branches that will be pushed: one, two',
    'Cards that stay on the old board: a, b', 'They get a comment. The work goes on from the issues.',
    'Files that are not committed. They stay on the old machine:', '/a: x, y', '/b: z',
    'Commits on no branch. They stay on the old machine:', '/c: abc', warning, note]
  full.forEach(line)
  const details = () => findAll('details', n => n.kids.some(k => textOf(k) === 'What will happen'))[0]
  assert.ok(details()?.props.open, 'The preview opens before the question.')
  assert.equal(flat(details()).trim(), ['What will happen', ...full].join(' '))
  await click(ask)
  assert.ok(!details().props.open)
  const stays = '3 files that are not committed stay on the old machine.'
  assert.ok(pageText().includes(`Move widgets to lab? ${stays} The PM on lab takes over. This machine then only shows the project. Confirm Cancel What will happen`))
  assert.equal(flat(byId(button('Confirm').props['aria-describedby'])).trim(), stays)
  assert.equal(flat(details()).trim(), ['What will happen', ...full].join(' '))
  await click('Cancel')
  assert.ok(details().props.open)
  assert.equal(findAll('img').length, 0)
  await click(again)
  await reply(h, path, empty)
  ;[full[0], 'No branch has to be pushed.', note].forEach(line)
  assert.deepEqual(lines().filter(t => full.includes(t)), [full[0], note])
  // Contract 12.188: a move that carries the board makes no new one.
  await click(again)
  await reply(h, path, { ...empty, board: { cards: 2, open: [], retired: { source: null, target: null }, leftOnOldBoard: [] } })
  line('The board moves with its cards. A file such as .env is not copied.')
  assert.ok(!lines().includes(note))
  await click(ask)
  line('Move widgets to lab?')
  assert.equal(button('Confirm').props['aria-describedby'], undefined)
  const before = h.calls.length
  await click('Cancel')
  assert.equal(h.calls.length, before)
  assert.deepEqual(posts(h), Array(6).fill(preview))
  await click(ask)
  const twice = async label => {
    const send = button(label).props.onClick
    send(); send(); render(); await settle()
  }
  await twice('Confirm')
  const send = ['POST', path, { to: 'lab', dryRun: false }]
  assert.deepEqual(posts(h), Array(6).fill(preview)) // the page reads the last move first
  await reply(h, path, none)
  assert.deepEqual(posts(h), [...Array(6).fill(preview), send])
  const running = { slug: 'widgets', from: 'local', to: 'lab', state: 'running', step: 'push', startedAt: 'a start', message: null, result: null }
  const poll = async (host, status) => {
    assert.equal(host.polls.size, 1)
    const [fn] = host.polls
    host.polls.delete(fn); fn(); await settle()
    const get = host.calls.find(c => !c.done && c.path === path && c.options.method === 'GET')
    assert.ok(get); get.resolve(status); await settle()
  }
  const steps = () => {
    ;['Check both machines: done', 'Push the branches: running', 'Set up on the new machine: waiting', 'Hand over: waiting',
      'This can take minutes. You can close this page; the move goes on.'].forEach(line)
    assert.ok(!hasButton('Remove') && !hasButton('Edit channel') && !hasButton(move))
  }
  await click('Back to projects')
  await poll(h, running)
  await openProject('widgets'); steps()
  await click('Back to projects')
  await click('Clients'); assert.equal(h.polls.size, 0)
  const labels482 = ['Check both machines', 'Push the branches', 'Move the cards', 'Set up on the new machine', 'Hand over']
  for (const step of ['inspect', 'push', 'board', 'take', 'release']) {
    await row('local', machines, { ...running, step, noCards: false })
    const index = ['inspect', 'push', 'board', 'take', 'release'].indexOf(step)
    assert.deepEqual(lines().filter(t => labels482.some(l => t.startsWith(l + ':'))),
      labels482.map((l, i) => l + ': ' + (i < index ? 'done' : i === index ? 'running' : 'waiting')))
  }
  // The command says whether the board moves (contract 12.205). `noCards` is also false for an older other machine, and in a
  // second run of a complete move.
  const moveLines = () => lines().filter(t => labels482.some(l => t.startsWith(l + ':')))
  for (const [step, states] of [['inspect', ['running', 'waiting', 'waiting', 'waiting']], ['take', ['done', 'done', 'running', 'waiting']],
    ['release', ['done', 'done', 'done', 'running']]]) {
    await row('local', machines, { ...running, step, noCards: false, carriesBoard: false })
    assert.deepEqual(moveLines(), labels482.filter(l => l !== 'Move the cards').map((l, i) => l + ': ' + states[i]))
  }
  await row('local', machines, { ...running, step: 'take', noCards: false, carriesBoard: true })
  assert.deepEqual(moveLines(), ['done', 'done', 'done', 'running', 'waiting'].map((state, i) => labels482[i] + ': ' + state))
  for (const extra of [{ noCards: true }, {}]) {
    await row('local', machines, { ...running, ...extra })
    steps(); assert.ok(!pageText().includes('Move the cards'))
  }
  const loadedMove = await row('local', machines, running)
  const lab = '/machines/lab/projects', box = '/machines/box/projects'
  const owned = { machine: 'lab', ok: true, projects: [{ slug: 'widgets', owned: true, key: 'key-widgets' }], error: null }
  const both = 'lab has this project, too, and both count as owner. Two PMs can work on it.'
  // Each write of the state file has its own time.
  let writes = 0
  const written = status => ({ ...status, at: 'write ' + ++writes })
  const answer = async (host, where, value) => { while (pending(host, where)) await reply(host, where, value) }
  const reload = async (host, owner, report) => {
    await answer(host, lab, report)
    await answer(host, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme', { owner })] })
    await answer(host, '/machines', { machines })
    await answer(host, lab, report)
  }
  const release = 'Both machines count as owner now. Continue soon, so that only one PM works.'
  await reply(loadedMove, lab, { ...owned, projects: [] })
  assert.ok(!lines().includes(both))
  steps()
  const stopped = { ...running, step: 'release', state: 'stopped', message: 'the move stopped in this step; run it again to continue' }
  let last = written(stopped)
  await poll(loadedMove, last)
  await reload(loadedMove, 'local', owned)
  assert.equal(loadedMove.polls.size, 0)
  line('Hand over: stopped'); line(stopped.message)
  line(release)
  line('There is no way back from here. To undo a finished move, move the project again.')
  await click('Close'); assert.equal(loadedMove.polls.size, 0)
  assert.ok(!hasButton(move) && !hasButton(bring))
  assert.ok(!lines().includes(both) && !lines().includes(stopped.message))
  line(release)
  await click('The move stopped. Show it'); line(stopped.message)
  const failed = { ...running, state: 'failed', message: 'A step failed. Here is the full reason.' }
  for (const [step, text] of [['inspect', 'This run changed nothing.'],
    ['push', 'The project still runs on this machine. Some branches can be on GitHub already.'],
    ['take', 'The project still runs on this machine. lab can have a part of it.']]) {
    const previous = posts(loadedMove)
    await twice('Continue')
    await reply(loadedMove, path, last)
    assert.deepEqual(posts(loadedMove), [...previous, ['POST', path, { to: 'lab', dryRun: false }]])
    await refuse(loadedMove, failed.message)
    last = written({ ...failed, step })
    await reply(loadedMove, path, last)
    await reload(loadedMove, 'local', step === 'inspect' ? owned : { ...owned, projects: [] })
    assert.equal(lines().filter(t => t === both).length, step === 'inspect' ? 1 : 0)
    line(text); line(failed.message); assert.equal(loadedMove.polls.size, 0)
  }
  const result = { ...empty, dryRun: false, warnings: [warning], gateway: { source: {}, target: {} } }
  const success = async (host, from, to, owner) => {
    assert.equal(host.polls.size, 0)
    await reply(host, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme', { owner })] })
    assert.ok(findAll('span').map(textOf).includes('Runs on ' + to))
    const messages = [`widgets runs on ${to} now.`, warning, `Restart the gateway of ${from}.`, `Restart the gateway of ${to}.`]
    assert.deepEqual(lines().filter(t => messages.includes(t)), messages)
  }
  // The answer to the read before the move, the answer to the move, and the file after it.
  const finish = async (host, file, value) => {
    await reply(host, path, file); await reply(host, path, value)
    const { from, to } = value
    await reply(host, path, written({ ...running, from, to, state: 'done', step: 'release', result: value }))
  }
  await click('Continue'); await finish(loadedMove, last, result)
  await success(loadedMove, 'this machine', 'lab', 'lab')
  const back = await row('lab')
  await click(bring); await click(show)
  const reverse = { from: 'lab', to: 'local' }
  await reply(back, path, { ...empty, ...reverse }); await click(ask)
  line('Move widgets to this machine?')
  await twice('Confirm'); await finish(back, none, { ...result, ...reverse })
  assert.deepEqual(posts(back), [true, false].map(dryRun => ['POST', path, { from: 'lab', dryRun }]))
  await success(back, 'lab', 'this machine', 'local')
  // An older script has none of the four fields. Its report keeps both restart lines above.
  assert.ok(!/On hold|Still to do|Moved from|Open cards that move|Move the cards/.test(pageText()))
  const items = ['Still to do', 'desk, operator: restart the gateway: hermes -p default gateway restart',
    'lab, operator: restart the gateway: hermes -p default gateway restart',
    'desk, operator: copy the files that git does not hold, such as .env']
  const caller = await row()
  await click(move); await type('ifp-move-widgets', 'lab'); await click(show); await reply(caller, path, plan)
  await click(ask); await click('Confirm')
  await reply(caller, path, { ...none, last: null }); await reply(caller, path, status.result)
  await reply(caller, path, status)
  await reload(caller, 'lab', { ...owned, projects: [] })
  assert.deepEqual(lines().filter(t => items.includes(t) || t.startsWith('Restart the gateway')), items)
  await click('Close'); assert.ok(!pageText().includes('Still to do'))
  const unfinished = 'The record of this move was not finished.'
  for (const last of [null, { ...status.last, run: '0000000000000000' }, { ...status.last, state: 'running', todo: [] }]) {
    await row('lab', machines, written({ ...status, last }))
    assert.deepEqual(lines().filter(t => t.startsWith('Restart the gateway') || items.includes(t) || t === unfinished),
      ['Restart the gateway of this machine.', 'Restart the gateway of lab.', ...(last?.state === 'running' ? [unfinished] : [])])
  }
  const received = { ...none, last: { ...status.last, from: 'lab', to: 'desk' } }
  const store = new Map()
  const arrive = async status => {
    const host = makeCtx('pending', { store }); mountRoot(host)
    await reply(host, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme', { owner: 'local' })] })
    await reply(host, '/machines', { machines }); await reply(host, path, status); await openProject('widgets')
  }
  await arrive(received)
  const record = ['Moved from lab to desk at noon.', ...items]
  assert.deepEqual(lines().filter(t => record.includes(t)), record)
  await click('Close'); assert.ok(!pageText().includes('Still to do'))
  await arrive(received); assert.deepEqual(lines().filter(t => record.includes(t)), [])
  await arrive({ ...none, last: { ...received.last, from: null, at: 'one' } }); line('Moved to desk at one.')
  await arrive({ ...none, last: { ...received.last, to: null, at: 'two' } }); line('Moved from lab at two.')
  await arrive({ ...none, last: { ...received.last, at: 'tomorrow', state: 'running', todo: [] } })
  line('The record of this move was not finished.')
  const reopened = await row('local', machines, running)
  await poll(reopened, written({ ...running, state: 'done', step: 'release', result }))
  await success(reopened, 'this machine', 'lab', 'lab')
  const closing = await row('local', machines, running)
  assert.equal(closing.polls.size, 1)
  root = null; render()
  assert.equal(closing.polls.size, 0)
  const dual = await row()
  const reads = () => summary(dual).filter(c => [box, lab].includes(c[1])).map(c => c.slice(0, 2))
  const pair = [['GET', box], ['GET', lab]]
  assert.deepEqual(reads(), pair)
  await reply(dual, lab, { ...owned, projects: [{ slug: 'widgets', owned: false, key: 'key-widgets' }, { slug: 'other', owned: true }] })
  assert.ok(!lines().includes(both))
  // A return to the tab: the answer of lab is old, and the request to box still runs (12.99).
  await click('Back to projects')
  await click('Clients'); later(); await click('Projects'); await reply(dual, '/machines', { machines })
  await reply(dual, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme')] })
  assert.deepEqual(reads(), [...pair, pair[1]])
  await click('Refresh', 0)
  await reply(dual, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme')] })
  await reply(dual, '/machines', { machines })
  assert.deepEqual(reads(), [...pair, pair[1], ...pair])
  await reply(dual, lab, owned); await reply(dual, box, owned)
  await openProject('widgets')
  assert.ok(!lines().includes(both))
  await click('Back to projects')
  await reply(dual, lab, owned)
  await reply(dual, box, { machine: 'box', ok: false, projects: [], error: 'Private diagnostic.' })
  line('box did not answer, so the page cannot say whether it has the same projects.')
  await openProject('widgets')
  assert.ok(!pageText().includes('Private diagnostic.') && !hasButton('It runs on box'))
  line(both)
  assert.ok(hasButton('It runs here'))
  await click('It runs on lab')
  const question = 'Name lab as the owner of widgets? This machine then only shows it.'
  assert.deepEqual(lines().filter(t => [both, question].includes(t)), [both, question])
  assert.ok(!hasButton('It runs on lab') && !hasButton('It runs here') && !hasButton(move))
  await click('Cancel'); assert.deepEqual(posts(dual), [])
  assert.deepEqual(lines().filter(t => [both, question].includes(t)), [both])
  await click('It runs on lab'); await twice('Confirm')
  assert.ok(buttonDisabled('Confirm') && buttonDisabled('Cancel'))
  const ownerPath = '/projects/widgets/owner'
  assert.deepEqual(posts(dual), [])
  await answer(dual, lab, owned) // the page asks that machine once more before it names it
  assert.deepEqual(posts(dual), [['POST', ownerPath, { owner: 'lab' }]])
  const remote = w('widgets', 'acme', { owner: 'lab' })
  await reply(dual, ownerPath, { project: remote, warnings: [warning] })
  await reply(dual, '/projects?cards=true&open=true', { projects: [remote] })
  line(warning)
  assert.ok(!lines().includes(both) && hasButton(bring))
  assert.ok(findAll('span').map(textOf).includes('Runs on lab'))

  // A refusal before the script writes leaves the file of the older run.
  const busy = "projects.py: a transfer of project 'widgets' runs already"
  const unsaved = "projects.py: no saved SSH machine 'lab' on this host"
  const refused = text => {
    line('Check both machines: failed'); line(text); line('This run changed nothing.')
    assert.ok(!lines().includes(failed.message))
  }
  const old = written({ ...failed, step: 'release' })
  const behind = await row('local', machines, old)
  line(failed.message)
  await click('Continue'); await reply(behind, path, old); await refuse(behind, busy); await reply(behind, path, old)
  refused(busy)
  await reload(behind, 'local', owned)
  refused(busy); line(both)
  await click('Back to projects'); await click('Clients'); later(); await click('Projects'); await reply(behind, path, old)
  await openProject('widgets')
  refused(busy)
  await click('Continue'); await reply(behind, path, old); await refuse(behind, unsaved)
  refused(unsaved)
  await answer(behind, path, old)
  refused(unsaved)
  await reload(behind, 'local', owned)
  await click('Close'); await click('Back to projects'); await click('Clients'); later(); await click('Projects'); await reply(behind, path, old)
  await openProject('widgets')
  assert.ok(!lines().includes(unsaved) && !hasButton('Continue'))
  await click('The move stopped. Show it'); refused(unsaved)
  await click('Continue'); await reply(behind, path, old); await refuse(behind, failed.message)
  await reply(behind, path, written({ ...failed, step: 'push' }))
  line('Push the branches: failed'); line(failed.message)
  assert.ok(!lines().includes(unsaved))
  for (const file of [none, written({ ...running, state: 'done', step: 'release', result })]) {
    const first = await row('local', machines, file)
    await click(move); await click(show); await reply(first, path, empty)
    await click(ask); await click('Confirm'); await reply(first, path, file); await refuse(first, unsaved); await reply(first, path, file)
    refused(unsaved)
    await click('Back to projects'); await click('Clients'); later(); await click('Projects'); await reply(first, path, file)
    await openProject('widgets')
    refused(unsaved)
  }
  const choice = written(failed)
  const alternate = await row('local', machines, choice)
  await click('Close')
  assert.ok(hasButton('The move stopped. Show it') && hasButton(move) && !lines().includes(release))
  await click(move); await type('ifp-move-widgets', 'box'); await click(show)
  await reply(alternate, path, { ...empty, to: 'box' })
  await click(ask); await click('Confirm'); await finish(alternate, choice, { ...result, to: 'box' })
  assert.deepEqual(posts(alternate), [true, false].map(dryRun => ['POST', path, { to: 'box', dryRun }]))
  await success(alternate, 'this machine', 'box', 'box')
  assert.ok(!hasButton('The move stopped. Show it'))
  await row('lab', machines, { ...failed, ...reverse })
  await click('Close')
  assert.ok(hasButton('The move stopped. Show it') && hasButton(bring))

  // An object of JavaScript has these names already. Each is the slug of the project and of its client here.
  for (const slug of ['constructor', 'toString', '__proto__']) {
    const where = '/projects/' + slug + '/transfer'
    for (const [owner, other, from, to] of [['local', 'lab', 'this machine', 'lab'], ['lab', 'local', 'lab', 'this machine']]) {
      for (const warnings of [[], [warning]]) {
        const named = await loaded([w(slug, slug, { owner })])
        await openProject(slug)
        await reply(named, '/machines', { machines })
        await reply(named, where, { slug, state: 'none' })
        const plan = { ...empty, slug, from: owner, to: other }
        await click(owner === 'local' ? move : bring)
        if (owner === 'local') await type('ifp-move-' + slug, 'lab')
        await click(show); await reply(named, where, plan)
        await click(ask); await click('Confirm')
        line('Check both machines: running')
        await reply(named, where, { slug, state: 'none' })
        line('Check both machines: running')
        await reply(named, where, { ...result, slug, from: owner, to: other, warnings })
        await reply(named, '/projects?cards=true&open=true', { projects: [w(slug, slug, { owner: other })] })
        assert.ok(findAll('span').map(textOf).includes('Runs on ' + to))
        const report = [`${slug} runs on ${to} now.`, ...warnings, `Restart the gateway of ${from}.`, `Restart the gateway of ${to}.`]
        assert.deepEqual(lines().filter(t => [...report, warning].includes(t)), report)
      }
    }
    const twin = await loaded([w(slug, slug, { owner: 'local' })])
    await openProject(slug)
    await reply(twin, '/machines', { machines }); await reply(twin, where, { slug, state: 'none' })
    await reply(twin, lab, { ...owned, projects: [{ slug, owned: true, key: 'key-' + slug }] })
    await click('It runs on lab'); line(`Name lab as the owner of ${slug}? This machine then only shows it.`)
    await click('Confirm')
    await answer(twin, lab, { ...owned, projects: [{ slug, owned: true, key: 'key-' + slug }] })
    const shown = w(slug, slug, { owner: 'lab' })
    await reply(twin, '/projects/' + slug + '/owner', { project: shown, warnings: [warning] })
    await reply(twin, '/projects?cards=true&open=true', { projects: [shown] })
    line(warning); assert.ok(hasButton(bring))
  }
}

// Contract 12.96. `serve` is a small backend: it answers each GET from `world`, and each case changes `world`.
{
  const { default: assert } = await import('node:assert/strict')
  const path = '/projects/widgets/transfer', ownerPath = '/projects/widgets/owner'
  const machines = [{ id: 'lab', label: 'Lab' }, { id: 'box', label: 'Box' }]
  const HOLD = Symbol('no answer yet')
  const offline = () => new Error('Hermes gateway unavailable')
  const noList = async h => { for (const cards of ['true&open=true', 'false']) await fail(h, '/projects?cards=' + cards, offline()) }
  const refusal = detail => new Error('409: ' + JSON.stringify({ detail }))
  const none = { slug: 'widgets', state: 'none' }
  const result = (from, to, more = {}) => ({ slug: 'widgets', from, to, dryRun: false, pushed: [], warnings: ['One warning.'],
    left: { dirty: [], detached: [], cards: [] }, replaces: [], gateway: { source: {}, target: {} }, ...more })
  const out_ = { from: 'local', to: 'lab' }, in_ = { from: 'lab', to: 'local' }
  let clock = 0
  const time = () => '2026-12-27T01:' + String(Math.floor(clock / 60)).padStart(2, '0') + ':' + String(clock++ % 60).padStart(2, '0') + 'Z'
  const file = (way, step, state, more = {}) => {
    const at = time()
    return { slug: 'widgets', ...way, state, step, startedAt: at, at, message: state === 'running' || state === 'done' ? null : 'The whole reason.',
      result: state === 'done' ? result(way.from, way.to) : null, run: String(clock).padStart(16, '0'), ...more }
  }
  // The next write of a run, or the file of an older version.
  const sameRun = ({ run, startedAt }) => ({ run, startedAt })
  const withoutRun = ({ run, ...older }) => older
  // owns: true, false, null for a machine that does not answer, HOLD for one that has not answered yet.
  const worldOf = (owner, move = none, owns = {}, more = {}) => ({ owner, move, machines, owns: { lab: HOLD, box: HOLD, ...owns }, ...more })
  const answerOf = (world, where) => {
    const projects = [w('widgets', 'acme', { owner: world.owner, ...world.row })]
    if (where.startsWith('/projects?')) return world.registry || { projects }
    if (where === '/machines') return world.machines instanceof Error || world.machines === HOLD ? world.machines : { machines: world.machines }
    if (where === path) return world.move
    if (where.startsWith('/projects/widgets/remote')) return { ok: true, cards: [], counts: {}, fetchedAt: null }
    const asked = /^\/machines\/(.*)\/projects$/.exec(where)
    if (!asked) return { clients: CLIENTS, settings: SETTINGS, ideas: [], ...CHANNELS, session: null }
    const owned = world.owns[asked[1]], key = 'key' in world ? world.key : 'key-widgets'
    return typeof owned === 'symbol' || owned instanceof Error ? owned : owned === null ? { machine: asked[1], ok: false, projects: [], error: 'offline' }
      : { machine: asked[1], ok: true, projects: [{ slug: 'widgets', owned, key }], error: null }
  }
  const serve = async (h, world) => {
    for (let round = 0; round < 40; round++) {
      const open = h.calls.filter(c => !c.done && c.options.method === 'GET' && answerOf(world, c.path) !== HOLD)
      if (!open.length) return
      for (const call of open) {
        const value = answerOf(world, call.path)
        if (value instanceof Error) call.reject(value); else call.resolve(value)
      }
      await settle()
    }
    throw new Error('the page asks without an end')
  }
  const open = async (world, opts = {}) => {
    startTab = 'projects'
    const h = makeCtx('pending', opts); mountRoot(h)
    await serve(h, world)
    await openProject('widgets')
    return h
  }
  const poll = async (h, world) => {
    assert.equal(h.polls.size, 1)
    const [fn] = h.polls
    h.polls.delete(fn); fn(); await settle(); await serve(h, world)
  }
  const startRefresh = async () => {
    await click('Back to projects')
    await click('Refresh')
    await openProject('widgets')
  }
  const refresh = async (h, world) => {
    await startRefresh(); await serve(h, world)
    // A change of key returns to the list. Check the action on the replacement project.
    if (projectButton('widgets')) await openProject('widgets')
  }
  const post = h => h.calls.find(c => !c.done && c.options.method === 'POST')
  const posts = h => h.calls.filter(c => c.options.method === 'POST').map(c => [c.path, c.options.body])
  const settlePost = async (h, value) => { const call = post(h); if (value instanceof Error) call.reject(value); else call.resolve(value); await settle() }
  const twice = async label => { const send = button(label).props.onClick; send(); send(); render(); await settle() }

  // The sentences and the controls of the table. `seen` reads all of them, so a case also shows that no other one is there.
  const T2 = m => m + ' has this project, too, and both count as owner. Two PMs can work on it.'
  const TR = 'Both machines count as owner now. Continue soon, so that only one PM works.'
  const TN = m => m + ' does not count as owner now, so only this machine does.'
  const INSPECT = 'This run changed nothing.', PUSH_IN = 'This run changed no owner. Some branches can be on GitHub already.'
  const PUSH = m => 'The project still runs on ' + m + '. Some branches can be on GitHub already.'
  const TAKE = (from, to) => 'The project still runs on ' + from + '. ' + to + ' can have a part of it.'
  const BACK = 'There is no way back from here. To undo a finished move, move the project again.'
  const MINUTES = 'This can take minutes. You can close this page; the move goes on.'
  const LOST = 'The connection was lost. The move can still run.', UNKNOWN = 'The state of the last move is not known.'
  const GATE = m => 'Restart the gateway of ' + m + '.', HERE = 'this machine'
  const FIRST = 'First use Bring to this machine. Then this page can name one owner.'
  const OTHER = (m, n) => m + ' does not count as owner now. ' + n + ' does.'
  const NOBODY = ['lab does not count as owner now, and no machine that answered does. No PM works on this project.',
    'To name this machine, run here: projects.py set --slug widgets --owner local']
  const GONE = 'The project runs on lab. The report of the move was lost.'
  const FAR = 'This machine cannot reach desk, so the move must start there.'
  const sentence = new RegExp(['has this project, too', '^Both machines count', 'does not count as owner now', '^This run changed', '^The project still runs on',
    '^First use Bring', '^To name this machine', '^widgets runs on', '^The project runs on', '^Restart the gateway of', '^Finished at', '^The connection was lost',
    '^The state of the last move', '^This machine cannot reach', '^This can take minutes', '^There is no way back', ': (failed|stopped|running)$'].join('|'))
  const MOVE = 'Move to another machine', BRING = 'Bring to this machine', SHOW = 'The move stopped. Show it', CONTINUE = 'Continue', CLOSE = 'Close'
  const RUN_HERE = 'It runs here', RUN_ON = m => 'It runs on ' + m
  const labels = [MOVE, BRING, SHOW, CONTINUE, CLOSE, RUN_HERE, RUN_ON('lab'), RUN_ON('box')]
  const lines = () => findAll('div', n => n.kids.length === 1 && typeof n.kids[0] === 'string').map(textOf)
  const controls = () => findButtons(isButton).map(n => textOf(n).trim()).filter(x => labels.includes(x))
  const is = (says, offers, note = '') => assert.deepEqual({ says: lines().filter(t => sentence.test(t)).sort(), offers: controls().sort() },
    { says: [...says].sort(), offers: [...offers].sort() }, note)
  const STEP = { inspect: 'Check both machines', push: 'Push the branches', take: 'Set up on the new machine', release: 'Hand over' }
  const at = (step, state) => (step === 'board' ? 'Move the cards' : STEP[step]) + ': ' + state

  // ---- the table of all states ----
  const rows = out.scenarios.moveTable = []
  const report = async (row, world, says, closed, offers = [], opts = {}) => {
    rows.push(row)
    const h = await open(world, opts)
    const { step, state } = world.move
    is([at(step, state), BACK, ...says], [CONTINUE, CLOSE, ...offers], row)
    assert.ok(lines().includes('The whole reason.'), row)
    await click(CLOSE)
    is(closed[0], [SHOW, ...closed[1]], row + ' closed')
    await click(SHOW)
    is([at(step, state), BACK, ...says], [CONTINUE, CLOSE, ...offers], row + ' shown again')
    return h
  }
  const plain = async (row, world, says, offers, opts = {}) => {
    rows.push(row)
    const h = await open(world, opts)
    is(says, offers, row)
    return h
  }
  const both = [RUN_ON('lab'), RUN_HERE]
  const closedAt = move => ({ store: new Map([['closedMoves', JSON.stringify([['widgets', move.at]])]]) })
  const doneOut = file(out_, 'release', 'done'), doneIn = file(in_, 'release', 'done')
  const states = ['failed', 'stopped']

  // 12.112: the list gives one short line for the same report and owner answers.
  const shortLine = async expected => {
    await click('Back to projects')
    const row = projectButton('widgets')
    assert.deepEqual(row.kids.filter(k => k?.tag === 'strong').map(textOf), expected ? [expected] : [])
    assert.deepEqual(rowDescription(row), row.kids.slice(1).filter(Boolean).map(k => textOf(k).trim()))
    await openProject('widgets')
  }
  const complete = more => worldOf('local', { ...doneIn, result: { ...doneIn.result, ...more } })
  for (const [world, expected] of [
    [worldOf('local', file(out_, 'push', 'running')), 'Move in progress.'],
    [worldOf('local', file(out_, 'push', 'failed')), 'Move failed.'],
    [worldOf('local', file(out_, 'push', 'failed'), { lab: true }), 'Move failed. Two owners.'],
    [worldOf('local', file(out_, 'push', 'stopped')), 'Move stopped.'],
    [worldOf('lab', file(out_, 'release', 'stopped')), 'Move stopped. Report lost.'],
    [worldOf('local', offline()), 'Move status unknown.'],
    [complete({ warnings: [] }), 'Move complete. Restart needed.'],
    [complete({ gateway: {} }), 'Move complete. Check warnings.'],
    [complete({}), 'Move complete. Restart needed. Check warnings.'],
    [complete({ gateway: {}, warnings: [] }), ''],
    [worldOf('local', none, { lab: true }), 'Two owners.'],
    [worldOf('lab', none, { lab: false }), 'No confirmed owner.'],
    [worldOf('lab', none, { lab: false, box: true }), 'Owner mismatch.'],
    [worldOf('desk'), 'Machine unreachable.'],
    [worldOf('lab', none, { lab: null }), '']
  ]) {
    await open(world)
    await shortLine(expected)
  }
  const finished = ['widgets runs on lab now.', `Finished at ${doneOut.at}.`]
  for (const [world, line, messages, offers] of [
    [worldOf('lab', file(in_, 'push', 'running'), { lab: false }),
      'Move in progress. No confirmed owner.', [at('push', 'running'), MINUTES, NOBODY[0]], []],
    [worldOf('lab', { ...doneOut, result: { ...doneOut.result, gateway: {}, warnings: [] } }, { lab: false }),
      'No confirmed owner.', [...finished, ...NOBODY], [CLOSE]],
    [worldOf('lab', { ...doneOut, result: { ...doneOut.result, warnings: [] } }, { lab: false }),
      'Move complete. Restart needed. No confirmed owner.', [...finished, GATE(HERE), GATE('lab'), ...NOBODY], [CLOSE]],
    [worldOf('lab', file(out_, 'release', 'stopped'), { lab: false, box: true }),
      'Move stopped. Report lost. Owner mismatch.', [GONE, GATE(HERE), GATE('lab'), OTHER('lab', 'box')], [CLOSE]],
    [worldOf('lab', file(in_, 'push', 'failed'), { lab: true, box: true }),
      'Move failed. Two owners.', [at('push', 'failed'), BACK, PUSH('lab'), T2('box')], [CONTINUE, CLOSE]],
    [worldOf('desk', offline()), 'Move status unknown. Machine unreachable.', [UNKNOWN, FAR], []]
  ]) {
    await open(world)
    await shortLine(line)
    is(messages, offers, line)
  }
  await open(complete({}))
  await click(CLOSE); await shortLine('')
  await open(worldOf('local', file(out_, 'release', 'failed'), { lab: true }))
  await click(CLOSE); await shortLine('Two owners.')
  await plain('1', worldOf('local'), [], [MOVE])
  await plain('1', worldOf('local', none, { lab: false, box: null }), [], [MOVE])
  await plain('1', worldOf('local', doneIn, { lab: false }), [], [MOVE], closedAt(doneIn))
  await plain('2', worldOf('local', none, { lab: true, box: false }), [T2('lab')], [MOVE, ...both])
  await plain('2', worldOf('local', none, { lab: true, box: true }), [T2('lab'), T2('box')], [MOVE, ...both, RUN_ON('box'), RUN_HERE])
  await plain('2', worldOf('local', doneIn, { lab: true }), [T2('lab')], [MOVE, ...both], closedAt(doneIn))
  for (const way of [out_, in_]) for (const owned of [true, false, null, HOLD]) {
    const lost = worldOf('local', file(way, 'push', 'running'), { lab: owned })
    const warnings = owned === true ? [T2('lab')] : []
    const h = await plain('3', lost, [at('push', 'running'), MINUTES, ...warnings], [])
    assert.ok(!hasButton('Edit channel') && !hasButton('Remove'))
    lost.move = offline(); await poll(h, lost); rows.push('4')
    is([at('push', 'running'), MINUTES, LOST, ...warnings], [], '4')
    await shortLine(owned === true ? 'Move may still be running. Two owners.' : 'Move may still be running.')
    lost.move = refusal('Status refused.'); await poll(h, lost)
    assert.ok(lines().includes('Status refused.'))
    assert.equal(findAll('summary', n => textOf(n) === 'Message').length, 0)
    assert.ok(!hasButton('Edit channel') && !hasButton('Remove'))
  }
  for (const state of states) for (const [way, push] of [[out_, PUSH(HERE)], [in_, PUSH_IN]]) {
    for (const [step, text] of [['inspect', INSPECT], ['push', push], ['board', way === out_ ? TAKE(HERE, 'lab') : PUSH_IN]]) {
      for (const owned of [false, null, HOLD]) await report('5', worldOf('local', file(way, step, state), { lab: owned }), [text], [[], [MOVE]])
      await report('6', worldOf('local', file(way, step, state), { lab: true }), [text, T2('lab')], [[T2('lab')], [MOVE, ...both]], both)
    }
  }
  for (const state of states) {
    await report('6', worldOf('local', file(out_, 'take', state), { lab: true }), [TAKE(HERE, 'lab'), T2('lab')], [[T2('lab')], [MOVE, ...both]], both)
    for (const owned of [false, null, HOLD]) await report('8', worldOf('local', file(out_, 'take', state), { lab: owned }), [TAKE(HERE, 'lab')], [[], [MOVE]])
    for (const [row, way, step] of [['7', in_, 'take'], ['9', in_, 'release'], ['9', out_, 'release']]) {
      for (const owned of [true, null, HOLD]) await report(row, worldOf('local', file(way, step, state), { lab: owned }), [TR], [[TR], []])
      await report('10', worldOf('local', file(way, step, state), { lab: false }), [TN('lab')], [[], [MOVE]])
      // `so only this machine does` is not true beside a third machine that counts as owner.
      await report('10', worldOf('local', file(way, step, state), { lab: false, box: true }), [T2('box')], [[T2('box')], [MOVE, RUN_ON('box'), RUN_HERE]], [RUN_ON('box'), RUN_HERE])
    }
  }
  const early = [[out_, 'inspect', INSPECT], [out_, 'push', PUSH(HERE)], [out_, 'board', TAKE(HERE, 'lab')], [out_, 'take', TAKE(HERE, 'lab')],
    [in_, 'inspect', INSPECT], [in_, 'push', PUSH_IN], [in_, 'board', PUSH_IN]]
  for (const [way, step, text] of early) for (const state of states) for (const silent of [null, HOLD]) {
    rows.push('6a')
    const world = worldOf('local', file(way, 'release', 'stopped'), { lab: silent })
    const h = await open(world)
    await click(CONTINUE); await serve(h, world)
    world.move = file(way, step, state); await settlePost(h, state === 'failed' ? refusal('projects.py: The whole reason.') : offline()); await serve(h, world)
    if (state === 'stopped') await poll(h, world)
    is([at(step, state), BACK, text, TR], [CONTINUE, CLOSE], '6a ' + step)
    await click(CLOSE); is([TR], [SHOW, MOVE], '6a closed')
  }
  for (const [row, way, move, name, from] of [['11', in_, doneIn, HERE, 'lab'], ['20', out_, doneOut, 'lab', HERE]]) for (const owned of [true, false, null, HOLD]) {
    const warnings = way === in_ && owned === true ? [T2('lab')] : way === out_ && owned === false ? NOBODY : []
    await plain(row, worldOf(way.to, move, { lab: owned }), [`widgets runs on ${name} now.`, `Finished at ${move.at}.`, GATE(from), GATE(name), ...warnings], [CLOSE])
    assert.ok(lines().includes('One warning.'))
  }
  await plain('12', worldOf('local', doneOut, { lab: false }), [], [MOVE])
  await plain('12', worldOf('local', doneOut, { lab: true }), [T2('lab')], [MOVE, ...both])

  // Each last state that the rows 13 to 16 take: none, a closed one, and a report that does not fit the owner (row 21).
  const odd = [file(in_, 'release', 'failed'), file(in_, 'release', 'stopped'), file(out_, 'release', 'failed'), file(out_, 'push', 'failed'), file(out_, 'take', 'stopped'),
    file({ from: 'box', to: 'local' }, 'take', 'failed'), doneIn, file({ from: 'local', to: 'box' }, 'release', 'done')]
  const remote = [[{ lab: true }, [], [BRING]], [{ lab: null, box: true }, [], [BRING]], [{ lab: HOLD }, [], [BRING]],
    [{ lab: true, box: true }, [T2('box'), FIRST], [BRING]], [{ lab: false, box: true }, [OTHER('lab', 'box')], [RUN_ON('box')]],
    [{ lab: false, box: false }, NOBODY, []], [{ lab: false, box: null }, NOBODY, []]]
  const numbers = ['13', '13', '13', '14', '15', '16', '16']
  for (const [i, [owns, says, offers]] of remote.entries()) {
    await plain(numbers[i], worldOf('lab', none, owns), says, offers)
    await plain(numbers[i], worldOf('lab', doneOut, owns), says, offers, closedAt(doneOut))
    for (const move of odd) await plain('21', worldOf('lab', move, owns), says, offers)
    // An owner and a silent machine have row 18. For a machine that denies it, the report says nothing about the owner (12.109).
    const denied = owns.lab === false
    const warnings = says.filter(text => text !== FIRST)
    for (const state of states) for (const [step, text] of [['inspect', INSPECT], ['push', PUSH('lab')], ['take', TAKE('lab', HERE)]]) {
      const move = file(in_, step, state)
      if (!denied) { await report('18', worldOf('lab', move, owns), [text, ...warnings], [says, offers]); continue }
      const h = await plain('18a', worldOf('lab', move, owns), [at(step, state), ...says], [CLOSE, ...offers])
      const whole = [...Object.keys(STEP).map((name, i, all) => at(name, i < all.indexOf(step) ? 'done' : name === step ? state : 'waiting')),
        'Message', 'The whole reason.', CLOSE].join(' ')
      const panel = () => findAll('div', n => n.kids.some(k => k && k.props && k.props.role === 'status')).map(n => textOf(n).replace(/\s+/g, ' ').trim())
      assert.deepEqual(panel(), [whole])
      await click(CLOSE); is(says, [SHOW, ...offers], '18a closed'); assert.deepEqual(panel(), [])
      await click(SHOW); is([at(step, state), ...says], [CLOSE, ...offers], '18a shown again'); assert.deepEqual(panel(), [whole])
      assert.deepEqual(posts(h), [])
    }
    const h = await plain('19', worldOf('lab', file(out_, 'release', 'stopped'), owns), [GONE, GATE(HERE), GATE('lab'), ...warnings], [CLOSE])
    await click(CLOSE); is(says, offers, '19 closed')
    await refresh(h, worldOf('lab', odd[2], owns)); is(says, offers)
  }
  for (const way of [out_, in_]) for (const owned of [true, false, HOLD]) {
    const world = worldOf('lab', file(way, 'take', 'running'), { lab: owned })
    const warnings = owned === false ? [NOBODY[0]] : []
    const h = await plain('17', world, [at('take', 'running'), MINUTES, ...warnings], [])
    world.move = offline(); await poll(h, world)
    is([at('take', 'running'), MINUTES, LOST, ...warnings], [], '17')
  }
  for (const move of [none, doneOut, file(out_, 'push', 'running'), file({ from: 'desk', to: 'local' }, 'push', 'failed')]) {
    const messages = move.state === 'running' ? [at('push', 'running'), MINUTES] : move.state === 'failed' ? [at('push', 'failed')] : []
    await plain('22', worldOf('desk', move, { lab: true, box: false }), [FAR, ...messages], move.state === 'failed' ? [CLOSE] : [])
  }

  // ---- the age of an answer: an answer that the page asked for before the end of the move does not count ----
  for (const way of [out_, in_]) for (const seen of ['running', 'reload']) for (const next of [true, false]) {
    const world = worldOf('local', seen === 'running' ? file(way, 'take', 'running') : HOLD, { box: false })
    const h = await open(world)
    const old = h.calls.filter(c => c.path === '/machines/lab/projects')
    assert.equal(old.length, 1)
    world.move = file(way, 'release', 'stopped')
    if (seen === 'running') await poll(h, world); else await serve(h, world)
    old[0].resolve({ machine: 'lab', ok: true, projects: [{ slug: 'widgets', owned: false, key: 'key-widgets' }], error: null }); await settle()
    is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE], 'old answer')
    const waiting = h.calls.filter(c => c.path === '/machines/lab/projects' && !c.done)
    assert.ok(waiting.length >= 1)
    await click(CONTINUE); await serve(h, world)
    world.move = file(way, 'inspect', 'failed'); await settlePost(h, refusal('projects.py: The whole reason.')); await serve(h, world)
    // The answer to the request from before the second end does not count either.
    waiting.at(-1).resolve({ machine: 'lab', ok: true, projects: [], error: null }); await settle()
    is([at('inspect', 'failed'), BACK, INSPECT, TR], [CONTINUE, CLOSE], 'old answer, then inspect')
    world.owns.lab = next; await serve(h, world)
    if (next) is([at('inspect', 'failed'), BACK, INSPECT, T2('lab')], [CONTINUE, CLOSE, ...both])
    else is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
  }

  for (const way of [out_, in_]) for (const older of [false, true]) for (const next of [true, false]) {
    // The answer was there already when the move stopped. It does not count, and the new one is held back.
    const world = worldOf('local', file(way, 'take', 'running'), { lab: older, box: false })
    const h = await open(world)
    world.owns.lab = HOLD; world.move = file(way, 'release', 'stopped'); await poll(h, world)
    is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE], 'answer from before the stop')
    await click(CONTINUE); await serve(h, world)
    world.move = file(way, 'inspect', 'failed'); await settlePost(h, refusal('projects.py: The whole reason.')); await serve(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT, TR], [CONTINUE, CLOSE])
    world.owns.lab = next; await serve(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT, ...(next ? [T2('lab')] : [])], [CONTINUE, CLOSE, ...(next ? both : [])])
  }
  {
    // Two projects ask one machine. The answer to the first end is older than the second end, so it counts for the first one only.
    const h = makeCtx(); mountRoot(h)
    const pair = { projects: ['one', 'two'].map(slug => w(slug, slug)) }
    await reply(h, '/projects?cards=true&open=true', pair); await reply(h, '/machines', { machines: [machines[0]] })
    const says = owned => ({ machine: 'lab', ok: true, projects: ['one', 'two'].map(slug => ({ slug, owned, key: 'key-' + slug })), error: null })
    const lab = () => h.calls.filter(c => c.path === '/machines/lab/projects')
    await reply(h, '/projects/one/transfer', { ...file(out_, 'release', 'stopped'), slug: 'one' })
    while (pending(h, '/projects?cards=true&open=true')) await reply(h, '/projects?cards=true&open=true', pair)
    const failed = { ...file(out_, 'release', 'stopped'), slug: 'two' }
    // The row of `two` reads its state only now. Its end is new, and the request for `one` runs.
    const asked = lab().length
    await reply(h, '/projects/two/transfer', failed)
    assert.equal(lab().length, asked)
    lab().at(-1).resolve(says(false)); await settle()
    await visitProject('one', () => assert.equal(lines().filter(t => t === TN('lab')).length, 1))
    await openProject('two')
    assert.equal(lines().filter(t => t === TR).length, 1)
    // `two` still knows that both machines counted as owner: `Continue` fails in `inspect`, and lab is silent.
    button(CONTINUE).props.onClick(); render(); await settle()
    await reply(h, '/projects/two/transfer', failed)
    await settlePost(h, refusal('projects.py: The whole reason.'))
    assert.equal(lines().filter(t => t === TR).length, 1); assert.ok(lines().includes(INSPECT))
    lab().at(-1).resolve(says(true)); await settle()
  }

  // ---- point 1: a lost connection is no failed step ----
  const preview = { ...result('local', 'lab'), dryRun: true }
  const start = async (world, first, opts = {}) => {
    const h = await open(world, opts)
    await click(first); if (hasButton('Show what will happen')) await click('Show what will happen')
    await settlePost(h, first === MOVE ? preview : { ...preview, ...in_ })
    await click('Move the project'); await click('Confirm'); await serve(h, world)
    return h
  }
  {
    const world = worldOf('local', file(in_, 'inspect', 'failed'), { lab: false })
    const h = await open(world); await click(CLOSE); await click(MOVE); await click('Show what will happen')
    await settlePost(h, preview); await click('Move the project'); await click('Confirm'); await serve(h, world)
    world.move = file(out_, 'push', 'running'); await poll(h, world)
    await settlePost(h, offline())
    is([at('push', 'running'), MINUTES, LOST], [], 'lost POST')
    world.move = offline(); await poll(h, world); is([at('push', 'running'), MINUTES, LOST], [])
    world.move = file(out_, 'take', 'running'); await poll(h, world)
    is([at('take', 'running'), MINUTES], [], 'the sentence goes away with the next answer')
    world.move = file(out_, 'release', 'done'); world.owner = 'lab'; await poll(h, world)
    is(['widgets runs on lab now.', `Finished at ${world.move.at}.`, GATE(HERE), GATE('lab'), ...NOBODY], [CLOSE])
    assert.equal(h.polls.size, 0)
    assert.equal(posts(h).filter(p => p[1].dryRun === false).length, 1)
  }
  for (const before of [none, file(out_, 'push', 'failed'), file(out_, 'release', 'stopped')]) {
    const world = worldOf('local', before, { lab: false })
    const h = before === none ? await start(world, MOVE) : await open(world)
    if (before !== none) { await click(CONTINUE); await serve(h, world) }
    // An answer of the plugin RPC after a restart of the gateway: the status is 410, and nobody knows what the move did.
    await settlePost(h, new Error('410: ' + JSON.stringify({ detail: 'the answer of this request is gone' })))
    is([at('inspect', 'running'), MINUTES, LOST], [])
    await poll(h, world); is([at('inspect', 'running'), MINUTES], [])
    await poll(h, { ...world, move: offline() }); is([at('inspect', 'running'), MINUTES, LOST], [])
    await poll(h, world); is([at('inspect', 'running'), MINUTES], [])
    await poll(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
    assert.ok(lines().includes('The move did not start.')); assert.equal(h.polls.size, 0)
    // A lost `Continue` keeps the run that it belongs to. A lost `Confirm` has none (contract 12.106).
    await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).at(-1), [path, { to: 'lab', dryRun: false, ...(before === none ? {} : { continue: true, run: before.run }) }])
  }
  {
    const world = worldOf('lab', file(in_, 'push', 'running'), { lab: true })
    const h = await open(world)
    world.move = offline(); await poll(h, world); is([at('push', 'running'), MINUTES, LOST], [])
    world.move = file(in_, 'push', 'running'); await poll(h, world); is([at('push', 'running'), MINUTES], [])
    world.move = file(in_, 'push', 'failed'); await poll(h, world); is([at('push', 'failed'), BACK, PUSH('lab')], [CONTINUE, CLOSE])
  }
  {
    const world = worldOf('local', none, { lab: false })
    const h = await start(world, MOVE)
    world.move = HOLD
    await settlePost(h, refusal('projects.py: step push failed on the source machine: the hook; run the same command again to continue'))
    is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE], 'a refusal is a failure at once')
  }
  {
    const world = worldOf('local', none, { lab: false })
    const h = await start(world, MOVE)
    world.move = HOLD
    await settlePost(h, refusal('projects.py: step board failed on the source machine: x; run the same command again to continue'))
    is([at('board', 'failed'), BACK, TAKE(HERE, 'lab')], [CONTINUE, CLOSE], 'the page reads the step `board` in a refusal')
  }

  // ---- point 2: the result of a move that ended while the page was closed ----
  {
    const store = new Map()
    const world = worldOf('lab', doneOut, { lab: true })
    const success = [`Finished at ${doneOut.at}.`, 'widgets runs on lab now.', GATE(HERE), GATE('lab')]
    await open(world, { store }); is(success, [CLOSE])
    await click(CLOSE); is([], [BRING])
    assert.deepEqual(JSON.parse(store.get('closedMoves')), [['widgets', doneOut.at]])
    await open(world, { store }); is([], [BRING], 'a reload after Close')
    world.move = { ...doneOut, at: time() }
    const later = await open(world, { store }); is([`Finished at ${world.move.at}.`, ...success.slice(1)], [CLOSE], 'a later move')
    await click(CLOSE); await refresh(later, world); is([], [BRING])
    const broken = await open(world, { storageFails: true }); is([`Finished at ${world.move.at}.`, ...success.slice(1)], [CLOSE])
    await click(CLOSE); is([], [BRING]); await refresh(broken, world); is([], [BRING])
    remount(broken); await serve(broken, world); is([], [BRING], 'the page remembers it without a storage')
    for (const wrong of ['{"widgets": 1}', 'null', '[1, null, ["widgets"]]', 'no JSON']) {
      await open(world, { store: new Map([['closedMoves', wrong]]) }); is([`Finished at ${world.move.at}.`, ...success.slice(1)], [CLOSE])
    }
  }
  {
    // A move that ends while the page is open: the time comes with the next status, and `Close` comes with it.
    const store = new Map(), world = worldOf('local', none, { lab: false })
    const h = await start(world, MOVE, { store })
    world.move = HOLD; world.owner = 'lab'; world.owns.lab = true; await settlePost(h, result('local', 'lab')); await serve(h, world)
    is(['widgets runs on lab now.', GATE(HERE), GATE('lab')], [])
    world.move = doneOut; await serve(h, world); await click(CLOSE); is([], [BRING])
    assert.deepEqual(JSON.parse(store.get('closedMoves')), [['widgets', doneOut.at]])
  }

  {
    // A refusal wrote no file. To close it or to show it again changes nothing for the older result of the file.
    const store = new Map([['closedMoves', JSON.stringify([['widgets', doneIn.at]])]])
    const world = worldOf('local', doneIn, { lab: false })
    const h = await start(world, MOVE, { store })
    await settlePost(h, refusal("projects.py: no saved SSH machine 'lab' on this host")); await serve(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
    await click(CLOSE); await click(SHOW)
    assert.deepEqual(JSON.parse(store.get('closedMoves')), [['widgets', doneIn.at]])
    await open(world, { store }); is([], [MOVE])
  }
  for (const late of [true, false]) for (const [way, first, from, to] of [[in_, BRING, 'lab', 'local'], [out_, MOVE, 'local', 'lab']]) {
    // The status after a success could not be read. The file always wins, so each other end in it takes the place of the success.
    const world = worldOf(from, none, { lab: from === 'lab' })
    const h = await start(world, first)
    world.move = offline(); world.owner = to; world.owns.lab = to === 'lab'; await settlePost(h, result(from, to)); await serve(h, world)
    is([`widgets runs on ${way === in_ ? HERE : 'lab'} now.`, GATE(way === in_ ? 'lab' : HERE), GATE(way === in_ ? HERE : 'lab')], [])
    // The last write of the state file failed, so the file says `stopped`: row 10 or row 19.
    if (late) {
      world.move = file(way, 'release', 'stopped'); await poll(h, world)
      if (way === in_) is([at('release', 'stopped'), BACK, TN('lab')], [CONTINUE, CLOSE])
      else is([GONE, GATE(HERE), GATE('lab')], [CLOSE])
      assert.equal(h.polls.size, 0)
    }
    world.owner = 'local'; world.owns.lab = false
    world.move = file(out_, 'push', 'failed'); await refresh(h, world); if (!late) await poll(h, world)
    is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
  }

  // ---- while the state of the last move is not there, or its first read failed, each machine is silent for the row ----
  for (const [owner, owns, usual, says, offers] of [
    ['local', { lab: true, box: false }, MOVE, [T2('lab')], [MOVE, ...both]],
    ['lab', { lab: true, box: true }, BRING, [T2('box'), FIRST], [BRING]],
    ['lab', { lab: false, box: true }, BRING, [OTHER('lab', 'box')], [RUN_ON('box')]],
    ['lab', { lab: false, box: false }, BRING, NOBODY, []]
  ]) {
    const world = worldOf(owner, HOLD, owns)
    const held = await open(world); is([], [usual], 'the state is not there yet')
    world.move = none; await serve(held, world); is(says, offers, 'the state is there')
    world.move = offline()
    const failed = await open(world); is([UNKNOWN], [usual], 'the first read failed')
    await refresh(failed, world); is([UNKNOWN], [usual], 'the second read failed, too')
    world.move = none; await refresh(failed, world); is(says, offers, 'a later read works')
    world.move = offline(); await refresh(failed, world); is(says, offers, 'a known state stays')
  }

  // ---- the five rules for the order of events ----
  const UNSENT = 'The state of the last move is not known, so nothing was sent.'
  const sent = h => posts(h).filter(p => p[1].dryRun === false).map(p => p[1])
  const confirmMove = async (h, world) => {
    await click(MOVE); await click('Show what will happen'); await settlePost(h, preview); await click('Move the project')
    await twice('Confirm'); await serve(h, world)
  }
  const orders = {
    'another window failed with another target, and the POST is lost': async () => {
      const world = worldOf('local', none, { lab: false, box: false })
      const h = await open(world)
      world.move = file({ from: 'local', to: 'box' }, 'push', 'failed')
      await confirmMove(h, world); await settlePost(h, offline())
      for (let n = 0; n < 3; n++) await poll(h, world)
      is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE]); assert.ok(lines().includes('The move did not start.'))
      await click(CONTINUE); await serve(h, world)
      assert.deepEqual(sent(h), [{ to: 'lab', dryRun: false }, { to: 'lab', dryRun: false }], 'the options in the file are of the other window')
    },
    'the read before `Confirm` fails': async () => {
      const world = worldOf('local', none, { lab: false })
      const h = await open(world)
      world.move = offline(); await confirmMove(h, world)
      assert.deepEqual(sent(h), []); is([UNSENT], [MOVE]); assert.equal(h.polls.size, 0)
      await shortLine('Check move details.')
      world.move = none; await refresh(h, world); is([], [MOVE])
      await confirmMove(h, world); assert.deepEqual(sent(h), [{ to: 'lab', dryRun: false }])
    },
    'the read before `Continue` fails': async () => {
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world), last = world.move
      world.move = offline(); await twice(CONTINUE); await serve(h, world)
      assert.deepEqual(sent(h), []); is([at('push', 'failed'), BACK, PUSH(HERE), UNSENT], [CONTINUE, CLOSE])
      world.move = last; await click(CONTINUE); await serve(h, world)
      assert.deepEqual(sent(h), [{ to: 'lab', dryRun: false, continue: true, run: world.move.run }]); is([at('inspect', 'running'), MINUTES], [])
    },
    'the read before a move finds a move that runs': async () => {
      const world = worldOf('local', none, { lab: false })
      const h = await open(world)
      world.move = file({ from: 'local', to: 'box' }, 'push', 'running'); await confirmMove(h, world)
      assert.deepEqual(sent(h), []); is([at('push', 'running'), MINUTES], [])
      world.move = file({ from: 'local', to: 'box' }, 'push', 'failed'); await poll(h, world)
      is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
    },
    'one request after a double click, and no promise before it is sent': async () => {
      const world = worldOf('local', none, { lab: false })
      const h = await open(world)
      world.move = HOLD; await confirmMove(h, world)
      assert.deepEqual(sent(h), []); is([at('inspect', 'running')], [])
      world.move = none; await serve(h, world); assert.deepEqual(sent(h), [{ to: 'lab', dryRun: false }])
    },
    'Close while a read runs': async () => {
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world)
      world.move = HOLD; await refresh(h, world); await click(CLOSE); is([], [SHOW, MOVE])
      world.owns.lab = HOLD; world.move = file(out_, 'release', 'failed'); await serve(h, world)
      is([at('release', 'failed'), BACK, TR], [CONTINUE, CLOSE])
      const last = world.move
      world.move = HOLD; await refresh(h, world); await click(CLOSE)
      world.move = last; await serve(h, world); is([TR], [SHOW], 'the same report stays closed')
    },
    'another window closed an end that this page has not seen': async () => {
      for (const first of [HOLD, offline(), none]) {
        const store = new Map(), world = worldOf('local', first, { lab: false, box: false })
        const h = await open(world, { store })
        world.move = file(out_, 'release', 'stopped'); world.owns.lab = HOLD
        store.set('closedMoves', JSON.stringify([['widgets', world.move.at]]))
        await refresh(h, world); is([TR], [SHOW], 'the older answer does not count')
        world.owns.lab = false; await serve(h, world); is([], [SHOW, MOVE])
      }
    },
    'another window closes the report that this page shows, and opens it': async () => {
      const store = new Map(), world = worldOf('lab', doneOut, { lab: true })
      const h = await open(world, { store }); assert.ok(hasButton(CLOSE))
      store.set('closedMoves', JSON.stringify([['widgets', doneOut.at]])); await refresh(h, world); is([], [BRING])
      store.set('closedMoves', '[]'); await refresh(h, world); assert.ok(hasButton(CLOSE))
    },
    'a success has Close when its time is known': async () => {
      const store = new Map(), world = worldOf('local', none, { lab: false })
      const h = await start(world, MOVE, { store })
      const success = ['widgets runs on lab now.', GATE(HERE), GATE('lab')]
      world.move = offline(); world.owner = 'lab'; world.owns.lab = true
      await settlePost(h, result('local', 'lab')); await serve(h, world); is(success, [])
      await poll(h, world); is(success, [])
      world.move = none; await poll(h, world); is(success, [])
      world.move = doneOut; await poll(h, world)
      is([...success, `Finished at ${doneOut.at}.`], [CLOSE]); assert.equal(h.polls.size, 0)
      await click(CLOSE); is([], [BRING]); await open(world, { store }); is([], [BRING])
    },
    'another window repeats the move after a success without a time, and that move stops': async () => {
      for (const next of [HOLD, null, true, false]) {
        const world = worldOf('lab', none, { lab: true })
        const h = await start(world, BRING)
        world.move = offline(); world.owner = 'local'; world.owns.lab = false
        await settlePost(h, result('lab', 'local')); await serve(h, world)
        is(['widgets runs on this machine now.', GATE('lab'), GATE(HERE)], [])
        // The other window moved the project back and brought it again. That second return trip stopped in `release`.
        world.move = file(in_, 'release', 'stopped'); world.owns.lab = next
        await refresh(h, world); await poll(h, world)
        is([at('release', 'stopped'), BACK, next === false ? TN('lab') : TR], [CONTINUE, CLOSE], String(next))
        for (const step of ['inspect', 'push', 'take']) assert.ok(lines().includes(at(step, 'done')), step)
        await click(CONTINUE); await serve(h, world)
        assert.deepEqual(sent(h), [{ from: 'lab', dryRun: false }, { from: 'lab', dryRun: false, continue: true, run: world.move.run }])
      }
    },
    'the last write of a success failed': async () => {
      const store = new Map(), world = worldOf('local', none, { lab: false })
      const h = await start(world, MOVE, { store })
      // The page reads the file after the end of the process and before the answer.
      world.move = file(out_, 'release', 'stopped'); world.owns.lab = HOLD; await poll(h, world)
      is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE])
      world.owner = 'lab'; await settlePost(h, result('local', 'lab')); await serve(h, world)
      is([GONE, GATE(HERE), GATE('lab')], [CLOSE]); assert.equal(h.polls.size, 0)
      await click(CLOSE); is([], [BRING]); await open(world, { store }); is([], [BRING])
    },
    'an older read answers last': async () => {
      const world = worldOf('local', none, { lab: false })
      const h = await open(world)
      const reads = () => h.calls.filter(c => c.path === path && c.options.method === 'GET' && !c.done)
      world.move = HOLD
      for (let n = 0; n < 2; n++) await refresh(h, world) // a return to the tab starts no second read (12.99)
      const [first, second] = reads()
      second.resolve(file(out_, 'push', 'failed')); await settle(); first.resolve(none); await settle()
      is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
      // The file from before the end of the move comes after the answer to the move.
      world.move = none
      const moved = await start(world, MOVE)
      world.move = HOLD; await poll(moved, world)
      const late = moved.calls.find(c => c.path === path && c.options.method === 'GET' && !c.done)
      world.owner = 'lab'; world.owns.lab = true; await settlePost(moved, result('local', 'lab')); await serve(moved, world)
      late.resolve(file(out_, 'release', 'running')); await settle()
      is(['widgets runs on lab now.', GATE(HERE), GATE('lab')], [])
    },
    'a closed report, and then a move that does not start': async () => {
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world); await click(CLOSE); await confirmMove(h, world); await settlePost(h, offline())
      for (let n = 0; n < 3; n++) await poll(h, world)
      is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
    },
    'a move ends while the page asks a machine that it is about to name': async () => {
      const world = worldOf('local', none, { lab: true, box: false })
      const h = await open(world); await click(RUN_ON('lab'))
      world.owns.lab = HOLD; await click('Confirm')
      const old = h.calls.filter(c => c.path === '/machines/lab/projects').at(-1)
      world.move = file(in_, 'release', 'done'); await refresh(h, world)
      old.resolve({ machine: 'lab', ok: true, projects: [{ slug: 'widgets', owned: true, key: 'key-widgets' }], error: null })
      await settle(); world.owns.lab = false; await serve(h, world)
      assert.deepEqual(posts(h), []); assert.ok(lines().includes('lab does not count as owner now, so nothing changed here.'))
    },
    'Refresh replaces the request of Confirm to a machine that it is about to name': async () => {
      const says = owned => owned === null ? { machine: 'x', ok: false, projects: [], error: 'offline' }
        : { machine: 'x', ok: true, projects: [{ slug: 'widgets', owned, key: 'key-widgets' }], error: null }
      for (const [owner, first, target] of [['local', { lab: true, box: false }, 'lab'], ['lab', { lab: false, box: true }, 'box']]) {
        for (const order of ['the replaced answer comes first', 'the replaced answer comes last']) for (const newest of [false, null, true]) {
          const note = [target, order, newest].join(', ')
          const world = worldOf(owner, none, first)
          const h = await open(world); await click(RUN_ON(target))
          world.owns[target] = HOLD; await click('Confirm'); await refresh(h, world)
          const [older, newer] = h.calls.filter(c => c.path === `/machines/${target}/projects` && !c.done)
          assert.ok(older && newer, note)
          const answers = [() => older.resolve(says(newest !== true)), () => newer.resolve(says(newest))]
          if (order.endsWith('last')) answers.reverse()
          answers[0](); await settle(); assert.deepEqual(posts(h), [], note + ': the click waits')
          answers[1](); await settle()
          assert.deepEqual(posts(h), newest ? [[ownerPath, { owner: target }]] : [], note)
          const text = target + (newest === null ? ' did not answer' : ' does not count as owner now') + ', so nothing changed here.'
          assert.equal(lines().includes(text), !newest, note)
        }
      }
    },
    '`Close` of an old report in a window that is behind': async () => {
      const store = new Map(), world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      await open(world, { store })
      const newer = file(out_, 'take', 'failed')
      store.set('closedMoves', JSON.stringify([['widgets', newer.at]])) // the other window has the newer report, and closed it
      await click(CLOSE); is([], [SHOW, MOVE])
      world.move = newer; await open(world, { store }); is([], [SHOW, MOVE])
    },
    'a registry from before the end of a move': async () => {
      const world = worldOf('lab', none, { lab: null, box: false })
      const h = await open(world); await startRefresh()
      world.move = file(in_, 'release', 'stopped'); await reply(h, path, world.move)
      await reply(h, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme', { owner: 'lab' })] })
      world.owner = 'local'; await serve(h, world)
      is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE])
      await click(CONTINUE); await serve(h, world)
      world.move = file(in_, 'inspect', 'failed'); await settlePost(h, refusal('projects.py: The whole reason.')); await serve(h, world)
      is([at('inspect', 'failed'), BACK, INSPECT, TR], [CONTINUE, CLOSE])
    },
    'a success after the stop of the same file was closed': async () => {
      const world = worldOf('local', none, { lab: false })
      const h = await start(world, MOVE)
      world.move = file(out_, 'release', 'stopped'); await poll(h, world); await click(CLOSE)
      world.owner = 'lab'; world.owns.lab = true; await settlePost(h, result('local', 'lab')); await serve(h, world)
      is([], [BRING], 'that report stays closed'); assert.equal(h.polls.size, 0)
      await refresh(h, world); is([], [BRING])
    },
    'the last writes of a success failed, from an earlier step on': async () => {
      const world = worldOf('lab', none, { lab: true })
      const h = await start(world, BRING)
      world.move = file(in_, 'push', 'stopped'); world.owner = 'local'; world.owns.lab = false
      await settlePost(h, result('lab', 'local')); await serve(h, world)
      is([at('push', 'stopped'), BACK, PUSH_IN], [CONTINUE, CLOSE], 'row 5, as after a reload')
    },
    'the owner in the row changes during the read before a move': async () => {
      const world = worldOf('lab', file(in_, 'push', 'failed'), { lab: true })
      const h = await open(world), last = world.move
      await startRefresh(); await reply(h, path, last)
      await click(CONTINUE)
      world.owner = 'local'; world.move = HOLD; await serve(h, world)
      world.move = offline(); await fail(h, path, offline()); await serve(h, world)
      assert.deepEqual(posts(h), []); assert.ok(lines().includes(UNSENT))
    },
    'a storage that keeps no change': async () => {
      const kept = pairs => Object.assign(new Map([['closedMoves', JSON.stringify(pairs)]]), { set: () => {} })
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world, { store: kept([['widgets', world.move.at]]) }); is([], [SHOW, MOVE])
      await click(SHOW); await refresh(h, world); is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
      await click(CLOSE); await refresh(h, world); is([], [SHOW, MOVE])
    }
  }
  for (const [name, run] of Object.entries(orders)) {
    try { await run() } catch (error) { error.message = name + ': ' + error.message; throw error }
  }

  // ---- orders of events between a request, a read, a click and another window ----
  {
    // `Close` before the page has read the file of a refused move. Only the read directly after the answer can name that report.
    const message = 'step push failed on the source machine: The whole reason.; run the same command again to continue'
    const refused = () => file(out_, 'push', 'failed', { message })
    const shown = [[at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE]]
    for (const first of ['works', 'fails', 'finds no end']) {
      const store = new Map(), world = worldOf('local', none, { lab: false })
      let h = await start(world, MOVE, { store })
      world.move = HOLD; await settlePost(h, refusal('projects.py: ' + message))
      await click(CLOSE); is([], [SHOW, MOVE], first)
      const own = refused()
      world.move = first === 'works' ? own : first === 'fails' ? offline() : none
      await serve(h, world); is([], [SHOW, MOVE], first)
      if (first === 'works') {
        await refresh(h, world); is([], [SHOW, MOVE], 'the same report stays closed')
        h = await open(world, { store }); is([], [SHOW, MOVE], 'closed after a reload')
      }
      // Another window tries again and fails with the same text.
      world.move = refused(); assert.notEqual(world.move.at, own.at)
      await refresh(h, world); is(...shown, first + ': a later end is a new report')
      await click(CLOSE); await open(world, { store }); is([], [SHOW, MOVE], first + ': closed after a reload')
    }
  }
  for (const old of [file(out_, 'push', 'failed'), doneIn, doneOut]) {
    // The page did not know the state before its request. It reads it first, so an older run is not taken for this one.
    const world = worldOf('local', offline(), { lab: false })
    const h = await open(world); await click(MOVE); await click('Show what will happen'); await settlePost(h, preview)
    world.move = old; await click('Move the project'); await twice('Confirm'); await serve(h, world)
    assert.deepEqual(posts(h), [true, false].map(dryRun => [path, { to: 'lab', dryRun }]))
    await settlePost(h, offline()); for (let n = 0; n < 3; n++) await poll(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE]); assert.ok(lines().includes('The move did not start.'))
  }
  {
    // Another window ends a move while a preview is open here: the report takes its place, and the preview does not come back.
    for (const [first, owns, step, says, closed] of [[RUN_HERE, true, 'release', [TR], [[TR], [SHOW]]], [MOVE, false, 'push', [PUSH(HERE)], [[], [SHOW, MOVE]]]]) {
      const world = worldOf('local', none, { lab: owns })
      const h = await open(world); await click(first); if (first === RUN_HERE) await settlePost(h, { ...preview, ...in_ })
      world.move = file(out_, step, 'failed'); await refresh(h, world)
      is([at(step, 'failed'), BACK, ...says], [CONTINUE, CLOSE]); assert.ok(!hasButton('Move the project'))
      await click(CLOSE); is(...closed)
    }
  }
  {
    // Another window moves the project and closes its report. Both windows have one storage.
    const store = new Map(), world = worldOf('local', none, { lab: false })
    const h = await open(world, { store }); await click('Back to projects'); await click('Ideas')
    world.move = doneOut; world.owner = 'lab'; world.owns.lab = true; store.set('closedMoves', JSON.stringify([['widgets', doneOut.at]]))
    later(); await click('Projects'); await serve(h, world); await openProject('widgets'); is([], [BRING])
  }
  {
    // The text on a choice that changed nothing goes away with the next Refresh.
    const world = worldOf('local', none, { lab: true })
    const h = await open(world); await click(RUN_ON('lab')); world.owns.lab = false; await click('Confirm'); await serve(h, world)
    const text = 'lab does not count as owner now, so nothing changed here.'
    is([text], [MOVE]); world.owns.lab = true; await refresh(h, world); is([T2('lab')], [MOVE, ...both])
  }
  {
    // The list comes after the request to a machine that is not saved any more. That machine is not named under the table.
    const world = worldOf('local', file({ from: 'desk', to: 'local' }, 'push', 'failed'), { lab: false, box: false, desk: HOLD }, { machines: HOLD })
    const h = await open(world); assert.ok(pending(h, '/machines/desk/projects'))
    world.machines = machines; await serve(h, world); world.owns.desk = null; await serve(h, world)
    await click('Back to projects')
    assert.ok(!pageText().includes('desk did not answer'))
    await openProject('widgets'); is([at('push', 'failed'), BACK, PUSH_IN], [CONTINUE, CLOSE])
  }
  {
    // The registry cannot be read after a failure. A third machine that counts as owner is still named.
    const world = worldOf('local', none, { lab: false, box: true })
    const h = await open(world); is([T2('box')], [MOVE, RUN_ON('box'), RUN_HERE])
    await click(MOVE); await click('Show what will happen'); await settlePost(h, preview); await click('Move the project'); await click('Confirm'); await serve(h, world)
    world.move = file(out_, 'push', 'failed'); await settlePost(h, refusal('projects.py: step push failed on the source machine: x'))
    await noList(h); await serve(h, world)
    is([at('push', 'failed'), BACK, PUSH(HERE), T2('box')], [CONTINUE, CLOSE, RUN_ON('box'), RUN_HERE])
  }
  {
    // `Refresh` asks each machine again also when the registry cannot be read.
    const world = worldOf('local', none, { lab: false, box: false })
    const h = await open(world); is([], [MOVE])
    world.owns.lab = true; const before = h.calls.length
    await startRefresh(); await noList(h); await serve(h, world)
    const asked = h.calls.slice(before).map(c => c.path)
    for (const id of ['lab', 'box']) assert.equal(asked.filter(p => p === `/machines/${id}/projects`).length, 1, id + ' is asked once')
    is([T2('lab')], [MOVE, ...both], 'the registry cannot be read')
  }
  for (const state of ['done', 'failed']) {
    // The answer to the request never comes. The file has the end of the run that the page saw.
    const world = worldOf('local', none, { lab: false })
    const h = await start(world, MOVE)
    world.move = file(out_, 'release', 'running'); await poll(h, world)
    world.move = file(out_, 'release', state, sameRun(world.move)); world.owner = state === 'done' ? 'lab' : 'local'; world.owns.lab = true
    await poll(h, world)
    if (state === 'done') is(['widgets runs on lab now.', `Finished at ${world.move.at}.`, GATE(HERE), GATE('lab')], [CLOSE])
    else is([at('release', 'failed'), BACK, TR], [CONTINUE, CLOSE])
  }

  // ---- points 3 and 8: the choice of an owner looks at that machine first ----
  for (const [gateway, notes] of [[{ restartNeeded: true }, [GATE(HERE)]], [undefined, []]]) {
    const world = worldOf('local', none, { lab: true })
    const h = await open(world)
    await click(RUN_ON('lab')); await twice('Confirm')
    assert.deepEqual(posts(h), [], 'the machine is asked first')
    await serve(h, world)
    assert.deepEqual(posts(h), [[ownerPath, { owner: 'lab' }]])
    world.owner = 'lab'; await settlePost(h, { project: w('widgets', 'acme', { owner: 'lab' }), gateway, warnings: ['One warning.'] }); await serve(h, world)
    is(notes, [BRING]); assert.ok(lines().includes('One warning.'))
  }
  for (const [owner, first, target] of [['local', { lab: true }, 'lab'], ['lab', { lab: false, box: true }, 'box']]) {
    for (const [now, text] of [[false, target + ' does not count as owner now, so nothing changed here.'], [null, target + ' did not answer, so nothing changed here.']]) {
      const world = worldOf(owner, none, first)
      const h = await open(world)
      await click(RUN_ON(target)); assert.ok(lines().includes(`Name ${target} as the owner of widgets? This machine then only shows it.`))
      world.owns[target] = now; await click('Confirm'); await serve(h, world)
      assert.ok(lines().includes(text), text); assert.ok(!hasButton('Confirm')); assert.deepEqual(posts(h), [])
    }
  }

  // ---- point 4: `It runs here` takes the project and names no owner ----
  {
    const world = worldOf('local', none, { lab: true })
    const h = await open(world)
    await twice(RUN_HERE)
    assert.deepEqual(posts(h), [[path, { from: 'lab', dryRun: true }]])
    is([T2('lab')], [CLOSE], 'the sentence stays')
    await settlePost(h, refusal('projects.py: these cards are running or can start: t_1; wait for them or block them first'))
    assert.ok(pageText().includes('these cards are running or can start: t_1; wait for them or block them first') && !hasButton('Move the project'))
    await click('Check again'); await settlePost(h, { ...preview, ...in_, left: { ...preview.left, dirty: [{ worktree: '/a', files: ['x'] }] }, replaces: [
      { field: 'client', old: 'old', new: 'acme' }, { field: 'discordChannel', old: '223456789012345678', new: null }, { field: 'notifyTarget', old: null, new: 'discord:1' }] })
    for (const text of ['On this machine, the client changes from old to acme.', 'On this machine, the Discord channel changes from 223456789012345678 to no value.',
      'On this machine, the notify target changes from no value to discord:1.']) assert.ok(lines().includes(text), text)
    await click('Move the project')
    assert.ok(lines().includes('Take widgets from lab? Only this machine then counts as owner.'))
    const changes = '1 file that is not committed stays on the old machine. 3 values on this machine change.'
    assert.ok(pageText().includes(`Only this machine then counts as owner. ${changes} The PM of this machine takes over. lab then only shows the project. Confirm Cancel What will happen`))
    assert.equal(flat(byId(button('Confirm').props['aria-describedby'])).trim(), changes)
    await click('Cancel'); await click('Move the project'); await twice('Confirm'); await serve(h, world)
    assert.deepEqual(posts(h), [true, true, false].map(dryRun => [path, { from: 'lab', dryRun }]))
    world.move = file(in_, 'release', 'done'); world.owns.lab = false
    await settlePost(h, result('lab', 'local')); await serve(h, world)
    is(['widgets runs on this machine now.', `Finished at ${world.move.at}.`, GATE('lab'), GATE(HERE)], [CLOSE])
    assert.ok(posts(h).every(p => p[0] !== ownerPath))
  }
  {
    const h = await open(worldOf('local')); await click(MOVE); await click('Show what will happen')
    await settlePost(h, { ...preview, replaces: [{ field: 'client', old: null, new: '<img src=x>' }, { field: 'discordChannel', old: '1', new: '2' }, { field: 'notifyTarget', old: 'a', new: null }] })
    for (const text of ['On lab, the client changes from no value to <img src=x>.', 'On lab, the Discord channel changes from 1 to 2.',
      'On lab, the notify target changes from a to no value.']) assert.ok(lines().includes(text), text)
    assert.equal(findAll('img').length, 0)
    await click('Check again'); await settlePost(h, { ...preview, replaces: [{ field: 'client', old: null, new: 'acme' }] })
    await click('Move the project')
    assert.ok(pageText().includes('1 value on lab changes. The PM on lab takes over. This machine then only shows the project. Confirm Cancel What will happen'))
  }
  {
    const effects = []
    for (const extra of [{ count: 51 }, {}]) {
      const h = await open(worldOf('local')); await click(MOVE); await click('Show what will happen')
      const dirty = [{ worktree: '/a', files: Array.from({ length: 50 }, (_, i) => `f${i}`), ...extra },
        { worktree: '/b', files: ['draft'] }]
      await settlePost(h, { ...preview, left: { ...preview.left, dirty } })
      await click('Move the project')
      effects.push(lines().find(line => line.endsWith('files that are not committed stay on the old machine.')))
    }
    assert.deepEqual(effects, ['52 files that are not committed stay on the old machine.',
      'At least 51 files that are not committed stay on the old machine.'])
  }

  // ---- point 5: a return trip that stops late in `take`, seen by the page that started it ----
  // The registry gives the row of this machine. The report stays when the kind of the row changes.
  for (const [step, state] of [['take', 'failed'], ['take', 'stopped'], ['release', 'failed'], ['release', 'stopped']]) {
    const world = worldOf('lab', none, { lab: true })
    const h = await start(world, BRING)
    world.move = file(in_, step, state); world.owner = 'local'
    const line = `projects.py: step ${step} failed on the target machine: The whole reason.; run the same command again to continue`
    if (state === 'failed') world.move.message = line
    await settlePost(h, state === 'stopped' ? offline() : refusal(line))
    if (state === 'stopped') await poll(h, world); else await serve(h, world)
    assert.ok(findAll('span').map(textOf).includes('Runs on this machine'))
    is([at(step, state), BACK, TR], [CONTINUE, CLOSE])
    assert.ok(pageText().includes(`${TR} ${BACK} Continue Close Check both machines: done`))
    const message = findAll('details', n => n.kids.some(k => textOf(k) === 'Message'))[0]
    assert.ok(!message.props.open)
    assert.equal(flat(message).trim(), 'Message ' + (state === 'failed' ? line : 'The whole reason.'))
    await twice(CONTINUE); await serve(h, world)
    assert.deepEqual(posts(h).map(p => p[1]), [{ from: 'lab', dryRun: true }, { from: 'lab', dryRun: false }, { from: 'lab', dryRun: false, continue: true, run: world.move.run }])
    world.move = file(in_, 'inspect', 'failed'); await settlePost(h, refusal('projects.py: The whole reason.')); await serve(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT, T2('lab')], [CONTINUE, CLOSE, ...both])
  }

  // ---- row 6a: what keeps the sentence on two owners after a stop in `release`, and what ends it ----
  for (const way of [out_, in_]) {
    const world = worldOf('local', file(way, 'release', 'stopped'), { lab: true })
    const h = await open(world)
    const again = async (step, owned, says) => {
      await click(CONTINUE); await serve(h, world)
      world.move = file(way, step, 'failed'); world.owns.lab = owned
      await settlePost(h, refusal('projects.py: The whole reason.')); await serve(h, world)
      is([at(step, 'failed'), BACK, ...says], [CONTINUE, CLOSE, ...(says.includes(T2('lab')) ? both : [])])
    }
    const push = way === out_ ? PUSH(HERE) : PUSH_IN
    await again('inspect', null, [INSPECT, TR])
    await click('Back to projects')
    assert.ok(lines().includes('lab did not answer, so the page cannot say whether it has the same projects.'))
    await openProject('widgets')
    await again('push', null, [push, TR])
    await refresh(h, world); is([at('push', 'failed'), BACK, push, TR], [CONTINUE, CLOSE])
    // A list of machines that cannot be read again changes nothing.
    world.machines = offline(); await refresh(h, world); is([at('push', 'failed'), BACK, push, TR], [CONTINUE, CLOSE]); world.machines = machines
    if (way === out_) {
      await again('take', null, [TAKE(HERE, 'lab'), TR])
      await again('take', true, [TAKE(HERE, 'lab'), T2('lab')])
      await again('take', false, [TAKE(HERE, 'lab')]); await again('take', null, [TAKE(HERE, 'lab')])
      await again('release', null, [TR])
    }
    await again('inspect', true, [INSPECT, T2('lab')])
    await again('inspect', null, [INSPECT, TR])
    // After an answer that denies the owner, only a new stop in release brings the sentence back.
    await again('inspect', false, [INSPECT]); await again('inspect', null, [INSPECT])
    await again('release', null, [TR]); await again('inspect', null, [INSPECT, TR])
    // The registry names the other machine, so this machine does not count as owner.
    world.owner = 'lab'; await refresh(h, world); world.owner = 'local'; await refresh(h, world)
    is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
    await again('release', null, [TR]); await again('inspect', null, [INSPECT, TR])
    // Another window ends the move.
    world.move = file(way, 'release', 'done'); world.owner = way.to; await refresh(h, world)
    const [from, to] = way === out_ ? [HERE, 'lab'] : ['lab', HERE]
    is([`widgets runs on ${to} now.`, `Finished at ${world.move.at}.`, GATE(from), GATE(to)], [CLOSE])
  }
  {
    // The line under the table is there after a read that failed, and not while the page waits for an answer.
    const quiet = 'lab did not answer, so the page cannot say whether it has the same projects.'
    const world = worldOf('local', none, { lab: null, box: false })
    const h = await open(world); await click('Back to projects'); assert.ok(lines().includes(quiet))
    world.owns.lab = HOLD; await click('Refresh'); await serve(h, world); assert.ok(!lines().includes(quiet))
    await openProject('widgets')
    world.owns.lab = true; await serve(h, world); is([T2('lab')], [MOVE, ...both])
    // A later read of the list of machines that fails keeps the list, and the page asks its machines again.
    world.machines = offline(); world.owns.lab = false; await refresh(h, world); is([], [MOVE])
    // A machine that is not in a new list says nothing any more.
    world.machines = machines; world.owns.lab = true; await refresh(h, world); is([T2('lab')], [MOVE, ...both])
    world.machines = [machines[1]]; await refresh(h, world); is([], [MOVE])
  }
  {
    // Many projects with an old move do not ask one machine at the same time.
    const slugs = ['one', 'two', 'three', 'four']
    const h = makeCtx(); mountRoot(h)
    const world = worldOf('local', none)
    const first = h.calls.find(c => c.path === '/projects?cards=true&open=true')
    first.resolve({ projects: slugs.map(slug => w(slug, 'acme')) }); await settle()
    await reply(h, '/machines', { machines })
    for (const slug of slugs) await reply(h, `/projects/${slug}/transfer`, { ...file(in_, 'release', 'done'), slug })
    const open_ = h.calls.filter(c => c.path === '/machines/lab/projects')
    assert.equal(open_.length, 2)
    open_[1].resolve(answerOf({ ...world, owns: { lab: false } }, '/machines/lab/projects')); await settle()
    assert.equal(h.calls.filter(c => c.path === '/machines/lab/projects').length, 3, 'one more for all that waited')
  }

  // ---- point 6: `Refresh` reads the state of the move ----
  {
    const world = worldOf('local', offline(), { lab: false })
    const h = await open(world); is([UNKNOWN], [MOVE])
    world.move = file(out_, 'push', 'running'); await refresh(h, world); is([at('push', 'running'), MINUTES], [], 'a move of another window')
    world.move = file(out_, 'push', 'failed'); await poll(h, world); is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
    const last = world.move
    world.move = offline(); await refresh(h, world); is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE], 'a known state stays')
    world.move = { ...last, step: 'release', state: 'done', at: time(), message: null, result: result('local', 'lab') }; world.owner = 'lab'
    await refresh(h, world); is(['widgets runs on lab now.', `Finished at ${world.move.at}.`, GATE(HERE), GATE('lab'), ...NOBODY], [CLOSE])
    world.move = none; world.owns.lab = true; await refresh(h, world); is([], [BRING], 'an old success goes away')
  }
  {
    // Another window ends a move after this page read the registry: the page reads the registry again.
    const world = worldOf('local', HOLD, { lab: true })
    const h = await open(world)
    world.move = doneOut; world.owner = 'lab'; await serve(h, world)
    is(['widgets runs on lab now.', `Finished at ${doneOut.at}.`, GATE(HERE), GATE('lab')], [CLOSE])
  }
  {
    // The same, but the page reads an old registry while the state is new already. It reads the registry once more after that.
    const world = worldOf('local', none, { lab: true })
    const h = await open(world); await startRefresh()
    await reply(h, path, doneOut); assert.ok(pending(h, '/projects?cards=true&open=true'))
    await reply(h, '/projects?cards=true&open=true', { projects: [w('widgets', 'acme', { owner: 'local' })] })
    assert.ok(pending(h, '/projects?cards=true&open=true'))
    world.move = doneOut; world.owner = 'lab'; await serve(h, world)
    is(['widgets runs on lab now.', `Finished at ${doneOut.at}.`, GATE(HERE), GATE('lab')], [CLOSE])
  }
  for (const first of [MOVE, BRING]) {
    // A success names the new owner at once, also when the registry cannot be read.
    const world = worldOf(first === MOVE ? 'local' : 'lab', none, { lab: first === BRING })
    const h = await start(world, first)
    const [from, to, way] = first === MOVE ? [HERE, 'lab', out_] : ['lab', HERE, in_]
    await settlePost(h, result(way.from, way.to))
    is([`widgets runs on ${to} now.`, GATE(from), GATE(to)], [])
    assert.ok(findAll('span').map(textOf).includes('Runs on ' + to))
  }

  // ---- point 7: the answer of the other machine wins over a sentence of the page, in each kind of row ----
  {
    const world = worldOf('local', file(in_, 'release', 'stopped'))
    const h = await open(world); is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE])
    world.owns.lab = false; await serve(h, world); is([at('release', 'stopped'), BACK, TN('lab')], [CONTINUE, CLOSE])
    world.owner = 'lab'; world.move = none; await refresh(h, world); is(NOBODY, [])
    world.owns.box = true; await serve(h, world); is([OTHER('lab', 'box')], [RUN_ON('box')])
    await click(RUN_ON('box')); await click('Confirm'); await serve(h, world)
    assert.deepEqual(posts(h), [[ownerPath, { owner: 'box' }]])
  }

  // ---- point 9: the rows do not need the list of machines ----
  for (const list of [offline(), HOLD, [], [machines[1]]]) {
    const known = Array.isArray(list), usual = known && list.length ? [MOVE] : []
    for (const [step, state, text] of [['push', 'failed', PUSH(HERE)], ['release', 'stopped', TR]]) {
      const world = worldOf('local', file(out_, step, state), {}, { machines: list })
      const h = await open(world); is([at(step, state), BACK, text], [CONTINUE, CLOSE])
      await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h), [[path, { to: 'lab', dryRun: false, continue: true, run: world.move.run }]])
      const line = "projects.py: no saved SSH machine 'lab' on this host"
      await settlePost(h, new Error('503: ' + JSON.stringify({ detail: line }))); await serve(h, world)
      assert.ok(lines().includes(line)); is([at('inspect', 'failed'), BACK, INSPECT, ...(step === 'release' ? [TR] : [])], [CONTINUE, CLOSE])
      await click(CLOSE); is(step === 'release' ? [TR] : [], [SHOW, ...usual])
    }
    const world = worldOf('local', file(out_, 'push', 'running'), {}, { machines: list })
    const h = await open(world); is([at('push', 'running'), MINUTES], [])
    world.move = file(out_, 'take', 'running'); await poll(h, world); is([at('take', 'running'), MINUTES], [])
    if (known) continue
    await open(worldOf('lab', file(in_, 'push', 'failed'), {}, { machines: list })); is([at('push', 'failed'), BACK, PUSH('lab')], [CONTINUE, CLOSE])
    // The page can ask the other machine of a move also without the list. Then the row says what it knows, without the two controls.
    await open(worldOf('local', file(out_, 'push', 'failed'), { lab: true }, { machines: list }))
    is([at('push', 'failed'), BACK, PUSH(HERE), T2('lab')], [CONTINUE, CLOSE])
  }

  // ---- contract 12.106: the identity of a project ----
  const QUIET = 'did not answer, so the page cannot say whether it has the same projects.'
  const ANOTHER = 'This is another project now, so nothing changed here.'
  // The slug belongs to another project from now on, here and on the machines.
  const swap = (world, key = 'key-of-another-project') => { world.row = { key }; world.key = key }
  // The page sent only `bodies`, says why, and has no preview and no question.
  const nothing = (h, bodies) => {
    assert.deepEqual(posts(h).map(p => p[1]), bodies); assert.equal(lines().filter(t => t === ANOTHER).length, 1)
    for (const label of ['Confirm', 'Move the project', 'Show what will happen', 'Check again']) assert.ok(!hasButton(label), label)
  }
  const identity = {
    'another project with the same slug on <M>': async () => {
      for (const owned of [true, false]) {
        const other = { key: 'another-key' }
        await open(worldOf('local', none, { lab: owned }, other)); is([], [MOVE], 'row 1')
        await open(worldOf('lab', none, { lab: owned }, other)); is(NOBODY, [], 'row 16')
        await open(worldOf('local', file(out_, 'release', 'stopped'), { lab: owned }, other)); is([at('release', 'stopped'), BACK, TN('lab')], [CONTINUE, CLOSE], 'row 10')
        assert.ok(!pageText().includes(QUIET) && !pageText().includes('another-key'))
      }
    },
    'an answer without a key, and a row without one': async () => {
      for (const silent of [{ key: null }, { key: undefined }, { row: { key: null } }, { row: { key: undefined } }, { key: null, row: { key: null } }]) for (const owned of [true, false]) {
        await open(worldOf('local', none, { lab: owned }, silent)); is([], [MOVE])
        await open(worldOf('lab', none, { lab: owned }, silent)); is([], [BRING], 'row 13')
        await open(worldOf('local', file(out_, 'release', 'stopped'), { lab: owned }, silent)); is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE], 'row 9')
        assert.ok(!pageText().includes(QUIET), 'the machine did answer')
      }
    },
    '`Confirm` of `It runs on <M>` looks at the key': async () => {
      for (const [key, text] of [['another-key', 'lab does not count as owner now, so nothing changed here.'], [null, 'lab did not answer, so nothing changed here.']]) {
        const world = worldOf('local', none, { lab: true })
        const h = await open(world); await click(RUN_ON('lab'))
        world.key = key; await twice('Confirm'); await serve(h, world)
        assert.deepEqual(posts(h), []); assert.ok(lines().includes(text), text)
      }
    },
    'only `Continue` sends the field `continue`': async () => {
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world); await click(CLOSE); await confirmMove(h, world)
      world.move = file(out_, 'take', 'failed'); await settlePost(h, refusal('projects.py: step take failed on the target machine: x')); await serve(h, world)
      await click(CONTINUE); await serve(h, world)
      assert.deepEqual(posts(h).map(p => p[1]), [{ to: 'lab', dryRun: true }, { to: 'lab', dryRun: false }, { to: 'lab', dryRun: false, continue: true, run: world.move.run }])
    },
    '`Continue` of a report whose project was removed': async () => {
      const world = worldOf('local', file(out_, 'release', 'stopped'), { lab: null })
      const h = await open(world); is([at('release', 'stopped'), BACK, TR], [CONTINUE, CLOSE])
      world.move = none; await click(CONTINUE); await serve(h, world)
      assert.deepEqual(posts(h), []); is([], [MOVE], 'no word of the old project')
    },
    'another project while `Confirm` of `It runs on <M>` waits': async () => {
      for (const next of ['key-of-another-project', null]) for (const owned of [true, false, null]) for (const when of next ? ['before Confirm', 'during the request'] : ['during the request']) {
        const world = worldOf('local', none, { lab: true })
        const h = await open(world); await click(RUN_ON('lab'))
        if (when === 'before Confirm') { swap(world, next); await refresh(h, world) }
        world.owns.lab = HOLD; await twice('Confirm')
        if (when === 'during the request') { swap(world, next); await refresh(h, world) }
        world.owns.lab = owned; await serve(h, world)
        nothing(h, []); assert.deepEqual(lines().filter(t => t.includes('so nothing changed here.')), [ANOTHER], 'no word on lab')
      }
    },
    'another project while a preview is open, or while its `Confirm` waits': async () => {
      for (const [owner, owns, first, way] of [['local', { lab: false }, MOVE, out_], ['lab', { lab: true }, BRING, in_], ['local', { lab: true }, RUN_HERE, in_]]) {
        const dry = [{ ...(way === out_ ? { to: 'lab' } : { from: 'lab' }), dryRun: true }]
        for (const when of ['before the preview', 'before Confirm', 'during the read']) {
          const world = worldOf(owner, none, owns)
          const h = await open(world); await click(first)
          const show = first === RUN_HERE ? 'Check again' : 'Show what will happen'
          if (first === RUN_HERE) await settlePost(h, { ...preview, ...way })
          if (when === 'before the preview') {
            swap(world); await refresh(h, world); await click(show); nothing(h, first === RUN_HERE ? dry : [])
            continue
          }
          if (first !== RUN_HERE) { await click(show); await settlePost(h, { ...preview, ...way }) }
          await click('Move the project')
          if (when === 'before Confirm') { swap(world); await refresh(h, world) }
          world.move = HOLD
          // The form of `Bring to this machine` starts again when the answers of the machines take its control away for a moment.
          if (hasButton('Confirm')) await twice('Confirm'); else { assert.ok(first === BRING && when === 'before Confirm'); await click(show) }
          if (when === 'during the read') { swap(world); await refresh(h, world) }
          world.move = none; await serve(h, world); nothing(h, dry)
        }
      }
    },
    'another project, and then `Continue`': async () => {
      const world = worldOf('local', file(out_, 'push', 'failed'), { lab: false })
      const h = await open(world)
      world.move = HOLD; await click(CONTINUE); swap(world); await refresh(h, world)
      world.move = none; await serve(h, world); nothing(h, [])
      // A refusal wrote no file, so only the key of its request tells the projects apart.
      const refused = worldOf('local', none, { lab: false }), r = await start(refused, MOVE)
      await settlePost(r, refusal('projects.py: The whole reason.')); await serve(r, refused)
      const before = posts(r).map(p => p[1])
      swap(refused); await refresh(r, refused); await click(CONTINUE); await serve(r, refused); nothing(r, before)
    },
    '`Continue` finds another run than the one on the screen': async () => {
      const first = file(out_, 'push', 'failed', { message: 'The first reason.' })
      for (const next of [file(out_, 'take', 'failed'), file(out_, 'take', 'stopped'), file({ from: 'local', to: 'box' }, 'take', 'failed')]) {
        const world = worldOf('local', first, { lab: false, box: false })
        const h = await open(world); assert.ok(lines().includes('The first reason.'))
        world.move = HOLD; await twice(CONTINUE); world.move = next; await serve(h, world)
        assert.deepEqual(posts(h), [])
        is([at('take', next.state), BACK, TAKE(HERE, next.to)], [CONTINUE, CLOSE]); assert.ok(lines().includes('The whole reason.'))
        await click(CONTINUE); await serve(h, world)
        assert.deepEqual(posts(h).map(p => p[1]), [{ to: next.to, dryRun: false, continue: true, run: next.run }], 'the operator sees that run now')
      }
      const done = worldOf('local', first, { lab: false }), d = await open(done)
      done.move = file(in_, 'release', 'done'); await click(CONTINUE); await serve(d, done)
      assert.deepEqual(posts(d), []); is(['widgets runs on this machine now.', `Finished at ${done.move.at}.`, GATE('lab'), GATE(HERE)], [CLOSE])
      // Another window closed the report of the run that this page finds. It stays closed (rule 3).
      const store = new Map(), shut = worldOf('local', first, { lab: false }), s = await open(shut, { store })
      shut.move = file(out_, 'take', 'failed'); store.set('closedMoves', JSON.stringify([['widgets', shut.move.at]]))
      await click(CONTINUE); await serve(s, shut); assert.deepEqual(posts(s), []); is([], [SHOW, MOVE])
    },
    'a refusal, then a move of another window, and then `Continue`': async () => {
      const world = worldOf('local', none, { lab: false }), h = await start(world, MOVE)
      await settlePost(h, refusal('projects.py: The own reason.')); await serve(h, world); is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
      const before = posts(h)
      world.move = HOLD; await twice(CONTINUE); world.move = file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }); await serve(h, world)
      assert.deepEqual(posts(h), before, 'the operator did not see that run')
      is([at('take', 'failed'), BACK, TAKE(HERE, 'lab')], [CONTINUE, CLOSE]); assert.ok(lines().includes('The whole reason.'))
      await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).at(-1)[1], { to: 'lab', dryRun: false, continue: true, run: world.move.run })
    },
    'a failure whose state could not be read, and then `Continue`': async () => {
      const world = worldOf('local', none, { lab: false }), h = await start(world, MOVE)
      world.move = offline(); await settlePost(h, refusal('projects.py: step push failed on the source machine: x')); await serve(h, world)
      is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
      const before = posts(h)
      world.move = file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }); await click(CONTINUE); await serve(h, world)
      assert.deepEqual(posts(h), before); is([at('take', 'failed'), BACK, TAKE(HERE, 'lab')], [CONTINUE, CLOSE])
    },
    'an older run with its own options, then a refusal, and then `Continue`': async () => {
      for (const older of [file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }), none]) {
        const world = worldOf('local', older, { lab: false }), h = await open(world)
        if (older !== none) await click(CLOSE)
        await confirmMove(h, world); await settlePost(h, refusal('projects.py: The own reason.')); await serve(h, world)
        assert.ok(lines().includes('projects.py: The own reason.')); await click(CONTINUE); await serve(h, world)
        assert.deepEqual(posts(h).map(p => p[1]), [{ to: 'lab', dryRun: true }, { to: 'lab', dryRun: false }, { to: 'lab', dryRun: false }])
      }
    },
    'a refused `Continue`, and then `Continue`': async () => {
      const world = worldOf('local', file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }), { lab: false }), h = await open(world)
      const again = { to: 'lab', dryRun: false, continue: true, run: world.move.run }
      for (const count of [1, 2, 3]) {
        await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), Array(count).fill(again))
        await settlePost(h, refusal('projects.py: The own reason.')); await serve(h, world)
        is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE]); assert.ok(lines().includes('projects.py: The own reason.'))
      }
    },
    'a lost `Continue`, and then `Continue`': async () => {
      const world = worldOf('local', file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }), { lab: false }), h = await open(world)
      const again = { to: 'lab', dryRun: false, continue: true, run: world.move.run }
      for (const count of [1, 2, 3]) {
        await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), Array(count).fill(again))
        await settlePost(h, offline()); for (let n = 0; n < 3; n++) await poll(h, world)
        is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE]); assert.ok(lines().includes('The move did not start.'))
      }
    },
    'a refused `Continue`, then a move of another window, and then `Continue`': async () => {
      const world = worldOf('local', file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null }), { lab: false }), h = await open(world)
      await click(CONTINUE); await serve(h, world); await settlePost(h, refusal('projects.py: The own reason.')); await serve(h, world)
      await click(CONTINUE); await serve(h, world); await settlePost(h, refusal('projects.py: The own reason.')); await serve(h, world)
      const before = posts(h)
      assert.deepEqual(before.map(p => p[1]), Array(2).fill({ to: 'lab', dryRun: false, continue: true, run: world.move.run }))
      world.move = HOLD; await twice(CONTINUE); world.move = file(out_, 'push', 'failed', { dest: '/srv/other', as: null }); await serve(h, world)
      assert.deepEqual(posts(h), before, 'the operator did not see that run')
      is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE]); assert.ok(lines().includes('The whole reason.'))
    },
    'two runs that started in the same second, and then `Continue`': async () => {
      const first = file(out_, 'take', 'failed', { dest: null, as: null, message: 'The first reason.' }), { startedAt } = first
      const world = worldOf('local', first, { lab: false }), h = await open(world)
      world.move = HOLD; await twice(CONTINUE); world.move = file(out_, 'push', 'failed', { dest: '/srv/chosen', as: null, startedAt }); await serve(h, world)
      assert.deepEqual(posts(h), [], 'the operator did not see that run')
      is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE]); assert.ok(lines().includes('The whole reason.'))
      await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), [{ to: 'lab', dryRun: false, continue: true, run: world.move.run }])
      // After a refusal, only `run` tells the older run and this one apart.
      const refused = worldOf('local', first, { lab: false }), r = await open(refused); await click(CLOSE)
      await confirmMove(r, refused); await settlePost(r, refusal('projects.py: The own reason.')); await serve(r, refused)
      const before = posts(r)
      refused.move = { ...first, run: 'another run', dest: '/srv/chosen' }; await click(CONTINUE); await serve(r, refused)
      assert.deepEqual(posts(r), before)
    },
    'a poll brings a run while the request waits, then a refusal, and then `Continue`': async () => {
      for (const click_ of ['Confirm', CONTINUE]) for (const own of [true, false]) {
        const world = worldOf('local', click_ === CONTINUE ? file(out_, 'push', 'failed') : none, { lab: false })
        const h = click_ === CONTINUE ? await open(world) : await start(world, MOVE)
        if (click_ === CONTINUE) { await click(CONTINUE); await serve(h, world) }
        world.move = file(out_, 'take', 'running', { dest: '/srv/chosen', as: null }); await poll(h, world)
        const polled = world.move
        world.move = offline(); await settlePost(h, refusal(own ? 'projects.py: step take failed on the target machine: x' : "projects.py: a transfer of project 'widgets' runs already"))
        await serve(h, world); is(own ? [at('take', 'failed'), BACK, TAKE(HERE, 'lab')] : [at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
        const before = posts(h)
        world.move = file(out_, 'take', 'failed', { dest: '/srv/chosen', as: null, ...sameRun(polled) }); await click(CONTINUE); await serve(h, world)
        assert.deepEqual(posts(h), before, click_ + ': the report is not of the run of the poll')
        is([at('take', 'failed'), BACK, TAKE(HERE, 'lab')], [CONTINUE, CLOSE]); assert.ok(lines().includes('The whole reason.'))
        await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).slice(before.length).map(p => p[1]), [{ to: 'lab', dryRun: false, continue: true, run: world.move.run }])
      }
    },
    'a state file without `run`, and then `Continue`': async () => {
      const first = withoutRun(file(out_, 'take', 'failed')), plain = { to: 'lab', dryRun: false }
      const world = worldOf('local', first, { lab: false }), h = await open(world)
      for (const [count, answer] of [refusal('projects.py: The own reason.'), offline(), refusal('projects.py: The own reason.')].entries()) {
        await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), Array(count + 1).fill(plain))
        await settlePost(h, answer); await serve(h, world)
        if (h.polls.size) for (let n = 0; n < 3; n++) await poll(h, world)
        is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE])
      }
      // Another run of the older version, also one that ended in the same second, and one of this version in the same second.
      for (const next of [withoutRun(file(out_, 'push', 'failed')), { ...first, startedAt: time() }, file(out_, 'push', 'failed', { startedAt: first.startedAt })]) {
        const other = worldOf('local', first, { lab: false }), o = await open(other)
        other.move = next; await click(CONTINUE); await serve(o, other)
        assert.deepEqual(posts(o), []); is([at(next.step, 'failed'), BACK, next.step === 'push' ? PUSH(HERE) : TAKE(HERE, 'lab')], [CONTINUE, CLOSE])
      }
      // Another window starts a run with its own options after the read of `Continue`. The POST has no field that takes them.
      const late = worldOf('local', first, { lab: false }), l = await open(late)
      await click(CONTINUE); await serve(l, late)
      late.move = file(out_, 'push', 'failed', { dest: '/srv/chosen', as: null }); await poll(l, late)
      assert.deepEqual(posts(l).map(p => p[1]), [plain])
      await click(CONTINUE); await serve(l, late); assert.deepEqual(posts(l).map(p => p[1]), [plain, { ...plain, continue: true, run: late.move.run }], 'the operator sees that run now')
    },
    'another window starts a run after the read of `Continue`': async () => {
      const late = refusal('projects.py: another move of widgets ran in the meantime, so nothing was moved')
      for (const order of ['`Refresh` reads the state, too', 'no other read', 'the read after the refusal fails']) for (const state of ['failed', 'stopped', 'running']) {
        const first = file(out_, 'take', 'failed', { dest: null, as: null, message: 'The first reason.' }), other = file(out_, 'push', state, { dest: '/srv/chosen', as: null })
        const world = worldOf('local', first, { lab: false }), h = await open(world), sentFirst = [{ to: 'lab', dryRun: false, continue: true, run: first.run }]
        const shown = note => { is([at('push', state), ...(state === 'running' ? [MINUTES] : [BACK, PUSH(HERE)])], state === 'running' ? [] : [CONTINUE, CLOSE], `${order}, ${state}: ${note}`); assert.ok(!lines().includes('The first reason.')) }
        if (order.startsWith('`Refresh`')) {
          // The two reads overlap: the one of `Continue` gives the run on the screen, and the later one gives the other run.
          world.move = HOLD; await click(CONTINUE); await startRefresh()
          const reads = h.calls.filter(c => !c.done && c.path === path); assert.equal(reads.length, 2)
          reads[0].resolve(first); await settle(); assert.deepEqual(posts(h).map(p => p[1]), sentFirst)
          world.move = other; await serve(h, world); shown('before the refusal')
          await settlePost(h, late); await serve(h, world)
        } else {
          await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), sentFirst)
          world.move = order === 'no other read' ? other : offline(); await settlePost(h, late); await serve(h, world)
          if (order !== 'no other read') {
            is([at('inspect', 'failed'), BACK, INSPECT], [CONTINUE, CLOSE]); assert.ok(lines().includes('projects.py: another move of widgets ran in the meantime, so nothing was moved'))
            world.move = other; await click(CONTINUE); await serve(h, world)
          }
        }
        shown('at the end'); assert.deepEqual(posts(h).map(p => p[1]), sentFirst)
        if (state !== 'running') { await click(CONTINUE); await serve(h, world); assert.deepEqual(posts(h).map(p => p[1]), [...sentFirst, { ...sentFirst[0], run: other.run }]) }
      }
      // The later read answers first. The page has seen the other run then, so it does not send a POST that the command refuses.
      const first = file(out_, 'take', 'failed'), world = worldOf('local', first, { lab: false }), h = await open(world)
      world.move = HOLD; await click(CONTINUE); await startRefresh()
      const reads = h.calls.filter(c => !c.done && c.path === path); reads[1].resolve(file(out_, 'push', 'failed')); await settle(); reads[0].resolve(first); await settle()
      assert.deepEqual(posts(h), []); is([at('push', 'failed'), BACK, PUSH(HERE)], [CONTINUE, CLOSE])
    },
    'an older backend': async () => {
      const text = 'The backend of this plugin does not know this request. Either it is older than this page (restart the gateway after an update: `hermes -p default gateway restart` from a shell), or it is switched off (Capabilities > Plugins, the Agent column of issue-flow-projects, or `hermes -p default plugins enable issue-flow-projects`). An older backend also answers only while a chat of the agent that has the plugin is in focus.'
      const count = () => pageText().split(text).length - 1
      const quiet = async note => {
        await click('Back to projects')
        assert.equal(count(), 1, note)
        assert.equal(textOf(findAll('div', n => n.props.role === 'alert')[0]), text)
        assert.ok(!pageText().includes('did not answer'))
        await openProject('widgets')
        for (const blame of ['did not answer', 'does not count', UNKNOWN, UNSENT]) assert.ok(!pageText().includes(blame), blame)
      }
      for (const old of [new Error('404: {"detail":"Not Found"}'), new Error('404: no JSON'), new Error('Error invoking remote method \'hermes:api\': Error: 404: {"detail":"Plugin not found"}')]) {
        for (const [owner, usual] of [['local', MOVE], ['lab', BRING]]) {
          const world = worldOf(owner, old, { lab: old, box: old })
          const h = await open(world); is([], [usual]); await quiet('the first load')
          await refresh(h, world); is([], [usual]); await quiet('after Refresh')
          await click(usual); await click('Show what will happen'); await settlePost(h, { ...preview, ...(owner === 'local' ? {} : in_) })
          await click('Move the project'); await click('Confirm'); await serve(h, world)
          assert.equal(posts(h).length, 1, 'the preview only'); assert.ok(lines().includes('Nothing was sent.')); await quiet('after Confirm')
          // The registry gives the same sentence, so it is not there twice.
          world.registry = old; await refresh(h, world); await quiet('also the registry')
          // The gateway was restarted.
          delete world.registry; world.move = none; world.owns = { lab: owner === 'lab', box: false }
          await refresh(h, world); is([], [usual]); await click('Back to projects'); assert.equal(count(), 0)
        }
      }
      // An older backend after an answer: the question on the owner, a first read that failed, and a move that ran.
      const old = new Error('404: {"detail":"Not Found"}')
      const world = worldOf('local', none, { lab: true, box: false })
      const h = await open(world); await click(RUN_ON('lab')); world.owns.lab = old; await click('Confirm'); await serve(h, world)
      assert.deepEqual(posts(h), []); assert.ok(lines().includes('Nothing changed here.')); await quiet('the question')
      const failed = worldOf('local', offline(), { lab: false }), f = await open(failed); is([UNKNOWN], [MOVE])
      Object.assign(failed, { move: old, owns: { lab: old, box: old } }); await refresh(f, failed); is([], [MOVE]); await quiet('after a failed read')
      const runs = worldOf('local', file(out_, 'push', 'running'), { lab: false }), r = await open(runs)
      for (const gone of [new Error('404: no JSON'), old]) { runs.move = gone; await poll(r, runs); is([at('push', 'running'), MINUTES], []); await quiet('during a move') }
      // A lost connection does not say that the backend is a new one. A 404 of projects.py is no older backend.
      await poll(r, { ...runs, move: offline() }); is([at('push', 'running'), MINUTES, LOST], []); await click('Back to projects'); assert.equal(count(), 1)
      const answered = new Error('404: ' + JSON.stringify({ detail: 'projects.py: no project with slug \'widgets\'' }))
      await open(worldOf('local', answered, { lab: answered, box: false })); is([UNKNOWN], [MOVE]); await click('Back to projects'); assert.equal(count(), 0)
      assert.ok(pageText().includes('lab ' + QUIET))
    }
  }
  // Each case mounts its own page, so one failure does not hide the next one.
  const failures = []
  for (const [name, run] of Object.entries(identity)) {
    try { await run() } catch (error) { failures.push(name + ': ' + error.stack) }
  }
  assert.ok(!failures.length, failures.join('\n'))
  out.scenarios.identity = Object.keys(identity)
}

// Contract 12.99: the last good answer of each source, and what happens to it. No case waits: `time` is the clock of the page.
{
  const { default: assert } = await import('node:assert/strict')
  const clock = Date.now
  let time = Date.parse('2026-12-27T10:00:00Z')
  Date.now = () => time
  const said = () => new Date(time).toISOString().replace('.000Z', 'Z')
  const localMinute = () => new Date(time - 5 * 3600000).toISOString().slice(11, 16)
  const LIST = '/projects?cards=true&open=true', QUICK = '/projects?cards=false', MACHINES = '/machines', NAMES = '/discord/channels'
  const BOARD = '/projects/gadgets/remote?digest=false', DIGEST = '/projects/gadgets/digest'
  const OWNS = '/machines/lab/projects', MOVES = ['/projects/widgets/transfer', '/projects/gadgets/transfer']
  const every = [LIST, MACHINES, NAMES, BOARD, DIGEST, OWNS, ...MOVES].sort()
  const card = { id: 't_1', title: 'OPS: Choose', parked: 'OPS', status: 'blocked', createdAt: null }
  const show = '/projects/gadgets/parked/t_1', field = 'ifp-answer-gadgets-t_1', GONE = 'This card is not open any more.'
  const local = n => w('widgets', 'acme', { discordChannel: '600000000000000002', cards: { todo: n }, openCards: [] })
  const remote = { ...w('gadgets', 'acme', { owner: 'lab' }), cards: null }
  // Each answer holds a number, so a case sees which one is on the page. `other` replaces the answer of some paths.
  const answerOf = (path, n, other) => path in other ? other[path] : ({
    [LIST]: { projects: [local(n), remote] }, [MACHINES]: { machines: [{ id: 'lab', label: 'Lab' }] },
    [NAMES]: { ...CHANNELS, channels: [{ id: '600000000000000002', name: 'room-' + n, category: null, boundTo: 'widgets' }] },
    [BOARD]: { slug: 'gadgets', owner: 'lab', ok: true, error: null, fetchedAt: said(), counts: { blocked: n }, cards: [card], digest: null, digestError: null },
    [DIGEST]: { slug: 'gadgets', digest: { text: 'Digest ' + n, url: 'none', updatedAt: 'then' } },
    [OWNS]: { machine: 'lab', ok: true, projects: [{ slug: 'gadgets', owned: true, key: 'key-gadgets' }], error: null },
    [show]: { body: 'Body', comments: [] }
  })[path] || (MOVES.includes(path) ? { slug: path.split('/')[2], state: 'none' } : { clients: CLIENTS, settings: SETTINGS, ideas: [], session: null })
  const serve = async (h, n = 1, held = [], other = {}) => {
    for (let round = 0; round < 20; round++) {
      const open = h.calls.filter(c => !c.done && c.options.method === 'GET' && !held.includes(c.path))
      if (!open.length) return
      open.forEach(c => c.resolve(answerOf(c.path, n, other)))
      await settle()
    }
    throw new Error('the page asks without an end')
  }
  const toggle = async open => { digestDetails().props.onToggle({ currentTarget: { open } }); render(); await settle() }
  const open = async (held = [], other = {}, digest = false) => {
    startTab = 'projects'
    const h = makeCtx(); mountRoot(h); await serve(h, 1, held, other)
    if (digest) await visitProject('gadgets', async () => { await toggle(true); await serve(h, 1, held, other) })
    return h
  }
  const since = (h, from) => h.calls.slice(from).map(c => c.path).filter(p => every.includes(p) || p === QUICK).sort()
  const flat = text => text.replace(/\s+/g, ' ').trim()
  const head = () => flat(textOf(byId('ifp-sources')))
  const row = () => flat(textOf(findAll('div', n => n.props['data-ifp-row'] === 'gadgets')[0]))
  const digestText = () => flat(textOf(digestDetails()))

  // 12.100: Answer uses the field of the project, even from another tab.
  const needs = () => flat(textOf(byId('ifp-needs')))
  {
    const will = { ...card, parked: 'WILL', title: 'WILL: Decide' }
    const here = { ...local(1), openCards: [{ ...will, id: 't_2' }, card, { ...card, id: 't_3', parked: 'AIBOX', title: 'AIBOX: Build' }] }
    const i = idea('road', 'acme', { name: 'Road' })
    const h = await open(['/ideas/road'], { [LIST]: { projects: [here, remote] }, '/ideas': { ideas: [i] },
      [BOARD]: { ...answerOf(BOARD, 1, {}), cards: [{ ...will, title: 'WILL: Check' }] } })
    assert.equal(needs(), 'Needs you (2) Decide widgets on this machine Answer Check gadgets on lab Answer Asking the idea Road')
    const order = []
    walk(tree, n => {
      if (n.props.role === 'tab') order.push(textOf(n))
      if (['ifp-needs', 'ifp-running', 'ifp-sources'].includes(n.props.id)) order.push(n.props.id)
    })
    assert.deepEqual(order, ['Projects', 'Ideas', 'Clients', 'ifp-needs', 'ifp-running', 'ifp-sources'])
    const styles = []
    walkAll(tree, n => { if (n.tag === 'style') styles.push(...n.kids) })
    assert.match(styles.join(' '), /@media \(max-width: 760px\)\s*\{\s*\.ifp-page button \{ min-height: 44px; \}/)
    for (const b of findButtons(b => b.props.role === 'tab' || textOf(b) === 'Answer')) {
      assert.ok(b.props.style.minHeight >= 44, textOf(b))
    }
    await visitProject('widgets', () => assert.ok(hasButton('OPS: Choose') && hasButton('AIBOX: Build')))
    await reply(h, '/ideas/road', { idea: i, process: { action: 'answer', openQuestions: 1 } })
    assert.equal(needs(), 'Needs you (3) Decide widgets on this machine Answer Check gadgets on lab Answer Road: 1 question Idea Answer')
    assert.deepEqual(findButtons(b => textOf(b) === 'Answer').map(b => b.props['aria-label']), ['Answer: Decide', 'Answer: Check', 'Answer: Road'])
    await click('Answer', 2); assert.ok(!rowEl('road'))
    await reply(h, '/ideas/road', { idea: i, process: { action: 'answer', openQuestions: 2 } })
    await click('Answer', 1); await reply(h, show, { body: 'Check?', comments: [] })
    assert.equal(focused()?.props.id, field)
    assert.ok(hasButton('Back to projects') && !hasButton('Clients'))
    await click('Back to projects')
    await click('Clients'); await click('Answer')
    const path = '/projects/widgets/parked/t_2', id = 'ifp-answer-widgets-t_2'
    await reply(h, path, { body: 'Decide?', comments: [] }); assert.equal(focused()?.props.id, id)
    await type(id, 'Yes'); await click('Send answer', 0)
    assert.equal(h.calls.filter(c => c.path === path + '/answer').length, 1)
    await reply(h, path + '/answer', {})
    await click('Back to projects')
    assert.equal(needs(), 'Needs you (2) Check gadgets on lab Answer Road: 2 questions Idea Answer')
  }
  {
    const h = await open(['/ideas'])
    await fail(h, '/ideas', new Error('offline'))
    assert.equal(needs(), 'Needs you (0) The ideas could not be read. A question there can be missing here. Retry')
    await click('Retry')
    const ideas = ['a', 'b', 'c', 'd'].map(name => idea(name, 'acme', { name }))
    const paths = ideas.map(i => '/ideas/' + i.slug)
    const reads = () => h.calls.filter(c => paths.includes(c.path)).map(c => c.path)
    await reply(h, '/ideas', { ideas })
    assert.deepEqual(reads(), paths.slice(0, 3))
    await fail(h, paths[0], new Error('offline')); await serve(h)
    assert.deepEqual(reads(), paths)
    assert.equal(needs(), 'Needs you (0) The idea a did not answer. A question there can be missing here. Retry')
    await click('Retry'); await serve(h)
    assert.equal(needs(), 'Needs you (0) Nothing needs you.')
    await click('Refresh'); await serve(h, 1, [], { '/ideas': { ideas } })
    assert.deepEqual(reads(), [...paths, paths[0], ...paths])
  }
  {
    const h = await open([BOARD]); assert.equal(needs(), 'Needs you (0) Asking lab')
    await fail(h, BOARD, new Error('offline'))
    assert.equal(needs(), 'Needs you (0) lab did not answer. A question there can be missing here. Retry')
    await click('Retry'); await serve(h); assert.equal(needs(), 'Needs you (0) Nothing needs you.')
    await open([BOARD], { [MACHINES]: { machines: [] } })
    assert.equal(needs(), 'Needs you (0) This machine cannot read lab. A question there can be missing here.')
    await open([], { [LIST]: { projects: [{ ...local(1), cards: null, openCards: null }] } })
    assert.equal(needs(), 'Needs you (0) this machine did not answer. A question there can be missing here. Retry')
    await open([], { [LIST]: { projects: [w('widgets', 'acme', { cards: { todo: 1 } })] } })
    assert.equal(needs(), 'Needs you (0) this machine did not answer. A question there can be missing here. Retry')
    await open([], { '/ideas': { ideas: [idea('road', 'acme')] } })
    assert.equal(needs(), 'Needs you (0) Nothing needs you.')
  }

  // Running counts both machines but shows only the first five cards.
  {
    const running = () => flat(textOf(byId('ifp-running')))
    assert.equal(running(), 'Running (0) No card runs.')
    const run = title => ({ id: title, title, status: 'running', startedAt: time / 1000 - 120 })
    for (const cards of [[], [run('Build')]]) {
      const h = await open([BOARD], { [LIST]: { projects: [{ ...local(1), openCards: cards }, remote] } })
      const known = cards.length ? 'Running (1) Build widgets on this machine 2 min' : 'Running (0)'
      assert.equal(running(), known + ' Checking boards…')
      await fail(h, BOARD, new Error('offline'))
      assert.equal(running(), known + ' Some boards are unavailable.')
      await click('Retry'); await serve(h)
      assert.equal(running(), cards.length ? known : 'Running (0) No card runs.')
      await click('Refresh')
      assert.equal(running(), known + ' Checking boards…')
      await serve(h)
    }
    await open([], { [LIST]: { projects: [{ ...local(1), openCards: [run('Build')] }, remote] },
      [BOARD]: { ...answerOf(BOARD, 1, {}), cards: [card, ...['A', 'B', 'C', 'D', 'E'].map(run)] } })
    assert.equal(running(), 'Running (6) Build widgets on this machine 2 min A gadgets on lab 2 min B gadgets on lab 2 min C gadgets on lab 2 min D gadgets on lab 2 min 1 more')
  }

  // 12.100: both owners have the same order. An empty part has no label.
  {
    const here = { ...local(1), cards: { blocked: 1 }, openCards: [card] }
    await open([], { [LIST]: { projects: [here, remote, REGISTRY[2]] } })
    const parts = slug => {
      const project = findAll('div', n => n.props['data-ifp-row'] === slug)[0]
      assert.ok(project, slug)
      const labels = []
      walk(project, n => {
        if (n.kids.length === 1 && ['blocked 1', 'Waiting for you', 'OPS: Choose', 'Repository', 'Folder', 'Board', 'Discord channel', 'Read at', 'Spec', 'Usage', 'Edit channel', 'Bring to this machine', 'Move to another machine'].includes(n.kids[0])) labels.push(n.kids[0])
      })
      return labels
    }
    const common = ['blocked 1', 'Waiting for you', 'OPS: Choose', 'Repository', 'Folder', 'Board']
    await openProject('widgets')
    assert.deepEqual(parts('widgets'), [...common, 'Discord channel', 'Usage', 'Edit channel', 'Move to another machine'])
    await click('Back to projects'); await openProject('gadgets')
    assert.deepEqual(parts('gadgets'), [...common, 'Read at', 'Bring to this machine'])
    await click('Back to projects'); await openProject('zed')
    assert.deepEqual(parts('zed'), ['Repository', 'Folder', 'Board', 'Spec', 'Usage', 'Edit channel', 'Move to another machine'])
  }

  // ---- the table: each row for each source ----
  async function checkBoard(read, state = '') {
    assert.equal(textOf(projectButton('gadgets')).trim(), `gadgets Runs on lab ${read ? '' : 'Last known: '}blocked 1`)
    await openProject('gadgets')
    assert.equal(row(), `Runs on lab blocked 1 ${state}Waiting for you OPS: Choose blocked · age unknown Project details Repository github acme/gadgets Folder /src/gadgets Board if-gadgets ${read ? `Read at ${read} ` : ''}PM digest What is still here Bring to this machine`)
    await click('Back to projects')
  }
  const lost = new Error('It broke.')
  const sources = {
    list: { path: LIST, error: 'It broke.', has: n => pageText().includes('todo ' + n),
      fail: async h => { await fail(h, LIST, lost); await fail(h, QUICK, lost) } },
    machines: { path: MACHINES, name: 'Machines: ', error: 'It broke.', has: () => hasButton('Move to another machine') },
    'channel names': { path: NAMES, name: 'Channel names: ', error: 'It broke.',
      has: n => pageText().includes('#room-' + n) },
    board: { path: BOARD, error: 'lab did not answer: offline', has: n => row().includes('blocked ' + n),
      fail: h => reply(h, BOARD, { ok: false, error: 'offline', counts: null, cards: [], fetchedAt: said() }) },
    'board, no answer of the backend': { path: BOARD, error: 'lab did not answer: It broke.', has: n => row().includes('blocked ' + n) },
    digest: { path: DIGEST, error: 'PM digest: gh failed: boom', has: n => digestText().includes('Digest ' + n),
      fail: h => fail(h, DIGEST, new Error('502: {"detail":"projects.py: no digest: gh failed: boom"}')) }
  }
  out.scenarios.sources = []
  for (const [name, { path, name: label = '', error, has, fail: broken = h => fail(h, path, lost) }] of Object.entries(sources)) {
    const h = await open([path], {}, path === DIGEST)
    const seen = []
    // The text of the state alone, without the answer and without `Read at`.
    const prefix = label || (path === BOARD ? 'Board gadgets: ' : path === DIGEST ? 'PM digest gadgets: ' : 'Projects: ')
    const is = async (number, text, answer) => {
      assert.equal(head(), text, name + ', row ' + number)
      if ([BOARD, DIGEST].includes(path) || (path === LIST && answer !== null)) {
        await visitProject(path === LIST ? 'widgets' : 'gadgets', () => {
          const unavailable = path === DIGEST ? 'PM digest unavailable.' : 'Board unavailable.'
          const states = ['', 'loading…', unavailable, '', 'Updating', `Offline. Last checked ${number === 5 ? first : ''}.`]
          const status = findAll('div', n => n.props['data-ifp-read'])
          assert.deepEqual(status.map(n => flat(textOf(n))), number === 3 ? [] : [states[number] + ([2, 5].includes(number) ? ` Retry Reasons ${error}` : '')])
          if ([2, 5].includes(number)) assert.deepEqual(sourceReasons(), [error])
        })
      }
      const project = path === DIGEST ? 'gadgets' : [MACHINES, NAMES].includes(path) ? 'widgets' : null
      if (project) await openProject(project)
      for (const n of [1, 2]) if (path !== MACHINES || answer === null) assert.equal(has(n), n === answer, `${name}, row ${number}, answer ${n}`)
      if (path === MACHINES && answer !== null) assert.ok(has())
      if (project) await click('Back to projects')
      seen.push(number)
    }
    const calls = () => h.calls.filter(c => c.path === path).length
    await is(1, prefix + 'loading…', null)
    const offline = 'No answer: ' + prefix.slice(0, -2) + '.'
    await broken(h); await is(2, offline + ' Retry', null)
    assert.deepEqual(sourceReasons(), [error])
    const from = calls(), retry = button('Retry').props.onClick
    retry(); retry(); render(); await settle()
    assert.equal(calls(), from + 1, 'a read that runs is not started a second time')
    await is(1, prefix + 'loading…', null)
    const first = localMinute()
    await serve(h, 1); await is(3, '', 1)
    if (path === BOARD) await checkBoard(first)
    time += 40000; await click('Refresh'); await serve(h, 1, [path])
    await is(4, 'Updating', 1)
    if (path === BOARD) await checkBoard(first, 'Updating ')
    time += 1000; await broken(h); await is(5, `${offline} Last checked ${first}. Retry`, 1)
    if (path === BOARD) await checkBoard('', `Offline. Last checked ${first}. Retry Reasons ${error} `)
    assert.deepEqual(sourceReasons(), [error])
    await click('Retry'); await is(4, 'Updating', 1)
    await serve(h, 2); await is(3, '', 2)
    out.scenarios.sources.push([name, seen])
  }

  {
    // The list with the counts fails, and the one without them works. A count that the page knows stays, and no unknown one is a 0.
    const h = await open([LIST]), added = w('fresh', 'acme')
    const text = 'Card counts could not be read: It broke.', quick = { [QUICK]: { projects: [{ ...local(0), cards: undefined }, remote, added] } }
    await fail(h, LIST, lost); await serve(h, 1, [], quick)
    assert.equal(head(), 'No answer: Projects. Retry'); assert.deepEqual(sourceReasons(), [text])
    assert.ok(pageText().includes('widgets') && pageText().includes('unavailable') && !pageText().includes('todo'))
    await openProject('widgets')
    assert.deepEqual(findAll('div', n => n.props['data-ifp-read']).map(n => flat(textOf(n))), [`Board unavailable. Retry Reasons ${text}`])
    await click('Retry'); await serve(h, 3); await click('Back to projects'); assert.ok(pageText().includes('todo 3')); const checked = localMinute()
    time += 1000; await click('Refresh'); await serve(h, 3, [LIST]); await fail(h, LIST, lost); await serve(h, 3, [], quick)
    assert.equal(head(), `No answer: Projects. Last checked ${checked}. Retry`); assert.deepEqual(sourceReasons(), [text])
    assert.ok(pageText().includes('todo 3') && pageText().includes('fresh') && pageText().includes('unavailable'))
    assert.ok(!pageText().includes('todo 0'))
  }

  {
    // A repository without a digest is an answer, too.
    const h = await open([], { [DIGEST]: { slug: 'gadgets', digest: null } })
    assert.deepEqual(since(h, 0).filter(p => p === DIGEST), [], 'a closed digest is not read')
    await openProject('gadgets'); await toggle(true); await serve(h, 1, [], { [DIGEST]: { slug: 'gadgets', digest: null } })
    assert.equal(digestText(), 'PM digest This repository has no PM digest.')
    await click('Back to projects')
    time += 1000; let from = h.calls.length; await click('Refresh'); assert.ok(since(h, from).includes(DIGEST), 'open: Refresh reads it')
    await serve(h); await visitProject('gadgets', () => toggle(false))
    from = h.calls.length; await click('Refresh'); assert.ok(!since(h, from).includes(DIGEST), 'closed: Refresh does not')
  }

  {
    const h = await open()
    await click('Refresh'); await serve(h, 1, ['/settings'])
    assert.deepEqual(h.calls.filter(c => !c.done).map(c => c.path), ['/settings'])
    assert.equal(head(), '', 'a settings read alone shows no Updating')
    await serve(h)
  }

  // ---- a failed read of the machines and of the names: Refresh tries both again ----
  {
    const h = await open([MACHINES, NAMES])
    await fail(h, MACHINES, lost); await fail(h, NAMES, lost)
    assert.equal(head(), 'No answer: Machines, Channel names. Retry')
    const from = h.calls.length; await click('Refresh')
    assert.deepEqual(since(h, from).filter(p => [MACHINES, NAMES].includes(p)), [NAMES, MACHINES])
    await serve(h, 1, [NAMES]); const oldest = localMinute()
    time += 5000; await serve(h); assert.equal(head(), '')
    time += 40000; await click('Refresh'); await serve(h, 1, [NAMES, BOARD])
    assert.equal(head(), 'Updating')
    await fail(h, NAMES, lost); await fail(h, BOARD, lost)
    assert.equal(head(), `No answer: Channel names, Board gadgets. Last checked ${oldest}. Retry`)
    assert.deepEqual(sourceReasons(), ['It broke.', 'lab did not answer: It broke.'])
    assert.ok(pageText().includes(head() + ' Reasons Channel names: It broke. Board gadgets: lab did not answer: It broke. Refresh Add project'))
    const start = h.calls.length
    button('Retry', 1).props.onClick(); render(); await settle()
    assert.deepEqual(since(h, start), [NAMES, BOARD])
    await serve(h); assert.equal(head(), '')
  }

  // The summary needs the board even when its row is on another tab.
  {
    const road = idea('road', 'acme', { name: 'Road' })
    const h = await open([LIST, '/ideas'], {}, false)
    await click('Clients')
    const from = h.calls.length
    await serve(h, 1, [], { '/ideas': { ideas: [road] }, '/ideas/road': { idea: road, process: { openQuestions: 1, action: 'answer' } } })
    assert.deepEqual(since(h, from).filter(p => [BOARD, OWNS, DIGEST].includes(p)), [BOARD])
    assert.equal(needs(), 'Needs you (1) Road: 1 question Idea Answer')
    time += 29000
    await click('Projects'); await serve(h)
    const reads = () => h.calls.slice(from).map(c => c.path).filter(p => [BOARD, '/ideas/road'].includes(p)).sort()
    assert.deepEqual(reads(), ['/ideas/road', BOARD])
    time += 1000
    const start = h.calls.length
    await click('Clients')
    assert.deepEqual(since(h, start), [BOARD])
    assert.deepEqual(reads(), ['/ideas/road', '/ideas/road', BOARD, BOARD])
    await serve(h)
  }

  // ---- the 30 seconds ----
  {
    const h = await open([], {}, true)
    const back = async ms => { const from = h.calls.length; await click('Clients'); time += ms; await click('Projects'); return from }
    assert.deepEqual(since(h, await back(29000)), [], '29 seconds')
    let from = await back(2000); await serve(h, 2)
    assert.deepEqual(since(h, from), every, '31 seconds')
    from = h.calls.length; await click('Refresh'); await serve(h, 3)
    assert.deepEqual(since(h, from), every, 'Refresh reads each source')
    // Each source has its own time: the board answers 20 seconds after the others.
    await click('Refresh'); await serve(h, 3, [BOARD]); time += 20000; await serve(h, 3)
    from = await back(11000); await serve(h, 3)
    assert.deepEqual(since(h, from), every.filter(p => p !== BOARD))
    // A read that runs is not started a second time by a return to the tab.
    time += 31000; await back(0); from = await back(31000)
    assert.deepEqual(since(h, from), [])
  }
  {
    // While a move runs, each return asks the machines for the owners. The three seconds of 12.92 read the move.
    const running = { [MOVES[0]]: { slug: 'widgets', from: 'local', to: 'lab', state: 'running', step: 'push', message: null, result: null } }
    const title = 'Decide' + 'x'.repeat(70)
    const here = { ...local(1), openCards: [{ ...card, parked: 'WILL', title: 'WILL: ' + title }] }
    const h = await open([], { ...running, [LIST]: { projects: [here, remote] } })
    assert.equal(needs(), `Needs you (1) ${title} widgets on this machine A move of this project runs.`)
    const [question] = findAll('div', n => n.kids.some(k => textOf(k) === 'A move of this project runs.'))
    assert.equal(question.props.style.gridTemplateColumns, 'minmax(0, 1fr)')
    const refresh = button('Refresh')
    const [actions] = findAll('div', n => n.kids.includes(refresh))
    assert.deepEqual(actions.kids.map(textOf), ['Refresh', 'Add project'])
    await openProject('widgets')
    const details = ['Repository', 'Folder', 'Board', 'Discord channel']
    const hidden = findAll('div', n => n.props.style?.display === 'none').map(textOf).join(' ')
    const widgets = textOf(findAll('div', n => n.props['data-ifp-row'] === 'widgets')[0])
    assert.deepEqual(details.filter(label => hidden.includes(label) || !widgets.includes(label)), [])
    await click('Back to projects')
    await click('Clients'); time += 1000; const from = h.calls.length; await click('Projects')
    assert.deepEqual(since(h, from), [OWNS])
    const [poll] = h.polls
    h.polls.delete(poll); poll(); await settle()
    await serve(h, 2, [], { [LIST]: { projects: [here, remote] },
      [MOVES[0]]: { ...running[MOVES[0]], state: 'failed', at: said(), message: 'Stopped.' } })
    assert.equal(needs(), `Needs you (1) ${title} widgets on this machine Answer`)
  }

  // 12.100: late answers and a move. Each case mounts its own page, so one failure does not hide the next one.
  {
    const late = {}
    for (const [note, moved] of [['the focus stays on Answer', false], ['the operator moves the focus to Back', true]]) {
      late['a late card, and ' + note] = async () => {
        const h = await open([], { [BOARD]: { ...answerOf(BOARD, 1, {}), cards: [{ ...card, parked: 'WILL', title: 'WILL: Check' }] } })
        rt.focus = button('Answer').path; await click('Answer')
        rt.revealed = null
        if (moved) rt.focus = button('Back to projects').path
        await reply(h, show, { body: 'Check?', comments: [] })
        assert.ok(has(field)); assert.equal(focused(), moved ? button('Back to projects') : byId(field))
        assert.deepEqual(rt.revealed, moved ? null : { path: byId(field).path, options: { block: 'nearest' } })
        // The page does not come back to that card later.
        rt.focus = button('Back to projects').path; await type(field, 'Yes'); await settle(); assert.equal(focused(), button('Back to projects'))
        await click('Back to projects'); await click('Answer')
        assert.equal(val(field), 'Yes'); assert.equal(focused(), byId(field))
        assert.deepEqual(rt.revealed, { path: byId(field).path, options: { block: 'nearest' } })
      }
    }
    late['the oldest time is the oldest one that the page shows'] = async () => {
      time = Date.parse('2026-12-28T04:59:57Z')
      const h = await open([NAMES, BOARD]), read = '2026-12-27 23:59', slow = answerOf(BOARD, 1, {})
      time += 5000; await serve(h, 1, [BOARD])
      time += 5000; await reply(h, BOARD, slow); await visitProject('gadgets', () => assert.ok(row().includes('Read at ' + read)))
      time += 40000; await click('Refresh'); await serve(h, 1, [NAMES, BOARD])
      await fail(h, NAMES, lost); await fail(h, BOARD, lost)
      assert.equal(head(), `No answer: Channel names, Board gadgets. Last checked ${read}. Retry`)
    }
    late['a move leaves the note, the error and the state of the usage'] = async () => {
      const USAGE = '/projects/widgets/usage', LOADING = 'Loading usage. This can take up to a minute.'
      const NOTE = 'Channel changed.'
      const running = { [MOVES[0]]: { slug: 'widgets', from: 'local', to: 'lab', state: 'running', step: 'push', message: null, result: null } }
      const h = await open()
      const texts = () => { const all = flat(textOf(findAll('div', n => n.props['data-ifp-row'] === 'widgets')[0])); return [LOADING, NOTE, 'It broke.'].map(text => all.split(text).length - 1) }
      await openProject('widgets'); await click('Edit channel'); await serve(h); await click('Unbind the channel'); await reply(h, '/projects/widgets', { project: local(1) }); await serve(h)
      await click('Usage'); assert.deepEqual(texts(), [1, 1, 0])
      await click('Back to projects'); await click('Refresh'); await openProject('widgets'); await serve(h, 1, [USAGE], running)
      assert.ok(!hasButton('Usage') && !hasButton('Edit channel')); assert.deepEqual(texts(), [1, 1, 0], 'during the move')
      await fail(h, USAGE, lost); assert.deepEqual(texts(), [0, 1, 1], 'an error during the move')
      const [poll] = h.polls; h.polls.delete(poll); poll(); await settle(); await serve(h)
      assert.ok(hasButton('Usage')); assert.deepEqual(texts(), [0, 1, 1], 'after the move')
    }
    // An idea: `before` is its state before the write, and `after` the one after it.
    const road = idea('road', 'acme', { name: 'Road' }), ROAD = '/ideas/road'
    const before = { idea: road, process: { stage: 'clarifications', action: 'answer', openQuestions: 1 } }
    const after = { idea: road, process: { stage: 'idea', action: 'wait', openQuestions: 0 } }
    const reads = h => h.calls.filter(c => c.path === ROAD)
    const ASKS = 'Needs you (1) Road: 1 question Idea Answer', NOTHING = 'Needs you (0) Nothing needs you.'
    const restart = async () => { await click('Restart the room'); await click('Confirm restart') }
    const finish = async (call, value) => { call.done = true; call.resolve(value); await settle() }
    const refuse = h => fail(h, ROAD + '/restart', new Error('504: {"detail":"projects.py did not finish in 200 seconds"}'))
    for (const oldFirst of [true, false]) {
      late['a write during the read of the summary, and the ' + (oldFirst ? 'old' : 'new') + ' answer comes first'] = async () => {
        const h = await open([ROAD], { '/ideas': { ideas: [road] } })
        await click('Ideas'); await click('Open'); assert.equal(reads(h).length, 1, 'the view shares the read')
        await restart(); await reply(h, ROAD + '/restart', { stage: 'idea' })
        assert.equal(reads(h).length, 2, 'one new read')
        const [old, fresh] = reads(h)
        if (oldFirst) { await finish(old, before); assert.equal(needs(), 'Needs you (0) Asking the idea Road') }
        await finish(fresh, after); assert.equal(needs(), NOTHING)
        if (!oldFirst) await finish(old, before)
        assert.equal(needs(), NOTHING); assert.ok(pageText().includes('The team is working.'))
        assert.equal(reads(h).length, 2)
      }
    }
    late['a write that ends after its view is closed'] = async () => {
      const h = await open([], { '/ideas': { ideas: [road] }, [ROAD]: before }); assert.equal(needs(), ASKS)
      await click('Ideas'); await serve(h, 1, [], { [ROAD]: before }); await click('Answer 1 question'); await serve(h, 1, [ROAD + '/questions'], { [ROAD]: before })
      const from = reads(h).length
      await restart(); await click('All ideas'); assert.equal(reads(h).length, from + 1, 'the row reads')
      await reply(h, ROAD + '/restart', { stage: 'idea' })
      await finish(reads(h)[from], before); assert.equal(reads(h).length, from + 2, 'the row reads again')
      await finish(reads(h)[from + 1], after)
      assert.equal(needs(), NOTHING); assert.ok(flat(textOf(rowEl('road'))).includes('The team is working.'))
    }
    // A write without an answer can have worked.
    late['a write that fails during the read of the summary'] = async () => {
      const h = await open([ROAD], { '/ideas': { ideas: [road] } })
      await click('Ideas'); await click('Open'); await restart(); await refuse(h)
      assert.equal(reads(h).length, 2); await finish(reads(h)[0], before); await finish(reads(h)[1], after)
      assert.equal(needs(), NOTHING); assert.ok(pageText().includes('The team is working.')); assert.equal(reads(h).length, 2)
    }
    // Three reads run. The read after a write does not wait for them, and the limit holds for the others.
    late['a write while its idea waits for its turn'] = async () => {
      const ideas = [...['a', 'b', 'c'].map(name => idea(name, 'acme', { name })), road, idea('last', 'acme', { name: 'last' })]
      const held = ideas.map(i => '/ideas/' + i.slug), h = await open(held, { '/ideas': { ideas } })
      const asked = () => h.calls.filter(c => held.includes(c.path)).map(c => c.path)
      assert.deepEqual(asked(), held.slice(0, 3))
      await click('Ideas'); await click('Open', 3); await restart(); await reply(h, ROAD + '/restart', { stage: 'idea' })
      assert.deepEqual(asked(), held.slice(0, 4))
      await finish(reads(h)[0], after); assert.ok(pageText().includes('The team is working.')); assert.deepEqual(asked(), held.slice(0, 4))
      await reply(h, held[0], after); assert.deepEqual(asked(), held)
    }
    const failures = []
    for (const [name, run] of Object.entries(late)) {
      try { await run() } catch (error) { failures.push(name + ': ' + error.stack) }
    }
    assert.ok(!failures.length, failures.join('\n'))
  }

  // ---- what the operator typed ----
  const refreshList = async () => { await click('Back to projects'); await click('Refresh') }
  const refreshHere = async slug => { await refreshList(); await openProject(slug) }
  const answering = async (text = 'My answer') => {
    const h = await open()
    await openProject('gadgets')
    await click(card.title); await reply(h, show, { body: 'Body', comments: [] })
    if (text) await type(field, text)
    return h
  }
  const board = cards => ({ [BOARD]: { ...answerOf(BOARD, 4, {}), cards } })
  const alone = projects => ({ [LIST]: { projects } })
  {
    const h = await answering()
    await click('Back to projects'); await click('Add project'); await type('ifp-slug', 'half-typed')
    await visitProject('widgets', async () => { await click('Remove'); assert.ok(hasButton('Confirm remove')) })
    const kept = async note => {
      assert.equal(val('ifp-slug'), 'half-typed', note)
      await visitProject('widgets', () => assert.ok(hasButton('Confirm remove'), note))
      await visitProject('gadgets', () => assert.deepEqual([val(field), byId(field).props.readOnly, hasButton('Send answer')],
        ['My answer', undefined, true], note))
      assert.ok(!pageText().includes(GONE), note)
    }
    await click('Refresh'); await kept('while the page reads')
    await serve(h, 2); await kept('after the new answers')
    await click('Refresh'); await fail(h, BOARD, lost); await serve(h, 2); await kept('after a failed read')
    await click('Clients'); time += 31000; await click('Projects'); await serve(h, 5); await kept('after a return to the tab')
    // A move of another window hides the answer, and does not remove it.
    const move = { slug: 'gadgets', from: 'lab', to: 'local', state: 'running', step: 'push', message: null, result: null }
    await click('Refresh'); await serve(h, 5, [], { [MOVES[1]]: move }); await visitProject('gadgets', () => assert.ok(!has(field)))
    const [poll] = h.polls; h.polls.delete(poll); poll(); await settle(); await serve(h, 5); await kept('after the move')
  }
  for (const [note, gone] of [['the card is done', board([])], ['the project runs here now', alone([local(4), { ...remote, owner: 'local' }])],
    ['the project is not in the registry', alone([local(4)])]]) {
    const h = await answering()
    const removed = note === 'the project is not in the registry'
    await refreshList(); await serve(h, 4, [], gone)
    if (!removed) await openProject('gadgets')
    const there = () => [pageText().includes(GONE), has(field) && val(field), has(field) && byId(field).props.readOnly, hasButton('Send answer')]
    assert.deepEqual(there(), [true, 'My answer', true, false], note)
    if (removed) await click('Refresh'); else await refreshHere('gadgets')
    await serve(h, 4, [], gone); assert.deepEqual(there(), [true, 'My answer', true, false], note + ', and the text stays')
    await click('Close'); assert.deepEqual(there(), [false, false, false, false], note + ', until Close')
  }
  {
    // An open card without a text says it, too. A closed one without a text says nothing.
    const h = await answering(''); await refreshHere('gadgets'); await serve(h, 4, [], board([])); assert.ok(pageText().includes(GONE) && !has(field))
    const closed = await answering(''); await click(card.title); await refreshHere('gadgets'); await serve(closed, 4, [], board([])); assert.ok(!pageText().includes(GONE))
  }

  {
    // The rows, the notices and the cards around a form change in number. React names a child without a key by its position.
    const spec = '/projects/alpha/spec', page = spec + '/page?path=spec.html'
    const alpha = { ...w('alpha', 'acme'), state: { exists: true, configured: true, spec: true, openCards: null }, cards: { todo: 1 } }
    const beta = owner => ({ ...w('beta', 'acme', { owner }), cards: null })
    const others = { [spec]: SPEC, [page]: { path: 'spec.html', html: '<p>x</p>', warnings: [] } }
    const lists = (...projects) => ({ ...others, ...alone(projects) })
    const h = await open([], lists(alpha, beta('local')))
    await openProject('alpha')
    const comment = 'ifp-spec-project-key-alpha-text'
    await click('Spec'); await serve(h, 1, [], lists(alpha, beta('local'))); await type(comment, 'My comment')
    await refreshHere('alpha'); await serve(h, 1, [], lists(alpha, beta('lab')))
    assert.equal(val(comment), 'My comment', 'another project of the client moved')
    // The project itself moves. Its comment form is not there any more, and the text is.
    const moved = lists({ ...alpha, owner: 'lab' }, beta('lab')), id = 'ifp-answer-alpha-spec'
    await refreshHere('alpha'); await serve(h, 1, [], moved)
    assert.deepEqual([val(id), byId(id).props.readOnly, has(comment), pageText().includes(GONE)], ['My comment', true, false, false])
    assert.ok(pageText().includes('Comment on the spec of alpha This project runs on lab. Add comments there. Comment Close'))
    await refreshHere('alpha'); await serve(h, 1, [], moved); assert.equal(val(id), 'My comment')
    await click('Close'); assert.ok(!has(id))

    // A text that was sent, or that the operator closed, is not kept.
    for (const end of [async g => { await click('Add comment'); await reply(g, spec + '/comments', { comment: { ...SPEC.comments[0], id: 'c-new' }, open: 1 }) },
      async () => { await click('Close') }]) {
      const g = await open([], lists(alpha))
      await openProject('alpha')
      await click('Spec'); await serve(g, 1, [], lists(alpha)); await type(comment, 'My comment'); render(); await end(g)
      await refreshHere('alpha'); await serve(g, 1, [], lists({ ...alpha, owner: 'lab' })); assert.ok(!has(id))
    }
  }
  {
    const notice = JSON.parse(process.argv[3])[1] // the notice on the restart
    const h = await open([], { '/version': notice })
    await click('Add project'); await type('ifp-slug', 'half-typed')
    const notices = () => findAll('div', n => n.props.role === 'status').length
    const before = notices(); assert.ok(before)
    await click('Refresh'); await fail(h, '/version', lost); await serve(h); assert.ok(notices() < before)
    assert.equal(val('ifp-slug'), 'half-typed', 'a notice went away')
    // A client gets one more project while its form is open.
    await click('Clients'); await click('Edit', 0); await type('ifp-c-name-acme', 'New name')
    await click('Projects'); await click('Refresh'); await serve(h, 1, [], { '/clients/full': { clients: [{ ...CLIENTS[0], projects: 3 }] } })
    await click('Clients'); assert.ok(pageText().includes('3 projects')); assert.equal(val('ifp-c-name-acme'), 'New name')
    await click('Cancel'); await click('Edit', 0); assert.equal(val('ifp-c-name-acme'), 'Acme Corp')
  }
  {
    // One more card on the other machine. The open Spec view stays the same one, so it does not read the spec again.
    const lists = { ...alone([local(1), { ...remote, state: { exists: true, configured: true, spec: true, openCards: null } }]),
      [showPath]: SPEC, [pagePath('spec.html')]: { path: 'spec.html', html: '<p>x</p>', warnings: [] } }
    const h = await open([], lists); await openProject('gadgets'); await click('Spec'); await serve(h, 1, [], lists)
    const reads = () => h.calls.filter(c => c.path === showPath).length
    assert.equal(reads(), 1); await refreshHere('gadgets')
    await serve(h, 4, [], { ...lists, ...board([card, { ...card, id: 't_2', title: 'Build', parked: null, status: 'running' }]) })
    assert.ok(pageText().includes('Build')); assert.equal(reads(), 1)
  }
  {
    // The channel form and the question on a remove belong to a row of this machine. The project gets another owner while they are open.
    const path = '/projects/widgets', other = alone([{ ...local(1), owner: 'lab' }, remote]), typed = '700000000000000007', id = 'ifp-answer-widgets-channel'
    const input = () => findAll('input', n => n.props.placeholder === 'channel id')[0]
    const writes = h => h.calls.filter(c => c.options.method !== 'GET').map(c => [c.options.method, c.path])
    const gone = () => findAll('div', n => n.kids.length > 1 && /^(Channel of|Remove) widgets$/.test(textOf(n.kids[0]))).map(n => flat(textOf(n)))
    const CHANNEL_GONE = 'Channel of widgets This project runs on lab. Change its channel there.', NOT_THERE = 'This project is not in the registry any more.'
    const editing = async (text = typed) => {
      const h = await open(); await openProject('widgets'); await click('Edit channel'); await fail(h, NAMES, lost); await serve(h)
      if (text) { input().props.onChange({ target: { value: text } }); render() }
      return h
    }
    // The registry loses the open project. Closing the notice keeps the draft.
    const loss = await open()
    await click('Refresh'); await openProject('widgets'); await click('Edit channel')
    await fail(loss, NAMES, lost); await fail(loss, NAMES, lost)
    input().props.onChange({ target: { value: typed } }); render()
    await serve(loss, 2, [], alone([remote]))
    assert.ok(projectButton('gadgets') && !hasButton('Back to projects'))
    assert.equal(textOf(focused()), 'Projects')
    const notice = 'Project widgets is not in the registry any more.'
    assert.ok(findAll('div', n => n.props.role === 'status' && flat(textOf(n)) === notice + ' Close').length)
    await click('Close'); assert.ok(!pageText().includes(notice)); assert.equal(val(id), typed)
    await click('Refresh'); await serve(loss, 2)
    assert.ok(projectButton('widgets'), 'The project does not open again by itself.')
    const h = await editing()
    const refreshWidgets = async () => refreshHere('widgets')
    await refreshWidgets(); await serve(h, 2); assert.equal(input().props.value, typed, 'the project is still here')
    await refreshWidgets(); await serve(h, 2, [], other)
    for (const note of ['the owner changed', 'and the text stays']) {
      assert.deepEqual([gone(), val(id), byId(id).props.readOnly, !!input(), hasButton('Use this id')], [[CHANNEL_GONE + ' Channel id Close'], typed, true, false, false], note)
      await refreshWidgets(); await serve(h, 2, [], other)
    }
    // The project comes back, and its form is there again. The host names its channels now, and the text is none of them.
    await refreshWidgets(); await serve(h, 2)
    assert.deepEqual(gone(), []); assert.ok(hasButton('Cancel') && !hasButton('Edit channel') && buttonDisabled('Use this channel'))
    await refreshWidgets(); await serve(h, 2, [], other); assert.equal(val(id), typed)
    await click('Close'); assert.ok(!has(id)); assert.deepEqual(gone(), [])
    await refreshWidgets(); await serve(h, 2); assert.ok(hasButton('Edit channel'), 'after Close the form is not there again')
    assert.deepEqual(writes(h), [], 'nothing is sent')

    // A channel of the list, a form without a text, and a project that is not in the registry.
    const picked = await open(); await openProject('widgets'); await click('Edit channel'); await serve(picked)
    findAll('select', n => n.kids.some(k => textOf(k).startsWith('#room-')))[0].props.onChange({ target: { value: '600000000000000002' } }); render()
    await refreshWidgets(); await serve(picked, 2, [], other); assert.deepEqual([gone(), val(id)], [[CHANNEL_GONE + ' Channel id Close'], '600000000000000002'])
    const empty = await editing(''); await refreshWidgets(); await serve(empty, 2, [], other); assert.deepEqual([gone(), has(id)], [[CHANNEL_GONE + ' Close'], false])
    const removed = await editing(); await refreshList(); await serve(removed, 2, [], alone([remote]))
    assert.deepEqual([gone(), val(id)], [[`Channel of widgets ${NOT_THERE} Channel id Close`], typed])
    const cancelled = await editing(); await click('Cancel'); await refreshWidgets(); await serve(cancelled, 2, [], other); assert.deepEqual(gone(), [])

    // The question on a remove.
    const asks = await open(); await openProject('widgets'); await click('Remove'); await refreshWidgets(); await serve(asks, 2, [], other)
    assert.deepEqual([gone(), hasButton('Confirm remove')], [['Remove widgets This project runs on lab. Remove it there. Close'], false])
    await click('Close'); assert.deepEqual(gone(), []); assert.deepEqual(writes(asks), [])

    // A request on its way: its form is not gone because of it. After a failure the text is there.
    for (const works of [true, false]) {
      const s = await editing(); await click('Use this id'); assert.deepEqual(writes(s), [['PATCH', path]])
      await refreshWidgets(); await serve(s, 2, [], other); assert.deepEqual(gone(), [], 'the answer is not there yet')
      if (works) await reply(s, path, { project: local(1) }); else await fail(s, path, lost)
      await serve(s, 2, [], other); assert.deepEqual(gone(), works ? [] : [CHANNEL_GONE + ' Channel id Close'])
      const r = await open(); await openProject('widgets'); await click('Remove'); await click('Confirm remove'); await refreshList(); await serve(r, 2, [], alone([remote])); assert.deepEqual(gone(), [])
      const [call] = r.calls.filter(c => !c.done && c.options.method === 'DELETE')
      if (works) call.resolve({}); else call.reject(lost)
      await settle(); await serve(r, 2, [], alone([remote])); assert.deepEqual(gone(), works ? [] : [`Remove widgets ${NOT_THERE} Close`])
    }
  }
  {
    // Another project has the slug now (12.106). No kept answer of the old project is on its row.
    const h = await open([], {}, true); await visitProject('gadgets', () => assert.ok(row().includes('blocked 1') && digestText().includes('Digest 1')))
    const swapped = alone([{ ...local(1), key: 'another' }, { ...remote, key: 'another' }])
    await click('Refresh'); await serve(h, 2, [BOARD, DIGEST], swapped)
    assert.equal(textOf(projectButton('gadgets')).trim(), 'gadgets Runs on lab loading… No confirmed owner.')
    await openProject('gadgets')
    assert.equal(row(), 'Runs on lab loading… lab does not count as owner now, and no machine that answered does. No PM works on this project. To name this machine, run here: projects.py set --slug gadgets --owner local Project details Repository github acme/gadgets Folder /src/gadgets Board if-gadgets PM digest loading… What is still here')
    await click('Back to projects')
    assert.equal(head(), 'Board gadgets: loading… PM digest gadgets: loading…')
    await serve(h, 3, [], swapped); await visitProject('gadgets', () => assert.ok(row().includes('blocked 3') && digestText().includes('Digest 3')))
    await click('Refresh'); await serve(h, 3, [LIST], swapped); await fail(h, LIST, lost)
    await serve(h, 3, [], { [QUICK]: { projects: [{ ...local(0), cards: undefined, key: 'a third one' }, remote] } })
    assert.ok(pageText().includes('unavailable') && !pageText().includes('todo 1'), 'the counts are of the old project')
  }

  // ---- one rule for each open form: the draft is outside of the row, and it belongs to one project ----
  {
    const SENDING = 'Sending…', SENT = 'Answer sent to lab.', ANOTHER = 'This is another project now, so nothing changed here.'
    const writes = h => h.calls.filter(c => c.options.method !== 'GET').map(c => [c.options.method, c.path, c.options.body ?? null])
    // `Refresh` takes the row away and brings it back, while the request that began before still runs.
    const awayAndBack = async (slug, h, away, back = {}) => {
      await refreshList(); await serve(h, 2, [], away)
      let between = pageText()
      if (projectButton(slug)) await visitProject(slug, () => { between += pageText() })
      await click('Refresh'); await serve(h, 3, [], back)
      await openProject(slug)
      return between
    }

    // An answer. The card goes away, or its whole project does.
    const shown = () => [val(field), pageText().includes(SENDING), buttonDisabled('Send answer')]
    for (const [note, away] of [['the card', board([])], ['the project', alone([local(2)])]]) {
      for (const works of [true, false]) {
        const h = await answering('Text A'); await click('Send answer')
        assert.deepEqual(shown(), ['Text A', true, true], note)
        const between = await awayAndBack('gadgets', h, away)
        assert.ok(!between.includes(card.title) && !between.includes(GONE), note + ' is away')
        assert.deepEqual(shown(), ['Text A', true, true], note + ' is back with its draft and its state')
        assert.ok(!byId(field).props.disabled); await type(field, 'Text B')
        button('Send answer').props.onClick(); render(); await settle()
        assert.deepEqual(writes(h), [['POST', show + '/answer', { text: 'Text A' }]], 'no second send while the first one runs')
        if (works) {
          await reply(h, show + '/answer', { card: 't_1' }); await serve(h, 4, [], board([]))
          assert.deepEqual([val(field), byId(field).props.readOnly, pageText().includes(SENT), pageText().includes(GONE), pageText().includes(SENDING)],
            ['Text B', true, true, true, false], note + ': the end of A leaves B')
        } else {
          await fail(h, show + '/answer', lost); await serve(h, 4)
          assert.deepEqual([...shown(), pageText().includes('It broke.'), pageText().includes(SENT)], ['Text B', false, false, true, false], note)
          await click('Send answer'); assert.deepEqual(writes(h)[1], ['POST', show + '/answer', { text: 'Text B' }])
        }
      }
      // The same text: it goes away. The row says that it was sent, also when it was away at that moment.
      const same = await answering('Text A'); await click('Send answer'); await refreshList(); await serve(same, 2, [], away)
      await click('Refresh'); await reply(same, show + '/answer', { card: 't_1' }); await serve(same, 4, [], board([]))
      await openProject('gadgets')
      assert.deepEqual([has(field), pageText().includes(SENT), pageText().includes(GONE)], [false, true, false], note)
      await refreshHere('gadgets'); await serve(same, 4, [], board([])); assert.ok(!pageText().includes(SENT))
    }
    const emptied = await answering('Text A'); await click('Send answer'); await type(field, '')
    await reply(emptied, show + '/answer', { card: 't_1' }); await serve(emptied, 4, [], board([])); assert.ok(!pageText().includes(GONE))

    // The channel.
    const path = '/projects/widgets', A = '700000000000000007', B = '700000000000000008', away = alone([remote])
    const CHANGED = 'Channel changed.'
    const input = () => findAll('input', n => n.props.placeholder === 'channel id')[0]
    const typeId = text => { input().props.onChange({ target: { value: text } }); render() }
    const editing = async text => {
      const h = await open(); await openProject('widgets'); await click('Edit channel'); await fail(h, NAMES, lost); await serve(h); if (text) typeId(text)
      return h
    }
    // The form reads the channels when it comes back. That read fails, so the typed id is shown.
    const channelBack = async h => {
      await refreshList(); await serve(h, 2, [], away); assert.ok(!pageText().includes('Channel of widgets'))
      await click('Refresh'); await serve(h, 3, [NAMES]); while (pending(h, NAMES)) await fail(h, NAMES, lost)
      await openProject('widgets')
    }
    for (const works of [true, false]) {
      const h = await editing(A); await click('Use this id'); await channelBack(h)
      assert.deepEqual([input().props.value, pageText().includes(SENDING), buttonDisabled('Use this id'), buttonDisabled('Cancel')], [A, true, true, true])
      typeId(B); button('Use this id').props.onClick(); render(); await settle()
      assert.deepEqual(writes(h), [['PATCH', path, { discordChannel: A }]])
      if (works) await reply(h, path, { project: local(1) }); else await fail(h, path, lost)
      assert.deepEqual([input().props.value, pageText().includes(CHANGED), pageText().includes(SENDING), buttonDisabled('Use this id')], [B, works, false, false])
      if (!works) assert.equal(textOf(findAll('div', n => n.props.role === 'alert').at(-1)), 'It broke.')
      await serve(h, 3); await refreshList(); await serve(h, 3, [], away); assert.equal(val('ifp-answer-widgets-channel'), B)
    }
    const sameId = await editing(A); await click('Use this id'); await channelBack(sameId)
    await reply(sameId, path, { project: local(1) }); await serve(sameId); assert.ok(hasButton('Edit channel') && pageText().includes(CHANGED))

    // The question on a remove, with its check box.
    const box = () => findAll('input', n => n.props.type === 'checkbox')[0]
    const r = await open(); await openProject('widgets'); await click('Remove'); box().props.onChange({ target: { checked: true } }); render()
    await awayAndBack('widgets', r, away); assert.ok(box().props.checked, 'the choice is a part of the draft')
    await click('Confirm remove'); await awayAndBack('widgets', r, away)
    assert.deepEqual([box().props.checked, buttonDisabled('Confirm remove'), pageText().includes(SENDING)], [true, true, true])
    button('Confirm remove').props.onClick(); render(); await settle()
    assert.deepEqual(writes(r), [['DELETE', path + '?archive_board=true', null]])
    await fail(r, path + '?archive_board=true', lost); assert.ok(pageText().includes('It broke.') && !buttonDisabled('Confirm remove'))

    // The comment on a spec. Its view opens again with the row, and reads the comment that an older view sent.
    const spec = '/projects/alpha/spec', id = 'ifp-spec-project-key-alpha-text', SAVING = 'Saving the comment…'
    const alpha = { ...w('alpha', 'acme'), state: { exists: true, configured: true, spec: true, openCards: null }, cards: { todo: 1 } }
    const withSpec = { ...alone([alpha, remote]), [spec]: SPEC, [spec + '/page?path=spec.html']: { path: 'spec.html', html: '<p>x</p>', warnings: [] } }
    const commenting = async () => {
      const h = await open([], withSpec); await openProject('alpha'); await click('Spec'); await serve(h, 1, [], withSpec); await type(id, 'Text A')
      return h
    }
    for (const next of ['Text B', 'Text A']) {
      const h = await commenting(); await click('Add comment'); await awayAndBack('alpha', h, alone([remote]), withSpec)
      assert.deepEqual([val(id), pageText().includes(SAVING), buttonDisabled('Add comment')], ['Text A', true, true])
      await type(id, next); button('Add comment').props.onClick(); render(); await settle()
      assert.deepEqual(writes(h).map(c => c.slice(0, 2)), [['POST', spec + '/comments']])
      const added = { ...SPEC.comments[0], id: 'c-new', page: SPEC.pages[0].id, body: 'Sent as A' }
      await reply(h, spec + '/comments', { comment: added, open: 1 }); await serve(h, 1, [], { ...withSpec, [spec]: { ...SPEC, comments: [added] } })
      assert.deepEqual([val(id), pageText().includes('Sent as A'), pageText().includes(SAVING)], [next === 'Text A' ? '' : next, true, false])
    }
    {
      // `Close` during the request hides the view. After a failure the text and the reason are there again.
      const h = await commenting(); await click('Add comment'); await click('Close'); await fail(h, spec + '/comments', lost)
      await click('Spec'); await serve(h, 1, [], withSpec); assert.equal(val(id), 'Text A'); assert.ok(pageText().includes('It broke.'))
    }

    // Another project gets the slug while a form is open. Its row shows nothing of the form, and nothing is sent to it.
    const swapped = alone([{ ...local(1), key: 'another' }, { ...remote, key: 'another' }])
    const swap = async h => { await refreshList(); await serve(h, 2, [], swapped) }
    const alones = title => findAll('div', n => n.kids.length > 1 && textOf(n.kids[0]) === title).map(n => flat(textOf(n)))
    const c = await editing(A), use = button('Use this id').props.onClick, make = button('Create channel "widgets"').props.onClick
    await swap(c); assert.deepEqual(alones('Channel of widgets'), [`Channel of widgets ${ANOTHER} Channel id Close`])
    assert.equal(val('ifp-answer-widgets-channel'), A)
    await openProject('widgets'); assert.deepEqual([!!input(), hasButton('Edit channel')], [false, true])
    use(); make(); await settle(); assert.deepEqual(writes(c), [], 'a click from before sends nothing')
    await serve(c, 2, [], swapped); await click('Edit channel'); await fail(c, NAMES, lost); assert.equal(input().props.value, '', 'the form of the new project is empty')
    await click('Cancel'); await click('Back to projects'); await click('Close'); assert.deepEqual(alones('Channel of widgets'), [])

    const q = await open(); await openProject('widgets'); await click('Remove'); const confirm = button('Confirm remove').props.onClick
    await swap(q); assert.deepEqual(alones('Remove widgets'), [`Remove widgets ${ANOTHER} Close`])
    await openProject('widgets'); assert.deepEqual([hasButton('Confirm remove'), hasButton('Remove')], [false, true])
    confirm(); await settle(); assert.deepEqual(writes(q), [])

    // The slug goes to another project between the two requests of a new channel.
    const n = await editing(); await click('Create channel "widgets"'); await refreshList(); await serve(n, 2, [NAMES], swapped)
    n.calls.find(x => !x.done && x.options.method === 'POST').resolve({ channel: { id: B, name: 'widgets' }, created: { category: false, channel: true } }); await settle(); await serve(n, 2, [], swapped)
    assert.deepEqual(writes(n), [['POST', NAMES, { name: 'widgets', client: 'acme' }]])
    // The form has the new channel as its choice, and the card says that it exists (12.124).
    assert.deepEqual(alones('Channel of widgets'), ['Channel of widgets This is another project now. The channel widgets was created, and it is not linked yet. Channel id Close'])
    assert.equal(val('ifp-answer-widgets-channel'), B)

    // An answer and a comment belong to one project in the same way.
    const a = await answering('Text A'); await swap(a)
    assert.deepEqual([val(field), byId(field).props.readOnly, hasButton('Send answer'), pageText().includes(GONE)], ['Text A', true, false, true])
    const s = await commenting(); await refreshList(); await serve(s, 2, [], { ...withSpec, ...alone([{ ...alpha, key: 'another' }, remote]) })
    await visitProject('alpha', () => assert.equal(val('ifp-spec-project-another-text'), ''))
    assert.deepEqual(alones('Comment on the spec of alpha'), [`Comment on the spec of alpha ${ANOTHER} Comment Close`])
    assert.equal(val('ifp-answer-alpha-spec'), 'Text A')
  }

  // ---- a write never uses a kept answer ----
  {
    const h = await answering()
    await refreshHere('gadgets'); const [old] = h.calls.filter(c => !c.done && c.path === BOARD)
    await click('Send answer')
    const sent = h.calls.filter(c => c.options.method === 'POST').map(c => [c.path, c.options.body])
    assert.deepEqual(sent, [[show + '/answer', { text: 'My answer' }]], 'the backend asks the machine, and the page decides nothing')
    let from = h.calls.length
    await reply(h, show + '/answer', { card: 't_1' }); assert.deepEqual(since(h, from), [BOARD], 'the board is read again')
    old.resolve(answerOf(BOARD, 7, {})); await settle()
    assert.ok(!pageText().includes(card.title) && !pageText().includes('blocked 7'), 'the read from before the write counts nowhere')
    await serve(h, 4, [], board([])); assert.ok(pageText().includes('Answer sent to lab.') && !pageText().includes(GONE))
    // The kept board still shows a card that is done. The machine refuses the answer.
    const late = await answering()
    await click('Send answer'); await fail(late, show + '/answer', new Error('409: {"detail":"projects.py: card t_1 is done; it waits for no answer"}'))
    assert.ok(pageText().includes('card t_1 is done; it waits for no answer') && val(field) === 'My answer')
    await serve(late, 4, [], board([])); assert.ok(pageText().includes(GONE) && val(field) === 'My answer')
  }
  {
    // The owner: a fresh answer says that lab has the project. The page asks lab once more, and its new answer decides.
    const says = owned => ({ [OWNS]: { machine: 'lab', ok: true, projects: [{ slug: 'widgets', owned, key: 'key-widgets' }], error: null }, ...alone([local(1)]) })
    const h = await open([], says(true)); await openProject('widgets'); await click('It runs on lab')
    const from = h.calls.length; await click('Confirm')
    assert.deepEqual(h.calls.slice(from).map(c => [c.options.method, c.path]), [['GET', OWNS]])
    await serve(h, 1, [], says(false))
    assert.ok(pageText().includes('lab does not count as owner now, so nothing changed here.'))
    assert.ok(h.calls.every(c => c.options.method === 'GET'))
  }

  // ---- where the answers are ----
  {
    const h = await open()
    const { connectionId, gatewayProfile, gateway } = sdk.host.state
    const has1 = async () => {
      const list = pageText()
      let room
      await visitProject('widgets', () => { room = pageText().includes('#room-1') })
      return [list.includes('todo 1'), room, list.includes('blocked 1'), list.includes('loading…')]
    }
    const from = h.calls.length
    remount(h); await settle()
    assert.deepEqual(await has1(), [true, true, true, false], 'the page opens again')
    assert.deepEqual(since(h, from), [OWNS, ...MOVES].sort(), 'the moves and the owners are no kept answers')
    await serve(h); assert.equal(h.ctx.storage.get('closedMoves', null), null)
    // A lost connection has no name for a moment. That is no other host.
    gateway.set('closed'); connectionId.set(null); render(); await settle(); assert.deepEqual(await has1(), [true, true, true, false])
    connectionId.set('local'); gateway.set('open'); render(); await settle(); assert.deepEqual(await has1(), [true, true, true, false])
    for (const [atom, other, name] of [[connectionId, 'server', 'local'], [gatewayProfile, 'boss', 'default']]) {
      atom.set(other); render(); await settle()
      assert.ok(!pageText().includes('todo 1') && !pageText().includes('#room-1')); assert.equal(head(), 'Projects: loading… Machines: loading… Channel names: loading…')
      const late = h.calls.filter(c => !c.done && c.path === LIST).at(-1)
      atom.set(name); render(); await settle()
      assert.ok(!pageText().includes('todo 1'), 'the first one starts with none again')
      late.resolve(answerOf(LIST, 9, {})); await settle(); assert.ok(!pageText().includes('todo 9'), 'an answer of the other host counts nowhere')
      await serve(h); assert.deepEqual(await has1(), [true, true, true, false])
    }
  }
  // ---- contract 12.116: the state of the page between its parts. Each case mounts its own page, and the contract names each one ----
  {
    const cases = {}
    // The operator leaves the page, and comes back later. The parts of the page are unmounted as React does it.
    const leave = () => { root = null; render() }
    const back = async (h, held = [], other = {}, n = 1) => { root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render(); render(); await serve(h, n, held, other) }
    const posts = (h, path) => h.calls.filter(c => c.options.method !== 'GET' && c.path === path)
    const end = async (call, value) => { call.done = true; if (value instanceof Error) call.reject(value); else call.resolve(value); await settle() }
    const reads = (h, path) => h.calls.filter(c => c.options.method === 'GET' && c.path === path)
    const alerts = () => findAll('div', n => n.props.role === 'alert').map(n => flat(textOf(n)))
    const notices = () => findAll('div', n => n.props.role === 'status').map(n => flat(textOf(n)))
    const isOpen = () => (hasButton('Back to projects') ? textOf(findAll('h2')[0]) : null)
    const GONE_NOTICE = slug => `Project ${slug} is not in the registry any more. Close`
    const answerOfIdea = async name => { findButtons(b => b.props['aria-label'] === 'Answer: ' + name)[0].props.onClick(); render(); await settle() }

    // Two ideas that wait for answers.
    const one = idea('one', 'acme', { name: 'One' }), two = idea('two', 'acme', { name: 'Two' })
    const asks = (i, openQuestions = 1) => ({ idea: i, state: { folder: { ...FOLDER_NONE, spec: true, specStatus: 'draft' }, room: roomState() },
      process: { stage: 'clarifications', round: 1, waitingOn: 'you', action: 'answer', openQuestions, blockingOpen: 0, queueProblem: null } })
    const waits = i => ({ ...asks(i), process: { stage: 'review', round: 1, waitingOn: 'team', action: 'wait', openQuestions: 0, blockingOpen: 0, queueProblem: null } })
    const question = { id: 'Q1', subject: 'Scope', text: 'What first?', why: '', blocking: false, options: [{ key: 'a', text: 'Web' }, { key: 'b', text: 'Phone' }], status: 'open' }
    const ideas = { '/ideas': { ideas: [one, two] }, '/ideas/one': asks(one), '/ideas/two': asks(two, 2),
      '/ideas/one/questions': { questions: [question] }, '/ideas/two/questions': { questions: [question] },
      '/ideas/one/spec': SPEC, '/ideas/one/spec/page?path=spec.html': { path: 'spec.html', html: '<p>x</p>', warnings: [] } }
    const LOST = new Error('504: {"detail":"It took too long."}')
    const inIdeas = async () => { const h = await open([], ideas); await click('Ideas'); await serve(h, 1, [], ideas); return h }
    const Q = slug => [`ifp-q-${slug}-Q1-text`, `ifp-q-${slug}-note`]
    const fill = async slug => { const [text, note] = Q(slug); await choose(`ifp-q-${slug}-Q1-b`); await type(text, 'Phone, because'); await type(note, 'A note') }
    const filled = slug => { const [text, note] = Q(slug); return [byId(`ifp-q-${slug}-Q1-b`).props.checked, val(text), val(note)] }
    const FULL = [true, 'Phone, because', 'A note'], EMPTY = [false, '', '']
    const show = async (h, slug, other = ideas) => { if (hasButton('All ideas')) await click('All ideas'); await serve(h, 1, [], other); inRow(rowEl(slug), 'button')[0].props.onClick(); render(); await settle(); await serve(h, 1, [], other) }
    const newIdea = () => [val('ifp-idea-client'), val('ifp-idea-name'), val('ifp-idea-text'), byId('ifp-idea-role-ux').props.checked]
    const typeIdea = async () => { await click('Plan an idea with the team'); await type('ifp-idea-client', 'acme'); await type('ifp-idea-name', 'Stock'); await type('ifp-idea-text', 'Many words.'); await check('ifp-idea-role-ux', true); await check('ifp-idea-role-challenger', false) }
    const IDEA = ['acme', 'Stock', 'Many words.', true]

    // 1. `Answer` and the forms of the ideas.
    cases['`Answer` of an idea while the form of a new idea has text'] = async () => {
      const h = await inIdeas(); await typeIdea()
      await answerOfIdea('One'); await serve(h, 1, [], ideas); assert.ok(has(Q('one')[0]) && !has('ifp-idea-text'))
      await click('All ideas'); await serve(h, 1, [], ideas); assert.ok(!has('ifp-idea-text'))
      await click('Plan an idea with the team'); assert.deepEqual(newIdea(), IDEA)
      await click('Cancel'); await click('Plan an idea with the team'); assert.deepEqual(newIdea(), ['', '', '', false], '`Cancel` empties it')
    }
    cases['`Answer` of an idea while another idea has half-filled answers'] = async () => {
      const h = await inIdeas(); await show(h, 'one'); await fill('one')
      await answerOfIdea('Two'); await serve(h, 1, [], ideas); assert.deepEqual(filled('two'), EMPTY, 'no text of another idea')
      await type(Q('two')[0], 'Of two')
      await answerOfIdea('One'); await serve(h, 1, [], ideas); assert.deepEqual(filled('one'), FULL)
      await show(h, 'two'); assert.equal(val(Q('two')[0]), 'Of two')
    }
    cases['`Answer` of an idea while the plan of another idea has a comment, and an approved one has a change'] = async () => {
      const h = await inIdeas(), id = 'ifp-spec-idea-one-text'
      await show(h, 'one'); await click('Read the plan'); await serve(h, 1, [], ideas); await type(id, 'My comment')
      await answerOfIdea('Two'); await serve(h, 1, [], ideas); assert.ok(!has(id))
      await show(h, 'one'); assert.equal(val(id), 'My comment')
      await clickLast('Close'); await click('Read the plan'); await serve(h, 1, [], ideas); assert.equal(val(id), '', '`Close` of the plan empties it')
      const stock = idea('stock', 'acme', { name: 'Stock', status: 'approved' })
      const more = { ...ideas, '/ideas': { ideas: [stock, two] }, '/ideas/stock': { ...waits(stock), process: { ...waits(stock).process, stage: 'approved', action: 'hand-off' } } }
      const g = await open([], more); await click('Ideas'); await serve(g, 1, [], more)
      const see = async () => { inRow(rowEl('stock'), 'button')[0].props.onClick(); render(); await settle(); await serve(g, 1, [], more) }
      await see(); await type('ifp-amend', 'Add a login.')
      await answerOfIdea('Two'); await serve(g, 1, [], more); await click('All ideas'); await serve(g, 1, [], more)
      await see(); assert.equal(val('ifp-amend'), 'Add a login.')
    }
    cases['answers that are on their way when `Answer` opens another idea'] = async () => {
      const path = '/ideas/one/answers'
      for (const works of [false, true]) {
        const h = await inIdeas(); await show(h, 'one'); await fill('one'); await click('Send answers')
        await answerOfIdea('Two'); await serve(h, 1, [], ideas)
        await show(h, 'one'); assert.deepEqual(filled('one'), FULL); assert.ok(pageText().includes('Sending…') && buttonDisabled('Send answers'))
        button('Send answers').props.onClick(); render(); await settle(); assert.equal(posts(h, path).length, 1, 'no second send')
        await answerOfIdea('Two'); await serve(h, 1, [], ideas)
        const after = works ? { ...ideas, '/ideas/one': asks(one, 3) } : ideas
        await end(posts(h, path)[0], works ? {} : LOST); await serve(h, 1, [], after)
        await answerOfIdea('One'); await serve(h, 1, [], after)
        assert.deepEqual([filled('one'), alerts()], works ? [EMPTY, []] : [FULL, ['It took too long.']])
        assert.ok(!pageText().includes('Sending…'))
      }
    }
    cases['a new idea that is on its way when `Answer` opens another idea'] = async () => {
      const made = { idea: idea('stock', 'acme', { name: 'Stock' }) }
      for (const works of [false, true]) {
        const h = await inIdeas(); await typeIdea(); await click('Create and open the idea')
        await answerOfIdea('Two'); await serve(h, 1, [], ideas)
        const after = works ? { ...ideas, '/ideas': { ideas: [one, two, made.idea] } } : ideas
        await end(posts(h, '/ideas')[0], works ? made : LOST); await serve(h, 1, [], after)
        assert.equal(textOf(findAll('h2')[0]), 'Two', 'the view of the operator stays')
        await click('All ideas'); await serve(h, 1, [], after); assert.equal(!!rowEl('stock'), works)
        await click('Plan an idea with the team')
        assert.deepEqual([newIdea(), alerts()], works ? [['', '', '', false], []] : [IDEA, ['It took too long.']])
      }
    }
    cases['a new idea that is on its way when its form or the page is left'] = async () => {
      const made = { idea: idea('stock', 'acme', { name: 'Stock' }) }, after = { ...ideas, '/ideas': { ideas: [one, two, made.idea] }, '/ideas/stock': waits(made.idea) }
      for (const during of ['form', 'closed', 'open again', 'other tab']) {
        const h = await inIdeas(); await typeIdea(); await click('Create and open the idea'); const [call] = posts(h, '/ideas')
        if (during === 'other tab') await click('Projects')
        else if (during !== 'form') leave()
        if (during === 'open again') await back(h, [], ideas)
        await end(call, made)
        if (during === 'closed') await back(h, [], after)
        if (during === 'other tab') await click('Ideas')
        await serve(h, 1, [], after)
        assert.equal(hasButton('All ideas'), during === 'form', during)
        if (during === 'form') { assert.equal(textOf(findAll('h2')[0]), 'Stock'); continue }
        assert.ok(rowEl('stock'), during); assert.ok(!has('ifp-idea-text'), during)
        await click('Plan an idea with the team'); assert.deepEqual([newIdea(), alerts()], [['', '', '', false], []], during)
      }
    }

    // Another window removes the idea `One` and makes a new one with its slug.
    const oneOf = (createdAt, status = 'planning') => {
      const i = { ...one, status, createdAt }
      return { ...ideas, '/ideas': { ideas: [i, two] }, '/ideas/one': asks(i) }
    }
    const NEW = '2026-12-27T00:00:00Z', OLD = 'Of the old idea', LATER = 'Of the new idea'
    const typed = () => findAll('textarea').map(n => n.props.value).filter(Boolean)
    const FORMS_OF_ONE = {
      'the comment': ['ifp-spec-idea-one-text', 'Add comment', '/ideas/one/spec/comments', { page: 'index', text: LATER }],
      'the answers': [Q('one')[0], 'Send answers', '/ideas/one/answers', { answers: [{ id: 'Q1', option: null, text: LATER }], note: null }],
      'the change': ['ifp-amend', 'Send to the team', '/ideas/one/amend', { text: LATER }]
    }
    cases['another window makes a new idea with the slug of an old one, and `Answer` opens it from the old list'] = async () => {
      for (const [kind, [id, label, path, body]] of Object.entries(FORMS_OF_ONE)) {
        const status = kind === 'the change' ? 'approved' : 'planning', before = oneOf(one.createdAt, status), after = oneOf(NEW, status)
        const h = await open([], before); await click('Ideas'); await show(h, 'one', before)
        if (kind === 'the comment') { await click('Read the plan'); await serve(h, 1, [], before) }
        await type(id, OLD); await answerOfIdea('Two'); await serve(h, 1, [], before)
        const lists = reads(h, '/ideas').length
        await answerOfIdea('One'); await serve(h, 1, ['/ideas/one'], after); assert.deepEqual([typed(), has(id)], [[], false], kind + ' before the state')
        await serve(h, 1, [], after); assert.deepEqual(typed(), [], kind); assert.equal(reads(h, '/ideas').length, lists + 1, 'the list is read again')
        if (kind === 'the comment') { assert.ok(!has(id)); await click('Read the plan'); await serve(h, 1, [], after) }
        assert.equal(val(id), '', kind); await type(id, LATER); await click(label)
        assert.deepEqual(h.calls.filter(c => c.options.method !== 'GET').map(c => [c.path, c.options.body]), [[path, body]])
        await end(posts(h, path)[0], { comment: { id: 'c-1', page: 'index', status: 'open', body: LATER }, open: 2 }); await serve(h, 1, [], after)
        await show(h, 'one', after); assert.deepEqual(typed(), [], kind); assert.equal(reads(h, '/ideas').length, lists + 1, 'once')
      }
    }
    cases['an idea becomes another one with its slug while its view is open'] = async () => {
      for (const first of ['state', 'list']) {
        for (const [kind, [id, label]] of Object.entries(FORMS_OF_ONE)) {
          const status = kind === 'the change' ? 'approved' : 'planning', before = oneOf(one.createdAt, status), after = { ...oneOf(NEW, status), ...alone([remote]) }
          const h = await open([], before); await openProject('widgets'); await click('Remove'); await click('Confirm remove')
          await click('Back to projects'); await click('Ideas'); await show(h, 'one', before)
          if (kind === 'the comment') { await click('Read the plan'); await serve(h, 1, [], before) }
          await type(id, OLD); const send = button(label).props.onClick
          const count = () => [reads(h, '/ideas').length, reads(h, '/ideas/one').length], from = count()
          if (first === 'state') await click('Refresh')
          else {
            await end(posts(h, '/projects/widgets')[0], {}); await serve(h, 1, ['/ideas/one'], after)
            assert.deepEqual([typed(), has(id)], [[], false], kind + ' before the state')
          }
          await serve(h, 1, [], after); assert.deepEqual(typed(), [], first + ': ' + kind)
          assert.deepEqual(count(), from.map(n => n + 1), first + ': one read of each')
          send(); render(); await settle(); assert.deepEqual(posts(h, FORMS_OF_ONE[kind][2]), [], 'a send of the old form')
          if (kind === 'the comment') { await click('Read the plan'); await serve(h, 1, [], after) }
          assert.equal(val(id), '', first + ': ' + kind)
        }
      }
    }

    // 2. The page is left and opened again.
    cases['each typed text after the page was closed and opened again'] = async () => {
      const h = await answering('My answer'); await serve(h, 1, [], ideas)
      await click('Back to projects'); await openProject('widgets'); await click('Edit channel'); await fail(h, NAMES, lost); await serve(h, 1, [], ideas)
      const input = () => findAll('input', n => n.props.placeholder === 'channel id')[0]
      input().props.onChange({ target: { value: '700000000000000007' } }); render()
      await click('Back to projects'); await click('Clients')
      await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Inc'); await click('Add client'); await type('ifp-nc-slug', 'new'); await type('ifp-nc-name', 'New one')
      await click('Ideas'); await click('Refresh'); await serve(h, 1, [], ideas); await typeIdea(); await show(h, 'one'); await fill('one')
      leave(); await back(h, [NAMES], ideas)
      assert.deepEqual(filled('one'), FULL)
      await click('All ideas'); await serve(h, 1, [NAMES], ideas); await click('Plan an idea with the team'); assert.deepEqual(newIdea(), IDEA)
      await click('Clients'); assert.deepEqual([val('ifp-c-name-acme'), val('ifp-nc-slug'), val('ifp-nc-name')], ['Acme Inc', 'new', 'New one'])
      await click('Projects'); await serve(h, 1, [NAMES], ideas)
      await visitProject('gadgets', () => assert.equal(val(field), 'My answer'))
      while (pending(h, NAMES)) await fail(h, NAMES, lost)
      await openProject('widgets'); assert.equal(input().props.value, '700000000000000007')
      assert.deepEqual(h.calls.filter(c => c.options.method !== 'GET'), [], 'nothing is sent')
    }
    cases['an answer that is on its way when the page is closed'] = async () => {
      for (const works of [false, true]) {
        for (const during of [false, true]) {
          const h = await answering('Text A'); await click('Send answer'); leave()
          const [call] = posts(h, '/projects/gadgets/parked/t_1/answer')
          if (during) { await end(call, works ? { card: 't_1' } : LOST); await back(h, [], works ? board([]) : {}) } else {
            await back(h); assert.equal(isOpen(), 'gadgets')
            assert.deepEqual([val(field), pageText().includes('Sending…'), buttonDisabled('Send answer')], ['Text A', true, true])
            button('Send answer').props.onClick(); render(); await settle()
            assert.equal(posts(h, call.path).length, 1, 'no second send')
            await end(call, works ? { card: 't_1' } : LOST); await serve(h, 2, [], works ? board([]) : {})
            assert.equal(pageText().includes('Answer sent to lab.'), works)
          }
          assert.deepEqual(works ? [has(field), alerts()] : [val(field), alerts(), buttonDisabled('Send answer')], works ? [false, []] : ['Text A', ['It took too long.'], false])
          assert.ok(!pageText().includes('Sending…'))
        }
      }
    }
    cases['a client that is on its way when the page is closed'] = async () => {
      const h = await open(); await click('Clients'); await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Inc'); await click('Save client'); await serve(h)
      const [call] = posts(h, '/clients/acme'); leave(); await back(h)
      assert.deepEqual([val('ifp-c-name-acme'), buttonDisabled('Save client')], ['Acme Inc', true])
      await end(call, LOST); assert.deepEqual([val('ifp-c-name-acme'), buttonDisabled('Save client'), alerts()], ['Acme Inc', false, ['It took too long.']])
      await click('Cancel'); await click('Edit', 0); assert.deepEqual([val('ifp-c-name-acme'), alerts()], ['Acme Corp', []])
    }
    cases['the form of a new client is hidden while its request runs, and the request fails'] = async () => {
      const h = await open(); await click('Clients'); await click('Add client'); await type('ifp-nc-slug', 'new'); await click('Save new client'); await click('Hide the form')
      await end(posts(h, '/clients')[0], LOST); assert.deepEqual(alerts(), [])
      for (let i = 0; i < 2; i++) {
        await click('Add client'); assert.deepEqual([val('ifp-nc-slug'), alerts()], ['new', ['It took too long.']])
        await click('Hide the form')
      }
      await click('Add client'); await type('ifp-nc-slug', 'newer'); assert.deepEqual(alerts(), [], 'a changed text takes the error away')
      await click('Save new client'); await end(posts(h, '/clients')[1], LOST); assert.deepEqual(alerts(), ['It took too long.'])
      await click('Save new client'); assert.deepEqual(alerts(), [], 'a new request, too')
    }
    cases['another project gets the slug after the page was closed, between the two requests of a new channel'] = async () => {
      const h = await open(); await openProject('widgets'); await click('Edit channel'); await serve(h)
      await click('Create channel "widgets"'); const [call] = posts(h, NAMES); leave()
      time += 31000; await back(h, [], alone([{ ...local(1), key: 'another' }, remote]))
      await end(call, { channel: { id: '700000000000000007' }, created: { category: false, channel: true } }); await serve(h, 1, [], alone([{ ...local(1), key: 'another' }, remote]))
      assert.deepEqual(h.calls.filter(c => c.options.method === 'PATCH'), [])
    }

    // 3. A project whose `key` is not known.
    const lab = (key, more = {}) => ({ ...remote, key, addedAt: '2026-12-01T00:00:00Z', ...more })
    cases['a move makes the clone, so the `key` comes while the project is open'] = async () => {
      const MOVE = MOVES[1], before = alone([local(1), lab(null)]), h = await open([], before)
      await openProject('gadgets'); await click('Bring to this machine'); await click('Show what will happen')
      await end(posts(h, MOVE)[0], { slug: 'gadgets', from: 'lab', to: 'local', dryRun: true, pushed: [], warnings: [], left: { dirty: [], detached: [], cards: [] } })
      await click('Move the project'); await click('Confirm'); await serve(h, 1, [], before)
      const result = { slug: 'gadgets', from: 'lab', to: 'local', warnings: [], gateway: { source: true, target: false } }
      await end(posts(h, MOVE)[1], result)
      const after = { ...alone([local(1), lab('key-gadgets', { owner: 'local', openCards: [] })]),
        [MOVE]: { slug: 'gadgets', from: 'lab', to: 'local', state: 'done', step: 'release', at: said(), message: null, result } }
      rt.focus = button('Back to projects').path
      await serve(h, 2, [], after)
      assert.equal(isOpen(), 'gadgets'); assert.ok(pageText().includes('gadgets runs on this machine now.') && pageText().includes('Restart the gateway of lab.'))
      assert.equal(focused(), button('Back to projects'), 'the focus stays')
      assert.ok(!pageText().includes('is not in the registry any more'))
      await click('Back to projects'); assert.equal(focused(), projectButton('gadgets'))
      assert.deepEqual(notices().filter(text => text.includes('registry')), [])
    }
    cases['the clone goes away and comes back, so the `key` does, too'] = async () => {
      const h = await open([], alone([local(1), lab('key-gadgets')]))
      await openProject('gadgets'); await click(card.title); await serve(h); await type(field, 'My answer')
      for (const key of [null, 'key-gadgets', null]) {
        await click('Refresh'); await serve(h, 2, [], alone([local(1), lab(key)]))
        assert.equal(isOpen(), 'gadgets'); assert.deepEqual([val(field), byId(field).props.readOnly], ['My answer', undefined], 'the text stays in its form')
      }
      // The page still knows the `key` of before, so another project does not take the place of this one.
      await click('Refresh'); await serve(h, 2, [], alone([local(1), lab('another', { addedAt: '2026-12-26T00:00:00Z' })]))
      assert.equal(isOpen(), null)
    }
    cases['a move out of this machine ends, well or not, and the `key` goes away while the project is open'] = async () => {
      const MOVE = MOVES[0]
      for (const works of [true, false]) {
        const h = await open(); await openProject('widgets'); await click('Move to another machine'); await click('Show what will happen')
        await end(posts(h, MOVE)[0], { slug: 'widgets', from: 'local', to: 'lab', dryRun: true, pushed: [], warnings: [], left: { dirty: [], detached: [], cards: [] } })
        await click('Move the project'); await click('Confirm'); await serve(h)
        const result = { slug: 'widgets', from: 'local', to: 'lab', warnings: [], gateway: { source: true, target: true } }
        const message = 'projects.py: step take failed on the machine lab: no space'
        await end(posts(h, MOVE)[1], works ? result : new Error('500: ' + JSON.stringify({ detail: message })))
        const moved = { ...local(1), key: null, owner: works ? 'lab' : 'local' }
        const owns = { machine: 'lab', ok: true, projects: [{ slug: 'gadgets', owned: true, key: 'key-gadgets' }, { slug: 'widgets', owned: works, key: 'key-widgets' }], error: null }
        await serve(h, 1, [], { ...alone([moved, remote]), [OWNS]: owns, [MOVE]: { slug: 'widgets', from: 'local', to: 'lab', state: works ? 'done' : 'failed', step: works ? 'release' : 'take', at: said(), message: works ? null : message, result: works ? result : null } })
        // The whole text of the report, from its first word to its last one.
        const REPORT = works ? `widgets runs on lab now. Finished at ${said()}. Restart the gateway of this machine. Restart the gateway of lab. Close`
          : 'The project still runs on this machine. lab can have a part of it. There is no way back from here. To undo a finished move, move the project again. Continue Close '
            + 'Check both machines: done Push the branches: done Set up on the new machine: failed Hand over: waiting Message ' + message
        const texts = findAll('div', n => textOf(n).includes(REPORT.slice(0, 24))).map(n => flat(textOf(n)))
        assert.equal(isOpen(), 'widgets'); assert.ok(texts.includes(REPORT), JSON.stringify(texts.at(-1)))
        assert.ok(!pageText().includes('is not in the registry any more'))
      }
    }
    for (const kind of ['card answer', 'channel id', 'spec comment']) {
      cases['a ' + kind + ' keeps the first `key` that a refresh supplies'] = async () => {
        const answer = kind === 'card answer', channel = kind === 'channel id'
        const slug = answer ? 'gadgets' : 'widgets', spec = '/projects/widgets/spec'
        const row = key => answer ? alone([local(1), lab(key)]) : {
          ...alone([{ ...local(1), key, addedAt: lab(null).addedAt, state: { exists: true, configured: true, spec: true } }, remote]),
          [spec]: SPEC, [spec + '/page?path=spec.html']: { path: 'spec.html', html: '<p>x</p>', warnings: [] }
        }
        const action = answer ? card.title : channel ? 'Edit channel' : 'Spec'
        const submit = answer ? 'Send answer' : channel ? 'Use this id' : 'Add comment'
        const id = key => answer ? field : channel ? 'ifp-channel-' + (key || slug) : 'ifp-spec-project-' + (key || slug) + '-text'
        const text = channel ? '600000000000000099' : 'Text of A'
        const outside = answer ? field : 'ifp-answer-widgets-' + (channel ? 'channel' : 'spec')
        const sentence = answer ? GONE : 'This is another project now, so nothing changed here.'
        for (const scenario of ['edit', 'return', 'refresh alone']) {
          const h = await open([], row(null))
          const load = async key => {
            await serve(h, 2, [NAMES], row(key))
            while (pending(h, NAMES)) await fail(h, NAMES, lost)
          }
          const refresh = async key => { await click('Refresh'); await load(key) }
          await openProject(slug); await click(action); await load(null)
          // A spec comment has no draft until the first letter. The last pass has no edit after the refresh.
          if (scenario === 'refresh alone') await type(id(null), text)
          else if (kind === 'spec comment') await type(id(null), 'T')
          await refresh('A')
          if (scenario !== 'refresh alone') await type(id('A'), text)
          if (scenario === 'return') {
            await refresh(null); assert.equal(val(id(null)), text)
            await refresh('A'); assert.equal(val(id('A')), text)
          }
          const send = button(submit).props.onClick
          await refresh('B')
          assert.deepEqual([val(outside), byId(outside).props.readOnly, pageText().includes(sentence)], [text, true, true], kind)
          await openProject(slug)
          if (kind !== 'spec comment' || !buttonDisabled(action)) await click(action)
          await load('B')
          assert.equal(val(id('B')), '')
          send(); await settle()
          assert.deepEqual(h.calls.filter(c => c.options.method !== 'GET'), [])
        }
      }
    }
    cases['a text of a project without a `key`, and another project with its slug'] = async () => {
      const h = await open([], alone([local(1), lab(null)]))
      await openProject('gadgets'); await click(card.title); await serve(h); await type(field, 'My answer'); await click('Back to projects')
      for (const key of [null, 'another']) {
        const other = alone([local(1), lab(key, { addedAt: '2026-12-26T00:00:00Z' })])
        await click('Refresh'); await serve(h, 2, [], other)
        assert.deepEqual([val(field), byId(field).props.readOnly], ['My answer', true], 'the text stands outside of the rows')
        await visitProject('gadgets', async () => {
          assert.ok(!has(field)); await click(card.title); await serve(h, 2, [], other); assert.equal(val(field), ''); await click(card.title)
        })
      }
      await click('Refresh'); await serve(h, 2, [], alone([local(1), lab(null)]))
      await visitProject('gadgets', () => assert.equal(val(field), 'My answer'))
    }

    // 4. The notice.
    cases['the notice on a project that left goes away when its slug is back'] = async () => {
      const h = await open(); await openProject('widgets'); await click('Refresh'); await serve(h, 1, [], alone([remote]))
      assert.ok(notices().includes(GONE_NOTICE('widgets')))
      await click('Refresh'); await serve(h, 1, [], alone([remote])); assert.ok(notices().includes(GONE_NOTICE('widgets')), 'it stays until then')
      await click('Refresh'); await serve(h); assert.ok(projectButton('widgets') && !notices().includes(GONE_NOTICE('widgets')))
      await click('Refresh'); await serve(h, 1, [], alone([remote])); assert.ok(!notices().includes(GONE_NOTICE('widgets')), 'the project was not open')
    }

    // 5. and 6. The reads of the ideas.
    const removeWidgets = async () => { await openProject('widgets'); await click('Remove'); await click('Confirm remove') }
    const NOTHING = 'Needs you (0) Nothing needs you.'
    cases['an idea of another window after a write on a project'] = async () => {
      const h = await open(); await removeWidgets(); await end(posts(h, '/projects/widgets')[0], {})
      const other = { ...ideas, ...alone([remote]) }; await serve(h, 1, ['/ideas/one'], other)
      assert.equal(needs(), 'Needs you (1) Two: 2 questions Idea Answer Asking the idea One'); assert.equal(reads(h, '/ideas/one').length, 1)
      await serve(h, 1, [], other); assert.equal(needs(), 'Needs you (2) One: 1 question Idea Answer Two: 2 questions Idea Answer')
      assert.deepEqual([reads(h, '/ideas/one').length, reads(h, '/ideas/two').length], [1, 1])
    }
    cases['a write that ends while `Refresh` reads the list of ideas'] = async () => {
      const h = await open([], { ...ideas, '/ideas/one': waits(one) })
      await click('Refresh'); await serve(h, 1, ['/ideas'], ideas)
      await removeWidgets(); await end(posts(h, '/projects/widgets')[0], {}); await serve(h, 1, [], { ...ideas, ...alone([remote]) })
      assert.equal(needs(), 'Needs you (2) One: 1 question Idea Answer Two: 2 questions Idea Answer', '`Refresh` still reads each idea again')
      assert.deepEqual([reads(h, '/ideas/one').length, reads(h, '/ideas/two').length], [2, 2])
    }
    cases['the list of ideas is closed before the answer of a row'] = async () => {
      const h = await open(['/ideas'], ideas); await click('Ideas'); await serve(h, 1, ['/ideas/one'], ideas)
      inRow(rowEl('two'), 'button')[0].props.onClick(); render(); await settle(); assert.ok(hasButton('All ideas')) // the row of `One` is gone
      await serve(h, 1, [], ideas)
      assert.equal(needs(), 'Needs you (2) One: 1 question Idea Answer Two: 2 questions Idea Answer'); assert.equal(reads(h, '/ideas/one').length, 1)
    }
    cases['the answers of an idea arrive after its view was closed'] = async () => {
      for (const works of [true, false]) {
        const h = await inIdeas(); await show(h, 'one'); await fill('one'); await click('Send answers')
        await answerOfIdea('Two'); await serve(h, 1, [], ideas)
        const from = reads(h, '/ideas/one').length
        await end(posts(h, '/ideas/one/answers')[0], works ? {} : LOST)
        assert.equal(needs(), 'Needs you (1) Two: 2 questions Idea Answer Asking the idea One'); assert.equal(reads(h, '/ideas/one').length, from + 1)
        await serve(h, 1, [], { ...ideas, '/ideas/one': waits(one) }); assert.equal(needs(), 'Needs you (1) Two: 2 questions Idea Answer')
        assert.equal(reads(h, '/ideas/one').length, from + 1)
      }
    }
    cases['the answers of an idea arrive while the list, or its view, is open again'] = async () => {
      const after = { ...ideas, '/ideas/one': waits(one) }
      for (const view of [false, true]) {
        const h = await inIdeas(); await show(h, 'one'); await fill('one'); await click('Send answers')
        if (view) { await answerOfIdea('Two'); await serve(h, 1, [], ideas); await show(h, 'one') } else await click('All ideas')
        await serve(h, 1, [], ideas); const from = reads(h, '/ideas/one').length
        await end(posts(h, '/ideas/one/answers')[0], {}); await serve(h, 1, [], after)
        assert.ok(flat(view ? pageText() : textOf(rowEl('one'))).includes('The team is working.')); assert.equal(reads(h, '/ideas/one').length, from + 1, 'one read')
      }
    }
    cases['an idea is removed after its view was closed'] = async () => {
      const h = await inIdeas(); await show(h, 'one'); await fill('one'); await click('Remove idea'); await click('Confirm remove idea')
      await answerOfIdea('Two'); await serve(h, 1, [], ideas)
      const later = { ...one, createdAt: '2026-12-27T00:00:00Z' }, without = { ...ideas, '/ideas': { ideas: [two] } }
      await end(posts(h, '/ideas/one?disband=true')[0], {}); await serve(h, 1, [], without)
      assert.equal(needs(), 'Needs you (1) Two: 2 questions Idea Answer'); assert.equal(textOf(findAll('h2')[0]), 'Two')
      const again = { ...ideas, '/ideas': { ideas: [later, two] }, '/ideas/one': asks(later) }
      await click('All ideas'); await serve(h, 1, [], again); await click('Refresh', 0); await serve(h, 1, [], again)
      await answerOfIdea('One'); await serve(h, 1, [], again); assert.deepEqual(filled('one'), EMPTY, 'the new idea with this slug has no text')
    }

    // 7. A failed read of a board.
    cases['a board that gives the error of an older backend, on each tab'] = async () => {
      const NOT_FOUND = new Error('404: {"detail":"Not Found"}'), running = () => flat(textOf(byId('ifp-running')))
      const FAILED = ['Needs you (0) lab did not answer. A question there can be missing here. Retry', 'Running (0) Some boards are unavailable.']
      for (const tab of ['Clients', 'Ideas', 'Projects']) {
        const h = await open([LIST]); await click(tab); await serve(h, 1, [BOARD]); await fail(h, BOARD, NOT_FOUND)
        assert.deepEqual([needs(), running()], FAILED, tab)
        await click('Retry'); await serve(h); assert.deepEqual([needs(), running()], [NOTHING, 'Running (0) No card runs.'], tab)
      }
      // The warning stands on `Projects` alone. There it names the reason, and on another tab the error is not left out.
      const h = await open([BOARD, ...MOVES]); await fail(h, BOARD, NOT_FOUND); for (const path of MOVES) await fail(h, path, NOT_FOUND)
      assert.deepEqual([needs(), running()], ['Needs you (0)', FAILED[1]]); assert.ok(pageText().includes('The backend of this plugin does not know this request.'))
      for (const tab of ['Clients', 'Ideas']) { await click(tab); await fail(h, BOARD, NOT_FOUND); assert.deepEqual([needs(), running()], FAILED, tab) }
    }

    // 8. and 10. Another host or profile.
    cases['another host or profile has its own open project and its own texts'] = async () => {
      const { connectionId, gatewayProfile } = sdk.host.state
      for (const [atom, other, name] of [[connectionId, 'server', 'local'], [gatewayProfile, 'boss', 'default']]) {
        const go = async (value, h, answers) => { atom.set(value); render(); await settle(); await serve(h, 1, [], answers) }
        const h = await open([], ideas); await click('Ideas'); await serve(h, 1, [], ideas); await typeIdea(); await show(h, 'one'); await fill('one')
        await click('Clients'); await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Inc')
        await click('Projects'); await openProject('gadgets'); await click(card.title); await serve(h, 1, [], ideas); await type(field, 'My answer'); await click('Send answer')
        const [call] = posts(h, '/projects/gadgets/parked/t_1/answer')
        // The other host has the same project, the same ideas and the same clients.
        await go(other, h, ideas)
        assert.equal(isOpen(), null); assert.deepEqual(notices().filter(text => text.includes('registry')), [])
        assert.ok(!pageText().includes('Sending…'))
        await end(call, LOST); assert.deepEqual(alerts(), [])
        await visitProject('gadgets', async () => { assert.ok(!has(field)); await click(card.title); await serve(h, 1, [], ideas); assert.equal(val(field), '') })
        await click('Clients'); assert.ok(!has('ifp-c-name-acme'))
        await click('Ideas'); await serve(h, 1, [], ideas); await show(h, 'one'); assert.deepEqual(filled('one'), EMPTY)
        await click('All ideas'); await serve(h, 1, [], ideas); await click('Plan an idea with the team'); assert.deepEqual(newIdea(), ['', '', '', false])
        await click('Projects'); await openProject('widgets')
        await go(name, h, ideas)
        assert.equal(isOpen(), 'gadgets'); assert.deepEqual([val(field), alerts()], ['My answer', ['It took too long.']])
        await click('Back to projects'); await click('Clients'); assert.equal(val('ifp-c-name-acme'), 'Acme Inc')
        await click('Ideas'); await serve(h, 1, [], ideas); await show(h, 'one'); assert.deepEqual(filled('one'), FULL)
        await go(other, h, { ...ideas, ...alone([remote]) }); await click('Projects')
        assert.equal(isOpen(), null); assert.ok(notices().includes(GONE_NOTICE('widgets')), 'the project of this host left')
        atom.set(name)
      }
    }
    // What the operator sees: the open project, the selected tab of the tab bar, and the panel. A hidden part is not in it.
    const sees = () => [isOpen(), ...findAll('button', b => b.props.role === 'tab' && b.props['aria-selected']).map(textOf), ...findAll('div', n => n.props.role === 'tabpanel').map(n => n.props.id)]
    const PROJECT = ['gadgets', 'ifp-panel-projects'], onTab = name => [null, name, 'ifp-panel-' + name.toLowerCase()]
    cases['another tab on another host, and then the way back to an open project'] = async () => {
      const { connectionId } = sdk.host.state
      for (const tab of ['Clients', 'Ideas']) {
        const h = await open(), go = async (value, answers) => { connectionId.set(value); render(); await settle(); await serve(h, 1, [], answers) }
        await openProject('gadgets'); assert.deepEqual(sees(), PROJECT)
        await go('server'); assert.deepEqual(sees(), onTab('Projects'))
        await click(tab); await serve(h); assert.deepEqual(sees(), onTab(tab))
        await go('local'); assert.deepEqual(sees(), PROJECT, tab)
        leave(); await back(h); assert.deepEqual(sees(), PROJECT, 'closed and opened again')
        await click('Back to projects'); assert.deepEqual(sees(), onTab('Projects'))
        // The project leaves the registry of its host meanwhile. The notice stands on `Projects`.
        await openProject('gadgets'); await go('server'); await click(tab); await serve(h); time += 31000; await go('local', alone([local(1)]))
        assert.deepEqual(sees(), onTab('Projects')); assert.ok(notices().includes(GONE_NOTICE('gadgets')))
        connectionId.set('local')
      }
    }
    cases['an add or a move ends after the window shows another host'] = async () => {
      const { connectionId } = sdk.host.state
      const go = async (h, value) => { connectionId.set(value); render(); await settle(); await serve(h) }
      for (const kind of ['add', 'move']) {
        const h = await open()
        if (kind === 'add') { await click('Add project'); await type('ifp-client', 'acme'); await type('ifp-slug', 'fresh'); await choose('ifp-source-path'); await type('ifp-folder', '/src/fresh'); await click('Add project') } else {
          await openProject('gadgets'); await click('Bring to this machine'); await click('Show what will happen')
          await end(posts(h, MOVES[1])[0], { slug: 'gadgets', from: 'lab', to: 'local', dryRun: true, pushed: [], warnings: [], left: { dirty: [], detached: [], cards: [] } })
          await click('Move the project'); await click('Confirm')
        }
        const call = posts(h, kind === 'add' ? '/projects' : MOVES[1]).at(-1)
        await go(h, 'server'); await click('Clients')
        await end(call, kind === 'add' ? { project: w('fresh', 'acme'), warnings: [] } : { slug: 'gadgets', from: 'lab', to: 'local', warnings: [], gateway: {} })
        await serve(h); assert.deepEqual(sees(), onTab('Clients'), kind)
        leave(); await back(h); assert.deepEqual(sees(), onTab('Clients'), kind + ' changes no tab of another host')
        await click('Projects'); await serve(h); await openProject('widgets')
        await go(h, 'local'); assert.deepEqual(sees(), kind === 'add' ? onTab('Projects') : PROJECT)
        await go(h, 'server'); assert.deepEqual(sees(), ['widgets', 'ifp-panel-projects'])
        connectionId.set('local')
      }
    }
    cases['the window shows another host between two requests of one form'] = async () => {
      const { connectionId } = sdk.host.state, SAYS = 'The window is connected to another host or profile now, so nothing changed here.'
      const MADE = 'The window is connected to another host or profile now. The channel widgets was created, and it is not linked yet.' // 12.124
      const h = await open(); await openProject('widgets'); await click('Edit channel'); await serve(h); await click('Create channel "widgets"')
      const [made] = posts(h, NAMES); await click('Back to projects'); await click('Clients'); await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Inc')
      const from = h.calls.length; await click('Save client'); const [read] = h.calls.slice(from)
      connectionId.set('server'); render(); await settle()
      await end(made, { channel: { id: '700000000000000007', name: 'widgets' }, created: { category: false, channel: true } }); await end(read, { clients: CLIENTS }); await serve(h)
      assert.deepEqual(h.calls.filter(c => c.options.method === 'PATCH'), [], 'the other host gets no write')
      connectionId.set('local'); render(); await settle(); await serve(h)
      assert.equal(val('ifp-c-name-acme'), 'Acme Inc'); assert.deepEqual(alerts(), [SAYS])
      await click('Projects'); await openProject('widgets'); assert.deepEqual(alerts(), [MADE])
    }

    // 9. An add that ends.
    cases['a project is added while another one is open, or none'] = async () => {
      for (const busy of [true, false]) {
        const h = await open(); await click('Add project'); await type('ifp-client', 'acme'); await type('ifp-slug', 'fresh'); await choose('ifp-source-path'); await type('ifp-folder', '/src/fresh')
        await click('Add project')
        const [call] = posts(h, '/projects'); assert.ok(call)
        if (busy) { await openProject('gadgets'); await click(card.title); await serve(h); await type(field, 'My answer'); rt.focus = byId(field).path }
        await end(call, { project: w('fresh', 'acme'), warnings: [] }); await serve(h, 2, [], alone([local(2), remote, { ...w('fresh', 'acme'), cards: {}, openCards: [] }]))
        assert.equal(isOpen(), busy ? 'gadgets' : 'fresh')
        if (!busy) continue
        assert.equal(focused(), byId(field)); assert.equal(val(field), 'My answer')
        await click('Back to projects'); assert.ok(projectButton('fresh') && pageText().includes('Project fresh was added.'))
      }
    }

    // ---- contract 12.119: a write never goes to another host, and `Add project` keeps its text. The contract names each case ----
    const { connectionId, gatewayProfile, gateway } = sdk.host.state
    const PLACE = 'The window is connected to another host or profile now, so nothing changed here.'
    const PLACES = [[connectionId, 'server', 'local'], [gatewayProfile, 'boss', 'default']]
    const CLOSED = 'The page was closed before the move started, so nothing changed here.' // 12.124
    const CLIENT_MADE = 'The window is connected to another host or profile now. The client new was created, and the project was not.'
    const CHANNEL_MADE = 'The window is connected to another host or profile now. The channel widgets was created, and it is not linked yet.'
    const writes = h => h.calls.filter(c => c.options.method !== 'GET').map(c => [c.options.method, c.path, c.options.body])
    const PREVIEW = { slug: 'gadgets', from: 'lab', to: 'local', dryRun: true, pushed: [], warnings: [], left: { dirty: [], detached: [], cards: [] } }
    const FAILED = { slug: 'gadgets', from: 'lab', to: 'local', state: 'failed', step: 'push', run: 'r1', startedAt: said(), at: said(), message: 'No space.', result: null }
    // Each control reads first and then sends. `start` clicks it. `sent` is its write, and `offers` a control of the row after the return.
    const BOTH = { [OWNS]: { machine: 'lab', ok: true, projects: [{ slug: 'widgets', owned: true, key: 'key-widgets' }], error: null }, ...alone([local(1)]) }
    const READ_FIRST = {
      confirm: { slug: 'gadgets', other: {}, read: MOVES[1], sent: ['POST', MOVES[1], { from: 'lab', dryRun: false }], offers: 'Bring to this machine',
        start: async h => {
          await click('Bring to this machine'); await click('Show what will happen'); await end(posts(h, MOVES[1])[0], PREVIEW)
          await click('Move the project'); await click('Confirm')
        } },
      continue: { slug: 'gadgets', other: { [MOVES[1]]: FAILED }, read: MOVES[1], sent: ['POST', MOVES[1], { from: 'lab', dryRun: false, continue: true, run: 'r1' }], offers: 'Continue',
        start: () => click('Continue') },
      owner: { slug: 'widgets', other: BOTH, read: OWNS, sent: ['POST', '/projects/widgets/owner', { owner: 'lab' }], offers: 'It runs on lab',
        start: async () => { await click('It runs on lab'); await click('Confirm') } }
    }
    // The click, and the read that it started. Nothing but a dry run is sent before that read has its answer.
    const clicked = async kind => {
      const { slug, other, read, start } = READ_FIRST[kind], h = await open([], other)
      await openProject(slug); await start(h)
      const sent = writes(h).length, [call] = h.calls.filter(c => !c.done && c.path === read && c.options.method === 'GET')
      assert.ok(call, kind)
      return { h, call, sent, value: answerOf(read, 1, other) }
    }
    // What the row says after the return. The write has not started, so no move runs and no preview is open.
    const returned = (kind, note = kind, says = PLACE) => {
      const { slug, offers } = READ_FIRST[kind]
      assert.equal(isOpen(), slug, note); assert.deepEqual(notices().filter(text => [PLACE, CLOSED].includes(text)), [says], note)
      assert.deepEqual([hasButton(offers), hasButton('Confirm'), pageText().includes('What will happen'), pageText().includes('Check both machines: running')], [true, false, false, false], note)
    }
    const others = {}
    const KINDS = [['confirm', '`Confirm` of a move'], ['continue', '`Continue` of a move'], ['owner', '`Confirm` of `It runs on <M>`']]
    for (const [kind, name] of KINDS) {
      const { other, offers } = READ_FIRST[kind]
      others['the window shows another host or profile during the read of ' + name] = async () => {
        for (const [atom, there, here] of PLACES) {
          for (const works of [true, false]) {
            const { h, call, sent, value } = await clicked(kind), note = there + ', ' + works
            atom.set(there); render(); await settle()
            await end(call, works ? value : LOST); await serve(h, 1, [], other)
            assert.equal(writes(h).length, sent, note); assert.ok(!pageText().includes(PLACE), note)
            atom.set(here); render(); await settle(); await serve(h, 1, [], other)
            returned(kind, note); assert.equal(writes(h).length, sent, note)
            // The sentence stands until the next click on a control of the row.
            await click(offers); assert.ok(!pageText().includes(PLACE), note)
          }
        }
      }
      others['the page is closed during the read of ' + name + ', and the host changes or not'] = async () => {
        for (const [atom, there, here] of PLACES) {
          const { h, call, sent, value } = await clicked(kind)
          leave(); atom.set(there); await end(call, value)
          assert.equal(writes(h).length, sent, there)
          atom.set(here); await back(h, [], other); returned(kind, there)
        }
        const { h, call, sent, value } = await clicked(kind)
        leave(); await end(call, value); assert.equal(writes(h).length, sent, 'the same host gets no write either')
        await back(h, [], other); returned(kind, 'the same host', CLOSED)
      }
    }
    others['the sentence of a move that was not sent goes away with `Refresh`, and belongs to one project'] = async () => {
      const { h, call, value } = await clicked('confirm')
      connectionId.set('server'); render(); await settle(); await end(call, value); await serve(h)
      connectionId.set('local'); render(); await settle(); await serve(h, 1, [], alone([local(1), { ...remote, key: 'another' }]))
      await visitProject('gadgets', () => assert.ok(!pageText().includes(PLACE), 'another project with the slug'))
      await click('Refresh'); await serve(h); await visitProject('gadgets', () => assert.ok(!pageText().includes(PLACE)))
      const next = await clicked('confirm')
      connectionId.set('server'); render(); await settle(); await end(next.call, next.value); await serve(next.h)
      connectionId.set('local'); render(); await settle(); await serve(next.h); returned('confirm')
      await click('Back to projects'); assert.ok(textOf(projectButton('gadgets')).includes('Check move details.'))
      await openProject('gadgets'); await click('Refresh'); await serve(next.h); assert.ok(!pageText().includes(PLACE))
    }
    // The page and the settings are closed, so no part of the page tells the store about the new host.
    const saving = async () => {
      const h = await open(); await click('Clients'); await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Inc')
      const from = h.calls.length; await click('Save client'); leave()
      return { h, read: h.calls[from] }
    }
    others['the page and the settings are closed, and the host changes between the two requests of `Save client`'] = async () => {
      for (const [atom, there, here] of PLACES) {
        const { h, read } = await saving(); atom.set(there)
        await end(read, { clients: CLIENTS }); assert.deepEqual(writes(h), [], there)
        atom.set(here); await back(h); await click('Clients')
        assert.deepEqual([val('ifp-c-name-acme'), alerts(), buttonDisabled('Save client')], ['Acme Inc', [PLACE], false], there)
      }
    }
    others['the page and the settings are closed, and the host changes between the two requests of a new channel'] = async () => {
      const h = await open(); await openProject('widgets'); await click('Edit channel'); await serve(h); await click('Create channel "widgets"')
      const [made] = posts(h, NAMES); leave(); connectionId.set('server')
      await end(made, { channel: { id: '700000000000000007', name: 'widgets' }, created: { category: false, channel: true } }); assert.deepEqual(writes(h).map(c => c[0]), ['POST'])
      connectionId.set('local'); await back(h); assert.equal(isOpen(), 'widgets'); assert.deepEqual(alerts(), [CHANNEL_MADE])
    }
    others['the connection is lost between the two requests of `Save client`'] = async () => {
      // The app names no host. That is a pause, and not another host (12.99).
      const pause = await saving(); gateway.set('closed'); connectionId.set(null)
      await end(pause.read, { clients: CLIENTS }); assert.deepEqual(writes(pause.h), [['PATCH', '/clients/acme', { name: 'Acme Inc' }]])
      gateway.set('open'); connectionId.set('local')
      // The app names another host already, and its connection is not open yet.
      const early = await saving(); gateway.set('connecting'); connectionId.set('server')
      await end(early.read, { clients: CLIENTS }); assert.deepEqual(writes(early.h), [])
    }
    others['the host changes before the page sends a request a second time over HTTP'] = async () => {
      const log = globalThis.__host
      for (const [method, there, sent] of [['PUT', 'server', 0], ['PUT', 'local', 1], ['GET', 'server', 1]]) {
        log.rpc = true; log.requests = []
        try {
          const h = makeCtx(); plugin.register(h.ctx)
          const got = h.registered.find(c => c.area === sdk.ROUTES_AREA).render().props.api.call(method, '/settings', undefined, 1000)
          const error = got.then(() => '', e => e.message)
          connectionId.set(there); log.requests[0].reject(Object.assign(new Error('unknown method'), { code: -32601 })); await settle()
          assert.equal(h.calls.length, sent, method + ' ' + there)
          if (sent) h.calls[0].resolve({})
          assert.equal(await error, sent ? '' : PLACE)
        } finally { log.rpc = false; connectionId.set('local') }
      }
    }

    // `Add project`.
    const FRESH = { ...w('fresh', 'acme'), cards: {}, openCards: [] }, withFresh = alone([local(1), remote, FRESH])
    const addForm = () => ['ifp-client', 'ifp-slug', 'ifp-folder'].map(val).concat(byId('ifp-source-path').props.checked)
    const typeAdd = async () => { await click('Add project'); await type('ifp-client', 'acme'); await type('ifp-slug', 'fresh'); await choose('ifp-source-path'); await type('ifp-folder', '/src/fresh') }
    const ADD = ['acme', 'fresh', '/src/fresh', true], NO_ADD = ['', '', '', false]
    others['the text of `Add project` after the page was closed and opened again'] = async () => {
      const h = await open(); await typeAdd(); leave(); await back(h)
      assert.ok(!has('ifp-slug'), 'the form is closed'); await click('Add project'); assert.deepEqual(addForm(), ADD)
      await click('Hide the form'); await click('Add project'); assert.deepEqual(addForm(), ADD, '`Hide the form` keeps it')
      const go = async value => { connectionId.set(value); render(); await settle(); await serve(h) }
      await go('server'); await click('Add project'); assert.deepEqual(addForm(), NO_ADD, 'another host has its own form')
      await go('local'); await click('Add project'); assert.deepEqual(addForm(), ADD)
      await click('Cancel'); await click('Add project'); assert.deepEqual(addForm(), NO_ADD, '`Cancel` empties it')
      assert.deepEqual(writes(h), [])
    }
    others['an add that is on its way when the page is closed'] = async () => {
      const SENDING = 'Sending… Creating the repository, cloning and creating the board can take a minute.'
      for (const during of ['closed', 'open again', 'form open again']) {
        const h = await open(); await typeAdd(); await click('Add project'); assert.ok(pageText().includes(SENDING)); leave()
        const [call] = posts(h, '/projects')
        if (during !== 'closed') await back(h)
        if (during === 'form open again') {
          await click('Add project'); assert.deepEqual(addForm(), ADD)
          assert.ok(pageText().includes(SENDING) && buttonDisabled('Add project') && buttonDisabled('Cancel'))
          button('Add project').props.onClick(); render(); await settle(); assert.equal(posts(h, '/projects').length, 1, 'no second send')
        }
        await end(call, { project: w('fresh', 'acme'), warnings: [] })
        if (during === 'closed') await back(h, [], withFresh)
        await serve(h, 1, [], withFresh)
        assert.equal(isOpen(), during === 'form open again' ? 'fresh' : null, during)
        assert.ok(pageText().includes('Project fresh was added.'), during) // also in a page that opens later (12.130)
        if (isOpen()) await click('Back to projects')
        assert.ok(projectButton('fresh'), during + ': the list is read again')
        await click('Add project'); assert.deepEqual([addForm(), alerts(), pageText().includes('Sending…')], [NO_ADD, [], false], during)
      }
    }
    others['the form of `Add project` is hidden while its request runs'] = async () => {
      const h = await open(); await typeAdd(); await click('Add project'); await click('Hide the form')
      await end(posts(h, '/projects')[0], { project: w('fresh', 'acme'), warnings: [] }); await serve(h, 1, [], withFresh)
      assert.equal(isOpen(), null); assert.ok(projectButton('fresh') && pageText().includes('Project fresh was added.'))
      await click('Add project'); assert.deepEqual(addForm(), NO_ADD)
    }
    others['an add that fails after the page was closed'] = async () => {
      for (const during of ['closed', 'form open again']) {
        const h = await open(); await typeAdd(); await click('Add project'); leave()
        if (during !== 'closed') { await back(h); await click('Add project') }
        await end(posts(h, '/projects')[0], LOST)
        if (during === 'closed') { await back(h); await click('Add project') }
        assert.deepEqual([addForm(), alerts(), buttonDisabled('Add project')], [ADD, ['It took too long.'], false], during)
        await click('Add project'); assert.deepEqual([posts(h, '/projects').length, alerts()], [2, []], 'it can be sent again')
      }
    }
    others['the host changes between the two requests of `Add project` with a new client'] = async () => {
      for (const closed of [false, true]) {
        const h = await open(); await typeAdd(); await type('ifp-client', '__new__'); await type('ifp-new-client', 'new'); await click('Add project')
        if (closed) leave()
        connectionId.set('server'); if (!closed) { render(); await settle() }
        await end(posts(h, '/clients')[0], { client: { slug: 'new' } }); await serve(h)
        assert.deepEqual(writes(h), [['POST', '/clients', { slug: 'new' }]])
        connectionId.set('local'); if (closed) await back(h); else { render(); await settle(); await serve(h) }
        await click('Add project'); assert.deepEqual([val('ifp-client'), has('ifp-new-client'), val('ifp-slug'), alerts()], ['new', false, 'fresh', [CLIENT_MADE]])
      }
    }

    // ---- contract 12.124: a move that starts always shows, and a refused form says what was done. The contract names each case ----
    const starts = {}
    const go = async (atom, value) => { atom.set(value); render(); await settle() }
    for (const [kind, name] of KINDS) {
      const { other, read, offers } = READ_FIRST[kind]
      starts['the window shows another host or profile and then the first one again, during the read of ' + name] = async () => {
        for (const [atom, there, here] of PLACES) {
          for (const works of [true, false]) {
            const { h, call, sent, value } = await clicked(kind), note = there + ', ' + works
            await go(atom, there); await serve(h, 1, [read], other)
            await go(atom, here); await serve(h, 1, [read], other); assert.ok(!call.done, note)
            await end(call, works ? value : LOST); await serve(h, 1, [], other)
            assert.equal(writes(h).length, sent, note); returned(kind, note, CLOSED)
            await click(offers); assert.ok(!pageText().includes(CLOSED), note + ': until the next click')
          }
        }
      }
      starts['the page is closed and opened again during the read of ' + name] = async () => {
        const { h, call, sent, value } = await clicked(kind)
        leave(); await back(h, [read], other); assert.ok(!call.done && !pageText().includes(CLOSED))
        await end(call, value); await serve(h, 1, [], other)
        assert.equal(writes(h).length, sent); returned(kind, kind, CLOSED)
        await click('Refresh'); await serve(h, 1, [], other); assert.ok(!pageText().includes(CLOSED), 'until `Refresh`')
      }
    }

    // A move that went out, and then the page is closed. The state file can still be from before the move.
    const MOVE = MOVES[1], moving = state => ({ [MOVE]: { ...FAILED, run: 'r2', message: null, ...state } })
    const RUNS = moving({ state: 'running', step: 'take', at: null }), DONE = { ...moving({ state: 'done', step: 'release', result: { warnings: [], gateway: {} } }), ...alone([local(1), { ...remote, owner: 'local' }]) }
    const poll = async (h, other) => { assert.equal(h.polls.size, 1); const [fn] = h.polls; h.polls.delete(fn); fn(); await settle(); await serve(h, 1, [], other) }
    const step = name => pageText().includes(name + ': running')
    const sentMove = async kind => {
      const { h, call, value } = await clicked(kind); await end(call, value)
      const post = posts(h, MOVE).at(-1); assert.ok(!post.done && !post.options.body.dryRun)
      return { h, post, count: writes(h).length }
    }
    for (const [kind, name] of KINDS.slice(0, 2)) {
      const { other, offers } = READ_FIRST[kind]
      starts['the page is closed after ' + name + ' sent its request'] = async () => {
        const { h, post, count } = await sentMove(kind); leave()
        const from = reads(h, MOVE).length; await back(h, [], other)
        assert.ok(reads(h, MOVE).length > from, 'the next page reads the state at once')
        for (let i = 0; i < 5; i++) { assert.deepEqual([step('Check both machines'), hasButton(offers)], [true, false], 'an old state of the file, read ' + i); await poll(h, other) }
        await poll(h, RUNS); assert.ok(step('Set up on the new machine'))
        await end(post, {}); await poll(h, DONE); assert.ok(pageText().includes('gadgets runs on this machine now.'))
        assert.equal(writes(h).length, count)
      }
    }
    starts['the page is closed after a move sent its request, and the move does not start'] = async () => {
      const { h, post } = await sentMove('confirm'); leave(); await back(h); await end(post, LOST)
      for (let i = 0; i < 3; i++) { assert.ok(step('Check both machines')); await poll(h) }
      assert.ok(pageText().includes('The move did not start.') && hasButton('Continue')); assert.equal(h.polls.size, 0)
      // The next page knows only the file.
      leave(); await back(h); assert.ok(hasButton('Bring to this machine') && !step('Check both machines'))
    }
    starts['the page is closed after `Confirm` of `It runs on <M>` sent its request'] = async () => {
      for (const works of [true, false]) {
        const { h, call, value } = await clicked('owner'); await end(call, value); leave(); await back(h, [], BOTH)
        const lists = reads(h, LIST).length, named = { ...BOTH, ...alone([{ ...local(1), owner: 'lab' }]) }
        await end(posts(h, '/projects/widgets/owner')[0], works ? { warnings: [] } : LOST); await serve(h, 1, [], named)
        assert.equal(reads(h, LIST).length, lists + 1); assert.ok(pageText().includes('Runs on lab'))
      }
    }
    starts['the read of a closed page ends after the next page sent the move'] = async () => {
      const { h, call, value } = await clicked('continue'); leave(); await back(h, [], { ...READ_FIRST.continue.other })
      // `back` answers each read, so the first page has said its sentence. The click takes it away.
      assert.ok(call.done); returned('continue', 'before', CLOSED)
      const again = await clicked('continue'); leave(); await back(again.h, [MOVE], READ_FIRST.continue.other)
      const [, second] = again.h.calls.filter(c => !c.done && c.path === MOVE); await end(second, value)
      await click('Continue'); const third = again.h.calls.filter(c => !c.done && c.path === MOVE).at(-1)
      await end(third, value); assert.equal(writes(again.h).length, again.sent + 1)
      await end(again.call, value); assert.equal(writes(again.h).length, again.sent + 1, 'one move')
      assert.ok(step('Check both machines') && !pageText().includes(CLOSED))
    }

    // The two forms whose first request is a write.
    const ADDED = ['POST', '/projects', { client: 'new', slug: 'fresh', path: '/src/fresh' }]
    const newClient = async () => { const h = await open(); await typeAdd(); await type('ifp-client', '__new__'); await type('ifp-new-client', 'new'); await type('ifp-new-name', 'New one'); await click('Add project'); return h }
    starts['a second click on `Add project` after the client was created'] = async () => {
      for (const why of ['host', 'closed', 'error']) {
        const h = await newClient(), first = ['POST', '/clients', { slug: 'new', name: 'New one' }]
        if (why === 'closed') leave()
        if (why !== 'error') { connectionId.set('server'); if (why === 'host') { render(); await settle() } }
        await end(posts(h, '/clients')[0], { client: { slug: 'new' } })
        if (why === 'error') { await end(posts(h, '/projects')[0], LOST); await serve(h) } else {
          await serve(h); connectionId.set('local')
          if (why === 'closed') await back(h); else { render(); await settle(); await serve(h) }
          await click('Add project')
        }
        assert.deepEqual(alerts(), [why === 'error' ? 'It took too long.' : CLIENT_MADE], why)
        assert.deepEqual([val('ifp-client'), has('ifp-new-client'), options('ifp-client').filter(o => o.value === 'new').length], ['new', false, 1], why)
        await click('Add project'); assert.deepEqual(writes(h), [first, ...(why === 'error' ? [ADDED] : []), ADDED], why)
        await end(posts(h, '/projects').at(-1), { project: w('fresh', 'new'), warnings: [] }); await serve(h, 1, [], withFresh)
        if (isOpen()) await click('Back to projects')
        await click('Add project'); assert.deepEqual([addForm(), alerts()], [NO_ADD, []], why + ': the form is empty after it')
      }
    }
    // `created`: what the server says about the channel. An older server can leave it out.
    const channelAgain = async (created, says) => {
      const ID = '700000000000000007', LINK = ['PATCH', '/projects/widgets', { discordChannel: ID }]
      const make = ['POST', NAMES, { name: 'widgets', client: 'acme' }]
      for (const label of ['Use this channel', 'Create channel "widgets"']) {
        for (const why of ['host', 'closed', 'error']) {
          const note = label + ', ' + why, h = await open(); await openProject('widgets'); await click('Edit channel'); await serve(h); await click('Create channel "widgets"')
          const [made] = posts(h, NAMES)
          if (why === 'closed') leave()
          if (why !== 'error') { connectionId.set('server'); if (why === 'host') { render(); await settle() } }
          await end(made, { channel: { id: ID, name: 'widgets', category: null }, ...(created ? { created } : {}) })
          if (why === 'error') { await end(posts(h, '/projects/widgets')[0], LOST); await serve(h) } else {
            await serve(h); connectionId.set('local')
            if (why === 'closed') await back(h); else { render(); await settle(); await serve(h) }
          }
          assert.deepEqual(alerts(), [why === 'error' ? 'It took too long.' : says], note)
          assert.deepEqual([val('ifp-channel-key-widgets'), options('ifp-channel-key-widgets').at(-1)], [ID, { value: ID, label: '#widgets', disabled: false }], note)
          await click(label); assert.deepEqual(writes(h), [make, ...(why === 'error' ? [LINK] : []), LINK], note)
          await end(posts(h, '/projects/widgets').at(-1), { project: local(1) }); await serve(h)
          assert.ok(!has('ifp-channel-key-widgets'), note + ': the form is closed after it')
        }
      }
    }
    starts['a second click in the form of a channel after the channel was created'] = async () => {
      await channelAgain({ category: false, channel: true }, CHANNEL_MADE)
      await channelAgain(null, CHANNEL_MADE)
    }
    starts['a second click in the form of a channel after the server found an older channel'] = async () => {
      const FOUND = 'The window is connected to another host or profile now. The channel widgets was there already, and this form linked nothing.'
      // The category is another question: the server can make it for a client and still find the channel.
      for (const category of [false, true]) await channelAgain({ category, channel: false }, FOUND)
    }
    // What the page says after the first request, by the answer of the server.
    const NEW_HOST = 'The window is connected to another host or profile now. ', NEW_PROJECT = 'This is another project now. '
    const doneWith = name => [[{ category: false, channel: true }, `The channel ${name} was created, and it is not linked yet.`],
      [{ category: false, channel: false }, `The channel ${name} was there already, and this form linked nothing.`]]
    const channelOf = (name, created) => ({ channel: { id: '700000000000000007', name, category: null }, created })
    const makeChannel = async () => { const h = await open(); await openProject('widgets'); await click('Edit channel'); await serve(h); await click('Create channel "widgets"'); return h }
    starts['a client `aborted` or a channel `build-aborted` in the sentence of a refused form'] = async () => {
      for (const [atom, there, here] of PLACES) {
        const h = await open(); await typeAdd(); await type('ifp-client', '__new__'); await type('ifp-new-client', 'aborted'); await click('Add project')
        await go(atom, there); await end(posts(h, '/clients')[0], { client: { slug: 'aborted' } }); await serve(h)
        await go(atom, here); await serve(h); await click('Add project')
        assert.deepEqual(alerts(), [NEW_HOST + 'The client aborted was created, and the project was not.'], there)
        for (const [created, done] of doneWith('build-aborted')) {
          const c = await makeChannel(); await go(atom, there); await end(posts(c, NAMES)[0], channelOf('build-aborted', created)); await serve(c)
          await go(atom, here); await serve(c); assert.deepEqual(alerts(), [NEW_HOST + done], there)
        }
      }
      // The filter stays for an error of the network.
      const h = await makeChannel(); await end(posts(h, NAMES)[0], new Error('The operation was aborted'))
      assert.deepEqual(alerts(), ['No answer within 620 seconds. The request may still be running on the host: reload the page in a while.'])
    }
    starts['another project gets the slug before the second request of a new channel'] = async () => {
      const swapped = alone([{ ...local(1), key: 'another' }, remote]), ID = '700000000000000007', LINK = ['PATCH', '/projects/widgets', { discordChannel: ID }]
      const outside = () => findAll('div', n => n.kids.length > 1 && textOf(n.kids[0]) === 'Channel of widgets').map(n => flat(textOf(n)))
      const swap = async h => { await click('Back to projects'); await click('Refresh'); await serve(h, 1, [], swapped) }
      for (const name of ['widgets', 'build-aborted']) {
        for (const [created, done] of doneWith(name)) {
          for (const when of ['during the first request', 'after the host was refused', 'after the second request failed']) {
            const h = await makeChannel(), [made] = posts(h, NAMES), note = [name, created.channel, when].join(', ')
            if (when === 'during the first request') await swap(h)
            if (when === 'after the host was refused') await go(connectionId, 'server')
            await end(made, channelOf(name, created))
            if (when === 'after the host was refused') { await serve(h); await go(connectionId, 'local'); await serve(h); assert.deepEqual(alerts(), [NEW_HOST + done], note) }
            if (when === 'after the second request failed') { await end(posts(h, '/projects/widgets')[0], LOST); await serve(h) }
            if (when !== 'during the first request') await swap(h)
            const says = NEW_PROJECT + (when === 'after the second request failed' ? 'It took too long.' : done)
            assert.deepEqual(outside(), [`Channel of widgets ${says} Channel id Close`], note)
            assert.equal(val('ifp-answer-widgets-channel'), ID, note)
            assert.deepEqual(writes(h).slice(1), when === 'after the second request failed' ? [LINK] : [], note)
          }
        }
      }
    }
    // The backend loses its RPC methods between the two requests, so the page would send the second one again over HTTP (12.119).
    starts['the host changes before the second request of a form goes out again over HTTP'] = async () => {
      const log = globalThis.__host, body = value => ({ done: true, status: 200, body: value })
      const answer = async () => {
        for (let round = 0; round < 20; round++) {
          const reads = log.requests.filter(r => !r.done && r.params.method === 'GET'); if (!reads.length) return
          reads.forEach(r => r.resolve(body(answerOf(r.params.path, 1, {})))); await settle()
        }
        throw new Error('the page asks without an end')
      }
      const sent = () => log.requests.filter(r => !r.done && r.params.method !== 'GET')
      const forms = [['/projects', { client: { slug: 'new' } }, 'The client new was created, and the project was not.',
        async () => { await typeAdd(); await type('ifp-client', '__new__'); await type('ifp-new-client', 'new'); await click('Add project') }],
      ...doneWith('widgets').map(([created, done]) => ['/projects/widgets', channelOf('widgets', created), done,
        async () => { await openProject('widgets'); await click('Edit channel'); await answer(); await click('Create channel "widgets"') }])]
      for (const [path, first, done, start] of forms) {
        log.rpc = true; log.requests = []
        try {
          startTab = 'projects'; const h = makeCtx(); mountRoot(h); await answer(); await start()
          sent()[0].resolve(body(first)); await settle()
          const [second] = sent(); assert.equal(second.params.path, path)
          connectionId.set('server'); second.reject(Object.assign(new Error('unknown method'), { code: -32601 })); await settle(); await answer(); await go(connectionId, 'local')
          await answer(); if (path === '/projects') await click('Add project')
          assert.deepEqual([alerts(), h.calls.length], [[NEW_HOST + done], 0])
        } finally { log.rpc = false; log.requests = []; connectionId.set('local') }
      }
    }

    starts['a newer report of a move takes the kept sentence away'] = async () => {
      const reports = { done: [DONE, 'gadgets runs on this machine now.'], running: [RUNS, 'Set up on the new machine: running'],
        failed: [moving({ message: 'Another reason.' }), 'Another reason.'] }
      for (const kind of ['confirm', 'continue']) {
        for (const [state, [after, text]] of Object.entries(reports)) {
          for (const says of [PLACE, CLOSED]) {
            const { other } = READ_FIRST[kind], note = [kind, state, says].join(', ')
            // The sentence comes first, and then another window moves the project.
            const { h, call, value } = await clicked(kind); leave()
            if (says === PLACE) connectionId.set('server')
            await end(call, value); connectionId.set('local')
            await back(h, [], other); returned(kind, note, says)
            leave(); await back(h, [], after)
            assert.deepEqual([pageText().includes(text), pageText().includes(says)], [true, false], note)
          }
          // The report comes first, and then the read of the closed page ends.
          const { h, call, value } = await clicked(kind); leave(); await back(h, [MOVE], after)
          await end(h.calls.filter(c => !c.done && c.path === MOVE).at(-1), after[MOVE]); await serve(h, 1, [MOVE], after)
          await end(call, value)
          assert.deepEqual([pageText().includes(text), pageText().includes(CLOSED)], [true, false], kind + ', ' + state + ', the report first')
        }
      }
      // The page of the click did not know the last move. The first state after it is an older one.
      const h = await open([MOVE]); await fail(h, MOVE, LOST); await openProject('gadgets'); await READ_FIRST.confirm.start(h)
      const call = pending(h, MOVE); leave(); await end(call, LOST)
      const older = READ_FIRST.continue.other; await back(h, [], older); returned('continue', 'an older report', CLOSED)
      leave(); await back(h, [], RUNS); assert.ok(!pageText().includes(CLOSED))
    }
    starts['the kept sentence does not come back when a later page cannot read the last move'] = async () => {
      // A page that is opened again, and its read of the last move fails.
      const blind = async (h, other) => { leave(); await back(h, [MOVE], other); await fail(h, MOVE, LOST); assert.ok(pageText().includes('The state of the last move is not known.')) }
      for (const kind of ['confirm', 'continue']) {
        const { other } = READ_FIRST[kind]
        for (const [state, after] of Object.entries({ done: DONE, running: RUNS, failed: moving({ message: 'Another reason.' }) })) {
          for (const says of [PLACE, CLOSED]) {
            const { h, call, value } = await clicked(kind), note = [kind, state, says].join(', '); leave()
            if (says === PLACE) connectionId.set('server')
            await end(call, value); connectionId.set('local')
            await blind(h, other); assert.ok(pageText().includes(says), note + ': no newer report yet')
            leave(); await back(h, [], after); assert.ok(!pageText().includes(says), note)
            await blind(h, after); assert.ok(!pageText().includes(says), note + ': after the report')
          }
          // The report comes first, and then the read of the closed page ends.
          const { h, call, value } = await clicked(kind), note = [kind, state, 'the report first'].join(', '); leave(); await back(h, [MOVE], after)
          await end(h.calls.filter(c => !c.done && c.path === MOVE).at(-1), after[MOVE]); await serve(h, 1, [MOVE], after)
          await end(call, value); await blind(h, after); assert.ok(!pageText().includes(CLOSED), note)
        }
      }
    }

    // ---- contract 12.130: the result of a write is kept when its page was closed. The contract names each case ----
    const results = {}
    const ADD_WARNING = 'The channel has no topic yet.', RESTART = 'hermes -p default gateway restart'
    const ADD_RESULT = { project: w('fresh', 'acme'), warnings: [ADD_WARNING], gateway: { restart: true, command: RESTART } }
    const ADD_BOX = `Project fresh was added. Close A new Discord route applies after the gateway is restarted (${RESTART}). ${ADD_WARNING}`
    // The whole box of the last add, once for each time that it is on the page.
    const addBoxes = () => findAll('div', n => n.kids.length && flat(textOf(n.kids[0])).startsWith('Project fresh was added.') && n.kids[0].tag === 'div').map(n => flat(textOf(n)))
    const hostTo = async (h, atom, value, other = {}) => { await go(atom, value); await serve(h, 1, [], other) }
    // An add that ends after its page was closed.
    const closedAdd = async (value = ADD_RESULT) => {
      const h = await open(); await typeAdd(); await click('Add project'); leave()
      await end(posts(h, '/projects').at(-1), value); return h
    }
    results['an add with a warning and a restart ends after the page was closed'] = async () => {
      const h = await closedAdd(); await back(h, [], withFresh)
      assert.deepEqual([addBoxes(), isOpen(), alerts()], [[ADD_BOX], null, []])
      // Until `Close`, also when the operator goes elsewhere before.
      leave(); await back(h, [], withFresh); assert.deepEqual(addBoxes(), [ADD_BOX])
      await click('Close'); assert.deepEqual(addBoxes(), [])
      leave(); await back(h, [], withFresh); assert.deepEqual(addBoxes(), [], 'it does not come back')
    }
    results['an add ends after the page was closed, with only a warning, only a restart, or none'] = async () => {
      const { gateway, ...warned } = ADD_RESULT
      for (const [value, says] of [[warned, `Project fresh was added. Close ${ADD_WARNING}`], [{ ...ADD_RESULT, warnings: [] }, ADD_BOX.slice(0, -ADD_WARNING.length - 1)],
        [{ project: ADD_RESULT.project }, 'Project fresh was added. Close']]) {
        const h = await closedAdd(value); await back(h, [], withFresh); assert.deepEqual(addBoxes(), [says])
      }
    }
    results['the next add takes the kept result of an add away'] = async () => {
      for (const works of [true, false]) {
        const h = await closedAdd(); await back(h, [], withFresh); assert.deepEqual(addBoxes(), [ADD_BOX])
        await typeAdd(); await type('ifp-slug', 'newer'); await type('ifp-folder', '/src/newer'); await click('Add project'); assert.deepEqual(addBoxes(), [])
        leave(); await end(posts(h, '/projects').at(-1), works ? { project: w('newer', 'acme'), warnings: [] } : LOST); await back(h, [], works ? alone([local(1), remote, FRESH, { ...FRESH, ...w('newer', 'acme') }]) : withFresh)
        assert.deepEqual([addBoxes(), pageText().includes('Project newer was added.')], [[], works])
      }
    }
    results['another host or profile does not show the kept result of an add'] = async () => {
      for (const [atom, there, here] of PLACES) {
        // The page is closed, and the window shows the other host before the add ends or after it.
        for (const when of ['before', 'after']) {
          const h = await open(); await typeAdd(); await click('Add project'); leave()
          if (when === 'before') atom.set(there)
          await end(posts(h, '/projects')[0], ADD_RESULT); atom.set(there)
          await back(h); assert.deepEqual([addBoxes(), pageText().includes(ADD_WARNING)], [[], false], there + ', ' + when)
          await hostTo(h, atom, here, withFresh); assert.deepEqual(addBoxes(), [ADD_BOX], there + ', ' + when)
          atom.set(here)
        }
        // The change of the host closes the page.
        const h = await open(); await typeAdd(); await click('Add project'); await hostTo(h, atom, there)
        await end(posts(h, '/projects')[0], ADD_RESULT); await serve(h); assert.deepEqual(addBoxes(), [])
        await hostTo(h, atom, here, withFresh); assert.deepEqual([addBoxes(), !!projectButton('fresh')], [[ADD_BOX], true])
        atom.set(here)
      }
    }

    const OWNER = '/projects/widgets/owner', OWNER_WARNING = 'The guide of the channel stays.', GATEWAY = 'Restart the gateway of this machine.'
    const NAMED = { ...BOTH, ...alone([{ ...local(1), owner: 'lab' }]) }, OWNER_RESULT = { warnings: [OWNER_WARNING], gateway: { restart: true, command: RESTART } }
    // What the open project says about the choice of the owner, in its order.
    const ownerSays = () => findAll('div').map(n => flat(textOf(n))).filter(text => [OWNER_WARNING, GATEWAY].includes(text))
    const inWidgets = async () => { let says; await visitProject('widgets', () => { says = ownerSays() }); return says }
    const sentOwner = async () => { const { h, call, value } = await clicked('owner'); await end(call, value); return { h, post: posts(h, OWNER).at(-1) } }
    const closedOwner = async (value = OWNER_RESULT) => { const { h, post } = await sentOwner(); leave(); await end(post, value); return h }
    results['the choice of an owner with a warning and a restart ends after the page was closed'] = async () => {
      const h = await closedOwner(); await back(h, [], NAMED)
      assert.equal(isOpen(), 'widgets'); assert.deepEqual(ownerSays(), [OWNER_WARNING, GATEWAY])
      // As in an open page: the list and the way back keep it, and it goes away with the page that has shown it.
      await click('Back to projects'); assert.ok(pageText().includes('Check move details.')); assert.deepEqual(await inWidgets(), [OWNER_WARNING, GATEWAY])
      leave(); await back(h, [], NAMED); assert.ok(!pageText().includes('Check move details.')); assert.deepEqual(await inWidgets(), [], 'it does not come back')
    }
    results['the choice of an owner ends after the page was closed, with only a warning, only a restart, or none'] = async () => {
      for (const [value, says] of [[{ warnings: [OWNER_WARNING] }, [OWNER_WARNING]], [{ gateway: OWNER_RESULT.gateway }, [GATEWAY]], [{ warnings: [] }, []]]) {
        const h = await closedOwner(value); await back(h, [], NAMED); assert.deepEqual(ownerSays(), says)
      }
    }
    results['the kept result of an owner waits until a page shows the project'] = async () => {
      const { h, post } = await sentOwner(); await click('Back to projects'); leave(); await end(post, OWNER_RESULT)
      for (let i = 0; i < 2; i++) { await back(h, [], NAMED); assert.equal(isOpen(), null); assert.ok(pageText().includes('Check move details.'), 'page ' + i); leave() }
      await back(h, [], NAMED); assert.deepEqual(await inWidgets(), [OWNER_WARNING, GATEWAY])
      leave(); await back(h, [], NAMED); assert.deepEqual(await inWidgets(), [])
    }
    results['the next choice of an owner, or a move, takes the kept result of an owner away'] = async () => {
      for (const works of [true, false]) {
        const h = await closedOwner(); await back(h, [], BOTH); assert.deepEqual(ownerSays(), [OWNER_WARNING, GATEWAY])
        await click('It runs on lab'); await click('Confirm'); await serve(h, 1, [], BOTH); const post = posts(h, OWNER).at(-1); assert.ok(!post.done)
        assert.deepEqual(ownerSays(), []); leave(); await end(post, works ? { warnings: [] } : LOST)
        await back(h, [], NAMED); assert.deepEqual(ownerSays(), [], 'works: ' + works)
      }
      const h = await closedOwner(); await back(h, [], NAMED); assert.deepEqual(ownerSays(), [OWNER_WARNING, GATEWAY])
      await click('Bring to this machine'); await click('Show what will happen'); await end(posts(h, MOVES[0]).at(-1), { ...PREVIEW, slug: 'widgets' })
      await click('Move the project'); await click('Confirm'); await serve(h, 1, [], NAMED); assert.ok(!posts(h, MOVES[0]).at(-1).options.body.dryRun)
      assert.deepEqual(ownerSays(), [])
    }
    results['another host, another profile or another project does not show the kept result of an owner'] = async () => {
      for (const [atom, there, here] of PLACES) {
        for (const when of ['before', 'after']) {
          const { h, post } = await sentOwner(); leave(); if (when === 'before') atom.set(there)
          await end(post, OWNER_RESULT); atom.set(there)
          await back(h, [], NAMED); assert.ok(!pageText().includes('Check move details.')); assert.deepEqual(await inWidgets(), [], there + ', ' + when)
          await hostTo(h, atom, here, NAMED); assert.equal(isOpen(), 'widgets'); assert.deepEqual(ownerSays(), [OWNER_WARNING, GATEWAY], there + ', ' + when)
          atom.set(here)
        }
      }
      const h = await closedOwner(); await back(h, [], alone([{ ...local(1), owner: 'lab', key: 'another' }]))
      assert.ok(!pageText().includes('Check move details.')); assert.deepEqual(await inWidgets(), [])
    }

    // A backend with the RPC methods (12.15). After 20 seconds it gives a job, and the page asks for the answer with `wait`.
    // `send` makes the write of a case and gives its request. The default is an add.
    const sendAdd = async answer => {
      await answer(); await typeAdd(); await click('Add project')
      const [add] = globalThis.__host.requests.filter(r => r.params.method === 'POST'); assert.equal(add.params.path, '/projects')
      return add
    }
    const viaJobs = async (run, send = sendAdd) => {
      const log = globalThis.__host, body = value => ({ done: true, status: 200, body: value }), JOB = 'c'.repeat(32), RUNNING = { done: false, job: JOB }
      const answer = async (other = {}) => {
        for (let round = 0; round < 20; round++) {
          const reads = log.requests.filter(r => !r.done && r.params.method === 'GET'); if (!reads.length) return
          reads.forEach(r => r.resolve(body(answerOf(r.params.path, 1, other)))); await settle()
        }
        throw new Error('the page asks without an end')
      }
      const waits = () => log.requests.filter(r => r.method === 'plugin.issue-flow-projects.wait')
      const settleWait = async value => { const call = waits().at(-1); assert.ok(!call.done); if (value instanceof Error) call.reject(value); else call.resolve(value); await settle() }
      log.rpc = true; log.requests = []
      try {
        startTab = 'projects'; const h = makeCtx(); mountRoot(h); const write = await send(answer)
        write.resolve(RUNNING); await settle(); assert.deepEqual(waits().map(r => r.params), [{ job: JOB }])
        await run({ h, JOB, RUNNING, body, answer, waits, settleWait })
        assert.equal(h.calls.length, 0); assert.ok(waits().every(r => r.params.job === JOB))
        assert.equal(log.requests.filter(r => r.params.method === 'POST').length, 1, 'one add')
      } finally { log.rpc = false; log.requests = [] }
    }
    const SENDS = 'Sending… Creating the repository, cloning and creating the board can take a minute.'
    // What the `wait` of that moment ends with when the window goes to another host: the route still runs, or the connection is closed.
    const CUT = new Error('Hermes gateway unavailable')
    results['the window shows another host or profile during an add of more than 20 seconds'] = async () => {
      for (const [atom, there, here] of PLACES) {
        for (const cut of [false, true]) {
          for (const closed of [false, true]) {
            await viaJobs(async ({ h, RUNNING, body, answer, waits, settleWait }) => {
              const note = [there, cut, closed].join(', ')
              if (closed) { leave(); atom.set(there) } else { await go(atom, there); await answer() }
              await settleWait(cut ? CUT : RUNNING); time += 700000; await settle()
              assert.equal(waits().length, 1, note + ': the other host gets no `wait`')
              // The app names the first host again before its connection is open.
              gateway.set('connecting'); await go(atom, here); assert.equal(waits().length, 1, note + ': not before the connection is open')
              gateway.set('open'); await settle(); if (closed) { root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render(); render() }
              await answer(); assert.equal(waits().length, 2, note)
              assert.deepEqual(addBoxes(), []); await click('Add project'); assert.ok(pageText().includes(SENDS) && buttonDisabled('Add project'), note); assert.deepEqual(alerts(), [])
              await click('Hide the form')
              await settleWait(body(ADD_RESULT)); await answer(withFresh)
              assert.deepEqual([addBoxes(), alerts(), !!projectButton('fresh')], [[ADD_BOX], [], true], note)
            })
          }
        }
      }
    }
    results['the window goes to another host twice during an add of more than 20 seconds'] = async () => {
      await viaJobs(async ({ RUNNING, body, answer, waits, settleWait }) => {
        for (const count of [1, 2]) {
          await go(connectionId, 'server'); await answer(); await settleWait(RUNNING); assert.equal(waits().length, count)
          await go(connectionId, 'local'); await answer(); assert.equal(waits().length, count + 1)
        }
        await settleWait(body(ADD_RESULT)); await answer(withFresh); assert.deepEqual(addBoxes(), [ADD_BOX])
      })
    }
    results['the answer of an add is gone after the return to its host'] = async () => {
      const GONE_ANSWER = 'the answer of this request is gone (the gateway restarted, or it was fetched already); reload the page to see what it did'
      for (const [atom, there, here] of PLACES) {
        await viaJobs(async ({ RUNNING, answer, waits, settleWait }) => {
          await go(atom, there); await answer(); await settleWait(RUNNING); assert.equal(waits().length, 1); assert.ok(!pageText().includes(GONE_ANSWER))
          await go(atom, here); await answer(); assert.equal(waits().length, 2)
          await settleWait({ done: true, status: 410, body: { detail: GONE_ANSWER } }); await answer()
          await click('Add project'); assert.deepEqual([addForm(), alerts(), addBoxes(), buttonDisabled('Add project')], [ADD, [GONE_ANSWER], [], false])
        })
      }
    }
    results['an error of the connection at the same host ends the request as before'] = async () => {
      await viaJobs(async ({ waits, settleWait }) => {
        await settleWait(CUT); assert.deepEqual([alerts(), waits().length], [['Hermes gateway unavailable'], 1])
      })
    }

    // ---- contract 12.132: the result of an add belongs to its project. The contract names each case ----
    const belongs = {}
    // As the backend: each entry has `addedAt`, and only the list has the `key`.
    const ADDED_AT = '2026-12-27T10:00:00Z', ADDED_LATER = '2026-12-27T11:00:00Z'
    const entry = (more = {}) => ({ ...FRESH, addedAt: ADDED_AT, ...more })
    const { key: noKey, ...POSTED } = entry()
    const ADD_ANSWER = { ...ADD_RESULT, project: POSTED, created: { repo: true } }
    const listOf = (...rows) => alone([local(1), remote, ...rows])
    const OTHERS = { 'another clone': entry({ key: 'another', addedAt: ADDED_LATER }), 'the same clone': entry({ addedAt: ADDED_LATER }),
      'no clone': entry({ key: null, addedAt: ADDED_LATER }), 'another clone in the same second': entry({ key: 'another' }) }
    // A new repository, so the next step of the project begins with the text for an empty one.
    const sentAdd = async () => {
      const h = await open(); await click('Add project'); await type('ifp-client', 'acme'); await type('ifp-slug', 'fresh')
      await serve(h, 1, [], { '/github/owners': OWNERS }); await click('Add project'); return h
    }
    const endAdd = h => end(posts(h, '/projects').at(-1), ADD_ANSWER)
    const refresh = async (h, rows, held = []) => { await click('Refresh'); await serve(h, 1, held, listOf(...rows)) }
    const FOR_EMPTY = 'Load the skill project-planner', FOR_CODE = 'Load the skill project-inherit'
    const nextStep = () => [FOR_EMPTY, FOR_CODE].filter(text => pageText().includes(text))
    // The box, and each of its texts anywhere on the page.
    const addSays = () => [addBoxes(), ['Project fresh was added.', ADD_WARNING, RESTART].filter(text => pageText().includes(text))]
    const NO_RESULT = [[], []]
    const checkOther = async note => {
      assert.deepEqual(addSays(), NO_RESULT, note); await visitProject('fresh', () => assert.deepEqual([addSays(), nextStep()], [NO_RESULT, [FOR_CODE]], note))
    }
    belongs['another project gets the slug of the added one'] = async () => {
      for (const [name, other] of Object.entries(OTHERS)) {
        for (const closed of [false, true]) {
          for (const goneFirst of [false, true]) {
            const note = [name, closed, goneFirst].join(', ')
            const h = await sentAdd(); await endAdd(h); await serve(h, 1, [], listOf(entry()))
            assert.deepEqual([isOpen(), addBoxes(), nextStep()], ['fresh', [ADD_BOX], [FOR_EMPTY]], note); await click('Back to projects')
            if (goneFirst) { await refresh(h, []); assert.deepEqual(addSays(), NO_RESULT, note) }
            if (closed) { leave(); time += 31000; await back(h, [], listOf(other)) } else await refresh(h, [other])
            await checkOther(note)
            leave(); time += 31000; await back(h, [], listOf(other)); await checkOther(note + ', next page')
            // It is gone for good, also when a list has the old entry again.
            await refresh(h, [entry()]); await checkOther(note + ', the old entry')
          }
        }
      }
    }
    belongs['another project gets the slug while the added one is open'] = async () => {
      // The same clone has the same `key`, so the project stays open (12.116).
      for (const [name, stays] of [['the same clone', true], ['no clone', true], ['another clone', false]]) {
        const h = await sentAdd(); await endAdd(h); await serve(h, 1, [], listOf(entry())); assert.deepEqual(nextStep(), [FOR_EMPTY])
        await refresh(h, [OTHERS[name]]); assert.equal(isOpen(), stays ? 'fresh' : null, name)
        if (stays) { assert.deepEqual([addSays(), nextStep()], [NO_RESULT, [FOR_CODE]], name); await click('Back to projects') }
        await checkOther(name)
      }
    }
    belongs['the first list after an add has another project with the slug'] = async () => {
      const other = OTHERS['another clone']
      for (const closed of [false, true]) {
        const h = await sentAdd(); if (closed) leave()
        await endAdd(h); if (closed) await back(h, [], listOf(other)); else { await serve(h, 1, [], listOf(other)); await click('Back to projects') }
        await checkOther('closed: ' + closed)
      }
      // The list without the counts is a list, too.
      const h = await sentAdd(); await endAdd(h); await end(reads(h, LIST).at(-1), LOST); await serve(h, 1, [], { ...listOf(other), [QUICK]: listOf(other)[LIST] })
      await click('Back to projects'); await checkOther('without the counts')
      for (const [atom, there, here] of PLACES) {
        const h = await sentAdd(); await hostTo(h, atom, there); await endAdd(h); await hostTo(h, atom, here, listOf(other)); await checkOther(there); atom.set(here)
      }
    }
    belongs['a list that is older than the add does not take its result away'] = async () => {
      for (const older of [[], [entry({ key: 'before', addedAt: '2026-12-01T00:00:00Z' })]]) {
        const h = await sentAdd(); await refresh(h, older, [LIST]); const late = reads(h, LIST).at(-1); assert.ok(!late.done)
        await endAdd(h); assert.deepEqual(addBoxes(), [ADD_BOX]); await end(late, listOf(...older)[LIST]); assert.deepEqual(addBoxes(), [ADD_BOX], 'a read from before the add')
        await serve(h, 1, [LIST]); assert.deepEqual(addBoxes(), [ADD_BOX], 'the old list')
        leave(); await back(h, [LIST]); assert.deepEqual(addBoxes(), [ADD_BOX], 'the old list in the next page')
        await end(reads(h, LIST).at(-1), LOST); await end(reads(h, QUICK).at(-1), LOST); assert.deepEqual(addBoxes(), [ADD_BOX], 'a failed read')
        await refresh(h, [entry()]); assert.deepEqual(addBoxes(), [ADD_BOX]); await visitProject('fresh', () => assert.deepEqual([addBoxes(), nextStep()], [[ADD_BOX], [FOR_EMPTY]]))
      }
    }
    belongs['the result of an add stays until `Close`, also when the `key` comes and goes'] = async () => {
      const h = await sentAdd(); await endAdd(h); await serve(h, 1, [], listOf(entry({ key: null }))); assert.deepEqual([isOpen(), addBoxes(), nextStep()], ['fresh', [ADD_BOX], [FOR_EMPTY]])
      await click('Back to projects')
      for (const key of ['key-fresh', null, 'key-fresh']) {
        await refresh(h, [entry({ key })]); assert.deepEqual(addBoxes(), [ADD_BOX], key)
        leave(); time += 31000; await back(h, [], listOf(entry({ key }))); assert.deepEqual(addBoxes(), [ADD_BOX], key)
        await visitProject('fresh', () => assert.deepEqual([addBoxes(), nextStep()], [[ADD_BOX], [FOR_EMPTY]], key))
      }
      await visitProject('widgets', () => assert.deepEqual(addSays(), NO_RESULT, 'not in another project'))
      await click('Close'); assert.deepEqual(addSays(), NO_RESULT); leave(); await back(h, [], listOf(entry())); assert.deepEqual(addSays(), NO_RESULT)
    }
    // Each choice is the one that is not the default at that moment. So a lost choice shows.
    const CHOICES = { 'Repository has code': [false, FOR_CODE], 'Repository is empty': [true, FOR_EMPTY] }
    belongs['the choice in `Next step` stays when the `key` comes and goes'] = async () => {
      for (const [choice, [closeFirst, text]] of Object.entries(CHOICES)) {
        const h = await sentAdd(); await endAdd(h); await serve(h, 1, [], listOf(entry({ key: null }))); assert.deepEqual(nextStep(), [FOR_EMPTY])
        if (closeFirst) { await click('Close'); await click('Back to projects'); leave(); time += 31000; await back(h, [], listOf(entry({ key: null }))); await openProject('fresh'); assert.deepEqual(nextStep(), [FOR_CODE]) }
        await click(choice); assert.deepEqual(nextStep(), [text], choice)
        for (const key of ['key-fresh', null, 'key-fresh']) { await refresh(h, [entry({ key })]); assert.deepEqual([isOpen(), nextStep()], ['fresh', [text]], choice + ', ' + key) }
        await click('Back to projects')
      }
    }
    belongs['another project with the slug starts with the default choice'] = async () => {
      for (const [name, other] of Object.entries(OTHERS)) {
        // With a null `key` before the other project, the page still knows the `key` of the old one.
        for (const last of ['key-fresh', null]) {
          const h = await sentAdd(); await endAdd(h); await serve(h, 1, [], listOf(entry({ key: null })))
          await click('Repository has code'); await refresh(h, [entry({ key: 'key-fresh' })]); await click('Repository is empty')
          await refresh(h, [entry({ key: last })]); assert.deepEqual(nextStep(), [FOR_EMPTY]); await click('Back to projects')
          await refresh(h, [other]); await checkOther(name + ', ' + last)
        }
      }
    }

    // ---- contract 12.140: the result of an owner belongs to one entry. The contract names each case ----
    const owned = {}
    const widgets = (more = {}) => ({ ...local(1), addedAt: ADDED_AT, ...more })
    const registryOf = (...rows) => ({ ...BOTH, ...alone(rows) })
    const HERE = registryOf(widgets()), THERE = registryOf(widgets({ owner: 'lab' })), WITHOUT = registryOf(remote)
    const TEXTS = [OWNER_WARNING, GATEWAY], HINT = 'Check move details.'
    // The choice of the owner until its `POST` is on the way.
    const chosen = async (before = HERE) => {
      const h = await open([], before); await openProject('widgets'); await click('It runs on lab'); await click('Confirm')
      const [ask] = reads(h, OWNS).filter(c => !c.done); await end(ask, before[OWNS])
      return { h, post: posts(h, OWNER).at(-1) }
    }
    // The end of the write. `page`: it stays open, it was closed, or the operator went to the list and then closed it.
    const written = async (page, after = THERE, before = HERE) => {
      const { h, post } = await chosen(before)
      if (page === 'list') await click('Back to projects')
      if (page !== 'open') leave()
      await end(post, OWNER_RESULT)
      if (page === 'open') await serve(h, 1, [], after); else await back(h, [], after)
      return h
    }
    const listed = async (h, world) => { await click('Refresh'); await serve(h, 1, [], world) }
    // What the open project and the list say about the choice.
    const resultSays = async () => {
      if (isOpen()) await click('Back to projects')
      const hint = pageText().includes(HINT)
      let says; await visitProject('widgets', () => { says = ownerSays() }); return [hint, says]
    }
    const NOTHING_SAID = [false, []]
    const NEW_ENTRIES = { 'the same clone': widgets({ addedAt: ADDED_LATER }), 'another clone': widgets({ key: 'another', addedAt: ADDED_LATER }),
      'no clone': widgets({ key: null, addedAt: ADDED_LATER }) }
    owned['another entry gets the slug of the one with the new owner'] = async () => {
      for (const [name, other] of Object.entries(NEW_ENTRIES)) {
        for (const page of ['open', 'closed', 'list']) {
          for (const goneFirst of [false, true]) {
            const note = [name, page, goneFirst].join(', ')
            const h = await written(page)
            if (goneFirst) await listed(h, WITHOUT)
            await listed(h, registryOf(other)); assert.deepEqual(await resultSays(), NOTHING_SAID, note)
            leave(); time += 31000; await back(h, [], registryOf(other)); assert.deepEqual(await resultSays(), NOTHING_SAID, note + ', next page')
            await listed(h, THERE); assert.deepEqual(await resultSays(), NOTHING_SAID, note + ', the old entry')
          }
        }
      }
    }
    owned['a list without the project takes the result of the owner away for good'] = async () => {
      for (const page of ['open', 'closed', 'list']) {
        const h = await written(page); await listed(h, WITHOUT)
        await listed(h, THERE); assert.deepEqual(await resultSays(), NOTHING_SAID, page)
        leave(); await back(h, [], THERE); assert.deepEqual(await resultSays(), NOTHING_SAID, page + ', next page')
      }
    }
    owned['a normal choice of an owner shows its result, also with a list from before the end of the write'] = async () => {
      for (const older of [HERE, WITHOUT]) {
        for (const closed of [false, true]) {
          const note = [older === HERE, closed].join(', ')
          const { h, post } = await chosen()
          await click('Refresh'); await serve(h, 1, [LIST], older); const late = reads(h, LIST).at(-1); assert.ok(!late.done, note)
          if (closed) leave()
          await end(post, OWNER_RESULT); await end(late, older[LIST])
          // The list that the page has at the end of the write is older than the choice, too.
          if (closed) await back(h, [LIST], THERE); else await serve(h, 1, [LIST], THERE)
          if (!closed) assert.deepEqual(ownerSays(), TEXTS, note + ', the old list')
          const [next] = reads(h, LIST).filter(c => !c.done); await end(next, LOST)
          for (const quick of reads(h, QUICK).filter(c => !c.done)) await end(quick, LOST)
          if (!closed) assert.deepEqual(ownerSays(), TEXTS, note + ', a failed read')
          await listed(h, THERE)
          if (!isOpen()) await openProject('widgets')
          assert.deepEqual(ownerSays(), TEXTS, note)
          // It goes away with the page that has shown it.
          leave(); await back(h, [], THERE); assert.deepEqual(await resultSays(), NOTHING_SAID, note + ', next page')
        }
      }
    }
    owned['the result of an owner stays when the `key` goes away and comes back'] = async () => {
      const h = await written('list')
      for (const key of [null, 'key-widgets', null]) {
        await listed(h, registryOf(widgets({ key, owner: 'lab' }))); assert.ok(pageText().includes(HINT), String(key))
      }
      assert.deepEqual(await resultSays(), [true, TEXTS])
    }
    // Contract 12.141: the page has this list at the end of the write, so the list is older than the choice.
    owned['a list from before the end of the write takes no result of an owner away'] = async () => {
      for (const closed of [false, true]) {
        const { h, post } = await chosen()
        await click('Refresh'); await serve(h, 1, [], WITHOUT)
        if (closed) leave()
        await end(post, OWNER_RESULT)
        if (closed) await back(h, [], THERE); else await serve(h, 1, [], THERE)
        if (!isOpen()) await openProject('widgets')
        assert.deepEqual(ownerSays(), TEXTS, String(closed))
      }
    }

    // ---- contract 12.144: a `wait` that a change of the host has ended, after the window is back. The contract names each case ----
    const returns = {}
    // The window goes to another host or profile and comes back, while the old `wait` has no end yet.
    const awayAndBack = async (atom, there, here, closed, answer, other) => {
      if (closed) { leave(); atom.set(there); atom.set(here) } else { await go(atom, there); await answer(); await go(atom, here); await answer(other) }
    }
    const pageAgain = h => { root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render(); render() }
    returns['the window goes to another host or profile and back during the `wait` of an add'] = async () => {
      for (const [atom, there, here] of PLACES) {
        for (const closed of [false, true]) {
          await viaJobs(async ({ h, RUNNING, body, answer, waits, settleWait }) => {
            const note = [there, closed].join(', ')
            await awayAndBack(atom, there, here, closed, answer)
            assert.equal(waits().length, 1, note); await settleWait(CUT); assert.equal(waits().length, 2, note)
            if (closed) pageAgain(h)
            // The form says that the request is on its way, and it has no error.
            const form = async () => {
              await click('Add project'); assert.ok(pageText().includes(SENDS), note); assert.deepEqual(alerts(), [], note)
              assert.ok(!pageText().includes(CUT.message), note); await click('Hide the form')
            }
            await answer(); await form()
            await settleWait(body(ADD_RESULT)); await answer(withFresh)
            assert.deepEqual([addBoxes(), alerts(), !!projectButton('fresh'), waits().length], [[ADD_BOX], [], true, 2], note)
            assert.ok(!pageText().includes(CUT.message), note)
          })
        }
      }
    }
    const sendOwner = async answer => {
      await answer(BOTH); await openProject('widgets'); await click('It runs on lab'); await click('Confirm'); await answer(BOTH)
      const [post] = globalThis.__host.requests.filter(r => r.params.method === 'POST'); assert.equal(post.params.path, OWNER)
      return post
    }
    returns['the window goes to another host or profile and back during the `wait` of the choice of an owner'] = async () => {
      for (const [atom, there, here] of PLACES) {
        for (const closed of [false, true]) {
          await viaJobs(async ({ h, body, answer, waits, settleWait }) => {
            const note = [there, closed].join(', ')
            await awayAndBack(atom, there, here, closed, answer, BOTH)
            await settleWait(CUT); assert.equal(waits().length, 2, note)
            if (closed) pageAgain(h)
            await answer(BOTH); await settleWait(body(OWNER_RESULT)); await answer(NAMED)
            assert.deepEqual([isOpen(), ownerSays(), alerts(), waits().length], ['widgets', [OWNER_WARNING, GATEWAY], [], 2], note)
            assert.ok(!pageText().includes(CUT.message), note)
          }, sendOwner)
        }
      }
    }
    returns['the old `wait` fails after the return and before the connection is open'] = async () => {
      for (const [atom, there, here] of PLACES) {
        await viaJobs(async ({ answer, waits, settleWait }) => {
          await go(atom, there); await answer(); gateway.set('connecting'); await go(atom, here)
          await settleWait(CUT); assert.equal(waits().length, 1, there + ': not before the connection is open')
          gateway.set('open'); render(); await settle(); await answer(); assert.equal(waits().length, 2, there)
        })
      }
    }
    returns['the time of the request is over after the return, and the page asks once more'] = async () => {
      const LATE = 'No answer within 620 seconds. The request may still be running on the host: reload the page in a while.'
      await viaJobs(async ({ RUNNING, answer, waits, settleWait }) => {
        await awayAndBack(connectionId, 'server', 'local', false, answer); time += 700000
        await settleWait(CUT); assert.deepEqual([waits().length, alerts()], [2, []])
        await settleWait(RUNNING); await answer(); await click('Add project')
        assert.deepEqual([waits().length, alerts()], [2, [LATE]])
      })
    }
    returns['a `wait` without a change of the host or profile shows its error, also after an earlier change'] = async () => {
      const shortLoss = async answer => { gateway.set('closed'); render(); await settle(); gateway.set('open'); render(); await settle(); await answer() }
      // The connection of the app can lose its name, too.
      const namelessLoss = async answer => {
        gateway.set('closed'); connectionId.set(null); render(); await settle(); connectionId.set('local'); gateway.set('open'); render(); await settle(); await answer()
      }
      for (const before of [async () => {}, shortLoss, namelessLoss]) {
        await viaJobs(async ({ answer, waits, settleWait }) => {
          await before(answer); await settleWait(CUT); assert.deepEqual([alerts(), waits().length], [[CUT.message], 1], before.name)
        })
      }
      // The change was during the first `wait`, and that one has an answer. The second `wait` saw no change.
      await viaJobs(async ({ RUNNING, answer, waits, settleWait }) => {
        await awayAndBack(connectionId, 'server', 'local', false, answer); await settleWait(RUNNING); assert.equal(waits().length, 2)
        await settleWait(CUT); await click('Add project'); assert.deepEqual([alerts(), waits().length], [[CUT.message], 2])
      })
    }
    returns['the page stops to listen when the `wait` ends, with each result'] = async () => {
      const listening = () => [connectionId, gatewayProfile, gateway].map(atom => atom.listening())
      let before
      const counted = async answer => { await answer(); await typeAdd(); before = listening(); await click('Add project'); return globalThis.__host.requests.find(r => r.params.method === 'POST') }
      const ENDS = {
        answer: ({ body }) => body(ADD_RESULT), error: () => CUT, 'route error': () => ({ done: true, status: 500, body: null }),
        'no answer of the route': () => ({}), 'time over': ({ RUNNING }) => { time += 700000; return RUNNING }
      }
      for (const [name, end] of Object.entries(ENDS)) {
        for (const changed of [false, true]) {
          await viaJobs(async jobs => {
            const note = name + ', ' + changed, { answer, waits, settleWait } = jobs
            assert.deepEqual(listening(), before.map(n => n + 1), note + ': it listens during the `wait`')
            if (changed) { await awayAndBack(connectionId, 'server', 'local', false, answer); await settleWait(CUT) }
            await settleWait(end(jobs)); await answer(withFresh)
            assert.deepEqual([listening(), waits().length], [before, changed ? 2 : 1], note)
          }, counted)
        }
      }
    }

    for (const [section, scenario, all] of [['12.116', 'pageState', cases], ['12.119', 'otherHost', others], ['12.124', 'moveShows', starts], ['12.130', 'keptResult', results],
      ['12.132', 'addIdentity', belongs], ['12.140', 'ownerEntry', owned], ['12.144', 'backAgain', returns]]) {
      const failures = []
      for (const [name, run] of Object.entries(all)) {
        try { await run() } catch (error) { failures.push(name + ': ' + String(error.message).slice(0, 300) + (/driver\.mjs:[56]\d+:\d+/.exec(error.stack) || [''])[0]) }
        connectionId.set('local'); gatewayProfile.set('default'); gateway.set('open')
      }
      assert.ok(!failures.length, failures.length + ' cases of ' + section + ' fail\n' + failures.join('\n'))
      out.scenarios[scenario] = Object.keys(all)
    }
  }
  Date.now = clock
}

// Contract 12.101: the question before a remove, failed reads, the keyboard, the age of a card, the client form and the board
// of another owner.
{
  const { default: assert } = await import('node:assert/strict')
  const flat = node => textOf(node).replace(/\s+/g, ' ').trim()
  const lost = new Error('It broke.')
  const writes = h => h.calls.filter(c => c.options.method !== 'GET').map(c => [c.options.method, c.path, c.options.body])
  const box = () => findAll('input', x => x.props.type === 'checkbox')[0]
  const tickBox = async checked => { box().props.onChange({ target: { checked } }); render(); await settle() }
  const inFocus = () => focused() && [focused().tag, flat(focused()) || focused().props.id || focused().props.type]
  const alerts = () => findAll('div', n => n.props.role === 'alert').map(flat)

  // ---- the question before a remove ----
  {
    startTab = 'projects'
    const h = await loaded()
    const question = () => findAll('span', n => textOf(n).startsWith('Remove ')).map(textOf)
    const START = 'Remove widgets from the registry and unbind its channel? ', ROUTE = ' The route of the channel goes, too.'
    await openProject('widgets'); await click('Remove')
    assert.deepEqual(question(), [START + 'The clone and the board stay.' + ROUTE])
    await tickBox(true); assert.deepEqual(question(), [START + 'The clone stays. The board is archived.' + ROUTE])
    await tickBox(false); assert.deepEqual(question(), [START + 'The clone and the board stay.' + ROUTE])
    await click('Cancel'); await click('Back to projects'); await openProject('gadgets'); await click('Remove')
    assert.deepEqual(question(), ['Remove gadgets from the registry and unbind its channel? The clone and the board stay.'])
    await tickBox(true); assert.deepEqual(question(), ['Remove gadgets from the registry and unbind its channel? The clone stays. The board is archived.'])
    assert.deepEqual(writes(h), [])
  }

  // ---- the clients: `No client yet` only after a good read, and `Retry` ----
  {
    startTab = 'clients'
    const h = makeCtx(); mountRoot(h)
    const said = () => pageText().includes('No client yet')
    const gets = () => h.calls.filter(c => c.path === '/clients/full').length
    assert.ok(pageText().includes('Clients: loading…') && !said())
    await fail(h, '/clients/full', lost)
    assert.ok(!said()); assert.deepEqual(alerts(), ['It broke.']); assert.ok(pageText().includes('Clients: It broke. Retry'))
    await click('Retry'); assert.equal(gets(), 2); assert.ok(!said())
    await reply(h, '/clients/full', { clients: [] })
    assert.ok(said() && !hasButton('Retry'))
    // After a good read, a failed one keeps the answer and says that it is old.
    await click('Projects'); await reply(h, '/projects?cards=true&open=true', { projects: [] }); await click('Refresh')
    await fail(h, '/clients/full', lost); await click('Clients')
    assert.ok(said() && /Clients: Offline\. Last checked \d\d:\d\d\. Retry/.test(pageText()))
  }

  // ---- the settings of the Projects tab have `Retry`, too ----
  {
    startTab = 'projects'
    const h = makeCtx(); mountRoot(h)
    await fail(h, '/settings', lost)
    await fail(h, '/machines', new Error('No machines.'))
    assert.ok(pageText().includes('No answer: Machines, Settings. Retry Reasons'))
    assert.deepEqual(reasonLines().map(n => n.kids.join('')), ['Machines: The list of machines could not be read. No machines.', 'Settings: It broke.'])
    assert.deepEqual(sourceReasons(), ['No machines.', 'It broke.'])
    assert.equal(findButtons(isButton).filter(n => textOf(n) === 'Retry').length, 1)
    const from = h.calls.length
    await click('Retry'); assert.deepEqual(h.calls.slice(from).map(c => c.path), ['/machines', '/settings'])
    await reply(h, '/settings', { settings: SETTINGS }); await reply(h, '/machines', { machines: [] })
    assert.ok(!pageText().includes('No answer:') && !hasButton('Retry'))
  }

  // ---- the settings page judges no field before it has the settings ----
  {
    startTab = 'projects'
    const h = makeCtx(); mountRoot(h, 'settings')
    const marked = () => findAll('input', x => x.props['aria-invalid']).map(x => x.props.id)
    const problems = ['Give a directory.', 'Profile name: lowercase letters', 'Prefix: lowercase letters']
    const none = note => { assert.deepEqual(problems.filter(p => pageText().includes(p)), [], note); assert.deepEqual(marked(), [], note); assert.ok(buttonDisabled('Save settings'), note) }
    await settle(); assert.ok(pageText().includes('Loading the settings…')); none('while they load')
    await fail(h, '/settings', lost); none('after a failed read'); assert.ok(pageText().includes('Settings: It broke. Retry'))
    await click('Retry'); none('while the second read runs')
    await reply(h, '/settings', { settings: { ...SETTINGS, dataDir: '' } })
    assert.ok(pageText().includes('Give a directory.')); assert.deepEqual(marked(), ['ifs-dataDir'])
    // The hint and the problem are linked to the field.
    const linked = id => { const p = byId(id).props; return [p['aria-describedby'], p['aria-invalid'], flat(byId(p['aria-describedby']))] }
    assert.deepEqual(linked('ifs-dataDir'), ['ifs-dataDir-note', true, 'Give a directory.'])
    assert.deepEqual(linked('ifs-pmProfile'), ['ifs-pmProfile-note', undefined, 'Project channels are routed to this profile.'])
    await type('ifs-dataDir', '/data')
    assert.deepEqual(linked('ifs-dataDir'), ['ifs-dataDir-note', undefined, 'Clones go to <directory>/<client>/<project>. ~ is the home folder of the host.'])
    assert.equal(byId('ifs-visibility').props['aria-describedby'], undefined, 'a field without hint and error has no link')
  }

  // ---- hint and error of other forms ----
  {
    startTab = 'projects'
    const h = await loaded(); await click('Add project', 0)
    await type('ifp-slug', 'Bad Slug')
    assert.deepEqual([byId('ifp-slug').props['aria-describedby'], byId('ifp-slug').props['aria-invalid'], flat(byId('ifp-slug-note'))],
      ['ifp-slug-note', true, 'Slug: lowercase letters, digits and -, at most 41 characters.'])
    await click('Cancel'); await openProject('widgets'); await click('Edit channel', 0); await fail(h, '/discord/channels', lost)
    const input = () => findAll('input', x => x.props.placeholder === 'channel id')[0]
    assert.equal(input().props['aria-invalid'], undefined)
    input().props.onChange({ target: { value: '12' } }); render(); await click('Use this id')
    assert.deepEqual([input().props['aria-invalid'], flat(byId(input().props['aria-describedby']))], [true, 'Discord channel id: 17 to 20 digits.'])
    await click('Cancel'); await click('Back to projects'); await click('Clients'); await click('Add client'); await type('ifp-nc-owner', '-'); await click('Save new client')
    assert.deepEqual([byId('ifp-nc-slug').props['aria-invalid'], flat(byId(byId('ifp-nc-slug').props['aria-describedby']))],
      [true, 'Slug: lowercase letters, digits and -, at most 41 characters.'])
    await type('ifp-nc-slug', 'new')
    assert.deepEqual([byId('ifp-nc-slug').props['aria-invalid'], byId('ifp-nc-owner').props['aria-invalid'], flat(byId('ifp-nc-owner-note'))],
      [undefined, true, 'GitHub owner: a user or organisation name.'])
    await click('Ideas'); await reply(h, '/ideas', { ideas: [] }); await click('Plan an idea with the team')
    assert.equal(flat(byId(byId('ifp-idea-mode-team').props['aria-describedby'])), 'The team starts from the text below.')
    assert.ok(flat(byId(byId('ifp-idea-role-pm').props['aria-describedby'])).startsWith('Leads the room'))
    await choose('ifp-idea-mode-team'); await click('Start planning')
    const text = byId('ifp-idea-text').props
    assert.equal(text['aria-invalid'], true)
    assert.deepEqual(text['aria-describedby'].split(' ').map(id => flat(byId(id))), ['Describe the idea: the team starts from this text.', '0 / 8000 characters'])
  }

  // ---- the tabs: one tab stop and the arrow keys ----
  {
    startTab = null
    const stops = () => findAll('button', x => x.props.role === 'tab').map(x => x.props.tabIndex)
    const selected = () => findAll('button', x => x.props.role === 'tab' && x.props['aria-selected']).map(flat)
    await loaded([])
    assert.deepEqual(selected(), ['Ideas'])
    await loaded()
    assert.deepEqual(selected(), ['Projects'])
    let prevented = 0
    const key = async (name, more = {}) => {
      const tab = findAll('button', x => x.props.role === 'tab' && x.props.tabIndex === 0)[0]
      tab.props.onKeyDown({ key: name, preventDefault: () => { prevented++ }, ...more }); render(); await settle()
    }
    assert.deepEqual(stops(), [0, -1, -1])
    for (const [name, label, at] of [['ArrowRight', 'Ideas', 1], ['ArrowRight', 'Clients', 2], ['ArrowRight', 'Projects', 0], ['ArrowLeft', 'Clients', 2], ['ArrowLeft', 'Ideas', 1],
      ['Home', 'Projects', 0], ['End', 'Clients', 2]]) {
      await key(name)
      assert.deepEqual([selected(), stops(), inFocus()], [[label], [0, 1, 2].map(i => (i === at ? 0 : -1)), ['button', label]], name)
      const panel = byId('ifp-panel-' + label.toLowerCase()).props
      assert.deepEqual([panel.role, panel['aria-labelledby']], ['tabpanel', 'ifp-tab-' + label.toLowerCase()])
    }
    const before = prevented
    await key('Enter'); await key('ArrowLeft', { altKey: true })
    assert.deepEqual([selected(), prevented], [['Clients'], before])
  }

  // ---- the focus goes to the question and back ----
  {
    startTab = 'projects'
    const h = await loaded()
    const manage = () => findAll('details', d => flat(d).startsWith('Manage'))[0]
    await openProject('widgets')
    assert.deepEqual([manage().props.open, textOf(manage())], [false, 'Manage Remove'])
    manage().props.onToggle({ currentTarget: { open: true } }); render()
    await click('Remove', 0); assert.deepEqual(inFocus(), ['input', 'checkbox'])
    assert.ok(textOf(manage()).includes('Remove widgets from the registry and unbind its channel? The clone and the board stay. The route of the channel goes, too.'))
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Remove'])
    assert.equal(findAll('div', r => r.props['data-ifp-row'] === 'widgets').length, 1)
    await click('Edit channel', 0)
    assert.equal(focused().tag, 'div', 'while the channels load, the form itself has the focus')
    await reply(h, '/discord/channels', CHANNELS); assert.equal(focused().tag, 'select', 'the first control of the form')
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Edit channel'])
    await click('Edit channel', 0); await reply(h, '/discord/channels', CHANNELS)
    await click('Unbind the channel'); await reply(h, '/projects/widgets', { project: REGISTRY[0] }); assert.deepEqual(inFocus(), ['button', 'Edit channel'], 'a sent answer')
    // An answer that comes while the operator is somewhere else leaves the focus there.
    await click('Edit channel', 0); await reply(h, '/discord/channels', CHANNELS)
    await click('Unbind the channel')
    elementAt(button('Back to projects').path).focus()
    await reply(h, '/projects/widgets', { project: REGISTRY[0] }); assert.deepEqual(inFocus(), ['button', 'Back to projects'])
    // A remove takes the row away, so the focus goes to the tab of the page.
    await click('Remove', 0); await click('Confirm remove'); await reply(h, '/projects/widgets', { removed: 'widgets' })
    while (pending(h, '/projects?cards=true&open=true')) await reply(h, '/projects?cards=true&open=true', { projects: REGISTRY.slice(1) })
    assert.ok(hasButton('Projects'), pageText())
    assert.deepEqual(inFocus(), ['button', 'Projects'])
    await click('Clients'); await click('Edit', 0); assert.deepEqual(inFocus(), ['input', 'ifp-c-name-acme'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Edit'])
    await click('Remove client', 0); assert.deepEqual(inFocus(), ['button', 'Confirm remove client'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Remove client'])
    await click('Remove client', 0); await click('Confirm remove client'); await reply(h, '/clients/empty', {})
    assert.deepEqual(inFocus(), ['button', 'Clients'])
  }
  {
    // An idea: the two questions of its view, and the one that the list opens.
    startTab = 'ideas'
    const i = { slug: 'inv', client: 'acme', name: 'Inventory', path: '/data/inv', room: 'r', members: ['if-pm'], status: 'planning', projects: [], createdAt: '2026-12-05T20:00:00Z' }
    const process = { stage: 'clarifications', round: 1, waitingOn: 'you', action: 'plan', openQuestions: 1, blockingOpen: 0, queueProblem: null }
    const state = { idea: i, state: { folder: { exists: true, spec: false, specStatus: null, repositories: null }, room: null }, process }
    const h = await loaded(); await reply(h, '/ideas', { ideas: [i] }); await reply(h, '/ideas/inv', state)
    await click('Remove'); await reply(h, '/ideas/inv', state)
    assert.deepEqual(inFocus(), ['input', 'checkbox'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Remove idea'])
    await click('Restart the room'); assert.deepEqual(inFocus(), ['button', 'Confirm restart'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'Restart the room'])
    await click('Write the plan now'); assert.deepEqual(inFocus(), ['Button', 'Yes, write the plan now'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['Button', 'Write the plan now'])
    // The answer takes the control away for the time of the next read: the focus stays on this part of the view.
    await click('Write the plan now'); await click('Yes, write the plan now'); await reply(h, '/ideas/inv/plan', {})
    assert.ok(focused() && focused().props['data-ifp-row'] === 'process')
    await reply(h, '/ideas/inv', state)
    await click('Remove idea'); await click('Confirm remove idea'); await reply(h, '/ideas/inv?disband=true', {})
    assert.deepEqual(inFocus(), ['button', 'Ideas'])
  }
  {
    // The hand-off of an approved idea.
    startTab = 'ideas'
    const i = { slug: 'stock', client: 'acme', name: 'Stock', path: '/data/stock', room: 'r', members: ['if-pm'], status: 'approved', projects: [], createdAt: '2026-12-05T20:00:00Z' }
    const state = { idea: i, state: { folder: { exists: true, spec: true, specStatus: 'approved', repositories: 1 }, room: null },
      process: { stage: 'approved', round: 1, waitingOn: 'you', action: 'hand-off', openQuestions: 0, blockingOpen: 0, queueProblem: null } }
    const h = await loaded(); await reply(h, '/ideas', { ideas: [i] }); await reply(h, '/ideas/stock', state)
    await click('Open'); await reply(h, '/ideas/stock', state)
    await click('Show what will be made')
    await reply(h, '/ideas/stock/hand-off', { clients: [], repositories: [{ repository: 'acme/tool', client: 'acme', visibility: 'private', state: 'create', reason: null }] })
    await click('Create the projects (1)'); assert.deepEqual(inFocus(), ['Button', 'Confirm'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['Button', 'Create the projects (1)'])
  }
  {
    // The questions of a move and of the owner.
    startTab = 'projects'
    const gadgets = { ...REGISTRY[1], owner: 'local' }
    const h = await loaded([REGISTRY[0], gadgets])
    await reply(h, '/machines', { machines: [{ id: 'lab', label: 'Lab' }] })
    const file = async () => { for (const slug of ['widgets', 'gadgets']) if (pending(h, `/projects/${slug}/transfer`)) await reply(h, `/projects/${slug}/transfer`, { slug, state: 'none' }) }
    await file()
    await reply(h, '/machines/lab/projects', { machine: 'lab', ok: true, projects: [{ slug: 'gadgets', owned: true, key: 'key-gadgets' }] })
    await openProject('gadgets'); await click('It runs on lab'); assert.deepEqual(inFocus(), ['Button', 'Confirm'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['button', 'It runs on lab'])
    await click('Back to projects'); await openProject('widgets')
    await click('Move to another machine', 0); assert.deepEqual(inFocus(), ['button', 'Show what will happen'])
    await click('Show what will happen')
    await reply(h, '/projects/widgets/transfer', { slug: 'widgets', from: 'local', to: 'lab', dryRun: true, pushed: [], warnings: [], left: { dirty: [], detached: [], cards: [] } })
    await click('Move the project'); assert.deepEqual(inFocus(), ['Button', 'Confirm'])
    await click('Cancel'); assert.deepEqual(inFocus(), ['Button', 'Move the project'])
    await click('Close'); assert.deepEqual(inFocus(), ['button', 'Move to another machine'])
    // The owner changes, so another kind of row takes the place of this one. The focus goes to that row.
    await click('Back to projects'); await openProject('gadgets')
    await click('It runs on lab'); await click('Confirm')
    await reply(h, '/machines/lab/projects', { machine: 'lab', ok: true, projects: [{ slug: 'gadgets', owned: true, key: 'key-gadgets' }] })
    await reply(h, '/projects/gadgets/owner', { project: { ...gadgets, owner: 'lab' } })
    assert.ok(focused() && focused().props['data-ifp-row'] === 'gadgets' && textOf(focused()).includes('Runs on lab'))
  }

  // ---- a date that is no number ----
  {
    startTab = 'projects'
    const h = await loaded([{ ...REGISTRY[1], owner: 'lab' }])
    const card = (id, more) => ({ id, title: id, parked: null, status: 'running', createdAt: null, ...more })
    await reply(h, '/projects/gadgets/remote?digest=false', { slug: 'gadgets', owner: 'lab', ok: true, error: null, fetchedAt: '2026-12-27T10:00:00Z', counts: {},
      cards: [card('t_text', { startedAt: '2026-12-27T09:00:00Z' }), card('t_word', { createdAt: 'yesterday' }), card('t_none', {})] })
    await openProject('gadgets')
    assert.deepEqual(findAll('span', n => textOf(n).startsWith('running · ')).map(textOf), Array(3).fill('running · age unknown'))
  }

  // ---- the client form sends only what the operator changed ----
  {
    startTab = 'clients'
    const h = await loaded()
    const now = more => ({ clients: [{ ...CLIENTS[0], ...more }, ...CLIENTS.slice(1)] })
    const save = async more => { await click('Save client'); await reply(h, '/clients/full', now(more)) }
    const notes = () => findAll('div', n => n.props.role === 'status').map(flat)
    await click('Edit', 0); assert.ok(buttonDisabled('Save client'))
    await type('ifp-c-name-acme', 'Acme Inc')
    await save({ githubOwner: 'other-org' })
    assert.deepEqual(writes(h), [['PATCH', '/clients/acme', { name: 'Acme Inc' }]], 'the field of the other window is not written over')
    await reply(h, '/clients/acme', {}); await reply(h, '/clients/full', now({ name: 'Acme Inc', githubOwner: 'other-org' }))
    await click('Edit', 0); await type('ifp-c-name-acme', 'Acme Ltd'); await type('ifp-c-owner-acme', '')
    await save({ name: 'Acme GmbH', githubOwner: 'new-org' })
    assert.equal(writes(h).length, 1, 'nothing is sent')
    assert.deepEqual(notes(), ['Another window changed name to Acme GmbH.', 'Another window changed GitHub owner to new-org.'])
    await save({ name: 'Acme GmbH', githubOwner: 'new-org' })
    assert.deepEqual(writes(h)[1], ['PATCH', '/clients/acme', { name: 'Acme Ltd', githubOwner: null }])
    await reply(h, '/clients/acme', {}); await reply(h, '/clients/full', now({ name: 'Acme Corp' }))
    // After the sentence, the operator can write the value of before over the new one.
    await click('Edit', 0); await type('ifp-c-name-acme', 'Mine'); await save({ name: 'Theirs' })
    await type('ifp-c-name-acme', 'Acme Corp'); await save({ name: 'Theirs' })
    assert.deepEqual(writes(h)[2], ['PATCH', '/clients/acme', { name: 'Acme Corp' }])
    await reply(h, '/clients/acme', {}); await reply(h, '/clients/full', now({ dataDir: '/old' }))
    // A field that the other window emptied, and a second change before the second `Save`.
    await click('Edit', 0); await type('ifp-c-dir-acme', '/mine')
    await save({ dataDir: null }); assert.deepEqual(notes(), ['Another window changed data directory to no value.'])
    await save({ dataDir: '/third' }); assert.deepEqual(notes(), ['Another window changed data directory to /third.'])
    await click('Save client'); await fail(h, '/clients/full', lost)
    assert.equal(writes(h).length, 3, 'without the value of now, nothing is sent'); assert.deepEqual(alerts(), ['It broke.'])
    await click('Cancel'); assert.deepEqual(notes(), [])
  }

  // ---- only a value that the page showed counts as seen ----
  {
    startTab = 'clients'
    const h = await loaded()
    const now = more => ({ clients: [{ ...CLIENTS[0], ...more }, ...CLIENTS.slice(1)] })
    const save = async more => { await click('Save client'); await reply(h, '/clients/full', now(more)) }
    const notes = () => findAll('div', n => n.props.role === 'status').map(flat)
    // The other window changes a field that the operator edits only after the first sentence.
    await click('Edit', 0); await type('ifp-c-name-acme', 'Mine')
    await save({ name: 'Theirs', githubOwner: 'their-org' })
    assert.deepEqual(notes(), ['Another window changed name to Theirs.'])
    await type('ifp-c-owner-acme', 'my-org')
    await save({ name: 'Theirs', githubOwner: 'their-org' })
    assert.deepEqual(writes(h), [], 'the owner of the other window was never named, so nothing is sent')
    assert.deepEqual(notes(), ['Another window changed GitHub owner to their-org.'])
    await save({ name: 'Theirs', githubOwner: 'their-org' })
    assert.deepEqual(writes(h), [['PATCH', '/clients/acme', { name: 'Mine', githubOwner: 'my-org' }]])
    await reply(h, '/clients/acme', {}); await reply(h, '/clients/full', now({ name: 'Before' }))
    // The same field changes again after its sentence, and then goes back to the value at the click on `Edit`.
    await click('Edit', 0); await type('ifp-c-name-acme', 'Mine')
    await save({ name: 'Theirs' }); assert.deepEqual(notes(), ['Another window changed name to Theirs.'])
    await save({ name: 'Third' }); assert.deepEqual(notes(), ['Another window changed name to Third.'])
    await save({ name: 'Before' }); assert.deepEqual(notes(), ['Another window changed name to Before.'])
    assert.equal(writes(h).length, 1, 'nothing is sent')
    await save({ name: 'Before' })
    assert.deepEqual(writes(h)[1], ['PATCH', '/clients/acme', { name: 'Mine' }])
  }

  // ---- the board of another owner ----
  {
    startTab = 'projects'
    const remote = { ...REGISTRY[1], owner: 'lab' }
    const h = await loaded([remote])
    const lists = () => h.calls.filter(c => c.path === '/projects?cards=true&open=true').length
    const BOARD = '/projects/gadgets/remote?digest=false'
    const before = lists()
    await openProject('gadgets')
    await reply(h, BOARD, { slug: 'gadgets', owner: 'box', ok: true, error: null, fetchedAt: '2026-12-27T10:00:00Z', counts: { blocked: 7 },
      cards: [{ id: 't_1', title: 'Card of box', parked: null, status: 'blocked' }] })
    assert.ok(!pageText().includes('Card of box') && !pageText().includes('blocked 7') && !pageText().includes('did not answer'))
    assert.equal(lists(), before + 1, 'the projects are read again')
    await reply(h, '/projects?cards=true&open=true', { projects: [{ ...remote, owner: 'box' }] })
    assert.ok(pageText().includes('Runs on box'))
    await reply(h, BOARD, { slug: 'gadgets', owner: 'box', ok: true, error: null, fetchedAt: '2026-12-27T10:00:00Z', counts: { blocked: 7 }, cards: [] })
    assert.ok(pageText().includes('blocked 7'))
  }
}

out.hostTouched = [...globalThis.__hostTouched].sort()
out.ctxTouched = [...globalThis.__ctxTouched].sort()
console.log(JSON.stringify(out))
