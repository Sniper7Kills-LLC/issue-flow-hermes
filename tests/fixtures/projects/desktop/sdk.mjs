// Stub of @hermes/plugin-sdk for tests/test_projects_plugin.py. It exports exactly the names that
// website/docs/developer-guide/desktop-plugin-sdk.md lists (the families written with a `*` there are
// left out), so an import of any other name stops the plugin at link time. Values are plain markers.
// `host` records the members a plugin touches in globalThis.__hostTouched and the calls in globalThis.__host
// (see driver.mjs). It has exactly `state` (three atoms), `newChat`, `composer.setDraft`, `openSession`, `notify`, `navigate` and, only while
// globalThis.__host.rpc is true, `request` (contract 12.15: "Host API", host.request(method, params?, timeoutMs?), the
// gateway JSON-RPC door; every call is kept pending in globalThis.__host.requests for the driver): the members
// this plugin may use are the ones the reference shows with their signatures ("Composer draft API", "Host API").
// openSession(id, { profile?, intent? }) opens a STORED session id; setDraft(id, text) answers false while no mounted
// surface owns that session (log.draftAnswers; the stub answers false for log.draftNotMounted calls after an openSession).
const touch = (name, value) => { (globalThis.__hostTouched = globalThis.__hostTouched || new Set()).add(name); return value }
const composer = new Proxy({
  setDraft: async (sessionId, text) => {
    const log = globalThis.__host
    log.drafts.push([sessionId, text])
    if (log.draftThrows) throw new Error('composer bus is down')
    return log.draftAnswers.length ? log.draftAnswers.shift() : true
  }
}, { get: (t, k) => touch('composer.' + String(k), t[k]) })
// `host.state`: atoms as the reference gives them (`get`, and `listen` of nanostores). A case sets one with `set`, and
// counts its listeners with `listening`.
const makeAtom = value => {
  const listeners = new Set()
  return { get: () => value, listen: f => { listeners.add(f); return () => listeners.delete(f) }, set: next => { value = next; listeners.forEach(f => f(value)) }, listening: () => listeners.size }
}
const state = { connectionId: makeAtom('local'), gatewayProfile: makeAtom('default'), gateway: makeAtom('open') }
export const host = new Proxy({
  state,
  newChat: async profile => {
    const log = globalThis.__host
    if (log.newChatFails) throw new Error('no chat surface')
    log.newChats.push(profile)
  },
  composer,
  openSession: async (id, options) => {
    const log = globalThis.__host
    log.opened.push([id, options === undefined ? null : JSON.parse(JSON.stringify(options))])
    if (log.openFails) throw new Error('no such session')
  },
  notify: toast => { globalThis.__host.toasts.push(JSON.parse(JSON.stringify(toast))); return 'toast-1' },
  navigate: () => {},
  request: (method, params, timeoutMs) => {
    const call = { method, params: JSON.parse(JSON.stringify(params === undefined ? null : params)), timeoutMs, done: false }
    call.promise = new Promise((resolve, reject) => { call.resolve = v => { call.done = true; resolve(v) }; call.reject = e => { call.done = true; reject(e) } })
    globalThis.__host.requests.push(call)
    return call.promise
  }
}, { get: (t, k) => touch('host.' + String(k), k === 'request' && !globalThis.__host.rpc ? undefined : t[k]) })
export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebarNav'
export const PANES_AREA = 'panes'
export const PALETTE_AREA = 'palette'
export const KEYBINDS_AREA = 'keybinds'
export const THEMES_AREA = 'themes'
export const WORKSPACE_PAGE_HEADER_AREA = 'workspacePageHeader'
export const MODEL_MENU_ROW_AREA = 'modelMenuRow'
export const SIDEBAR_NAV_PREFS_AREA = 'sidebarNav.prefs'
export const SETTINGS_PLUGINS_AREA = 'settings.plugins'
export const STATUSBAR_AREAS = { left: 'statusBar.left', right: 'statusBar.right' }
export const TITLEBAR_AREAS = { left: 'titleBar.left', center: 'titleBar.center', right: 'titleBar.right' }
export const COMPOSER_AREAS = {}
export const KANBAN_CARD_AREAS = {}
export const SESSION_ROW_AREAS = {}
export const APPEARANCE_AREAS = {}
// UI kit: a marker string is a valid element type for the test renderer.
export const Button = 'Button'
export const Input = 'Input'
export const Textarea = 'Textarea'
export const Switch = 'Switch'
export const Checkbox = 'Checkbox'
export const SegmentedControl = 'SegmentedControl'
export const ConfirmDialog = 'ConfirmDialog'
export const Badge = 'Badge'
export const Kbd = 'Kbd'
export const KbdGroup = 'KbdGroup'
export const SearchField = 'SearchField'
export const ScrollArea = 'ScrollArea'
export const Separator = 'Separator'
export const Skeleton = 'Skeleton'
export const GlyphSpinner = 'GlyphSpinner'
export const Loader = 'Loader'
export const EmptyState = 'EmptyState'
export const ErrorState = 'ErrorState'
export const CopyButton = 'CopyButton'
export const StatusDot = 'StatusDot'
export const LogView = 'LogView'
export const Codicon = 'Codicon'
export const DecodeText = 'DecodeText'
// SandboxedFrame as "Embedding external content" of the reference describes it: props src (an absolute http(s): or
// data: URL; any other scheme renders nothing and warns), title (required), sandbox (extra tokens, filtered through the
// allowlist; an emptied set falls back to allow-scripts), className, style, onLoad, onError, ref. Nothing else is a prop
// and nothing is spread onto the element. It renders an iframe with loading="lazy" and referrerPolicy="no-referrer".
// ref.current is the iframe; its contentWindow is the window messages come from (event.source). Every render is recorded
// in globalThis.__frames for the driver.
const FRAME_PROPS = new Set(['src', 'title', 'sandbox', 'className', 'style', 'onLoad', 'onError', 'ref'])
const SANDBOX_TOKENS = new Set(['allow-scripts', 'allow-forms', 'allow-downloads', 'allow-pointer-lock', 'allow-orientation-lock', 'allow-presentation'])
export function SandboxedFrame(props) {
  const log = (globalThis.__frames = globalThis.__frames || { renders: [], warnings: [], problems: [], last: null })
  Object.keys(props).filter(k => !FRAME_PROPS.has(k)).forEach(k => log.problems.push('not a prop of SandboxedFrame: ' + k))
  if (typeof props.title !== 'string' || !props.title) log.problems.push('title is required')
  let scheme = ''
  try { scheme = new URL(props.src).protocol } catch (e) { scheme = '' }
  if (!['data:', 'http:', 'https:'].includes(scheme)) {
    log.warnings.push('refusing to embed ' + JSON.stringify(props.src))
    return null
  }
  const tokens = String(props.sandbox || '').split(/\s+/).map(t => t.trim().toLowerCase()).filter(t => t && SANDBOX_TOKENS.has(t))
  const sandbox = tokens.length ? [...new Set(tokens)].join(' ') : 'allow-scripts'
  const ref = props.ref
  let frame = ref && typeof ref === 'object' ? ref.current : null
  if (!frame) frame = { tagName: 'IFRAME', contentWindow: { name: 'guest-window-' + (log.renders.length + 1) } }
  if (typeof ref === 'function') ref(frame)
  else if (ref && typeof ref === 'object') ref.current = frame
  log.last = frame
  log.renders.push({ src: props.src, title: props.title, sandbox, hadRef: !!ref, props: Object.keys(props).sort() })
  return { type: 'iframe', props: { className: props.className, loading: 'lazy', referrerPolicy: 'no-referrer', sandbox, src: props.src, style: props.style, title: props.title, onLoad: props.onLoad, onError: props.onError }, key: null }
}
export const Tip = 'Tip'
export const Contribute = 'Contribute'
export const WorkspacePageHeaderControl = 'WorkspacePageHeaderControl'
export const cn = (...a) => a.filter(Boolean).join(' ')
export const icons = {}
export const haptic = () => {}
export const useI18n = () => ({})
export const useValue = atom => {
  const [, draw] = globalThis.__rt.useState(null)
  globalThis.__rt.useEffect(() => atom.listen(() => draw({})), [atom])
  return atom.get()
}
export const atom = () => ({})
export const computed = () => ({})
export const useQuery = () => ({})
export const useMutation = () => ({})
export const useQueryClient = () => ({})
export const queryClient = {}
export const useTheme = () => ({})
export const requestTheme = () => false
export const profileColor = () => ''
export const profileColorSoft = () => ''
export const relativeTime = () => ''
export const fmtDateTime = () => ''
export const fmtDayTime = () => ''
export const coarseElapsed = () => ''
export const evaluateRuntimeReadiness = () => ({})
export const PLUGIN_APP_ACTIONS = []
export const pluginSettingsHref = () => ''
