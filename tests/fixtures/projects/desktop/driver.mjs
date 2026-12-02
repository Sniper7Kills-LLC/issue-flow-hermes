// Test driver for plugins/issue-flow-projects/desktop/plugin.js (tests/test_projects_plugin.py).
// Imports the plugin against stub SDK modules, calls register() with a stub ctx that records every
// member the plugin touches, mounts the registered page in a tiny renderer (hooks, effects, state;
// no DOM) and drives it through the scenarios below. Prints one JSON object on stdout.
//   node driver.mjs <path of plugin.mjs>

const rt = { cur: null, store: new Map(), effects: [], dirty: false }
globalThis.__rt = rt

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
  for (let n = 0; n < 8; n++) { await tick(); if (rt.dirty || rt.effects.length) render() }
}
const walk = (node, f) => { if (node && typeof node === 'object') { f(node); node.kids.forEach(k => walk(k, f)) } }
const textOf = node => typeof node === 'string' ? node : node ? node.kids.map(textOf).join(' ') : ''
const pageText = () => textOf(tree).replace(/\s+/g, ' ')
function findAll(tag, pred = () => true) { const out = []; walk(tree, n => { if (n.tag === tag && pred(n)) out.push(n) }); return out }
function button(label, nth = 0) {
  const all = findAll('Button', n => textOf(n).trim() === label)
  if (!all[nth]) throw new Error('no button ' + label + ' #' + nth + ' in: ' + pageText())
  return all[nth]
}
async function click(label, nth = 0) {
  const b = button(label, nth)
  if (b.props.disabled) throw new Error('button ' + label + ' is disabled')
  b.props.onClick()
  render()
  await settle()
}
async function type(id, value) {
  const [input] = findAll('input', n => n.props.id === id)
  if (!input) throw new Error('no input ' + id)
  input.props.onChange({ target: { value } })
  render()
}

// ---- the stub ctx ----------------------------------------------------------------------------
function makeCtx(mode = 'pending') {
  const touched = new Set()
  const registered = []
  const calls = []
  const real = {
    source: 'plugin:issue-flow-projects',
    register: c => { registered.push(c); return () => {} },
    registerMany: cs => { cs.forEach(c => registered.push(c)); return () => {} },
    rest: (path, options) => {
      if (mode === 'throw') throw new Error('desktop bridge unavailable')
      const call = { path, options: options || {} }
      call.promise = new Promise((resolve, reject) => { call.resolve = resolve; call.reject = reject })
      calls.push(call)
      return call.promise
    }
  }
  const ctx = new Proxy(real, {
    get(t, k) { if (typeof k === 'string') touched.add(k); return k in t ? t[k] : () => { throw new Error('ctx.' + String(k) + ' is a stub') } }
  })
  return { ctx, touched, registered, calls }
}

const [pluginPath] = process.argv.slice(2)
const plugin = (await import(pluginPath)).default
const sdk = await import('@hermes/plugin-sdk')
const out = { id: plugin.id, name: plugin.name, keys: Object.keys(plugin).sort(), scenarios: {} }

function mount(h) {
  rt.store = new Map()
  rt.effects = []
  plugin.register(h.ctx)
  const page = h.registered.find(c => c.area === sdk.ROUTES_AREA)
  root = page.render()
  render()
}
const w = (slug, client, extra = {}) => ({ slug, client, path: '/src/' + slug, board: 'if-' + slug,
  forge: { type: 'github', owner: client, repo: slug }, discordChannel: null, ...extra })
const REGISTRY = [w('widgets', 'acme', { discordChannel: '123456789012345678' }), w('gadgets', 'acme'), w('zed', 'zeta')]

// register: one page, one nav entry, only listed ctx members
{
  const h = makeCtx()
  plugin.register(h.ctx)
  out.scenarios.register = {
    registered: h.registered.map(c => ({ id: c.id, area: c.area, data: c.data, hasRender: typeof c.render === 'function' })),
    touched: [...h.touched].sort(), restCalls: h.calls.length,
    areas: { routes: sdk.ROUTES_AREA, nav: sdk.SIDEBAR_NAV_AREA }
  }
}

// loading: the registry first, counts "loading" until the counts request has ended
{
  const h = makeCtx(); mount(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText(), calls: h.calls.map(c => [c.options.method, c.path, c.options.timeoutMs]) })
  snap('mounted')
  h.calls[0].resolve({ projects: REGISTRY }); await settle(); snap('registry')
  await settle(); snap('registry-later')
  h.calls[1].resolve({ projects: [
    { ...REGISTRY[0], cards: { todo: 2, done: 1 } }, { ...REGISTRY[1], cards: {} }, { ...REGISTRY[2], cards: null }] })
  await settle(); snap('counts')
  out.scenarios.loading = s
}

// the counts request fails: the registry stays, the error is text, counts are unavailable only now
{
  const h = makeCtx(); mount(h)
  const s = { steps: [] }
  const snap = label => s.steps.push({ label, text: pageText() })
  h.calls[0].resolve({ projects: REGISTRY }); await settle()
  snap('before'); h.calls[1].reject(new Error('504: {"detail":"projects.py did not finish in 180 seconds"}')); await settle(); snap('after')
  out.scenarios.countsFail = s
}

