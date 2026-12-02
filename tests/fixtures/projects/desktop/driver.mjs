// Test driver for plugins/issue-flow-projects/desktop/plugin.js (tests/test_projects_plugin.py).
// Imports the plugin against stub SDK modules, calls register() with a stub ctx that records every
// member the plugin touches, mounts the registered pages in a tiny renderer (hooks, effects, state;
// no DOM) and drives them through the scenarios below. Prints one JSON object on stdout.
//   node driver.mjs <path of plugin.mjs>

const rt = { cur: null, store: new Map(), effects: [], dirty: false }
globalThis.__rt = rt
globalThis.__hostTouched = new Set()
globalThis.__ctxTouched = new Set()
globalThis.__host = { newChats: [], drafts: [], draftAnswers: [], newChatFails: false }

function slot() {
  const key = rt.cur.path + '#' + rt.cur.i++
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
  return { tag: node.type, props, kids: [].concat(expand(children === undefined ? null : children, here, 0) ?? []).flat(Infinity) }
}
let root = null
let tree = null
function render() {
  for (let n = 0; n < 50; n++) {
    rt.dirty = false
    tree = expand(root, '', 0)
    const run = rt.effects.splice(0)
    run.forEach(f => f())
    if (!rt.dirty && !rt.effects.length) return
  }
  throw new Error('render does not settle')
}
const tick = () => new Promise(r => setTimeout(r, 0))
async function settle() {
  for (let n = 0; n < 12; n++) { await tick(); if (rt.dirty || rt.effects.length) render() }
}
const walk = (node, f) => { if (node && typeof node === 'object') { f(node); node.kids.forEach(k => walk(k, f)) } }
const textOf = node => typeof node === 'string' ? node : node ? node.kids.map(textOf).join(' ') : ''
const pageText = () => textOf(tree).replace(/\s+/g, ' ')
function findAll(tag, pred = () => true) { const out = []; walk(tree, n => { if (n.tag === tag && pred(n)) out.push(n) }); return out }
const byId = id => { const out = []; walk(tree, n => { if (n.props && n.props.id === id) out.push(n) }); if (!out[0]) throw new Error('no element ' + id + ' in: ' + pageText()); return out[0] }
const has = id => { let found = false; walk(tree, n => { if (n.props && n.props.id === id) found = true }); return found }
const val = id => byId(id).props.value
// A primary action is the kit's Button, a secondary or destructive one a plain button.
const isButton = n => n.tag === 'Button' || n.tag === 'button'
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
  const touched = new Set()
  const registered = []
  const settingsPages = []
  const calls = []
  const clipboard = []
  const real = {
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
    os: { writeClipboard: async text => { clipboard.push(text); return opts.clipboardFails ? false : true } },
    setTimeout: (fn, ms) => { const t = setTimeout(fn, 0); return () => clearTimeout(t) }
  }
  if (!opts.noSettingsApi) real.registerSettingsPage = page => { settingsPages.push(page); return () => {} }
  const ctx = new Proxy(real, {
    get(t, k) { if (typeof k === 'string') { touched.add(k); globalThis.__ctxTouched.add(k) } return k in t ? t[k] : undefined }
  })
  return { ctx, touched, registered, settingsPages, calls, clipboard }
}

const [pluginPath] = process.argv.slice(2)
const plugin = (await import(pluginPath)).default
const sdk = await import('@hermes/plugin-sdk')
const out = { id: plugin.id, name: plugin.name, keys: Object.keys(plugin).sort(), scenarios: {} }

