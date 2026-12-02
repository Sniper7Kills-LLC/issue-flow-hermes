// Stub of @hermes/plugin-sdk for tests/test_projects_plugin.py. It exports exactly the names that
// website/docs/developer-guide/desktop-plugin-sdk.md lists (the families written with a `*` there are
// left out), so an import of any other name stops the plugin at link time. Values are plain markers.
// `host` records the members a plugin touches in globalThis.__hostTouched and the calls in globalThis.__host
// (see driver.mjs). It has exactly `newChat`, `composer.setDraft` and `navigate`: the members this plugin
// may use are the ones the reference shows with their signatures.
const touch = (name, value) => { (globalThis.__hostTouched = globalThis.__hostTouched || new Set()).add(name); return value }
const composer = new Proxy({
  setDraft: async (sessionId, text) => {
    const log = globalThis.__host
    log.drafts.push([sessionId, text])
    return log.draftAnswers.length ? log.draftAnswers.shift() : true
  }
}, { get: (t, k) => touch('composer.' + String(k), t[k]) })
export const host = new Proxy({
  newChat: async profile => {
    const log = globalThis.__host
    if (log.newChatFails) throw new Error('no chat surface')
    log.newChats.push(profile)
  },
  composer,
  navigate: () => {}
}, { get: (t, k) => touch('host.' + String(k), t[k]) })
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
export const SandboxedFrame = 'SandboxedFrame'
export const Tip = 'Tip'
export const Contribute = 'Contribute'
export const WorkspacePageHeaderControl = 'WorkspacePageHeaderControl'
export const cn = (...a) => a.filter(Boolean).join(' ')
export const icons = {}
export const haptic = () => {}
export const useI18n = () => ({})
export const useValue = () => undefined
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