// every kind of backend failure is text in the page
const failures = {
  http: new Error('503: {"detail":"projects.py is not installed at /h/issue-flow/projects.py; run install.sh --dashboard-plugin"}'),
  notMounted: new Error('404: {"detail":"Plugin not found"}'),
  plain: new Error('Hermes API returned HTML for /api/plugins/issue-flow-projects/projects'),
  aborted: Object.assign(new Error('signal is aborted without reason'), { name: 'AbortError' }),
  string: 'just a string'
}
out.scenarios.failures = {}
for (const [name, error] of Object.entries(failures)) {
  const h = makeCtx(); mount(h)
  h.calls[0].reject(error); await settle()
  out.scenarios.failures[name] = { text: pageText(), calls: h.calls.length }
}
{
  const h = makeCtx('throw'); mount(h); await settle()
  out.scenarios.failures.syncThrow = { text: pageText() }
}

// actions on a loaded page
async function loaded() {
  const h = makeCtx(); mount(h)
  h.calls[0].resolve({ projects: REGISTRY }); await settle()
  h.calls[1].resolve({ projects: REGISTRY.map(p => ({ ...p, cards: { todo: 1 } })) }); await settle()
  return h
}
const summary = h => h.calls.map(c => [c.options.method, c.path, c.options.body === undefined ? null : c.options.body, c.options.timeoutMs])
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Remove', 0)
  s.confirmShown = pageText(); s.callsAfterRemoveClick = h.calls.length - n
  await click('Cancel', 0); s.afterCancel = pageText().includes('Confirm remove'); s.callsAfterCancel = h.calls.length - n
  await click('Remove', 0)
  // one archive checkbox is rendered inside the confirm step
  const [box] = findAll('input', x => x.props.type === 'checkbox'); box.props.onChange({ target: { checked: true } }); render()
  await click('Confirm remove', 0)
  s.deleteCall = summary(h).slice(n)
  h.calls[n].resolve({ removed: 'gadgets', boardArchived: true }); await settle()
  s.reloadCalls = summary(h).slice(n + 1).map(c => c[1])
  out.scenarios.remove = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Edit channel', 0)
  const [input] = findAll('input', x => x.props.placeholder && x.props.placeholder.startsWith('channel id'))
  input.props.onChange({ target: { value: '12ab' } }); render()
  await click('Save'); s.invalid = pageText(); s.callsAfterInvalid = h.calls.length - n
  input.props.onChange({ target: { value: '987654321098765432' } }); render()
  const [again] = findAll('input', x => x.props.placeholder && x.props.placeholder.startsWith('channel id'))
  again.props.onChange({ target: { value: '987654321098765432' } }); render()
  await click('Save'); s.patch = summary(h).slice(n)
  h.calls[n].reject(new Error('400: {"detail":"discord channel \'1\' is not valid"}')); await settle(); s.patchError = pageText()
  out.scenarios.channel = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Edit channel', 0)
  const [input] = findAll('input', x => x.props.placeholder && x.props.placeholder.startsWith('channel id'))
  input.props.onChange({ target: { value: '' } }); render()
  await click('Save'); s.unbind = summary(h).slice(n)
  out.scenarios.unbind = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Usage', 0)
  s.loading = pageText().includes('Loading usage'); s.call = summary(h).slice(n)
  h.calls[n].resolve({ board: 'if-widgets', total: { runs: 3, requests: 9, inputTokens: 100, outputTokens: 50, costUsd: 0.5 },
    byRole: { 'if-worker': { runs: 3, requests: 9, inputTokens: 100, outputTokens: 50, costUsd: 0.5 } } }); await settle()
  s.report = pageText(); await click('Close'); s.closed = pageText().includes('Usage of')
  out.scenarios.usage = s
}
{
  const h = await loaded(); const n = h.calls.length; const s = {}
  await click('Add project', 0)               // the toggle in the header opens the form (it then reads "Hide the form")
  s.formShown = pageText().includes('Project slug')
  await type('ifp-client', 'Acme'); await type('ifp-slug', 'newone'); await type('ifp-path', '/src/newone')
  await click('Add project', 0); s.invalid = pageText(); s.callsAfterInvalid = h.calls.length - n
  await type('ifp-client', 'acme'); await type('ifp-channel', '123456789012345678')
  await click('Add project', 0); s.post = summary(h).slice(n)
  s.busy = pageText().includes('Working')
  h.calls[n].resolve({ project: w('newone', 'acme') }); await settle(); s.reload = summary(h).slice(n + 1).map(c => c[1])
  // the clone variant
  await click('Add project', 0); await click('Clone a URL')
  await type('ifp-client', 'acme'); await type('ifp-slug', 'cloned'); await type('ifp-clone', 'git@example.org:acme/cloned.git'); await type('ifp-dest', '/src/acme/cloned')
  const m = h.calls.length; await click('Add project', 0); s.clonePost = summary(h).slice(m)
  h.calls[m].reject(new Error('409: {"detail":"slug \'cloned\' already exists"}')); await settle(); s.cloneError = pageText()
  out.scenarios.add = s
}
{
  // an empty registry says so; a stale answer (a reload started meanwhile) is ignored
  const h = makeCtx(); mount(h)
  h.calls[0].resolve({ projects: [] }); await settle(); h.calls[1].resolve({ projects: [] }); await settle()
  const s = { empty: pageText() }
  await click('Refresh'); const n = h.calls.length
  await click('Refresh').catch(e => { s.refreshWhileLoading = String(e.message).slice(0, 40) })
  out.scenarios.empty = s
}

console.log(JSON.stringify(out))