function mountRoot(h, which = 'page') {
  rt.store = new Map()
  rt.effects = []
  plugin.register(h.ctx)
  if (which === 'page') root = h.registered.find(c => c.area === sdk.ROUTES_AREA).render()
  else root = h.settingsPages[0].render()
  render()
}
const w = (slug, client, extra = {}) => ({
  slug, client, path: '/src/' + slug, board: 'if-' + slug, forge: { type: 'github', owner: client, repo: slug },
  discordChannel: null, state: { exists: true, configured: false, spec: false, openCards: null }, ...extra
})
const REGISTRY = [
  w('widgets', 'acme', { discordChannel: '123456789012345678' }),
  w('gadgets', 'acme', { state: { exists: true, configured: false, spec: true, openCards: null } }),
  w('zed', 'zeta', { state: { exists: true, configured: true, spec: true, openCards: null } })
]
const SETTINGS = { dataDir: '~/src', pmProfile: 'if-pm', boardPrefix: 'if-', github: { owner: null, visibility: 'private' }, discord: { guildId: null, freeResponse: true } }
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
  await reply(h, '/projects?cards=false', { projects })
  await reply(h, '/projects?cards=true', { projects: projects.map(p => ({ ...p, cards: { todo: 1 }, state: p.state ? { ...p.state, openCards: 1 } : undefined })) })
  if (channels) await reply(h, '/discord/channels', channels) // the page's own lookup of the channel names
  return h
}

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

// loading: the registry first, counts "loading" until the counts request has ended
{
  const h = makeCtx(); mountRoot(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText(), calls: h.calls.map(c => [c.options.method, c.path, c.options.timeoutMs]) })
  snap('mounted')
  await reply(h, '/clients/full', { clients: CLIENTS })
  await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=false', { projects: REGISTRY }); snap('registry')
  await settle(); snap('registry-later')
  await reply(h, '/projects?cards=true', { projects: [
    { ...REGISTRY[0], cards: { todo: 2, done: 1 } }, { ...REGISTRY[1], cards: {} }, { ...REGISTRY[2], cards: null }] }); snap('counts')
  out.scenarios.loading = s
}

// the counts request fails: the registry stays, the error is text, counts are unavailable only now
{
  const h = makeCtx(); mountRoot(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText() })
  await reply(h, '/projects?cards=false', { projects: REGISTRY })
  snap('before'); await fail(h, '/projects?cards=true', new Error('504: {"detail":"projects.py did not finish in 180 seconds"}')); snap('after')
  out.scenarios.countsFail = s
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
  await fail(h, '/projects?cards=false', error)
  out.scenarios.failures[name] = { text: pageText(), calls: h.calls.length }
}
{
  const h = makeCtx('throw'); mountRoot(h); await settle()
  out.scenarios.failures.syncThrow = { text: pageText() }
}
{
  const h = makeCtx(); mountRoot(h)
  await fail(h, '/clients/full', new Error('500: {"detail":"clients are broken"}'))
  await fail(h, '/settings', new Error('500: {"detail":"settings are broken"}'))
  await reply(h, '/projects?cards=false', { projects: REGISTRY })
  out.scenarios.partial = { text: pageText() }
}

// remove with a confirm step
{
  const h = await loaded(); const n = h.calls.length; const s = {}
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
  await click('Edit channel', 1)
  s.lookup = summary(h, n)
  s.loadingText = pageText().includes('Loading the channels')
  await reply(h, '/discord/channels', CHANNELS)
  const [sel] = findAll('select', x => x.kids.some(o => textOf(o).includes('taken by')))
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
  await click('Edit channel', 0); await reply(h, '/discord/channels', CHANNELS)
  const m = h.calls.length
  await click('Unbind the channel'); s.unbind = summary(h, m, m + 1)
  out.scenarios.channel = s
}
{
  // a failing lookup leaves a typed id
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Edit channel', 1)
  await fail(h, '/discord/channels', new Error('502: {"detail":"the bot may not read this server\'s channels (HTTP 403)"}'))
  s.error = pageText()
  s.typedDisabled = buttonDisabled('Use this id')
  const [input] = findAll('input', x => x.props.placeholder === 'channel id')
  input.props.onChange({ target: { value: '12ab' } }); render()
  await click('Use this id'); s.invalid = pageText(); s.callsAfterInvalid = h.calls.length - n - 1
  const [again] = findAll('input', x => x.props.placeholder === 'channel id')
  again.props.onChange({ target: { value: '987654321098765432' } }); render()
  await click('Use this id'); s.patch = summary(h, n + 1)
  out.scenarios.channelFallback = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Usage', 0)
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
  await choose('ifp-discord-new')
  s.channelName = val('ifp-channel-name')
  await type('ifp-visibility', 'public')
  const m = h.calls.length
  await click('Add project', 0); s.post = summary(h, m)
  s.busy = pageText().includes('Working') && buttonDisabled('Add project', 0) && buttonDisabled('Cancel')
  s.noSecondRequest = await click('Add project', 0).then(() => 'clicked', e => String(e.message).slice(0, 40))
  await reply(h, '/projects', { project: w('newone', 'acme'), created: { repo: true }, gateway: { restartNeeded: true, command: 'hermes gateway restart' }, warnings: ['a warning'] })
  s.afterAdd = pageText()
  s.reload = summary(h, m + 1).map(c => c[1]).filter(p => p.startsWith('/projects'))
  out.scenarios.addRepo = s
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
  await reply(h, '/projects?cards=false', { projects: [] })
  await click('Add project', 0)
  await type('ifp-client', 'acme'); await type('ifp-slug', 'abc')
  const m = h.calls.length
  await reply(h, '/github/owners', OWNERS)
  await click('Add project', 0)
  out.scenarios.noSettings = { folder: val('ifp-folder'), error: pageText().includes('Settings: settings are broken'), post: summary(h, m).filter(c => c[0] === 'POST') }
}
{
  const h = makeCtx(); mountRoot(h)
  await reply(h, '/clients/full', { clients: [] })
  await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=false', { projects: [] }); await reply(h, '/projects?cards=true', { projects: [] })
  out.scenarios.empty = { text: pageText() }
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
  await reply(h, '/projects?cards=false', { projects: states })
  const s = { loadingCounts: pageText() }
  await reply(h, '/projects?cards=true', { projects: states.map(p => ({ ...p, cards: {}, state: p.state ? { ...p.state, openCards: p.state.configured ? 4 : 0 } : undefined })) })
  s.all = pageText()
  await click('Copy the text', 0); s.clip1 = [...h.clipboard]
  await click('Repository is empty', 0); s.afterEmpty = pageText()
  await click('Copy the text', 0); s.clip2 = [...h.clipboard]
  await click('Copy the command', 0); s.clip3 = [...h.clipboard]
  s.copyNote = pageText().includes('Copied.')
  await click('Open a new chat with this text', 0)
  s.chat = JSON.parse(JSON.stringify({ newChats: globalThis.__host.newChats, drafts: globalThis.__host.drafts }))
  s.chatNote = pageText().includes('The text is in the input of a new chat (profile boss)')
  out.scenarios.nextStep = s
}
{
  // no channel: the command; the copy control can fail; the chat control can fail
  const h = makeCtx('pending', { clipboardFails: true }); mountRoot(h)
  await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: SETTINGS, file: {} })
  await reply(h, '/projects?cards=false', { projects: [w('solo', 'acme', { path: '/src/acme/solo' })] })
  await reply(h, '/projects?cards=true', { projects: [w('solo', 'acme', { path: '/src/acme/solo' })] })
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
  await reply(h, '/projects?cards=false', { projects: [...REGISTRY, fresh] })
  await reply(h, '/projects?cards=true', { projects: [...REGISTRY, fresh].map(p => ({ ...p, cards: {} })) })
  s.text = pageText()
  s.nextStepPanels = (s.text.match(/Next step/g) || []).length
  s.promptCount = (s.text.match(/Repository: \/src\/brand/g) || []).length
  let banner = null
  walk(tree, n => { if (n.props.style && n.props.style.border && n.kids[0] && textOf(n.kids[0]).includes('Project brand was added.')) banner = textOf(n) })
  s.banner = banner.replace(/\s+/g, ' ')
  out.scenarios.freshRepo = s
}

// the settings page
{
  const h = makeCtx(); mountRoot(h, 'settings')
  const s = { call: summary(h) }
  s.loading = pageText().includes('Loading the settings')
  await reply(h, '/settings', { settings: { ...SETTINGS, dataDir: '~/code', github: { owner: 'acme-org', visibility: 'internal' }, discord: { guildId: '800000000000000001', freeResponse: false } }, file: {} })
  s.values = ['ifs-dataDir', 'ifs-pmProfile', 'ifs-boardPrefix', 'ifs-owner', 'ifs-visibility', 'ifs-guildId'].map(id => val(id))
  s.free = byId('ifs-freeResponse').props.checked
  await type('ifs-pmProfile', 'Bad Name'); await type('ifs-guildId', '12')
  s.problems = pageText(); s.saveDisabled = buttonDisabled('Save settings')
  const n = h.calls.length
  await type('ifs-pmProfile', 'boss'); await type('ifs-guildId', ''); await type('ifs-owner', ''); await type('ifs-boardPrefix', 'pm-')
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
  await click('Try again'); s.retry = summary(h)
  out.scenarios.settingsFail = s
}

// the clients section: one compact read-only row per client; Edit opens its fields
{
  const h = await loaded(); const n = h.calls.length; const s = {}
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
  await click('Save client', 0); s.patch = summary(h, n)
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

// the Discord channel names: one lookup per page, after the registry, never blocking; ids stay when it fails
{
  const named = [
    w('widgets', 'acme', { discordChannel: '600000000000000002' }),
    w('gadgets', 'acme', { discordChannel: '123456789012345678', state: { exists: true, configured: false, spec: true, openCards: null } })
  ]
  const h = makeCtx(); mountRoot(h); const s = {}
  await reply(h, '/clients/full', { clients: CLIENTS }); await reply(h, '/settings', { settings: SETTINGS, file: {} })
  s.lookupsBeforeRegistry = h.calls.filter(c => c.path === '/discord/channels').length
  await reply(h, '/projects?cards=false', { projects: named })
  s.afterRegistry = summary(h).filter(c => c[1] === '/discord/channels' || c[1].startsWith('/projects'))
  s.idsWhileLoading = pageText().includes('600000000000000002') && !pageText().includes('#widgets')
  await reply(h, '/projects?cards=true', { projects: named.map(p => ({ ...p, cards: {} })) })   // the list does not wait for the names
  s.listDone = pageText().includes('no cards') && !pageText().includes('#widgets')
  await reply(h, '/discord/channels', CHANNELS)
  s.titled = findAll('span', x => x.props.title === '600000000000000002').map(x => [textOf(x).trim(), x.props.title])
  s.unknown = findAll('span', x => x.props.title === '123456789012345678').map(x => [textOf(x).trim(), x.props.title])
  s.text = pageText()
  s.lookups = h.calls.filter(c => c.path === '/discord/channels').length
  await click('Refresh', 0)
  await reply(h, '/projects?cards=false', { projects: named }); await reply(h, '/projects?cards=true', { projects: named.map(p => ({ ...p, cards: {} })) })
  s.lookupsAfterRefresh = h.calls.filter(c => c.path === '/discord/channels').length
  s.stillNamed = pageText().includes('#widgets')
  out.scenarios.channelNames = s
}
{
  const h = makeCtx(); mountRoot(h); const s = {}
  const named = [w('widgets', 'acme', { discordChannel: '600000000000000002' })]
  await reply(h, '/projects?cards=false', { projects: named })
  await fail(h, '/discord/channels', new Error('503: {"detail":"DISCORD_BOT_TOKEN is not set"}'))
  await reply(h, '/projects?cards=true', { projects: named.map(p => ({ ...p, cards: {} })) })
  s.text = pageText()
  out.scenarios.channelNamesFail = s
}

// the kind of each button: Button for the one primary action of an area, plain buttons for the rest
{
  const h = await loaded(); const s = { kinds: {}, styles: {} }
  const note = label => { s.kinds[label] = kindOf(label) }
  ;['Refresh', 'Add project', 'Edit channel', 'Usage', 'Remove', 'Copy the text', 'Repository is empty', 'Add client', 'Edit'].forEach(note)
  const plain = label => findButtons(x => textOf(x).trim() === label)[0].props.style
  s.styles.edit = plain('Edit'); s.styles.remove = plain('Remove');
  await click('Add project', 0)       // opens the form: its submit is the only Add project
  note('Add project'); s.kinds.formCancel = kindOf('Cancel')
  await click('Edit', 0); note('Save client')
  s.kinds.clientCancel = kindOf('Cancel')
  await click('Remove', 0); note('Confirm remove'); s.styles.confirm = plain('Confirm remove')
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

out.hostTouched = [...globalThis.__hostTouched].sort()
out.ctxTouched = [...globalThis.__ctxTouched].sort()
console.log(JSON.stringify(out))
