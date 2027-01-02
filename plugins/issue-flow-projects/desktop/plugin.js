// issue-flow-projects: the desktop half (Hermes desktop app and Webapp) of the issue-flow projects
// registry. One ESM file, no build step, no JSX, no external resource. Imports only what a disk
// plugin may import: @hermes/plugin-sdk, react, react/jsx-runtime.
//
// One page "Projects" with a sidebar nav entry and three tabs (Projects, Ideas, Clients; contract 12.100), with the "Plan an idea with the team" form and the ideas (contract 12.5, 12.8, 12.9), and one settings page (Settings > Plugins); a project with a spec has a "Spec" control that shows the rendered spec read-only in the kit's SandboxedFrame, with a comment panel (SpecView below). All
// data goes through the one function `call` below to the routes of dashboard/plugin_api.py; nothing else is
// called. `call` asks the routes over the gateway's plugin JSON-RPC (host.request, the window's own agent:
// contract 12.15), because Hermes sends ctx.rest to the agent of the chat in focus and the registry belongs to
// the installation, not to an agent. On a backend without those methods it uses ctx.rest
// (/api/plugins/issue-flow-projects/), as before. The page reads the registry
// with the card counts in one request: the counts come from the file of each board (contract 12.98), so they cost
// no `hermes` process. For each board whose file cannot give them, the backend starts one `hermes` command. When the
// request fails, the page reads the registry without the counts. Each read keeps its last good
// answer on the page while it runs again (contract 12.99, "the sources" below).
//
// The UI kit gives no props for most of its components in the SDK reference, so the page uses the
// `Button` of the kit and plain elements (input, select, label, table) for everything else.
import { Button, host, ROUTES_AREA, SandboxedFrame, SETTINGS_PLUGINS_AREA, SIDEBAR_NAV_AREA, useValue } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'issue-flow-projects' // must match the folder name
const PAGE_PATH = '/issue-flow-projects'

const NAME = /^[a-z0-9][a-z0-9-]{0,40}$/
const CHANNEL = /^[0-9]{17,20}$/
const OWNER = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}$/
const REPO = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/
const PROFILE = /^[a-z0-9][a-z0-9_-]{0,63}$/
const PREFIX = /^[a-z0-9][a-z0-9_-]{0,21}$/
const NEW_CLIENT = '__new__'
const SPEC_NAV = 'ifp-spec-nav' // the message a link of a served spec page posts to its parent: {type, path}
const COMMENT_MAX = 8000
const KICKOFF_MAX = 8000
const SLUG_MAX = 41
const NAME_MAX = 80
const OPEN_PREFIX = 'Webapp > Bots > '

// ctx.rest gives up after 30 s unless told otherwise; the backend allows these times.
const QUICK_MS = 60 * 1000 // registry, settings, clients
const LOOKUP_MS = 130 * 1000 // one Discord or GitHub call (backend: 120 s)
const LIST_MS = 200 * 1000 // backend: 180 s for `list --cards`
const SLOW_MS = 620 * 1000 // backend: 600 s for add (clone), usage, set, remove
const DRAFT_TRIES = 8 // setDraft answers false until the opened conversation's composer is mounted
const DRAFT_WAIT_MS = 400
const RPC_CALL = 'plugin.' + ID + '.call' // {method, path, body?}: {done: true, status, body} or {done: false, job}
const RPC_WAIT = 'plugin.' + ID + '.wait' // {job}: the same answer, for a route that was still running
const RPC_MS = 45 * 1000 // one RPC: the backend answers within 20 s, done or not

// Colours come from theme variables only; the page leaves the background alone.
const S = {
  root: { display: 'flex', flexDirection: 'column', gap: '16px', padding: '16px', height: '100%', overflow: 'auto', fontSize: '0.875rem' },
  box: { display: 'flex', flexDirection: 'column', flexShrink: 0, gap: '8px', padding: '12px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px' },
  row: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' },
  // A wrap layout for form fields: every field is label above control and sits at the top of its line,
  // so a tall neighbour (a hint, a problem) never stretches the others.
  fields: { display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', gap: '12px' },
  group: { display: 'flex', flexDirection: 'column', flexShrink: 0, alignItems: 'flex-start', gap: '10px', padding: '10px 12px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px' },
  line: { display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', gap: '4px 16px', padding: '4px 0', borderBottom: '1px solid var(--ui-stroke-secondary)' },
  title: { fontWeight: 600 },
  quiet: { color: 'var(--ui-text-tertiary)' },
  mono: { fontFamily: 'var(--font-mono, monospace)', fontSize: '0.8125rem', wordBreak: 'break-all' },
  prompt: { fontFamily: 'var(--font-mono, monospace)', fontSize: '0.8125rem', whiteSpace: 'pre-wrap', wordBreak: 'break-word', padding: '6px 8px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '4px' },
  error: { padding: '8px', border: '1px solid var(--ui-accent)', borderRadius: '6px', color: 'var(--ui-text-secondary)', whiteSpace: 'pre-wrap' },
  problem: { color: 'var(--ui-accent)' },
  table: { width: '100%', borderCollapse: 'collapse' },
  th: { textAlign: 'left', padding: '4px 8px', color: 'var(--ui-text-tertiary)', fontWeight: 500, borderBottom: '1px solid var(--ui-stroke-secondary)' },
  td: { textAlign: 'left', padding: '6px 8px', verticalAlign: 'top', borderBottom: '1px solid var(--ui-stroke-secondary)' },
  field: { display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: '2px', minWidth: '180px', flex: '0 1 260px' },
  input: { padding: '4px 6px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '4px', background: 'transparent', color: 'inherit', font: 'inherit' },
  plain: { padding: '3px 10px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px', background: 'transparent', color: 'inherit', font: 'inherit' },
  danger: { padding: '3px 10px', border: '1px solid var(--ui-accent)', borderRadius: '6px', background: 'transparent', color: 'var(--ui-accent)', font: 'inherit' },
  cols: { display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', gap: '12px' },
  pages: { display: 'flex', flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: '6px', flex: '1 1 100%' },
  framebox: { flex: '0 0 auto', width: '100%', minWidth: 0, height: '75vh', minHeight: '480px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px', overflow: 'hidden' },
  frame: { width: '100%', height: '100%', border: 0 },
  comment: { display: 'flex', flexDirection: 'column', gap: '2px', padding: '6px 8px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '4px' },
  text: { whiteSpace: 'pre-wrap', wordBreak: 'break-word' },
  tabs: { display: 'flex', flexWrap: 'wrap', flexShrink: 0, gap: '4px', borderBottom: '1px solid var(--ui-stroke-secondary)' },
  tab: { minHeight: 44, padding: '6px 10px', border: 0, borderBottom: '2px solid transparent', background: 'transparent', color: 'var(--ui-text-secondary)', font: 'inherit', cursor: 'pointer' },
  tabOn: { minHeight: 44, padding: '6px 10px', border: 0, borderBottom: '2px solid var(--ui-accent)', background: 'transparent', color: 'inherit', font: 'inherit', fontWeight: 600, cursor: 'pointer' },
  panel: { display: 'flex', flexDirection: 'column', flexShrink: 0, gap: '16px' },
  chip: { display: 'inline-block', marginRight: '4px', padding: '0 6px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '999px', fontSize: '0.75rem' }
}

// Text for a screen reader only.
const HIDDEN = { position: 'absolute', width: '1px', height: '1px', overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap' }

// Plain elements: h(type, props, ...children). `key` goes to jsx's third argument.
function h(type, props, ...kids) {
  const { key, ...rest } = props || {}
  if (kids.length === 0) return jsx(type, rest, key)
  if (kids.length === 1) return jsx(type, { ...rest, children: kids[0] }, key)
  return jsxs(type, { ...rest, children: kids }, key)
}

const div = (style, ...kids) => h('div', { style }, ...kids)
const span = (style, ...kids) => h('span', { style }, ...kids)

// The one primary action of an area: the kit's Button.
function btn(label, onClick, disabled) {
  return h(Button, { disabled: !!disabled, onClick }, label)
}

// Secondary and destructive actions: plain buttons (the reference gives Button no variant prop).
// `opens`: the name of the question that this control opens (contract 12.101).
function plainButton(style, label, onClick, disabled, opens) {
  return h('button', { type: 'button', style: { ...style, cursor: disabled ? 'default' : 'pointer', opacity: disabled ? 0.5 : 1 }, disabled: !!disabled, onClick, 'data-ifp-opens': opens }, label)
}
const sbtn = (label, onClick, disabled, opens) => plainButton(S.plain, label, onClick, disabled, opens)
const dbtn = (label, onClick, disabled, opens) => plainButton(S.danger, label, onClick, disabled, opens)

const Group = (title, ...kids) => div(S.group, span(S.title, title), ...kids)

// What the Discord lookup gave: { names: id -> channel name, categories: id -> category name }.
function channelInfoOf(data) {
  const names = {}
  const categories = {}
  if (data && Array.isArray(data.channels)) data.channels.forEach(c => { if (c && c.id && c.name) names[c.id] = c.name })
  if (data && Array.isArray(data.categories)) data.categories.forEach(c => { if (c && c.id && c.name) categories[c.id] = c.name })
  return { names, categories }
}

function show(value) {
  return value === null || value === undefined || value === '' ? '-' : String(value)
}

// What `call` rejects with: Error("<status>: <body>"), the body being {"detail": "<one line>"} (ctx.rest throws
// that, and the RPC transport builds the same). The Electron bridge may wrap that in its own prefix.
// `detail` is null for an error that is no answer of the backend.
function answerIn(raw) {
  const cut = raw.replace(/^Error invoking remote method '[^']*':\s*/, '').replace(/^(Error:\s*)+/, '')
  const body = cut.replace(/^\d{3}:\s*/, '')
  let detail = null
  try {
    const parsed = JSON.parse(body)
    if (parsed && typeof parsed.detail === 'string') detail = parsed.detail
    else if (parsed && Array.isArray(parsed.detail)) detail = parsed.detail.map(d => (d && d.msg) || String(d)).join('; ')
  } catch (ignored) {
    /* not JSON: show it as it is */
  }
  return { status: body === cut ? 0 : Number(cut.slice(0, 3)), body, detail }
}

const OLD_BACKEND = 'The backend of this plugin does not know this request. Either it is older than this page (restart the gateway after an update: `hermes -p default gateway restart` from a shell), or it is switched off (Capabilities > Plugins, the Agent column of issue-flow-projects, or `hermes -p default plugins enable issue-flow-projects`). An older backend also answers only while a chat of the agent that has the plugin is in focus.'

// True for a 404 of the backend itself. A 404 of projects.py names projects.py in its detail.
function isOldBackend(error) {
  const { status, detail } = answerIn(String((error && error.message) || error || ''))
  return status === 404 && !(detail || '').startsWith('projects.py: ')
}

// An error whose text the page has written for the operator. `messageOf` changes nothing in it: a name in the text can hold a word
// of its filters, for example the client `aborted` (contract 12.124).
class PageError extends Error {}

// The text for an error of `call`. A request that ran out of time is an abort.
function messageOf(error, ms) {
  if (error instanceof PageError) return error.message
  const raw = String((error && error.message) || error || 'unknown error')
  const { status, body, detail } = answerIn(raw)
  let text = detail === null ? body : detail
  // An answer of the backend can hold the word "aborted", for example in the name of a branch.
  if (!(status && detail !== null) && ((error && error.name === 'AbortError') || /\baborted\b/i.test(raw))) {
    return 'No answer within ' + Math.round((ms || QUICK_MS) / 1000) + ' seconds. The request may still be running on the host: reload the page in a while.'
  }
  if (status === 404 && /not found/i.test(text) && !/slug/.test(text)) {
    text += '\n' + OLD_BACKEND
  }
  return text
}

// ---- the sources (contract 12.99) -------------------------------------------------------------
//
// A source is one read and its last good answer: the list of projects, the list of machines, the channel names, the board of a
// project on another machine, and its digest. It lives outside the components, so a page that opens again shows the answer at once.
//   answer   what the page shows, or undefined
//   at       when the last good answer came (`now`), or null without one. `time` is its text
//   error    why the last read failed, or ''. A failed read can still give an answer, for example the projects without counts
//   run      the read whose answer counts, or null
//   old      a write changed what the source reads, and no later read has ended well
//   stamp    counts the answers. `ended` counts the reads that ended, well or not
//   ask      the read: it gives { answer, time? }, or { error, answer? }

const FRESH_MS = 30 * 1000 // a return to the tab does not read a younger answer again
const now = () => Date.now() // the one clock of the page
const isRecent = at => typeof at === 'number' && now() - at >= 0 && now() - at < FRESH_MS
const isFresh = source => isRecent(source.at) && !source.old
const redraw = source => source.draws.forEach(draw => draw())

// Start a read. A read that runs already is not started a second time. `again`: a write made that one too old, so this one takes
// its place.
// `skip`: the read gave nothing that the source can keep, for example the board of another owner (contract 12.101).
async function readSource(source, again) {
  if (source.run && !again) return
  const run = source.run = {}
  redraw(source)
  const got = await source.ask(source.answer).catch(err => ({ error: messageOf(err) }))
  if (source.run !== run) return
  source.run = null
  source.ended++
  if (got.skip) return redraw(source)
  source.error = got.error || ''
  if (got.answer !== undefined) {
    source.answer = got.answer
    source.stamp++
  }
  if (!got.error) {
    source.at = now()
    source.time = got.time || new Date(source.at).toISOString().replace(/\.\d+Z$/, 'Z')
    source.old = false
  }
  redraw(source)
}

const visitSource = (source, forced) => { if (forced || !isFresh(source)) readSource(source) }

// What the page keeps for one host and profile while the app is open (contract 12.116): the drafts, what a row says after a
// request, and the open project. `draws`: the parts of the page that show a box now. A request that ends after its page was
// left writes into the same box, so the next page shows it.
// `sent`: slug -> a move of `useMoves` whose request still waits for its answer (contract 12.124).
// `added` and `named`: the result of the last add, and of the last choice of an owner for each project (contract 12.130).
const newBox = () => ({ values: new Map(), draws: new Set() })
const newKept = place => ({ place, drafts: newBox(), notes: newBox(), answered: newBox(), removed: newBox(), unsent: newBox(), added: newBox(), named: newBox(), sent: new Map(), project: null })

const placeName = (connection, profile) => JSON.stringify([connection || '', profile || ''])

// The host and profile that the app names now, or null. It names one also before its connection is open. The app gives the
// values at each moment (`get`), so this works while no part of the page is drawn (contract 12.119).
function appPlace() {
  const read = name => host?.state?.[name]?.get()
  const connection = read('connectionId'), socket = read('gateway')
  return connection || socket === undefined || socket === 'open' ? placeName(connection, read('gatewayProfile')) : null
}

// The job of a request belongs to the host and profile that the request went to (contract 12.130). `null` is a place that nobody
// knew, so it stops nothing.
const isShown = place => place === null || appPlace() === place

// Notes whether the app named another host or profile than `place` since this call (contract 12.144). It listens to the app,
// because the page can be closed. `null` is a place that nobody knew, and a moment without a name is no other place.
function watchPlace(place) {
  let left = false
  const look = () => {
    const shown = appPlace()
    if (place !== null && shown !== null && shown !== place) left = true
  }
  const stops = appAtoms().map(atom => atom.listen(look))
  return { left: () => left, stop: () => stops.forEach(stop => stop()) }
}

const appAtoms = () => ['connectionId', 'gatewayProfile', 'gateway'].map(name => host?.state?.[name]).filter(Boolean)

// Resolves when the app names `place` again and its connection is open. It listens to the app, because the page can be closed.
function shownAgain(place) {
  return new Promise(resolve => {
    const atoms = appAtoms()
    const look = () => {
      const socket = host?.state?.gateway?.get()
      if (!isShown(place) || (socket !== undefined && socket !== 'open')) return
      stops.forEach(stop => stop())
      resolve()
    }
    const stops = atoms.map(atom => atom.listen(look))
    look() // the app can be back already
  })
}

const NO_CHANGE = ', so nothing changed here.'
const ANOTHER_PLACE = 'The window is connected to another host or profile now' + NO_CHANGE
const ANOTHER_PROJECT = 'This is another project now' + NO_CHANGE
const PAGE_CLOSED = 'The page was closed before the move started, so nothing changed here.'
// The first request of a form was a write, so `nothing changed here` is not true when the second one is refused (contract 12.124).
// `why`: ANOTHER_PLACE or ANOTHER_PROJECT. `done`: what the first request did.
const partDone = (why, done) => why.slice(0, -NO_CHANGE.length) + '. ' + done
// Send the second request, or say why not. `call` can refuse it, too, before it goes out again over HTTP (contract 12.119).
async function sendSecond(why, done, request) {
  const refused = text => Object.assign(new PageError(partDone(text, done)), { done })
  if (why) throw refused(why)
  try {
    return await request()
  } catch (error) {
    throw error instanceof PageError && error.message === ANOTHER_PLACE ? refused(ANOTHER_PLACE) : error
  }
}

function newSources() {
  const all = new Map()
  const kept = new Map()
  let place = null
  function get(key) {
    if (!all.has(key)) all.set(key, { answer: undefined, at: null, time: '', error: '', run: null, old: false, stamp: 0, ended: 0, ask: null, draws: new Set() })
    return all.get(key)
  }
  return {
    get,
    // A write changed what these sources read. One that is not on the page is read when it is there again.
    changed: start => [...all].forEach(([key, source]) => {
      if (!key.startsWith(start)) return
      source.old = true
      if (source.draws.size) readSource(source, true)
      else source.run = null
    }),
    // The page knows a part of the next answer already.
    edit: (key, change) => {
      const source = get(key)
      if (source.answer === undefined) return
      source.answer = change(source.answer)
      redraw(source)
    },
    // Unlike an answer, a text of the operator is still there on the way back to its host and profile.
    kept: () => {
      if (!kept.has(place)) kept.set(place, newKept(place))
      return kept.get(place)
    },
    // The answers belong to one host and profile. Another one starts with none.
    place: () => place,
    // The one check before a write that follows another request (contract 12.119): why it must not go out, or ''. `at`: the host
    // and profile of the first request. It asks the app, because only a drawn page calls `enter`. When the app names no host, the
    // connection is lost. That is a pause, so the last known place counts.
    refusal: at => ((appPlace() ?? place) === at ? '' : ANOTHER_PLACE),
    enter: next => {
      if (next !== place) all.clear()
      place = next
    }
  }
}

function useSource(api, key, ask) {
  const [, draw] = useState(null)
  const source = api.sources.get(key)
  source.ask = ask
  useEffect(() => {
    const again = () => draw({})
    source.draws.add(again)
    again() // an answer can come between the first drawing and this line
    return () => { source.draws.delete(again) }
  }, [source])
  return source
}

// Call `visit(forced)` when this part of the page appears, on each return to the tab, and on `Refresh`, which counts `stamp` up.
// `of`: what the part shows. When it changes, the part has other sources.
function useVisits(active, stamp, visit, of) {
  const seen = useRef(stamp)
  useEffect(() => {
    if (!active) return
    const forced = seen.current !== stamp
    seen.current = stamp
    visit(forced)
  }, [active, stamp, of])
}

function localTime(stamp) {
  if (!stamp) return stamp
  const date = new Date(stamp)
  if (!Number.isFinite(date.getTime())) return stamp
  const two = n => String(n).padStart(2, '0')
  const day = d => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
  const clock = `${two(date.getHours())}:${two(date.getMinutes())}`
  return day(date) === day(new Date(now())) ? clock : day(date) + ' ' + clock
}

// What the page says about the state of a source: the table of contract 12.99. The answer itself stands elsewhere.
function SourceState({ source, label }) {
  const known = source.at !== null
  const name = label ? span(S.quiet, label + ':') : null
  if (source.run) return div(S.row, name, span(S.quiet, known ? 'Updating' : 'loading…'))
  if (!source.error) return null
  return div(S.row,
    name,
    known ? h('span', { title: source.error }, 'Offline. Last checked ' + localTime(source.time) + '.')
      : h(ErrorBox, { text: source.error }),
    sbtn('Retry', () => readSource(source)))
}

const projectsIn = data => (Array.isArray(data && data.projects) ? data.projects : [])

// The clients and the settings are sources, too (contract 12.101).
const askClients = call => call('GET', '/clients/full', undefined, QUICK_MS).then(
  data => ({ answer: Array.isArray(data && data.clients) ? data.clients : [] }), err => ({ error: messageOf(err, QUICK_MS) }))

const askSettings = call => call('GET', '/settings', undefined, QUICK_MS).then(
  data => ({ answer: (data && data.settings) || {} }), err => ({ error: messageOf(err, QUICK_MS) }))

// The registry with the card counts. Without the counts, a project keeps the last ones that the page knows.
async function askList(call, kept) {
  let error
  try {
    return { answer: projectsIn(await call('GET', '/projects?cards=true&open=true', undefined, LIST_MS)) }
  } catch (err) {
    error = 'Card counts could not be read: ' + messageOf(err, LIST_MS)
  }
  try {
    const quick = projectsIn(await call('GET', '/projects?cards=false', undefined, QUICK_MS))
    return { error, answer: quick.map(p => {
      const old = (kept || []).find(k => k.slug === p.slug && k.key === p.key && k.board === p.board && k.owner === p.owner)
      return { ...p, cards: old?.cards, openCards: old?.openCards }
    }) }
  } catch (err) {
    return { error: messageOf(err, QUICK_MS) }
  }
}

const askMachines = call => call('GET', '/machines', undefined, LIST_MS).then(
  data => ({ answer: (data && data.machines) || [] }), err => ({ error: messageOf(err, LIST_MS) }))

const askChannels = call => call('GET', '/discord/channels', undefined, LOOKUP_MS).then(
  data => ({ answer: channelInfoOf(data) }), err => ({ error: messageOf(err, LOOKUP_MS) }))

// The answers belong to one project, not to its slug: another project can get the slug, and then the `key` differs (contract 12.106).
const boardKey = ({ slug, owner, key }) => ['board:' + slug, owner, key || ''].join('\n')
const digestKey = project => ['digest:' + project.slug, project.key || ''].join('\n')
const askBoard = (api, slug, owner) => api.call('GET', '/projects/' + encodeURIComponent(slug) + '/remote?digest=false', undefined, QUICK_MS).then(
  board => {
    // The registry names another owner now. The row is old, so the page reads the projects again (contract 12.101).
    if (typeof board.owner === 'string' && board.owner !== owner) {
      api.sources.changed('list')
      return { skip: true }
    }
    return board.ok ? { answer: board, time: board.fetchedAt } : { error: owner + ' did not answer: ' + board.error }
  },
  err => ({ error: owner + ' did not answer: ' + messageOf(err, QUICK_MS) }))

// `answer` is null when the repository has no digest.
const askDigest = (call, slug) => call('GET', '/projects/' + encodeURIComponent(slug) + '/digest', undefined, QUICK_MS).then(
  data => ({ answer: data.digest }), err => ({ error: 'PM digest: ' + messageOf(err, QUICK_MS).replace(/^projects\.py: (no digest: )?/, '') }))

// ---- the focus of a question (contract 12.101) -----------------------------------------------

const CONTROLS = 'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])'

// The kit's `Button` that opens the question `name`. The mark is on an element around it, because the reference gives
// `Button` no props. A plain button takes the mark itself (`sbtn`, `dbtn`).
const opens = (name, control) => h('span', { 'data-ifp-opens': name }, control)

// True when the focus is in `node`, or nowhere. An answer that comes late must not take the focus from the place where the
// operator has put it meanwhile.
function mayFocus(node) {
  const doc = node.ownerDocument
  const at = doc && doc.activeElement
  return !at || at === doc.body || node.contains(at)
}

// `open` names the question that shows, or is ''. A question that opens gets the focus on its first control. When it closes,
// the control that opened it gets the focus back, or `row` when that control is gone. Attach `row` and `question` as refs; each
// of the two elements has `tabIndex: -1`. `was`: what was open before the first drawing. `leave(to)`: `to` gets the focus
// instead, because the answer takes the row away.
function useQuestionFocus(open, was = open) {
  const row = useRef(null), question = useRef(null)
  const before = useRef(was), away = useRef(null)
  useEffect(() => {
    const closed = before.current
    if (closed === open) return
    before.current = open
    const to = away.current
    away.current = null
    if (open) {
      const node = question.current
      if (node) (node.querySelector(CONTROLS) || node).focus()
    } else if (row.current && !mayFocus(row.current)) return
    else if (to) to()
    else if (row.current) {
      const opener = row.current.querySelector('[data-ifp-opens="' + closed + '"]')
      // A marked plain button, or the button inside a marked element. A button that is not ready cannot take the focus.
      const control = opener && (opener.querySelector(CONTROLS) || (opener.disabled === false && opener))
      ;(control || row.current).focus()
    }
  }, [open])
  return { row, question, leave: to => { away.current = to } }
}

// The row of a project that takes the place of another kind of row gets the focus when a sent answer asked for that.
function useWantedRow(api, slug, row) {
  useEffect(() => {
    if (api.wanted !== slug) return
    api.wanted = null
    if (row.current) row.current.focus()
  }, [])
}

// ---- the rules of the add form and of the next step (plain functions) -----------------------

// <data directory of the client, else of the settings>/<client>/<project>; '' until both names are valid.
// The `~` stays as typed: the backend expands it.
function folderFor(settings, clients, clientSlug, slug) {
  if (!NAME.test(clientSlug || '') || !NAME.test(slug || '')) return ''
  const known = (clients || []).find(c => c.slug === clientSlug)
  const dir = (known && known.dataDir) || (settings && settings.dataDir) || ''
  return dir ? dir.replace(/\/+$/, '') + '/' + clientSlug + '/' + slug : '' // unknown: the backend picks its default
}

function ownerChoices(info, clients, clientSlug) {
  const known = (clients || []).find(c => c.slug === clientSlug)
  const all = [known && known.githubOwner, info && info.default, ...((info && info.orgs) || []), info && info.login]
  return all.filter((v, i) => v && all.indexOf(v) === i)
}

function planPrompt(code, project) {
  return 'Load the skill ' + (code ? 'project-inherit' : 'project-planner') + ' and plan this project. Repository: ' + project.path + '. Board: ' + project.board + '.'
}

function pmPrompt(project) {
  return 'Load the issue-flow-pm skill and run it on this repository. Board: ' + project.board + '.'
}

// 'missing' | 'plan' | 'review' | 'pm' | 'configured' | 'unknown', from the `state` of the backend.
function nextStepKind(project) {
  const s = project && project.state
  if (!s) return 'unknown'
  if (!s.exists) return 'missing'
  if (s.planning && s.planning.stage !== 'approved') return 'resume'
  if (!s.configured && !s.spec) return 'plan'
  if (!s.configured && s.specStatus && s.specStatus !== 'approved') return 'review'
  if (!s.configured) return 'pm'
  return 'configured'
}

// Who has a new project (contract 12.168): one item of `handedOver`, as text. `label` is the name of another machine, when the page
// knows it. `names` has the channels by their id.
function handedOverText({ slug, machine, label, channel, pm }, names) {
  return slug + ' runs on ' + (machine === 'local' ? 'this machine' : label || machine) + '. '
    + (channel ? 'Its channel is ' + (names?.[channel] ? '#' + names[channel] : 'the one with the id ' + channel) + '. To start, write there: ' + pm.step
      : 'It has no Discord channel. Tell its PM: ' + pm.step)
    + (pm.state === 'waits for a restart of the gateway' ? ' The PM answers after a restart of the gateway there.' : '')
}

// ---- ideas and planning rooms (contract 12.5): the rules of the form and of a row ------------

// The team of a planning room. `profile` is the profile that joins; the PM's is the pmProfile setting.
const ROLES = [
  { key: 'pm', label: 'PM', profile: null, fixed: true, on: true, concern: 'Leads the room, writes the spec files and asks you the questions.' },
  { key: 'product', label: 'Product', profile: 'if-product', on: true, concern: 'Who the users are, what the product must do and what comes first.' },
  { key: 'architect', label: 'Architect', profile: 'if-architect', on: true, concern: 'How it is built: the repositories, their borders and what they need from each other.' },
  { key: 'architect2', label: 'Architect 2', profile: 'if-architect-2', on: true, concern: 'A second view of the architecture, from another model: where it differs from the architect, and what both missed.' },
  { key: 'challenger', label: 'Challenger', profile: 'if-challenger', on: true, concern: 'Argues against what the team is about to write down, your own answers included, so that nothing passes because nobody objected.' },
  { key: 'ux', label: 'UX', profile: 'if-ux', on: false, concern: 'How people use it: flows, screens and wording.' },
  { key: 'qa', label: 'QA', profile: 'if-qa', on: false, concern: 'How each feature is checked: acceptance criteria and risks.' }
]

// A room seats at most this many members (contract 12.3, 12.14.2).
const ROOM_MAX = 6

// The slug that a working name gives: lower case, each run of other characters one '-', trimmed, at most 41.
function slugOf(name) {
  return String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+/, '').slice(0, SLUG_MAX).replace(/-+$/, '')
}

// The members of the request, or undefined when the team is the default one (the script then uses its own pmProfile).
function membersOf(checked, pmProfile) {
  const chosen = ROLES.filter(r => r.fixed || checked[r.key])
  if (chosen.length === ROLES.filter(r => r.fixed || r.on).length && chosen.every(r => r.fixed || r.on)) return undefined
  return chosen.map(r => r.profile || pmProfile)
}

// The two ways to start (contract 12.9).
const MODES = [
  { key: 'interview', label: 'Interview me first', hint: 'One agent asks you about the idea and you answer at length. Best for a large idea.' },
  { key: 'team', label: 'Start the team now', hint: 'The team starts from the text below.' }
]

const IDEA_CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u2028\u2029\ufeff]/
const ideaChars = text => Array.from(text.trim()).length // characters as the script counts them, not UTF-16 units

// `required`: the text of "Start the team now"; the first words of an interview are optional.
function kickoffProblem(text, required = true) {
  if (!text.trim()) return required ? 'Describe the idea: the team starts from this text.' : ''
  if (ideaChars(text) > KICKOFF_MAX) return 'At most ' + KICKOFF_MAX + ' characters.'
  if (IDEA_CONTROL.test(text)) return 'The text has a control character.'
  return ''
}

// The handle a member is addressed with in the room (contract 12.3).
function handleOf(profile) {
  return String(profile).replace(/^if-/, '')
}

// "<client name> / <idea name> planning": the name of the room in Bots.
function roomNameOf(idea, clients) {
  if (idea.roomName) return idea.roomName // the name the room was created with; a later client rename does not change it
  const known = (clients || []).find(c => c.slug === idea.client)
  return ((known && known.name) || idea.client) + ' / ' + (idea.name || idea.slug) + ' planning'
}

// What the team is doing, from `state.room` (the five cases of 12.5), or '' when the room could not be read.
function roomWording(room) {
  if (!room) return ''
  if (room.working) return 'the team is working'
  if (room.waitingForOperator) return 'waiting for your answer in the room'
  if (room.lastActivity === 'bounded') return 'paused at the discussion limit: say Continue in the room'
  if (room.messages === 0) return 'no message yet: describe the idea in the room'
  return 'idle'
}

// The plan in the planning folder, from `state.folder`.
function planWording(folder) {
  if (!folder || !folder.spec) return 'no spec yet'
  let text = folder.specStatus ? 'spec ' + folder.specStatus : 'spec (no status)'
  if (typeof folder.repositories === 'number') text += ', ' + folder.repositories + (folder.repositories === 1 ? ' repository' : ' repositories')
  return text
}

// ---- the planning process (contract 12.8): stages, the sentence, the question form -----------

const STAGES = ['Idea', 'Clarifications', 'Review', 'Plan', 'Projects', 'Issue-flow launch']
const STAGE_INDEX = { interview: 0, idea: 0, clarifications: 1, review: 2, plan: 3, approved: 4 } // `approved`: the hand-off, the stage Projects
const ANSWER_MAX = 2000
const NOTE_MAX = 4000
const SPEC_HTML = '/docs/specs/spec.html'

const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many)

// The one sentence for what happens now, from `process` (and whether the room could be read).
function processSentence(process, room) {
  if (process.action === 'restart') return 'The planning room is gone (disbanded, or deleted in Bots). Restart the room to continue; the planning folder is intact.'
  if (process.action === 'wake') {
    const named = ((room && room.unwoken) || []).map(m => '@' + String(m).replace(/^@/, '')).join(', ')
    return 'The lead named ' + named + ' but the room did not wake them: a handle followed by ":" or "." is not a mention.'
  }
  if (process.action === 'interview') return 'One agent interviews you about the idea. Start the team when the brief is written.'
  if (process.action === 'wait' || process.waitingOn === 'team') return 'The team is working.'
  if (process.action === 'answer') {
    const open = Number(process.openQuestions) || 0
    const blocking = Number(process.blockingOpen) || 0
    return plural(open, 'question', 'questions') + ' for you (' + (blocking > 0 ? blocking + ' must be answered before a plan' : 'none must be answered before a plan') + ').'
  }
  if (process.action === 'plan') return 'No open question: the plan can be written.'
  if (process.action === 'approve') return 'The plan is ready for your approval.'
  if (process.action === 'hand-off' || process.stage === 'approved') return 'The plan is approved. Create its projects.'
  if (process.action === 'publish' && process.stage === 'plan') return 'The question queue cannot be read, so its questions are not shown. Ask the lead to correct it.'
  if (process.action === 'publish') return 'The lead has not written the question queue yet.'
  if (!room) return 'The room could not be read, so the next step is not known.'
  if (process.stage === 'plan') return 'The plan is not ready: tell the lead in the room what is missing.'
  return 'Nothing to do on this page now.'
}

// The sentence with the pause note (contract 12.8).
const sentenceOf = (process, room, status) => status === 'handed-off' ? 'The projects are made.'
  : processSentence(process, room) + (process.paused ? ' The team stopped at its discussion limit.' : '')

// "Review, round 2": the stage now, with the round beside Clarifications and Review (the stepper's rule).
function stageLabel(process) {
  const now = STAGE_INDEX[process.stage]
  const round = Number(process.round) || 0
  return (STAGES[now] || String(process.stage)) + (round > 0 && (now === 1 || now === 2) ? ', round ' + round : '')
}

function Stepper({ process, status }) {
  const now = status === 'handed-off' ? STAGE_INDEX.approved + 1 : STAGE_INDEX[process.stage]
  const round = Number(process.round) || 0
  return h(
    'ol',
    { 'aria-label': 'Planning stages', style: { display: 'flex', flexWrap: 'wrap', gap: '6px', margin: 0, padding: 0, listStyle: 'none' } },
    ...STAGES.map((name, i) =>
      h(
        'li',
        {
          key: name,
          'aria-current': i === now ? 'step' : undefined,
          style: { padding: '2px 8px', border: '1px solid ' + (i === now ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'), borderRadius: '999px', fontWeight: i === now ? 600 : 400, color: i > now ? 'var(--ui-text-tertiary)' : 'inherit' }
        },
        span(null, name),
        i < now ? h('span', { 'aria-hidden': 'true' }, ' \u2713') : null,
        i < now ? h('span', { style: HIDDEN }, ' (done)') : null,
        round > 0 && (i === 1 || i === 2) ? span(S.quiet, ' round ' + round) : null
      )
    )
  )
}

// What the operator has given for one question.
const given = a => !!a && (a.option !== null || a.text.trim() !== '')
const noAnswer = { option: null, text: '' }
const NO_ANSWERS = { answers: {}, note: '' }

// The open questions as a form (contract 12.8): grouped by subject in the order given (blocking first), radio options with the
// recommended one marked, a text field each, "Choose all recommended", a note, "Send answers" (only the answered ones).
// The answers and the note are a draft of the idea, so they are still there when the view of another idea took this place (12.116).
function QuestionsForm({ idea, api, drafts, locked, onSent }) {
  const { call } = api
  const slug = idea.slug
  const [load, setLoad] = useState({ state: 'loading', questions: [], problem: '', error: '' })
  const [sent, setSent] = useState(false)
  const form = ideaForm(idea, 'answers')
  const { text: typed = NO_ANSWERS, sending: busy, error } = drafts.get(form) || {}
  const { answers, note } = typed
  const edit = change => drafts.keep(form, { text: { ...typed, ...change } })
  const alive = useRef(true)
  const asked = useRef(0)

  function reload() {
    const mine = ++asked.current
    setLoad(old => ({ ...old, state: 'loading', error: '' }))
    call('GET', '/ideas/' + encodeURIComponent(slug) + '/questions', undefined, LOOKUP_MS).then(
      data => {
        if (!alive.current || mine !== asked.current) return
        setLoad({ state: 'done', questions: Array.isArray(data && data.questions) ? data.questions : [], problem: (data && data.problem) || '', error: '' })
      },
      err => {
        if (alive.current && mine === asked.current) setLoad(old => ({ ...old, state: 'failed', error: messageOf(err, LOOKUP_MS) }))
      }
    )
  }
  useEffect(() => {
    alive.current = true
    reload()
    return () => { alive.current = false }
  }, [slug])

  const questions = load.questions
  const answerOf = id => answers[id] || noAnswer
  const setAnswer = (id, patch) => edit({ answers: { ...answers, [id]: { ...answerOf(id), ...patch } } })
  const chosen = questions.filter(q => given(answerOf(q.id)))
  const recommendedOf = q => (q.options || []).find(o => o.recommended)
  const fillable = questions.filter(q => !given(answerOf(q.id)) && recommendedOf(q))
  const tooLong = questions.filter(q => Array.from(answerOf(q.id).text.trim()).length > ANSWER_MAX).map(q => q.id)
  const noteTooLong = Array.from(note.trim()).length > NOTE_MAX
  const disabled = busy || sent || locked

  function chooseRecommended() {
    edit({ answers: { ...answers, ...Object.fromEntries(fillable.map(q => [q.id, { ...answerOf(q.id), option: recommendedOf(q).key }])) } })
  }
  async function send() {
    if (disabled || !chosen.length || tooLong.length || noteTooLong) return
    const body = {
      answers: chosen.map(q => { const a = answerOf(q.id); return { id: q.id, option: a.option, text: a.text.trim() || null } }),
      note: note.trim() || null
    }
    const done = await drafts.send(form, LOOKUP_MS, () => call('POST', '/ideas/' + encodeURIComponent(slug) + '/answers', body, LOOKUP_MS))
    if (!done || !alive.current) return
    setSent(true)
    onSent('Sent. The team reviews your answers now.')
  }

  const groups = []
  questions.forEach(q => {
    const subject = q.subject || 'Other'
    let g = groups.find(x => x.subject === subject)
    if (!g) { g = { subject, items: [] }; groups.push(g) }
    g.items.push(q)
  })
  const field = (q, a) => {
    const base = 'ifp-q-' + slug + '-' + q.id
    return div(
      { display: 'flex', flexDirection: 'column', gap: '4px', padding: '6px 0', borderTop: '1px solid var(--ui-stroke-secondary)' },
      div(S.row, span(S.title, q.id), span(null, q.text), q.blocking ? span(S.chip, 'needed for the plan') : null),
      q.why ? h('span', { id: base + '-why', style: S.quiet }, q.why) : null,
      h(
        'fieldset',
        { style: { border: 0, margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: '2px' }, disabled },
        h('legend', { style: HIDDEN }, 'Options for ' + q.id),
        ...(q.options || []).map(o =>
          h('label', { key: o.key, htmlFor: base + '-' + o.key, style: { display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', gap: '2px 6px', padding: '2px 0', cursor: 'pointer' } },
            h('input', { id: base + '-' + o.key, type: 'radio', name: base, value: o.key, checked: a.option === o.key, disabled, onChange: () => setAnswer(q.id, { option: o.key }) }),
            span(null, o.key + ') ' + o.text),
            o.recommended ? span(S.chip, 'Recommended') : null,
            o.recommended && o.because ? span({ ...S.quiet, flexBasis: '100%', paddingLeft: '22px' }, o.because) : null
          )
        )
      ),
      h('label', { htmlFor: base + '-text', style: S.quiet }, 'Your own answer or a comment'),
      h('textarea', { id: base + '-text', style: { ...S.input, width: '100%', minHeight: '40px' }, value: a.text, disabled, onChange: e => setAnswer(q.id, { text: e.target.value }),
        'aria-describedby': [q.why && base + '-why', tooLong.includes(q.id) && base + '-problem'].filter(Boolean).join(' ') || undefined, 'aria-invalid': tooLong.includes(q.id) || undefined }),
      tooLong.includes(q.id) ? h('span', { id: base + '-problem', style: S.problem }, 'At most ' + ANSWER_MAX + ' characters.') : null,
      a.option !== null || a.text !== '' ? div(S.row, sbtn('Clear this answer', () => setAnswer(q.id, { option: null, text: '' }), disabled)) : null
    )
  }
  return div(
    S.box,
    span(S.title, 'Questions'),
    load.state === 'loading' && !questions.length ? span(S.quiet, 'Loading the questions…') : null,
    load.state === 'failed' ? h(ErrorBox, { text: load.error }) : null,
    load.problem ? h(ErrorBox, { text: load.problem }) : null,
    load.state === 'done' && !questions.length && !load.problem ? span(S.quiet, 'No open question.') : null,
    questions.length ? div(S.row, sbtn('Choose all recommended', chooseRecommended, disabled || !fillable.length), span(S.quiet, 'You can change any of them before you send.')) : null,
    ...groups.map(g => div({ ...S.group, alignItems: 'stretch' }, span(S.title, g.subject), ...g.items.map(q => field(q, answerOf(q.id))))),
    questions.length
      ? div(
          { display: 'flex', flexDirection: 'column', gap: '8px' },
          div(
            { ...S.field, flex: '0 0 auto', alignItems: 'stretch' },
            h('label', { htmlFor: 'ifp-q-' + slug + '-note' }, 'Note to the team'),
            h('textarea', { id: 'ifp-q-' + slug + '-note', style: { ...S.input, width: '100%', minHeight: '40px' }, value: note, disabled, onChange: e => edit({ note: e.target.value }),
              'aria-describedby': noteTooLong ? 'ifp-q-' + slug + '-note-problem' : undefined, 'aria-invalid': noteTooLong || undefined }),
            noteTooLong ? h('span', { id: 'ifp-q-' + slug + '-note-problem', style: S.problem }, 'At most ' + NOTE_MAX + ' characters.') : null
          ),
          div(S.row, btn('Send answers', send, disabled || !chosen.length || tooLong.length > 0 || noteTooLong), span(S.quiet, chosen.length + ' of ' + questions.length + ' answered; the others stay open.')),
          busy ? span(S.quiet, 'Sending…') : null,
          h(ErrorBox, { text: error })
        )
      : null,
    div(S.row, sbtn('Reload the questions', reload, load.state === 'loading' || disabled))
  )
}

// The plan commit that the panel with "Approve the plan" showed first, for each idea (contract 12.58). It is outside the
// components: it must stay when the operator leaves the view or the page and comes back. `useIdeaState` removes it.
const shownPlans = new Map()
const planKey = idea => idea.slug + '\n' + idea.path

// The stepper, the sentence and the controls of the stage (contract 12.8). `locked`: the row's state is being read.
function ProcessPanel({ idea, process, room, interview, api, drafts, locked, onDone, onRestart }) {
  const { call } = api
  const [ask, setAsk] = useState('') // '', 'plan', 'approve', 'start': the confirm-first controls
  const [acting, setActing] = useState('') // the request in flight: 'plan', 'approve', 'queue', 'continue', 'start'
  const [chat, setChat] = useState({ busy: false, note: '' }) // "Open the interview in a new chat"
  const [err, setErr] = useState({ where: '', text: '' })
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  const [copying, setCopying] = useState(false)
  const [copied, setCopied] = useState('')

  // `send` makes the one request (a literal path at each call site); `done` is the note after a success.
  function run(where, send, done) {
    setActing(where)
    setErr({ where: '', text: '' })
    send().then(
      () => {
        if (!alive.current) return
        setActing('')
        setAsk('')
        onDone(done)
      },
      e => {
        if (!alive.current) return
        setActing('')
        setErr({ where, text: messageOf(e, LOOKUP_MS) })
      }
    )
  }
  function copyText(text) {
    setCopying(true)
    api.copy(text).then(ok => {
      if (!alive.current) return
      setCopying(false)
      setCopied(ok ? 'Copied.' : 'Could not copy. Select the text and copy it by hand.')
    })
  }

  // The interview text goes into a new chat's input; the operator reads it and sends it. The page sends nothing.
  function openInterview() {
    setChat({ busy: true, note: '' })
    api.openChat(interview.prompt, interview.profile).then(result => {
      if (alive.current) setChat({ busy: false, note: result.message })
    })
  }
  const hasFile = !!(interview && interview.ideaFile)
  const hasBrief = !!(interview && interview.brief)
  const startRequest = () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/start', undefined, LOOKUP_MS)
  const startNow = () => run('start', startRequest, 'Started. The team reads idea.md and collects its questions.')

  const open = Number(process.openQuestions) || 0
  const blocking = Number(process.blockingOpen) || 0
  const off = locked || !!acting
  const canPlan = (process.action === 'plan' || process.canPlan === true) && blocking === 0
  const planRequest = () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/plan', { force: false }, LOOKUP_MS)
  const errorFor = where => (err.where === where ? h(ErrorBox, { text: err.text }) : null)
  const specPath = String(idea.path || '').replace(/\/+$/, '') + SPEC_HTML
  // The operator approves the commit that the panel showed first, never a newer one by itself (contract 12.58).
  const planCommit = idea.planCommit
  const shownKey = planKey(idea)
  if (process.action === 'approve' && planCommit && !shownPlans.has(shownKey)) shownPlans.set(shownKey, planCommit)
  const shownCommit = shownPlans.get(shownKey)
  const planChanged = !!shownCommit && !!planCommit && planCommit !== shownCommit
  const canApprove = !!planCommit && !planChanged
  // The open question was about the commit of before. It must not come back after "I have read it".
  useEffect(() => {
    if (planChanged && ask === 'approve') setAsk('')
  }, [planChanged, ask])
  // `shownPlans` is no state: the new object of `setErr` renders the panel again.
  const takePlan = () => { shownPlans.set(shownKey, planCommit); setErr({ where: '', text: '' }) }
  const focus = useQuestionFocus(ask)
  return h(
    'div',
    { ref: focus.row, tabIndex: -1, 'data-ifp-row': 'process', style: { display: 'flex', flexDirection: 'column', gap: '8px', maxWidth: '860px' } },
    h(Stepper, { process, status: idea.status }),
    span(null, sentenceOf(process, room, idea.status)),
    process.paused && process.action !== 'restart' && process.action !== 'wake'
      ? div(
          S.row,
          sbtn('Let the team continue', () => run('continue', () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/continue', undefined, LOOKUP_MS), 'Sent. The team continues its discussion.'), off),
          acting === 'continue' ? span(S.quiet, 'Sending…') : null,
          errorFor('continue')
        )
      : null,
    process.action === 'restart'
      ? div(S.row, opens('restart-panel', btn('Restart the room', onRestart, off)))
      : null,
    process.action === 'wake'
      ? div(
          S.box,
          div(S.row, btn('Wake the team', () => run('wake', () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/wake', undefined, LIST_MS), 'Sent. The named members answer now.'), off)),
          acting === 'wake' ? span(S.quiet, 'Sending…') : null,
          errorFor('wake')
        )
      : null,
    process.action === 'interview'
      ? div(
          S.box,
          interview
            ? div(
                S.row,
                api.canOpenChat ? sbtn('Open the interview in a new chat', openInterview, chat.busy) : null,
                sbtn('Copy the interview text', () => copyText(interview.prompt), copying)
              )
            : span(S.quiet, 'The interview text is not available from this backend.'),
          chat.note ? span(S.quiet, chat.note) : null,
          copied ? span(S.quiet, copied) : null,
          span(S.quiet, 'The interview saves to idea.md as it goes. To continue it later, open its conversation under Sessions, or start a new one: it reads what is saved.'),
          ask === 'start'
            ? h(
                'div',
                { ref: focus.question, tabIndex: -1, style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
                span(null, 'The interview has not written a brief yet. Start the team with what is in idea.md?'),
                div(S.row, btn('Yes, start the team', startNow, off), sbtn('Cancel', () => { setAsk(''); setErr({ where: '', text: '' }) }, off))
              )
            : div(
                S.row,
                opens('start', btn('Start the team', hasBrief ? startNow : () => { setErr({ where: '', text: '' }); setAsk('start') }, off || !hasFile)),
                !hasFile ? span(S.quiet, 'idea.md is empty: hold the interview first, or write the idea into it.') : null
              ),
          acting === 'start' ? span(S.quiet, 'Starting…') : null,
          errorFor('start')
        )
      : null,
    process.action === 'answer'
      ? h(QuestionsForm, { key: [idea.slug, process.round, open, blocking].join(':'), idea, api, drafts, locked: off, onSent: text => onDone(text) })
      : null,
    process.action === 'publish'
      ? div(
          S.box,
          process.queueProblem ? span(null, process.queueProblem) : null,
          div(S.row, sbtn('Ask the lead for the question queue', () => run('queue', () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/questions/request', undefined, LOOKUP_MS), 'Asked. The lead writes the question queue in the room.'), off)),
          acting === 'queue' ? span(S.quiet, 'Asking…') : null,
          errorFor('queue')
        )
      : null,
    canPlan
      ? div(
          S.box,
          ask === 'plan'
            ? h(
                'div',
                { ref: focus.question, tabIndex: -1, style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
                span(null, plural(open, 'open question becomes an assumption', 'open questions become assumptions') + ' with the recommended choice. Write the plan now?'),
                div(S.row, btn('Yes, write the plan now', () => run('plan', planRequest, 'Sent. The team writes the plan now.'), off), sbtn('Cancel', () => { setAsk(''); setErr({ where: '', text: '' }) }, off))
              )
            : div(S.row, opens('plan', btn('Write the plan now', open > 0 ? () => { setErr({ where: '', text: '' }); setAsk('plan') } : () => run('plan', planRequest, 'Sent. The team writes the plan now.'), off))),
          acting === 'plan' ? span(S.quiet, 'Sending…') : null,
          errorFor('plan')
        )
      : null,
    process.action === 'approve'
      ? div(
          S.box,
          div(null, span(S.quiet, 'Spec page: '), span(S.mono, specPath)),
          planChanged
            ? div(S.row, span(S.problem, 'The plan changed since you opened it. Read it again before you approve it.'), sbtn('I have read it', takePlan, off))
            : null,
          ask === 'approve' && canApprove
            ? h(
                'div',
                { ref: focus.question, tabIndex: -1, style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
                span(null, 'Approve the plan as it stands now? The lead then marks the spec approved.'),
                div(S.row, btn('Yes, approve the plan', () => run('approve', () => call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/approve', { commit: shownCommit }, LOOKUP_MS), 'Approved. The lead confirms in the room.'), off), sbtn('Cancel', () => { setAsk(''); setErr({ where: '', text: '' }) }, off))
              )
            : div(S.row, sbtn('Copy the spec path', () => copyText(specPath), copying), opens('approve', btn('Approve the plan', () => { setErr({ where: '', text: '' }); setAsk('approve') }, off || !canApprove))),
          planCommit === undefined ? span(S.quiet, 'This machine runs an older version. Run the installer again.') : null,
          planCommit === null ? span(S.quiet, 'No commit holds the plan yet. Ask the lead to commit it.') : null,
          acting === 'approve' ? span(S.quiet, 'Approving…') : null,
          copied ? span(S.quiet, copied) : null,
          errorFor('approve')
        )
      : null
  )
}

// ---- small components ------------------------------------------------------------------------

// The hint or the problem of a field is linked to its control (contract 12.101). `id` is the id of the control.
const noted = (id, problem, hint) => (problem || hint ? { 'aria-describedby': id + '-note', 'aria-invalid': problem ? true : undefined } : {})
const noteOf = (id, problem, hint) => (problem || hint ? h('span', { id: id + '-note', style: problem ? S.problem : S.quiet }, problem || hint) : null)

function Field({ id, label, value, onChange, placeholder, hint, problem, disabled }) {
  return div(
    S.field,
    h('label', { htmlFor: id }, label),
    h('input', { id, style: S.input, value, disabled: !!disabled, placeholder: placeholder || '', onChange: e => onChange(e.target.value), ...noted(id, problem, hint) }),
    noteOf(id, problem, hint)
  )
}

function Choice({ id, label, value, onChange, options, problem, hint, disabled }) {
  return div(
    S.field,
    h('label', { htmlFor: id }, label),
    h(
      'select',
      { id, style: { ...S.input, maxWidth: '100%' }, value, disabled: !!disabled, onChange: e => onChange(e.target.value), ...noted(id, problem, hint) },
      ...options.map(o => h('option', { key: o.value, value: o.value, disabled: !!o.disabled }, o.label))
    ),
    noteOf(id, problem, hint)
  )
}

function ErrorBox({ text, id }) {
  return text ? h('div', { id, style: S.error, role: 'alert' }, text) : null
}

function rowCounts(cards, source) {
  if (!cards) return source.error ? 'unavailable' : source.run ? 'loading…' : 'unavailable'
  const counts = Object.keys(cards).sort().map(name => name + ' ' + cards[name]).join(' · ')
  return (source.error ? 'Last known: ' : '') + (counts || 'no cards')
}

function CardCounts({ cards, loading }) {
  if (cards === null || cards === undefined) return span(S.quiet, loading ? 'loading…' : 'unavailable')
  const names = Object.keys(cards).sort()
  if (!names.length) return span(S.quiet, 'no cards')
  return div(null, ...names.map(name => h('span', { key: name, style: S.chip }, name + ' ' + cards[name])))
}

function UsagePanel({ slug, report, onClose }) {
  const total = report.total || {}
  const roles = Object.keys(report.byRole || {}).sort()
  const money = v => '$' + Number(v || 0).toFixed(2)
  return div(
    S.box,
    div(S.row, span(S.title, 'Usage of ' + slug + ' (board ' + show(report.board) + ')'), sbtn('Close', onClose)),
    h(
      'p',
      null,
      total.runs + ' runs, ' + total.requests + ' requests, ' + total.inputTokens + ' input and ' + total.outputTokens +
        ' output tokens, estimated cost ' + money(total.costUsd) +
        (total.missing ? ' (' + total.missing + ' runs without data)' : '') + '.'
    ),
    roles.length
      ? h(
          'table',
          { style: S.table },
          h('thead', null, h('tr', null, ...['Role', 'Runs', 'Requests', 'Input', 'Output', 'Cost'].map(n => h('th', { key: n, style: S.th }, n)))),
          h(
            'tbody',
            null,
            ...roles.map(role => {
              const r = report.byRole[role]
              return h(
                'tr',
                { key: role },
                h('td', { style: S.td }, role),
                h('td', { style: S.td }, String(r.runs)),
                h('td', { style: S.td }, String(r.requests)),
                h('td', { style: S.td }, String(r.inputTokens)),
                h('td', { style: S.td }, String(r.outputTokens)),
                h('td', { style: S.td }, money(r.costUsd))
              )
            })
          )
        )
      : h('p', { style: S.quiet }, 'No runs recorded yet.')
  )
}

// `message` and "Go on with the plan" (contract 12.38), in "Next step" and in the Spec view. When no new chat opens, the texts
// to copy are there.
function ResumePlan({ project, message, api, profile, session }) {
  const [opened, openPm] = usePmOpen(api, session)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const text = resumePrompt(project)
  const command = 'cd ' + project.path + ' && hermes -p ' + profile
  const fallback = !api.canOpenChat || opened.failed
  function copy(value) {
    setBusy(true)
    api.copy(value).then(ok => {
      setBusy(false)
      setNote(ok ? 'Copied.' : 'Could not copy. Select the text and copy it by hand.')
    })
  }
  return div(S.box,
    span(null, message),
    fallback ? h('div', { style: S.prompt }, text) : null,
    fallback ? h('div', { style: S.prompt }, command) : null,
    div(S.row,
      sbtn('Go on with the plan', () => openPm(text, profile), opened.busy),
      fallback ? sbtn('Copy the text', () => copy(text), busy) : null,
      fallback ? sbtn('Copy the command', () => copy(command), busy) : null,
      session ? sbtn('Open the PM conversation', () => openPm(''), opened.busy) : null),
    opened.note ? span(S.quiet, opened.note) : null,
    note ? span(S.quiet, note) : null)
}

// What to do next with a project, from its `state`. `fresh` is true for a repository this page just
// created: it is known to be empty. Nothing else tells an empty repository from one with code, so the
// planning step offers both wordings (the choice defaults to "has code" except for a fresh repository).
function NextStep({ project, pmProfile, channelNames, api, fresh, session }) {
  const [code, setCode] = useState(!fresh)
  const [opened, openPm] = usePmOpen(api, session)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const kind = nextStepKind(project)
  const profile = pmProfile || 'if-pm'
  const channelName = project.discordChannel && channelNames && channelNames[project.discordChannel]
  const where = project.discordChannel
    ? 'Give it in the Discord channel ' + (channelName ? '#' + channelName + ' ' : '') + 'of this project (channel id ' + project.discordChannel + ').'
    : 'No Discord channel is bound. Start a PM chat in the clone:'
  const command = 'cd ' + project.path + ' && hermes -p ' + profile
  const prompt = kind === 'plan' ? planPrompt(code, project) : kind === 'pm' ? pmPrompt(project) : ''

  function copy(text) {
    setBusy(true)
    api.copy(text).then(ok => {
      setBusy(false)
      setNote(ok ? 'Copied.' : 'Could not copy. Select the text and copy it by hand.')
    })
  }
  function openChat() {
    setBusy(true)
    setNote('')
    api.openChat(prompt, profile).then(result => {
      setBusy(false)
      setNote(result.message)
    })
  }

  let body
  if (kind === 'unknown') body = span(S.quiet, 'The state of the clone is not available from this backend version.')
  else if (kind === 'missing') body = span(null, 'The folder ' + project.path + ' is not a git repository any more. Clone it again, or remove the project.')
  else if (kind === 'configured') return null // nothing to do: nothing is shown
  else if (kind === 'resume') {
    const plan = project.state.planning
    body = h(ResumePlan, { project, api, profile, session, message: plan.waitingFor === 'approval' ? 'The spec waits for your approval.'
      : 'Planning is at the stage "' + plan.stage + '". ' + plan.openQuestions + ' questions wait for your answer.' })
  }
  else if (kind === 'review') {
    body = div(S.box, span(null, 'The spec is not approved yet (status: ' + project.state.specStatus + '). Read it under Spec, leave your comments there, then give the PM the text that the Spec view shows: to revise, or that the spec is approved.'),
      session ? div(S.row, sbtn('Open the PM conversation', () => openPm(''), opened.busy), opened.note ? span(S.quiet, opened.note) : null) : null)
  }
  else {
    body = div(
      S.box,
      kind === 'plan'
        ? span(null, 'Planning: this project has no .issue-flow.json and no spec yet. Give the PM this text.')
        : span(null, 'The spec exists and the project is not configured. Give the PM this text.'),
      kind === 'plan'
        ? div(S.row,
            sbtn('Repository is empty', () => setCode(false), !code),
            sbtn('Repository has code', () => setCode(true), code),
            span(S.quiet, code ? 'Wording of project-inherit.' : 'Wording of project-planner.'))
        : null,
      h('div', { style: S.prompt }, prompt),
      span(S.quiet, where),
      project.discordChannel ? null : h('div', { style: S.prompt }, command),
      div(S.row,
        sbtn('Copy the text', () => copy(prompt), busy),
        project.discordChannel ? null : sbtn('Copy the command', () => copy(command), busy),
        api.canOpenChat ? sbtn('Open a new chat with this text', openChat, busy) : null,
        session ? sbtn('Open the PM conversation', () => openPm(''), opened.busy) : null),
      note ? span(S.quiet, note) : null,
      opened.note ? span(S.quiet, opened.note) : null
    )
  }
  return div(null, span(S.title, 'Next step'), body)
}

// ---- add form --------------------------------------------------------------------------------

// Its fields are a draft of the host and profile (contract 12.119).
const NEW_PROJECT = {
  client: '', newClient: '', newName: '', slug: '', source: 'repo', owner: '', repoName: '', repoTouched: false,
  visibility: '', clone: '', folder: '', folderTouched: false, discord: 'new', channel: '', channelName: '', channelTouched: false
}
function AddForm({ api, drafts, added, clients, settings, onCancel }) {
  const { call } = api
  const { text: form = NEW_PROJECT, sending: busy, error } = drafts.get(NEW_PROJECT_FORM) || {}
  const setForm = change => drafts.keep(NEW_PROJECT_FORM, { text: change(form) })
  const [owners, setOwners] = useState({ state: 'idle', data: null, error: '' })
  const [channels, setChannels] = useState({ state: 'idle', data: null, error: '' })
  const [tried, setTried] = useState(false)
  const set = key => value => setForm(old => ({ ...old, [key]: value }))

  const clientSlug = form.client === NEW_CLIENT ? form.newClient : form.client
  const repoName = form.repoTouched ? form.repoName : form.slug
  const folder = form.folderTouched ? form.folder : folderFor(settings, clients, clientSlug, form.slug)
  const channelName = form.channelTouched ? form.channelName : form.slug
  const visibility = form.visibility || (settings && settings.github && settings.github.visibility) || 'private'
  const ownerList = ownerChoices(owners.data, clients, clientSlug)
  const owner = form.owner && ownerList.includes(form.owner) ? form.owner : ownerList[0] || ''

  function loadOwners() {
    setOwners({ state: 'loading', data: null, error: '' })
    call('GET', '/github/owners', undefined, LOOKUP_MS).then(
      data => setOwners({ state: 'done', data, error: '' }),
      err => setOwners({ state: 'failed', data: null, error: messageOf(err, LOOKUP_MS) })
    )
  }
  function loadChannels() {
    setChannels({ state: 'loading', data: null, error: '' })
    call('GET', '/discord/channels', undefined, LOOKUP_MS).then(
      data => setChannels({ state: 'done', data, error: '' }),
      err => setChannels({ state: 'failed', data: null, error: messageOf(err, LOOKUP_MS) })
    )
  }
  useEffect(() => {
    if (form.source === 'repo' && owners.state === 'idle') loadOwners()
  }, [form.source, owners.state])
  useEffect(() => {
    if (form.discord === 'existing' && channels.state === 'idle') loadChannels()
  }, [form.discord, channels.state])

  const problems = {}
  if (!clientSlug) problems.client = form.client === NEW_CLIENT ? 'Give the new client a name (a slug).' : 'Choose a client.'
  else if (!NAME.test(clientSlug)) problems.client = 'Client: lowercase letters, digits and -, at most 41 characters.'
  else if (form.client === NEW_CLIENT && (clients || []).some(c => c.slug === clientSlug)) problems.client = 'This client exists: choose it in the list.'
  if (!form.slug) problems.slug = 'Give the project a slug.'
  else if (!NAME.test(form.slug)) problems.slug = 'Slug: lowercase letters, digits and -, at most 41 characters.'
  if (form.source === 'repo') {
    if (!repoName) problems.repoName = 'Give the repository a name.'
    else if (!REPO.test(repoName) || /\.git$/.test(repoName)) problems.repoName = 'Repository name: letters, digits, . - _ (at most 100).'
    if (!owner) problems.owner = owners.state === 'failed' ? 'The owner could not be read: see the message beside it.' : 'No owner yet.'
  }
  if (form.source === 'clone' && !form.clone.trim()) problems.clone = 'Give the clone URL.'
  if (form.source === 'path' && !folder.trim()) problems.folder = 'Give the folder of the existing clone.'
  if (form.discord === 'existing' && !CHANNEL.test(form.channel.trim())) problems.channel = 'Choose a channel (a Discord channel id has 17 to 20 digits).'
  if (form.discord === 'new' && !channelName.trim()) problems.channelName = 'Give the channel a name.'
  const typed = { client: clientSlug, slug: form.slug, repoName, owner, clone: form.clone, folder, channel: form.channel, channelName }
  const shown = key => (tried || (typed[key] || '') !== '') && problems[key]

  async function submit() {
    setTried(true)
    if (busy || Object.keys(problems).length) {
      if (error) drafts.keep(NEW_PROJECT_FORM, { error: '' })
      return
    }
    const body = { client: clientSlug, slug: form.slug }
    if (form.source === 'repo') {
      body.createRepo = owner + '/' + repoName
      body.visibility = visibility
      if (folder.trim()) body.dest = folder.trim()
    } else if (form.source === 'clone') {
      body.clone = form.clone.trim()
      if (folder.trim()) body.dest = folder.trim()
    } else body.path = folder.trim()
    if (form.discord === 'existing') body.discordChannel = form.channel.trim()
    if (form.discord === 'none') body.noDiscord = true
    // The backend makes the channel by default, and a failure of Discord is then a warning. Only a name of its own needs the options,
    // and with them a failure stops the add (contract 12.168).
    if (form.discord === 'new' && form.channelTouched) {
      body.discordCreate = true
      body.discordName = channelName.trim()
    }
    let result
    const done = await drafts.send(NEW_PROJECT_FORM, SLOW_MS, async take => {
      const add = () => {
        added.clear()
        return call('POST', '/projects', body, SLOW_MS)
      }
      if (form.client === NEW_CLIENT) {
        await call('POST', '/clients', { slug: clientSlug, ...(form.newName.trim() ? { name: form.newName.trim() } : {}) }, QUICK_MS)
        // The client exists now, so the next click must not make it again (contract 12.124).
        take({ ...form, client: clientSlug, newClient: '', newName: '' })
        result = await sendSecond(drafts.refusal(NEW_PROJECT_FORM), `The client ${clientSlug} was created, and the project was not.`, add)
      } else result = await add()
    })
    // The add can take minutes, and this page can be closed now. The result waits in the store for the next page of this host and
    // profile (contract 12.130). The page that shows decides what else to do.
    if (done) {
      const { project: { slug, key, addedAt }, gateway, warnings, handedOver = null } = result
      const list = api.sources.get('list')
      added.set('last', { slug, key, addedAt, list, stamp: list.stamp, fresh: form.source === 'repo', gateway: gateway?.command || '', warnings: warnings || [], handedOver })
      if (drafts.isHere()) api.projectAdded(slug)
    }
    if (done === false && form.client === NEW_CLIENT) api.sources.changed('clients') // the client can be there already
  }

  const clientOptions = [{ value: '', label: 'Choose…' }, ...(clients || []).map(c => ({ value: c.slug, label: c.name && c.name !== c.slug ? c.name + ' (' + c.slug + ')' : c.slug })), { value: NEW_CLIENT, label: 'New client…' }]
  // The list of clients can be older than a client that this form has just made.
  if (!clientOptions.some(o => o.value === form.client)) clientOptions.splice(-1, 0, { value: form.client, label: form.client })
  const channelOptions = [{ value: '', label: channels.state === 'loading' ? 'Loading channels…' : 'Choose a channel…' }]
  if (channels.data) {
    const cats = {}
    ;(channels.data.categories || []).forEach(c => { cats[c.id] = c.name })
    ;(channels.data.channels || []).forEach(c =>
      channelOptions.push({ value: c.id, disabled: !!c.boundTo, label: '#' + c.name + (c.category && cats[c.category] ? ' (' + cats[c.category] + ')' : '') + (c.boundTo ? ' — taken by ' + c.boundTo : '') })
    )
  }

  const radio = (name, id, value, label) =>
    h('label', { style: S.row }, h('input', { type: 'radio', name, id, checked: form[name === 'ifp-source' ? 'source' : 'discord'] === value, disabled: busy, onChange: () => set(name === 'ifp-source' ? 'source' : 'discord')(value) }), label)

  return div(
    S.box,
    span(S.title, 'Add project'),
    Group(
      'Project',
      div(
        S.fields,
        h(Choice, { id: 'ifp-client', label: 'Client', value: form.client, onChange: set('client'), options: clientOptions, problem: shown('client'), disabled: busy }),
        form.client === NEW_CLIENT
          ? h(Field, { id: 'ifp-new-client', label: 'New client slug', value: form.newClient, onChange: set('newClient'), placeholder: 'acme', disabled: busy })
          : null,
        form.client === NEW_CLIENT
          ? h(Field, { id: 'ifp-new-name', label: 'Client name (optional)', value: form.newName, onChange: set('newName'), placeholder: 'Acme Corp', hint: 'Also the name of its Discord category.', disabled: busy })
          : null,
        h(Field, { id: 'ifp-slug', label: 'Project name (slug)', value: form.slug, onChange: set('slug'), placeholder: 'widgets', problem: shown('slug'), hint: 'Board: ' + ((settings && settings.boardPrefix) || 'if-') + (form.slug || '<slug>') + '.', disabled: busy })
      )
    ),
    Group(
      'Code',
      span(S.quiet, 'Where does the code come from?'),
      div(S.row, radio('ifp-source', 'ifp-source-repo', 'repo', 'A new GitHub repository'), radio('ifp-source', 'ifp-source-clone', 'clone', 'Clone a URL'), radio('ifp-source', 'ifp-source-path', 'path', 'An existing folder')),
      form.source === 'repo'
        ? div(S.fields,
            h(Choice, { id: 'ifp-owner', label: 'Owner', value: owner, onChange: set('owner'), options: ownerList.length ? ownerList.map(o => ({ value: o, label: o })) : [{ value: '', label: owners.state === 'loading' ? 'Loading…' : 'No owner' }], problem: shown('owner') || false, disabled: busy || owners.state === 'loading' }),
            h(Field, { id: 'ifp-repo-name', label: 'Repository name', value: repoName, onChange: v => setForm(old => ({ ...old, repoName: v, repoTouched: true })), problem: shown('repoName'), disabled: busy }),
            h(Choice, { id: 'ifp-visibility', label: 'Visibility', value: visibility, onChange: set('visibility'), options: ['private', 'internal', 'public'].map(v => ({ value: v, label: v })), disabled: busy }))
        : null,
      form.source === 'repo' && owners.state === 'failed' ? div(S.row, h(ErrorBox, { text: 'GitHub owners: ' + owners.error }), sbtn('Try again', loadOwners, busy)) : null,
      div(S.fields,
        form.source === 'clone' ? h(Field, { id: 'ifp-clone', label: 'Clone URL', value: form.clone, onChange: set('clone'), placeholder: 'git@github.com:acme/widgets.git', problem: shown('clone'), disabled: busy }) : null,
        h(Field, {
          id: 'ifp-folder',
          label: form.source === 'path' ? 'Folder of the existing clone' : 'Folder for the clone',
          value: folder,
          onChange: v => setForm(old => ({ ...old, folder: v, folderTouched: true })),
          problem: shown('folder'),
          hint: form.source === 'path' ? 'A git repository with a remote named origin.' : 'Data directory / client / project. You can change it.',
          disabled: busy
        }))
    ),
    Group(
      'Discord',
      div(S.row, radio('ifp-discord', 'ifp-discord-none', 'none', 'None'), radio('ifp-discord', 'ifp-discord-existing', 'existing', 'An existing channel'), radio('ifp-discord', 'ifp-discord-new', 'new', 'A new channel')),
      form.discord === 'existing' && channels.state !== 'failed'
        ? div(S.fields, h(Choice, { id: 'ifp-channel', label: 'Channel', value: form.channel, onChange: set('channel'), options: channelOptions, problem: shown('channel'), disabled: busy || channels.state === 'loading' }))
        : null,
      form.discord === 'existing' && channels.state === 'failed'
        ? div(S.fields,
            h(ErrorBox, { text: 'Discord channels: ' + channels.error }),
            sbtn('Try again', loadChannels, busy),
            h(Field, { id: 'ifp-channel-id', label: 'Or type the channel id', value: form.channel, onChange: set('channel'), placeholder: '123456789012345678', problem: shown('channel'), disabled: busy }))
        : null,
      form.discord === 'new'
        ? div(S.fields, h(Field, { id: 'ifp-channel-name', label: 'Channel name', value: channelName, onChange: v => setForm(old => ({ ...old, channelName: v, channelTouched: true })), problem: shown('channelName'), hint: 'Created under the category of the client' + (clientSlug ? ' ' + clientSlug : '') + ' (made when it has none).', disabled: busy }))
        : null
    ),
    h(ErrorBox, { text: error }),
    busy ? span(S.quiet, 'Sending… Creating the repository, cloning and creating the board can take a minute.') : null,
    div(S.row, btn('Add project', submit, busy), sbtn('Cancel', onCancel, busy))
  )
}

// ---- ideas (contract 12.5) -------------------------------------------------------------------

// "Plan an idea with the team": one request, `POST /ideas`, which makes the folder and the room. With the interview (the first
// choice, selected at first) no message is posted and the text is optional; with "Start the team now" the text is posted.
// Its fields are a draft, so they are there again after the page closed the form for another idea (contract 12.116).
const NEW_IDEA = { mode: 'interview', client: '', newClient: '', name: '', slug: '', slugTouched: false, roles: { pm: true, product: true, architect: true, architect2: true, challenger: true, ux: false, qa: false }, text: '' }
function IdeaForm({ api, drafts, clients, settings, onCancel }) {
  const { call } = api
  const { text: form = NEW_IDEA, sending: busy, error } = drafts.get(NEW_IDEA_FORM) || {}
  const setForm = change => drafts.keep(NEW_IDEA_FORM, { text: change(form) })
  const [tried, setTried] = useState(false)
  const set = key => value => setForm(old => ({ ...old, [key]: value }))
  const pmProfile = (settings && settings.pmProfile) || 'if-pm'

  const clientSlug = form.client === NEW_CLIENT ? form.newClient : form.client
  const slug = form.slugTouched ? form.slug : slugOf(form.name)
  const problems = {}
  if (!clientSlug) problems.client = form.client === NEW_CLIENT ? 'Give the new client a name (a slug).' : 'Choose a client.'
  else if (!NAME.test(clientSlug)) problems.client = 'Client: lowercase letters, digits and -, at most 41 characters.'
  else if (form.client === NEW_CLIENT && (clients || []).some(c => c.slug === clientSlug)) problems.client = 'This client exists: choose it in the list.'
  if (form.name.length > NAME_MAX) problems.name = 'At most ' + NAME_MAX + ' characters.'
  else if (IDEA_CONTROL.test(form.name)) problems.name = 'The name has a control character.'
  if (!slug) problems.slug = 'Give the idea a slug.'
  else if (!NAME.test(slug)) problems.slug = 'Slug: lowercase letters, digits and -, at most 41 characters.'
  const interview = form.mode === 'interview'
  const teamSize = ROLES.filter(r => r.fixed || form.roles[r.key]).length
  const tooMany = teamSize > ROOM_MAX
  const text = kickoffProblem(form.text, !interview)
  if (text) problems.text = text
  const typed = { client: clientSlug, name: form.name, slug, text: form.text }
  const shown = key => (tried || (typed[key] || '') !== '') && problems[key]

  async function submit() {
    setTried(true)
    if (busy || tooMany || Object.keys(problems).length) {
      if (error) drafts.keep(NEW_IDEA_FORM, { error: '' })
      return
    }
    const body = { client: clientSlug, slug }
    if (form.name.trim()) body.name = form.name.trim()
    const members = membersOf(form.roles, pmProfile)
    if (members) body.members = members
    body.interview = interview
    body.kickoff = interview ? form.text.trim() || null : form.text.trim()
    let result
    const done = await drafts.send(NEW_IDEA_FORM, LIST_MS, async () => { result = await call('POST', '/ideas', body, LIST_MS) })
    // The form can be closed now, or be the one of a newer page. The page that shows decides what to do.
    if (done && drafts.isHere()) api.ideaStarted(result, body)
  }

  const clientOptions = [{ value: '', label: 'Choose…' }, ...(clients || []).map(c => ({ value: c.slug, label: c.name && c.name !== c.slug ? c.name + ' (' + c.slug + ')' : c.slug })), { value: NEW_CLIENT, label: 'New client…' }]
  const count = ideaChars(form.text)
  return div(
    S.box,
    span(S.title, 'Plan an idea with the team'),
    span(S.quiet, 'A planning room is a group chat of the team. It turns your idea into a spec and a repository layout; the repositories are made afterwards.'),
    Group(
      'How to begin',
      ...MODES.map(m =>
        div(
          { display: 'flex', flexDirection: 'column', gap: '0' },
          h('label', { htmlFor: 'ifp-idea-mode-' + m.key, style: S.row },
            h('input', { id: 'ifp-idea-mode-' + m.key, type: 'radio', name: 'ifp-idea-mode', value: m.key, checked: form.mode === m.key, disabled: busy, onChange: () => set('mode')(m.key), 'aria-describedby': 'ifp-idea-mode-' + m.key + '-note' }),
            m.label),
          h('span', { id: 'ifp-idea-mode-' + m.key + '-note', style: S.quiet }, m.hint)
        )
      )
    ),
    Group(
      'Idea',
      div(
        S.fields,
        h(Choice, { id: 'ifp-idea-client', label: 'Client', value: form.client, onChange: set('client'), options: clientOptions, problem: shown('client'), disabled: busy }),
        form.client === NEW_CLIENT
          ? h(Field, { id: 'ifp-idea-new-client', label: 'New client slug', value: form.newClient, onChange: set('newClient'), placeholder: 'acme', disabled: busy })
          : null,
        h(Field, { id: 'ifp-idea-name', label: 'Working name', value: form.name, onChange: set('name'), placeholder: 'Inventory system', problem: shown('name'), disabled: busy }),
        h(Field, { id: 'ifp-idea-slug', label: 'Slug', value: slug, onChange: v => setForm(old => ({ ...old, slug: v, slugTouched: true })), placeholder: 'inventory', problem: shown('slug'), hint: 'Follows the name. You can change it.', disabled: busy })
      )
    ),
    Group(
      'Team',
      ...ROLES.map(r =>
        div(
          { display: 'flex', flexDirection: 'column', gap: '0' },
          h('label', { style: S.row },
            h('input', { id: 'ifp-idea-role-' + r.key, type: 'checkbox', checked: !!(r.fixed || form.roles[r.key]), disabled: busy || !!r.fixed, onChange: e => setForm(old => ({ ...old, roles: { ...old.roles, [r.key]: e.target.checked } })),
              'aria-describedby': 'ifp-idea-role-' + r.key + '-note' + (tooMany ? ' ifp-idea-team-problem' : ''), 'aria-invalid': (tooMany && !r.fixed && !!form.roles[r.key]) || undefined }),
            r.label + (r.fixed ? ' (always in the room)' : '')),
          h('span', { id: 'ifp-idea-role-' + r.key + '-note', style: S.quiet }, r.concern)
        )
      ),
      tooMany ? h('span', { id: 'ifp-idea-team-problem', style: S.problem }, 'A room seats at most ' + ROOM_MAX + ' members: uncheck one role.') : null
    ),
    div(
      { ...S.field, flex: '0 0 auto' },
      h('label', { htmlFor: 'ifp-idea-text', style: S.title }, interview ? 'First words (optional)' : 'Describe your idea'),
      h('textarea', {
        id: 'ifp-idea-text', style: { ...S.input, width: '100%', minHeight: '140px' }, value: form.text, disabled: busy,
        placeholder: interview ? 'Optional: what you already know. The interviewer asks the rest.' : 'A rough description is enough. The team asks its questions in the room.',
        onChange: e => set('text')(e.target.value),
        'aria-describedby': (shown('text') ? 'ifp-idea-text-problem ' : '') + 'ifp-idea-text-count', 'aria-invalid': (!!shown('text') || count > KICKOFF_MAX) || undefined
      }),
      shown('text') ? h('span', { id: 'ifp-idea-text-problem', style: S.problem }, shown('text')) : null,
      h('span', { id: 'ifp-idea-text-count', style: count > KICKOFF_MAX ? S.problem : S.quiet }, count + ' / ' + KICKOFF_MAX + ' characters')
    ),
    h(ErrorBox, { text: error }),
    busy ? span(S.quiet, 'The room is being created. This takes a few seconds.') : null,
    div(S.row, btn(interview ? 'Create and open the idea' : 'Start planning', submit, busy || tooMany), sbtn('Cancel', onCancel, busy))
  )
}

// The state of one idea (GET /ideas/{slug}: slow). One read when the row or the view shows, and again for each Refresh (`stamp`
// of the list's Refresh, or `load` of a view); `active`: the Ideas tab shows. Nothing polls.
const questionCount = data => data?.process?.action === 'answer' ? Number(data.process.openQuestions) : 0

function useIdeaState(idea, api, active, stamp) {
  const [info, setInfo] = useState({ state: 'loading', data: null, warning: '', error: '' })
  const alive = useRef(true)
  const asked = useRef(0)

  function load() {
    const mine = ++asked.current, writes = api.ideaWrites.get(idea.slug)?.ended
    // A write ended after this read began, so the answer can show the state from before it.
    const isOld = () => api.ideaWrites.get(idea.slug)?.ended !== writes
    setInfo(old => ({ ...old, state: 'loading', error: '' }))
    // The page notes the number of questions, also when this row or view is closed before the answer (contract 12.116).
    api.readIdea(idea.slug).then(
      data => {
        if (!alive.current || mine !== asked.current) return
        if (isOld()) return load()
        // The idea left the stage in which it can be approved: the next plan is shown anew (contract 12.58).
        if (data && data.idea && data.process && data.process.stage !== 'plan') shownPlans.delete(planKey(data.idea))
        setInfo({ state: 'done', data, warning: (data && data.warning) || '', error: '' })
      },
      err => {
        if (!alive.current || mine !== asked.current) return
        if (isOld()) return load()
        setInfo(old => ({ ...old, state: 'failed', error: messageOf(err, LOOKUP_MS) }))
      }
    )
  }
  useEffect(() => {
    alive.current = true
    if (active) load()
    return () => { alive.current = false }
  }, [idea.slug, stamp, active])
  // Another idea has the slug now, so this state is not its state (contract 12.116).
  const isOther = !!info.data?.idea && api.ideaIds.get(idea.slug) !== ideaOf(info.data.idea)
  useEffect(() => { if (active && isOther && info.state === 'done') load() }, [active, isOther, info.state])
  return [isOther ? { ...info, state: info.state === 'failed' ? 'failed' : 'loading', data: null, warning: '' } : info, load]
}

const processOf = info => (info.data && info.data.process && typeof info.data.process === 'object' ? info.data.process : null)

// One compact row of the list (contract 12.9): name, client, stage with round, the sentence, one control. No stepper, no form.
function IdeaListRow({ idea, api, active, stamp, onOpen }) {
  // A row has no form, so it reads its idea again after each write, also after one that failed.
  const [info] = useIdeaState(idea, api, active, stamp + ':' + api.ideaWrites.get(idea.slug)?.ended)
  const state = info.data && info.data.state
  const room = state && state.room
  const process = processOf(info)
  const done = info.state === 'done'
  const label = process && process.action === 'answer' ? 'Answer ' + plural(Number(process.openQuestions) || 0, 'question', 'questions')
    : process && process.action === 'interview' ? 'Open the interview'
    : process && process.action === 'restart' ? 'Restart the room'
    : process && process.action === 'wake' ? 'Wake the team' : 'Open'
  return h(
    'div',
    { 'data-ifp-idea-row': idea.slug, style: { display: 'flex', flexDirection: 'column', gap: '4px', padding: '8px 0', borderBottom: '1px solid var(--ui-stroke-secondary)' } },
    div(S.row, span(S.title, idea.name || idea.slug), span(S.quiet, 'client ' + idea.client), process ? span(S.chip, stageLabel(process)) : null),
    info.state === 'loading' && !process ? span(S.quiet, 'loading…') : null,
    process ? span(null, sentenceOf(process, room, (info.data.idea || idea).status)) : null,
    done && !process ? span(null, room ? span(null, span(S.quiet, 'Team: '), roomWording(room)) : span(S.quiet, 'The room could not be read' + (info.warning ? '' : '.'))) : null,
    done && !process && info.warning ? div(S.quiet, info.warning) : null,
    info.state === 'failed' ? h(ErrorBox, { text: info.error }) : null,
    div(S.row, sbtn(label, () => onOpen('')), sbtn('Remove', () => onOpen('remove')))
  )
}

function HandOffPanel({ idea, api, drafts, locked, onDone, onWarnings, onHandedOver }) {
  const change = ideaForm(idea, 'amend')
  const { text = '', sending: amending, error: amendError } = drafts.get(change) || {}
  const length = Array.from(text).length
  const [plan, setPlan] = useState(null)
  const [discordCreate, setDiscordCreate] = useState(true)
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [previewError, setPreviewError] = useState('')
  const [stopped, setStopped] = useState(false) // a write failed: the count of the table is old
  const [machines, setMachines] = useState([]) // the saved SSH machines of this host
  const [picked, setPicked] = useState('') // the machine that the operator chose; '' takes the one of the plan
  const [machinesError, setMachinesError] = useState('')
  const pending = useRef(false)
  const alive = useRef(true)
  const focus = useQuestionFocus(confirm ? 'hand-off' : '')
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    api.call('GET', '/machines', undefined, LIST_MS).then(
      data => { if (alive.current) setMachines(data.machines || []) },
      err => { if (alive.current) setMachinesError(messageOf(err, LIST_MS)) })
  }, [])

  function showPlan(next) {
    setPlan(next)
    setConfirm(false)
    setStopped(false)
    setError('')
  }
  function takePreview(next) {
    showPlan(next)
    if (next.repositories.some(r => r.sendTo)) setPicked('')
  }
  function drop() {
    showPlan(null)
    setPreviewError('')
    setDiscordCreate(true)
    setPicked('')
  }
  // The table belongs to one status. The text of the change stays.
  useEffect(drop, [idea.status])

  async function run(action, request, success, timeout) {
    if (off || pending.current) return
    pending.current = true
    setBusy(action)
    // The reason of a stopped run stays until the next write.
    if (action === 'write') setError('')
    setPreviewError('')
    if (amendError) drafts.keep(change, { error: '' })
    try {
      const result = await request()
      if (alive.current) success(result)
    } catch (err) {
      if (alive.current) {
        const report = { preview: setPreviewError, write: setError }[action]
        report(messageOf(err, timeout))
        if (action === 'write') {
          setStopped(true)
          onDone()
        }
      }
    } finally {
      pending.current = false
      if (action === 'write') {
        // A run that failed can have made a part of the projects and channels.
        api.sources.changed('list')
        if (discordCreate) api.sources.changed('channels')
      }
      if (alive.current) setBusy('')
    }
  }

  const off = locked || !!busy || !!amending
  async function amend() {
    if (off || pending.current) return
    const done = await drafts.send(change, LIST_MS, () => api.call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/amend', { text }, LIST_MS))
    if (done && alive.current) onDone()
  }
  const form = div(S.box,
    h('label', { htmlFor: 'ifp-amend', style: S.title }, 'Change the spec'),
    span(S.quiet, 'The team revises the plan and asks you about what is open. Then you approve it again. The projects keep working until you update them.'),
    h('textarea', { id: 'ifp-amend', style: { ...S.input, minHeight: '72px', minWidth: 0 }, value: text,
      disabled: off, onChange: e => drafts.keep(change, { text: e.target.value }), 'aria-describedby': 'ifp-amend-count', 'aria-invalid': length > NOTE_MAX || undefined }),
    div(S.row, h('span', { id: 'ifp-amend-count', style: length > NOTE_MAX ? S.problem : S.quiet }, length + ' / ' + NOTE_MAX),
      sbtn('Send to the team', amend, off || !text.trim() || length > NOTE_MAX),
      amending ? span(S.quiet, 'Sending…') : null),
    h(ErrorBox, { text: amendError }))
  if (idea.status === 'handed-off') return form
  const rows = plan ? plan.repositories : []
  const refused = rows.filter(r => r.state === 'refused').length
  const fresh = rows.filter(r => r.state === 'create' || r.state === 'empty')
  const count = fresh.length
  // Contract 12.54 and 12.57. A repository that the layout calls public never gets the copy. An older backend can say true.
  const open = fresh.filter(r => r.visibility === 'public' && r.copy === false).map(r => r.name)
  // Contract 12.50. The machines can come after the preview, so the choice is worked out here and not when the preview comes.
  const labelOf = id => (machines.find(m => m.id === id) || { label: id }).label
  const awaited = machines.filter(m => rows.some(r => r.sendTo === m.id))
  const machine = picked || (awaited.length === 1 ? awaited[0].id : 'local')
  const sends = rows.filter(r => r.sendTo === machine).length
  // The route counts the entries with a dry run before it starts the real run. Another machine takes twice as long.
  const timeout = (rows.length * (machine === 'local' ? 1 : 2) + 1) * SLOW_MS
  // The backend makes the channels by default, and a failure of Discord is then a warning (contract 12.168).
  const body = { ...(discordCreate ? {} : { noDiscord: true }), ...(machine === 'local' ? {} : { machine }) }
  const write = () => run('write', () => api.call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/hand-off', body, timeout),
    result => {
      onWarnings((result && result.warnings) || [])
      onHandedOver(((result && result.handedOver) || []).map(item => ({ ...item, label: labelOf(item.machine) })))
      drop()
      onDone()
    }, timeout)
  const update = !!idea.handedOffCommit || count === 0
  const updateQuestion = count
    ? 'Update the projects from this plan, and create ' + count + ' repositories on GitHub?'
    : 'Update the projects from this plan?'
  const question = !count && sends ? 'Send ' + sends + ' projects to ' + labelOf(machine) + '?'
    : (update ? updateQuestion : 'Create ' + count + ' repositories on GitHub and register ' + count + ' projects?')
      + (count && machine !== 'local' ? ' The new projects go to ' + labelOf(machine) + '.' : '')
      + (open.length ? ' Everyone can read the part of the plan in: ' + open.join(', ') + '.' : '')
  // A plan with only retired repositories still has an update: the run sets the idea to handed off.
  const runnable = count || rows.some(r => r.state === 'project') || (rows.length > 0 && rows.every(r => r.state === 'retired'))
  const states = { create: 'will be made', empty: 'is there and empty', project: update ? 'gets the new plan' : 'has a project already', retired: 'retired' }
  // Contract 12.54. A project without the copy gets no new plan, so its row does not say so. An older backend gives no `copy`.
  const happens = r => {
    if (r.state === 'refused') return r.reason
    const alone = r.copy === false
    const text = r.sendTo ? 'waits for ' + labelOf(r.sendTo) : alone && r.state === 'project' ? 'has a project already' : states[r.state]
    return text + (alone ? ', without the main plan' : '')
  }
  const cell = { textAlign: 'left', verticalAlign: 'top', padding: '4px', borderBottom: '1px solid var(--ui-stroke-secondary)' }
  return h('div', { ref: focus.row, tabIndex: -1, style: S.box },
    div(S.row, sbtn('Show what will be made', () => {
      if (!stopped) showPlan(null)
      run('preview', () => api.call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/hand-off', { dryRun: true }, SLOW_MS), takePreview, SLOW_MS)
    }, off)),
    busy ? span(S.quiet, 'This can take minutes.') : null,
    h(ErrorBox, { text: previewError }),
    h(ErrorBox, { text: error }),
    ...((plan && plan.warnings) || []).map(text =>
      h('div', { key: text, 'data-ifp-plan-warning': true, style: { overflowWrap: 'anywhere' } }, text)),
    plan ? h('table', { style: { width: '100%', tableLayout: 'fixed', overflowWrap: 'anywhere', borderCollapse: 'collapse' } },
      h('thead', null, h('tr', null, ...['Repository', 'Client', 'Visibility', 'What happens'].map(name => h('th', { key: name, scope: 'col', style: cell }, name)))),
      h('tbody', null, ...rows.map(r => h('tr', { key: r.repository },
        h('td', { style: cell }, r.repository),
        h('td', { style: cell }, (r.client || '—') + (plan.clients.some(c => c.slug === r.client && c.new) ? ' (new)' : '')),
        h('td', { style: cell }, r.visibility),
        h('td', { style: cell }, happens(r)))))) : null,
    refused ? span(S.problem, 'Change the plan first: ' + refused + ' repositories cannot be made.') : null,
    !refused && runnable ? div(S.group,
      h('label', { style: S.row }, h('input', { id: 'ifp-hand-discord', type: 'checkbox', checked: discordCreate,
        disabled: off || confirm, onChange: e => setDiscordCreate(e.target.checked) }), 'Also make a Discord channel for each project'),
      confirm ? h('div', { ref: focus.question, tabIndex: -1, style: S.row },
        stopped ? (busy === 'write' ? null : span(null, 'The run stopped. Continue makes what is left.'))
          : span(null, question),
        btn(stopped ? 'Continue' : 'Confirm', write, off),
        sbtn('Cancel', () => { if (stopped) drop(); else setConfirm(false) }, off))
        // The question names the machine, so a list of machines that comes now must not change the choice.
        : div(S.row, opens('hand-off', btn(update ? 'Update the projects' : 'Create the projects (' + count + ')', () => { setPicked(machine); setConfirm(true) }, off)),
          machines.length ? h(Choice, { id: 'ifp-hand-machine', label: 'Make the projects on', value: machine, onChange: setPicked,
            disabled: off, options: [{ value: 'local', label: 'This machine' }, ...machines.map(m => ({ value: m.id, label: m.label }))] }) : null,
          h(ErrorBox, { text: machinesError }))) : null,
    form)
}

// One idea in full (contract 12.9): heading, stepper, sentence, the stage's controls, then a quiet block.
function IdeaView({ idea, clients, channelNames, api, drafts, active, startMode, onBack, onProject }) {
  const { call } = api
  // A write that began before this view was opened again can end now. After a failed one the view keeps its state and the error.
  const [info, load] = useIdeaState(idea, api, active, api.ideaWrites.get(idea.slug)?.done || 0)
  // The list can be older than the state, and name an idea that is gone. So the forms belong to the idea of the state, and none
  // shows before it (contract 12.116).
  const entry = info.data && info.data.idea && typeof info.data.idea === 'object' ? info.data.idea : idea
  const identity = info.data ? ideaOf(entry) : ''
  const spec = ideaForm(entry, 'spec')
  const [mode, setMode] = useState(startMode === 'remove' ? 'remove' : '') // '', 'remove', 'restart'
  const [disband, setDisband] = useState(true) // "also disband the room" is checked at first
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [copying, setCopying] = useState(false)
  const [adding, setAdding] = useState(false) // the request of 'Add the challenger' runs
  const [addError, setAddError] = useState('')
  const [planOpen, setPlanOpen] = useState(false) // the plan (docs/specs of the planning folder) is shown
  useEffect(() => { if (identity) setPlanOpen(!!drafts.get(spec)) }, [identity])
  const [handedOver, setHandedOver] = useState([]) // who has each new project (contract 12.168), until the same "Close"
  const [warnings, setWarnings] = useState([]) // of the hand-off runs, until "Close"; the panel drops its own state when the status changes
  const [fromPanel, setFromPanel] = useState(false) // the restart was asked in the stage panel, so the focus goes back there
  // The list can open this view with the question on a remove: then the question gets the focus at once.
  const focus = useQuestionFocus(mode === 'restart' && fromPanel ? 'restart-panel' : mode, '')
  const askRestart = panelAsked => { setError(''); setFromPanel(panelAsked); setMode('restart') }
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  function remove() {
    setBusy(true)
    setError('')
    call('DELETE', '/ideas/' + encodeURIComponent(idea.slug) + (disband ? '?disband=true' : ''), undefined, LOOKUP_MS).then(
      () => {
        drafts.forget(ideaOf(entry))
        if (alive.current) api.focusTab() // the view goes away with the idea
        if (drafts.isHere()) api.ideaRemoved(idea.slug)
      },
      err => {
        if (!alive.current) return
        setBusy(false)
        setError(messageOf(err, LOOKUP_MS))
      }
    )
  }
  function restart() {
    setBusy(true)
    setError('')
    call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/restart', undefined, LIST_MS).then(
      made => {
        if (!alive.current) return
        setBusy(false)
        setMode('')
        // The stage `plan` says that the new room has the text of the amendment (contract 12.52).
        setNote('A new room is ready. ' + (made && made.stage === 'plan' ? 'The team has your change again.' : 'Start the team when you are ready.'))
        load()
      },
      err => {
        if (!alive.current) return
        setBusy(false)
        setError(messageOf(err, LIST_MS))
      }
    )
  }
  function addChallenger() {
    setAdding(true)
    setAddError('')
    call('POST', '/ideas/' + encodeURIComponent(idea.slug) + '/members', { add: ['if-challenger'] }, LIST_MS).then(
      () => {
        if (!alive.current) return
        setAdding(false)
        setNote('The challenger joined the room. It speaks from the next stage message on.')
        load()
      },
      err => {
        if (!alive.current) return
        setAdding(false)
        setAddError(messageOf(err, LIST_MS))
      }
    )
  }
  function copy(text) {
    setCopying(true)
    api.copy(text).then(ok => {
      if (!alive.current) return
      setCopying(false)
      setNote(ok ? 'Copied.' : 'Could not copy. Select the text and copy it by hand.')
    })
  }

  const state = info.data && info.data.state
  const loading = info.state === 'loading'
  const room = state && state.room
  const folder = state && state.folder
  const process = processOf(info)
  const interview = info.data && info.data.interview && typeof info.data.interview === 'object' ? info.data.interview : null
  // The stage panel stays while a state read runs or has failed, locked, so a half-filled form is not lost. An older backend
  // gives no `process`: then the present wording stays and no stage control is shown.
  const panel = locked => h(ProcessPanel, { key: 'process:' + identity, idea: entry, process, room, interview, api, drafts, locked, onDone: text => { setNote(text); load() }, onRestart: () => askRestart(true) })
  const done = info.state === 'done'
  const interviewing = !!process && process.action === 'interview'
  const members = Array.isArray(entry.members) ? entry.members : idea.members || []
  const canAdd = entry.status === 'planning' && !members.includes('if-challenger')
  return h(
    'div',
    { ref: focus.row, tabIndex: -1, style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    div(
      S.row,
      sbtn('All ideas', onBack),
      h('h2', { style: { margin: 0, fontSize: '1.125rem', fontWeight: 600 } }, idea.name || idea.slug),
      span(S.quiet, 'client ' + idea.client),
      folder && folder.spec ? sbtn('Read the plan', () => setPlanOpen(true), planOpen) : null,
      sbtn('Restart the room', () => askRestart(false), busy || mode !== '', 'restart'),
      dbtn('Remove idea', () => { setDisband(true); setError(''); setMode('remove') }, busy || mode !== '', 'remove')
    ),
    loading ? span(S.quiet, 'Team and plan: loading…') : null,
    process ? panel(!done) : null,
    entry.status === 'handed-off' ? div(S.row, ...(entry.projects || []).map(slug =>
      h('div', { key: slug }, sbtn('Show project ' + slug, () => onProject(slug), !done)))) : null,
    warnings.length || handedOver.length ? h('div', { 'data-ifp-run-warnings': true, role: 'status', style: S.box },
      div(S.row, span(S.title, 'The run is done. Read this:'), sbtn('Close', () => { setWarnings([]); setHandedOver([]) })),
      ...handedOver.map(item => h('div', { key: 'handed-over:' + item.slug, style: { overflowWrap: 'anywhere' } }, handedOverText(item, channelNames))),
      ...warnings.map(text => h('div', { key: text, style: { overflowWrap: 'anywhere' } }, text))) : null,
    identity && (entry.status === 'approved' || entry.status === 'handed-off')
      ? h(HandOffPanel, { key: 'hand-off:' + identity, idea: entry, api, drafts, locked: !done, onDone: load, onWarnings: more => setWarnings(old => [...new Set([...old, ...more])]),
        onHandedOver: more => setHandedOver(old => [...old.filter(item => !more.some(next => next.slug === item.slug)), ...more]) }) : null,
    done && !process ? div(null, room ? span(null, span(S.quiet, 'Team: '), roomWording(room)) : span(S.quiet, 'The room could not be read' + (info.warning ? '' : '.'))) : null,
    info.state === 'failed' ? h(ErrorBox, { text: info.error }) : null,
    note ? span(S.quiet, note) : null,
    planOpen && identity ? h(SpecView, { key: 'plan:' + identity, project: entry, idea: true, locked: !done, api, session: null, drafts, onReloadSession: load, onClose: () => { drafts.close(spec); setPlanOpen(false) } }) : null,
    div(
      S.box,
      div(null, span(S.quiet, 'Room in Bots: '), roomNameOf(idea, clients)),
      div(null, span(S.quiet, 'Members: '), members.map(m => '@' + handleOf(m)).join(' ') || '-'),
      canAdd
        ? div(S.row, sbtn('Add the challenger', addChallenger, adding || busy), adding ? span(S.quiet, 'Adding…') : null, addError ? span(S.problem, addError) : null)
        : null,
      done && !interviewing ? div(null, span(S.quiet, 'Plan: '), planWording(folder)) : null,
      done && info.warning ? div(S.quiet, info.warning) : null,
      div(null, span(S.quiet, 'Planning folder: '), span(S.mono, show(idea.path))),
      mode === 'restart'
        ? h(
            'div',
            { ref: focus.question, tabIndex: -1, style: S.box },
            span(null, 'Disband the room ' + roomNameOf(idea, clients) + ' and create a new room with the same members? The room\'s messages are lost. The planning folder ' + show(idea.path) + ' is kept. '
              + (entry.amending && entry.amending.text ? 'Afterwards the team gets your change again.' : 'Afterwards: Start the team.')),
            div(S.row, dbtn('Confirm restart', restart, busy), sbtn('Cancel', () => { setMode(''); setError('') }, busy)),
            busy ? span(S.quiet, 'Restarting…') : null
          )
        : null,
      mode === 'remove'
        ? h(
            'div',
            { ref: focus.question, tabIndex: -1, style: S.box },
            span(null, 'Remove the idea ' + idea.slug + ' from the registry? The planning folder ' + show(idea.path) + ' is kept.'),
            h('label', { style: S.row },
              h('input', { type: 'checkbox', checked: disband, disabled: busy, onChange: e => setDisband(e.target.checked) }),
              'also disband the room'),
            div(S.row, dbtn('Confirm remove idea', remove, busy), sbtn('Cancel', () => { setMode(''); setError('') }, busy)),
            busy ? span(S.quiet, 'Removing…') : null
          )
        : div(
            S.row,
            sbtn(loading ? 'Loading' : 'Refresh', load, loading || busy),
            sbtn('Copy the path', () => copy(idea.path), copying || !idea.path)
          ),
      h(ErrorBox, { text: error })
    )
  )
}

// The list view of the Ideas tab: the buttons, the form, one compact row for each idea.
function IdeasList({ ideas, error, loading, clients, settings, formOpen, notice, api, drafts, active, stamp, onPlan, onRefresh, onCloseForm, onOpen }) {
  return div(
    S.panel,
    div(
      S.box,
      span(S.title, 'Ideas'),
      div(
        S.row,
        btn('Plan an idea with the team', onPlan),
        sbtn(loading ? 'Loading' : 'Refresh', onRefresh, loading),
        span(S.quiet, 'A planning room is a group chat of the team. Each idea shows what it waits for.')
      ),
      h(ErrorBox, { text: error }),
      loading && !ideas ? span(S.quiet, 'Loading the ideas…') : null
    ),
    notice,
    formOpen ? h(IdeaForm, { api, drafts, clients, settings, onCancel: () => { drafts.close(NEW_IDEA_FORM); onCloseForm() } }) : null,
    ideas && ideas.length
      ? div(S.box, ...ideas.map(i => h(IdeaListRow, { key: i.slug, idea: i, api, active, stamp, onOpen: mode => onOpen(i.slug, mode) })))
      : ideas && !loading && !error && !formOpen ? span(S.quiet, 'No idea yet. Use Plan an idea with the team.') : null
  )
}

// ---- one project -----------------------------------------------------------------------------

// `draft`: the open form in `useDrafts`. Its `text` is the id that the operator typed or chose, or undefined before that.
// Its `made` is the channel that this form has created or found, and not linked yet (contract 12.124).
// `onSend(request)` sends it, and gives true when the request ended well.
function ChannelEditor({ project, api, draft, onKeep, onSend, refusal, onCancel, focus }) {
  const { call } = api
  const [channels, setChannels] = useState({ state: 'loading', data: null, error: '' })
  const { text, sending: busy, error, made } = draft
  const typed = text ?? '', pick = text ?? project.discordChannel ?? ''
  // Contract 12.101. The first control of this form is the list of channels, which comes with the answer. Until then the form
  // itself has the focus, so no key reaches `Unbind the channel` by chance. `focus`: the operator has just opened the form.
  const box = useRef(null)
  useEffect(() => {
    if (!focus || !box.current) return
    if (channels.state === 'loading') box.current.focus()
    else if (mayFocus(box.current)) {
      const node = box.current.querySelector('select, input')
      if (node) node.focus()
    }
  }, [channels.state])
  const id = 'ifp-channel-' + (project.key || project.slug)
  const linked = error ? { id, 'aria-describedby': 'ifp-channel-error-' + project.slug, 'aria-invalid': true } : { id }
  useEffect(() => {
    call('GET', '/discord/channels', undefined, LOOKUP_MS).then(
      data => setChannels({ state: 'done', data, error: '' }),
      err => setChannels({ state: 'failed', data: null, error: messageOf(err, LOOKUP_MS) })
    )
  }, [])
  const names = () => api.sources.changed('channels')
  const bind = channel => call('PATCH', '/projects/' + encodeURIComponent(project.slug), { discordChannel: channel }, SLOW_MS)
  function save(value) {
    if (value && !CHANNEL.test(value)) {
      onKeep({ error: 'Discord channel id: 17 to 20 digits.' })
      return
    }
    onSend(() => bind(value || null)).then(done => { if (done) names() })
  }
  function createNew() {
    onSend(async take => {
      if (made) return bind(made.id) // a second request could make a second channel
      const { channel, created } = await call('POST', '/discord/channels', { name: project.slug, client: project.client }, LOOKUP_MS)
      take(channel.id, { made: channel })
      // The server gives back a channel of this name that it finds, and then it makes none. That one can be linked already.
      const done = `The channel ${channel.name} was ` + (created?.channel === false ? 'there already, and this form linked nothing.' : 'created, and it is not linked yet.')
      // The slug can go to another project during the first request, or the window to another host.
      return sendSecond(refusal(), done, () => bind(channel.id))
    }).then(names) // also after a failure: the channel can be there already
  }
  const options = [{ value: '', label: 'Choose a channel…' }]
  if (channels.data) {
    const cats = {}
    ;(channels.data.categories || []).forEach(c => { cats[c.id] = c.name })
    ;(channels.data.channels || []).forEach(c => {
      const taken = c.boundTo && c.boundTo !== project.slug
      options.push({ value: c.id, disabled: !!taken, label: '#' + c.name + (c.category && cats[c.category] ? ' (' + cats[c.category] + ')' : '') + (taken ? ' — taken by ' + c.boundTo : '') })
    })
  }
  // The list can be older than the new channel.
  if (made && !options.some(o => o.value === made.id)) options.push({ value: made.id, disabled: false, label: '#' + made.name })
  const listed = options.some(o => o.value === pick) // a kept text can be no channel of the list
  return h(
    'div',
    { ref: box, tabIndex: -1, role: 'group', 'aria-label': 'Discord channel of ' + project.slug, style: S.box },
    channels.state === 'loading' ? span(S.quiet, 'Loading the channels of the server…') : null,
    channels.state === 'failed' ? h(ErrorBox, { text: 'Discord channels: ' + channels.error }) : null,
    channels.state !== 'loading' ? h('label', { htmlFor: id }, 'Discord channel') : null,
    channels.state === 'done'
      ? div(S.row,
          h('select', { style: S.input, value: listed ? pick : '', onChange: e => onKeep({ text: e.target.value }), ...linked }, ...options.map(o => h('option', { key: o.value, value: o.value, disabled: !!o.disabled }, o.label))),
          btn('Use this channel', () => save(pick), busy || !pick || !listed || pick === project.discordChannel))
      : null,
    channels.state === 'failed'
      ? div(S.row,
          h('input', { style: S.input, value: typed, placeholder: 'channel id', onChange: e => onKeep({ text: e.target.value }), ...linked }),
          btn('Use this id', () => save(typed.trim()), busy || !typed.trim()))
      : null,
    div(S.row,
      sbtn('Create channel "' + project.slug + '"', createNew, busy || channels.state === 'loading'),
      project.discordChannel ? dbtn('Unbind the channel', () => save(''), busy) : null,
      sbtn('Cancel', onCancel, busy),
      busy ? span(S.quiet, 'Sending…') : null),
    h(ErrorBox, { id: 'ifp-channel-error-' + project.slug, text: error })
  )
}

// ---- spec review (contract 11.7) -------------------------------------------------------------

// The document comes from the backend as text. SandboxedFrame takes a data: URL (base64 keeps every byte,
// and the Webapp decodes exactly this form before it hands the document to its guest shell).
function dataUrl(html) {
  const bytes = new TextEncoder().encode(html)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000))
  return 'data:text/html;charset=utf-8;base64,' + btoa(binary)
}

// What the backend would refuse, said before a request is made (the backend checks the same rules).
function commentProblem(text) {
  const t = text.trim()
  if (!t) return ''
  if (t.length > COMMENT_MAX) return 'A comment has at most ' + COMMENT_MAX + ' characters.'
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u2028\u2029\ufeff]/.test(t)) return 'A comment has no control characters.'
  if (t.split(/\r?\n/).some(line => /^##(\s|\[|$)/.test(line) || /^\s*(status|date):/.test(line))) {
    return 'No line of a comment may start with "##", "status:" or "date:": the comment file would read it as another block.'
  }
  return ''
}

// The text for the PM (contract 11.8).
function handOff(open) {
  if (open > 0) return 'I left ' + open + (open === 1 ? ' review comment' : ' review comments') + ' on the spec. Revise.'
  return 'I have no comments. The spec is approved.'
}

// True when the PM has finished the spec and asks for the approval (contract 12.52). A state of the plan decides alone.
function readyForApproval(project, status) {
  const plan = project.state && project.state.planning
  return plan ? plan.waitingFor === 'approval' : status === 'review'
}

function resumePrompt(project) {
  const plan = project.state && project.state.planning
  const skill = plan && plan.skill === 'project-inherit' ? 'project-inherit' : 'project-planner'
  return 'Load the skill ' + skill + ' and go on with the plan of this project. Repository: ' + project.path + '. Work in that folder.'
}

// Only a new chat needs the instructions to resume the plan.
function usePmOpen(api, session) {
  const [state, setState] = useState({ busy: false, note: '' })
  const alive = useRef(true)
  const asking = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  function run(text, newProfile) {
    if (asking.current) return
    asking.current = true
    setState({ busy: true, note: '' })
    const request = newProfile ? api.openChat(text, newProfile) : api.openPm(session, text)
    request.then(result => {
      asking.current = false
      if (alive.current) setState({ busy: false, note: result.message, failed: !result.ok })
    })
  }
  return [state, run]
}

const KIND_TITLES = { index: 'Index', feature: 'Features', page: 'Pages', mockup: 'Mockups' }

// The page list, the rendered page in the frame, the comments of that page, and the text to give the PM.
// The frame gets the page as a data: URL. A link inside the page posts {type: 'ifp-spec-nav', path} to its parent;
// only a message whose source is this frame's window, with that type and a path that is in the page list, navigates.
// `drafts`: the open forms of the page. The spec of a project on another machine is only read, so it gives none.
// `locked`: the state of the idea is being read, so nobody knows yet whether the comment belongs to it.
function SpecView({ project, idea, locked, api, pmProfile, session, drafts, onReloadSession, onClose }) {
  const { call } = api
  const readOnly = !idea && project.owner && project.owner !== 'local'
  // An idea's plan is the same package in its planning folder (contract 12.12): the same view over the idea routes.
  const [opened, openPm] = usePmOpen(api, session)
  const slug = project.slug
  const specId = 'ifp-spec-' + (idea ? 'idea-' + slug : 'project-' + (project.key || slug))
  const commentId = specId + '-text'
  const [show, setShow] = useState({ state: 'loading', data: null, error: '' })
  const [doc, setDoc] = useState({ state: 'idle', path: '', url: '', warnings: [], error: '', note: '' })
  const [sel, setSel] = useState('') // the page of the list that is chosen: the frame shows it when it is rendered
  const [section, setSection] = useState('')
  const own = useDrafts(api)
  const kept = drafts || own, form = idea ? ideaForm(project, 'spec') : formOf(project, 'spec')
  const typed = kept.get(form) || {}
  const comment = typed.text || '', saving = !!typed.sending
  const [busy, setBusy] = useState('') // '' | 'remove:<id>'
  const [error, setError] = useState('')
  const [copyNote, setCopyNote] = useState('')
  const [copying, setCopying] = useState(false)
  const frameRef = useRef(null)
  const alive = useRef(true)
  const asking = useRef({ show: false, page: false, comment: false }) // one request in flight for each action
  const live = useRef({})

  const pages = (show.data && show.data.pages) || []
  const comments = (show.data && show.data.comments) || []
  const current = pages.find(p => p.path === sel) || null

  function loadPage(path) {
    if (asking.current.page) return
    asking.current.page = true
    setDoc(old => ({ ...old, state: 'loading', error: '', note: '' }))
    ;(idea
      ? call('GET', '/ideas/' + encodeURIComponent(slug) + '/spec/page?path=' + encodeURIComponent(path), undefined, LOOKUP_MS)
      : call('GET', '/projects/' + encodeURIComponent(slug) + '/spec/page?path=' + encodeURIComponent(path), undefined, LOOKUP_MS)
    ).then(
      result => {
        asking.current.page = false
        if (!alive.current) return
        try {
          const url = dataUrl(String(result.html))
          setSel(path)
          setDoc({ state: 'ready', path, url, warnings: result.warnings || [], error: '', note: '' })
        } catch (err) {
          setDoc(old => ({ ...old, state: 'ready', error: 'The page could not be prepared for the frame: ' + messageOf(err) }))
        }
      },
      err => {
        asking.current.page = false
        if (!alive.current) return
        setDoc(old => ({ ...old, state: 'ready', error: messageOf(err, LOOKUP_MS) }))
      }
    )
  }

  function loadShow() {
    if (asking.current.show) return
    asking.current.show = true
    setShow(old => ({ ...old, state: 'loading', error: '' }))
    ;(idea
      ? call('GET', '/ideas/' + encodeURIComponent(slug) + '/spec', undefined, LOOKUP_MS)
      : call('GET', '/projects/' + encodeURIComponent(slug) + '/spec', undefined, LOOKUP_MS)
    ).then(
      data => {
        asking.current.show = false
        if (!alive.current) return
        setShow({ state: 'ready', data, error: '' })
        const list = (data && data.pages) || []
        const target = list.find(p => p.path === live.current.sel) || list.find(p => p.rendered) || list[0]
        if (target) choosePage(target)
      },
      err => {
        asking.current.show = false
        if (!alive.current) return
        setShow(old => ({ ...old, state: 'failed', error: messageOf(err, LOOKUP_MS) }))
      }
    )
  }

  // A page of the list is chosen: a rendered one is fetched, one that is not rendered is only named (its comments still work).
  function choosePage(page) {
    if (page.rendered) {
      loadPage(page.path)
      return
    }
    setSel(page.path)
    setDoc(old => ({ ...old, url: '', error: '', note: page.title + ' has not been rendered yet. The PM renders it on the next round.' }))
  }

  // Navigation, from the page list and from a message of the frame. Unknown paths are said, never requested.
  function open(path) {
    const page = pages.find(p => p.path === path)
    if (page) choosePage(page)
    else setDoc(old => ({ ...old, note: 'The link points to ' + path + ', which is not a page of this spec.' }))
  }
  live.current = { open, sel }

  useEffect(() => {
    alive.current = true
    loadShow()
    // The frame's window is the only sender that counts: ref.current is read when a message arrives, because the
    // Webapp replaces the frame element when it restarts the guest.
    const stop = api.listen(api.win, 'message', event => {
      const frame = frameRef.current
      const guest = frame && frame.contentWindow
      if (!guest || !event || event.source !== guest) return
      const data = event.data
      if (!data || typeof data !== 'object' || data.type !== SPEC_NAV || typeof data.path !== 'string') return
      if (asking.current.page) return
      live.current.open(data.path)
    })
    return () => {
      alive.current = false
      stop()
    }
  }, [])
  // An older view of this spec sent the comment. Only a new read shows it here.
  const waits = useRef(false)
  useEffect(() => {
    if (saving) waits.current = !asking.current.comment
    else if (waits.current) {
      waits.current = false
      loadShow()
    }
  }, [saving])

  const problem = commentProblem(comment)
  const sections = current ? current.sections || [] : []
  const mine = current && current.id ? comments.filter(c => c.page === current.id) : []
  const others = comments.length - mine.length

  async function addComment() {
    if (asking.current.comment || !current || !current.id || !comment.trim() || problem) return
    asking.current.comment = true
    setError('')
    const body = { page: current.id, text: comment.trim() }
    if (section) body.section = section
    let result
    const done = await kept.send(form, LOOKUP_MS, async () => {
      result = await (idea
        ? call('POST', '/ideas/' + encodeURIComponent(slug) + '/spec/comments', body, LOOKUP_MS)
        : call('POST', '/projects/' + encodeURIComponent(slug) + '/spec/comments', body, LOOKUP_MS))
    })
    asking.current.comment = false
    if (done && alive.current) setShow(old => ({ ...old, data: { ...old.data, comments: [...old.data.comments, result.comment], open: result.open } }))
  }

  function removeComment(id) {
    if (asking.current.comment || saving) return
    asking.current.comment = true
    setBusy('remove:' + id)
    setError('')
    if (typed.error) kept.keep(form, { error: '' })
    ;(idea
      ? call('DELETE', '/ideas/' + encodeURIComponent(slug) + '/spec/comments/' + encodeURIComponent(id), undefined, LOOKUP_MS)
      : call('DELETE', '/projects/' + encodeURIComponent(slug) + '/spec/comments/' + encodeURIComponent(id), undefined, LOOKUP_MS)
    ).then(
      result => {
        asking.current.comment = false
        if (!alive.current) return
        setBusy('')
        setShow(old => ({ ...old, data: { ...old.data, comments: old.data.comments.filter(c => c.id !== id), open: result.open } }))
      },
      err => {
        asking.current.comment = false
        if (!alive.current) return
        setBusy('')
        setError(messageOf(err, LOOKUP_MS))
      }
    )
  }

  function copy(text) {
    setCopying(true)
    api.copy(text).then(ok => {
      if (!alive.current) return
      setCopying(false)
      setCopyNote(ok ? 'Copied.' : 'Could not copy. Select the text and copy it by hand.')
    })
  }

  const data = show.data
  const newChat = !idea && !session && data && data.status !== 'approved'
  const profile = pmProfile || 'if-pm'
  const ready = !idea && !!data && readyForApproval(project, data.status)
  // An open comment asks for a revision at each stage. An idea has its own rule (contract 12.8).
  const unfinished = !idea && !!data && !data.commentsError && !data.open && data.status !== 'approved' && !ready
  const draft = newChat ? resumePrompt(project) + '\n' + handOff(data.open) : ''
  const pending = session === undefined
  const fallback = !pending && newChat && (!api.canOpenChat || opened.failed)
  const command = 'cd ' + project.path + ' && hermes -p ' + profile
  const text = fallback ? draft : data && handOff(data.open)
  const loadingShow = show.state === 'loading'
  const working = busy !== '' || saving
  const where = idea
    ? 'Give it to the lead in the planning room: Bots > ' + (project.roomName || project.room || slug) + '.'
    : project.discordChannel
    ? 'Give it to the PM in the Discord channel of this project.'
    : 'Give it to the PM in a chat: ' + command
  const kinds = ['index', 'feature', 'page', 'mockup'].filter(k => pages.some(p => p.kind === k))
  const sectionOptions = [{ value: '', label: 'The whole page' }, ...sections.map(s => ({ value: s.id, label: s.title }))]
  const titleOf = c => (c.section ? (sections.find(s => s.id === c.section) || {}).title || c.section : 'The whole page')

  const notices = []
  if (data && data.exists && !data.rendered) {
    notices.push('The rendered site (spec.html) is missing, so the pages cannot be shown yet. The PM renders it on the next round.' + (readOnly ? '' : ' You can still comment on a page of the list.'))
  } else if (data && data.exists && data.stale) {
    notices.push('The markdown of the spec is newer than the rendered site, so what you read may be out of date. The PM re-renders it on the next round.')
  }
  ;((data && data.warnings) || []).forEach(w => notices.push(w))

  return div(
    S.box,
    div(
      S.row,
      span(S.title, (idea ? 'Plan of ' : 'Spec of ') + slug + (data && data.status ? ' (' + data.status + ')' : '')),
      sbtn(loadingShow ? 'Loading' : 'Reload', () => { loadShow(); if (onReloadSession) onReloadSession() }, loadingShow || working),
      sbtn('Close', onClose)
    ),
    loadingShow && !data ? span(S.quiet, 'Loading the spec…') : null,
    readOnly ? span(S.quiet, 'This project runs on ' + project.owner + '. Add comments there. You read the copy on this machine. It can be older than the one on ' + project.owner + '.') : null,
    h(ErrorBox, { text: show.error }),
    data && !data.exists ? span(S.quiet, idea ? 'This idea has no docs/specs/spec.md yet. The lead writes it in the stage Plan.' : 'This project has no docs/specs/spec.md yet. The PM writes it in the planning step.') : null,
    ...notices.map((n, i) => h('div', { key: 'n' + i, style: S.quiet }, n)),
    data && data.exists
      ? div(
          S.cols,
          div(
            S.pages,
            ...kinds.flatMap(kind => [
              span({ ...S.quiet, marginLeft: '6px' }, KIND_TITLES[kind]),
              ...pages.filter(p => p.kind === kind).map(p =>
                h('button', {
                  key: p.path, type: 'button', title: p.rendered ? p.path : p.path + ' (not rendered yet)',
                  style: { ...S.plain, textAlign: 'left', fontWeight: current && current.path === p.path ? 600 : 400, cursor: doc.state === 'loading' ? 'default' : 'pointer', opacity: doc.state === 'loading' ? 0.5 : 1 },
                  disabled: doc.state === 'loading', onClick: () => open(p.path)
                }, p.title)
              )
            ])
          ),
          div(
            { flex: '1 1 100%', minWidth: 0, display: 'flex', flexDirection: 'column', gap: '6px' },
            doc.state === 'loading' ? span(S.quiet, 'Loading the page…') : null,
            h(ErrorBox, { text: doc.error }),
            doc.note ? span(S.quiet, doc.note) : null,
            ...doc.warnings.map((w, i) => h('div', { key: 'w' + i, style: S.quiet }, w)),
            doc.url
              ? div(S.framebox, h(SandboxedFrame, { ref: frameRef, src: doc.url, title: 'Spec page: ' + (current ? current.title : doc.path), style: S.frame }))
              : span(S.quiet, data.rendered ? (doc.state === 'loading' ? '' : 'Choose a page of the list.') : '')
          )
        )
      : null,
    data && data.exists
      ? div(
          S.box,
          span(S.title, current ? 'Comments on ' + current.title : 'Comments'),
          !readOnly && current && !current.id ? span(S.quiet, 'A mockup has no comments of its own. Comment on the feature page that shows it.') : null,
          current && current.id && !mine.length ? span(S.quiet, 'No comment on this page yet.') : null,
          ...mine.map(c =>
            h('div', { key: c.id, style: S.comment },
              div(S.row, span(S.chip, c.status), span(S.quiet, titleOf(c) + (c.date ? ' · ' + c.date : '') + (c.author ? ' · ' + c.author : '')),
                !readOnly && c.removable ? sbtn('Remove comment', () => removeComment(c.id), working) : null),
              div(S.text, c.body))
          ),
          others > 0 ? span(S.quiet, others === 1 ? '1 comment on another page.' : others + ' comments on other pages.') : null,
          !readOnly && current && current.id
            ? div(
                S.fields,
                h(Choice, { id: specId + '-section', label: 'Section', value: section, onChange: setSection, options: sectionOptions, disabled: working }),
                div(
                  { ...S.field, flex: '1 1 320px' },
                  h('label', { htmlFor: commentId }, 'Comment'),
                  h('textarea', { id: commentId, style: { ...S.input, width: '100%', minHeight: '72px' }, value: comment, onChange: e => kept.keep(form, { text: e.target.value }),
                    'aria-describedby': commentId + '-note', 'aria-invalid': !!problem || undefined }),
                  h('span', { id: commentId + '-note', style: problem ? S.problem : S.quiet }, problem || 'Written to docs/specs/review-comments.md; the ' + (idea ? 'lead' : 'PM') + ' reads it on the next round.')
                )
              )
            : null,
          !readOnly && current && current.id ? div(S.row, btn('Add comment', addComment, locked || working || !comment.trim() || !!problem)) : null,
          saving ? span(S.quiet, 'Saving the comment…') : null,
          h(ErrorBox, { text: error || typed.error })
        )
      : null,
    readOnly ? h(ErrorBox, { text: data && data.commentsError }) : data && data.exists
      ? unfinished ? h(ResumePlan, { project, api, profile, session, message: 'The plan is not ready for your approval yet.' }) : div(
          S.box,
          span(S.title, 'Text for the PM'),
          data.commentsError
            ? h(ErrorBox, { text: data.commentsError })
            : div(
                null,
                h('div', { style: S.prompt }, text),
                fallback ? h('div', { style: S.prompt }, command) : span(S.quiet, where),
                div(S.row,
                  sbtn('Copy the text', () => copy(text), copying),
                  fallback ? sbtn('Copy the command', () => copy(command), copying) : null,
                  (session || newChat) && (data.open > 0 || ready) ? sbtn(data.open > 0 ? 'Ask for a revision' : 'Approve the spec',
                    () => { if (!pending) openPm(newChat ? draft : handOff(data.open), newChat ? profile : undefined) }, pending || opened.busy) : null,
                  session ? sbtn('Open the PM conversation', () => openPm(''), opened.busy) : null,
                  copyNote ? span(S.quiet, copyNote) : null),
                session ? span(S.quiet, 'Opens the conversation with the PM (' + (session.title || session.id) + ') and puts the text in its message box. You send it.') : null,
                opened.note ? span(S.quiet, opened.note) : null
              )
        )
      : null
  )
}

const machineName = id => id === 'local' ? 'this machine' : id
const otherMachine = move => move.to === 'local' ? move.from : move.to
const hasEnded = move => !!move && (move.state === 'failed' || move.state === 'stopped')
const TWO_OWNERS = 'Both machines count as owner now. Continue soon, so that only one PM works.'
const moveStyle = { ...S.box, minWidth: 0, maxWidth: 'min(65ch, 75vw)', overflowWrap: 'anywhere' }
const plainStyle = { maxWidth: moveStyle.maxWidth, overflowWrap: 'anywhere' }

const MOVE_LINE = {
  running: 'Move in progress.', disconnected: 'Move may still be running.',
  failed: 'Move failed.', stopped: 'Move stopped.', lost: 'Move stopped. Report lost.',
  unknown: 'Move status unknown.', notice: 'Check move details.',
  restart: 'Move complete. Restart needed.', warnings: 'Move complete. Check warnings.',
  restartWarnings: 'Move complete. Restart needed. Check warnings.',
  two: 'Two owners.', none: 'No confirmed owner.', mismatch: 'Owner mismatch.', unreachable: 'Machine unreachable.'
}

// What a row says and offers about its machines: the table of contract 12.96, and the only place that decides it.
//   owner      the owner in the row
//   move       the last move as the page knows it (useMoves), or undefined
//   hidden     the operator closed the report of that move
//   released   the other machine of a move that this page saw end in release, until that machine denies the owner
//   answers    machine -> whether it counts as owner. A silent machine is not in the map
//   machines   the saved machines, or null when the page has no list
//   notice     a separate message about the move or the choice of owner
// `report` is the panel. Each of `says` is a sentence; `on` and `here` name the machine of its two controls.
function moveView({ slug, owner, move, hidden, released, answers, machines, notice }) {
  const view = { report: null, reopen: false, usual: '', says: [], moveState: notice ? 'notice' : '', ownerState: '' }
  const local = owner === 'local'
  const saved = id => (machines || []).some(m => m.id === id)
  const say = (text, controls) => { view.says.push({ text, ...controls }) }
  const unreachable = !local && machines && !saved(owner)
  const { state, step, from, to } = move || {}
  if (state === 'none' && !hidden) view.record = move.last
  if (state === 'running') {
    view.moveState = move.lost ? 'disconnected' : 'running'
    view.report = { kind: 'running' }
  }
  if (state === 'done' && move.result && to === owner && !hidden) {
    const { gateway, warnings } = move.result
    const restart = gateway?.source || gateway?.target
    if (warnings?.length) view.moveState = restart ? 'restartWarnings' : 'warnings'
    else if (restart) view.moveState = 'restart'
    view.report = { kind: 'done' }
  }
  if (state === 'unknown') {
    view.moveState = 'unknown'
    say('The state of the last move is not known.')
  }
  const ended = hasEnded(move)
  const owners = [...answers].filter(([id, owned]) => owned && id !== owner).map(([id]) => id)
  const twins = (controls = () => ({})) => owners.forEach(id =>
    say(`${id} has this project, too, and both count as owner. Two PMs can work on it.`, controls(id)))
  const source = machineName(from), target = machineName(to)
  const texts = new Map([
    ['inspect', 'This run changed nothing.'],
    ['push', local && to === 'local' ? 'This run changed no owner. Some branches can be on GitHub already.'
      : `The project still runs on ${source}. Some branches can be on GitHub already.`],
    ['take', `The project still runs on ${source}. ${target} can have a part of it.`]
  ])
  // The board moves before `take` writes the owner (contract 12.188).
  texts.set('board', texts.get(local && to === 'local' ? 'push' : 'take'))

  if (local) {
    const other = ended ? otherMachine(move) : ''
    // take writes the owner here at its end, and release takes it from the other machine at its end.
    const late = ended && (step === 'release' || (step === 'take' && to === 'local'))
    const both = late && answers.get(other) !== false
    if (ended && hidden) view.reopen = true
    if (ended && !hidden) {
      view.moveState = state
      const alone = owners.length ? '' : `${other} does not count as owner now, so only this machine does.`
      view.report = { kind: 'ended', text: both ? TWO_OWNERS : late ? alone : texts.get(step) }
    }
    const unconfirmedRelease = ended && released === other && !answers.has(other)
    if (both || unconfirmedRelease || owners.length) view.ownerState = 'two'
    if (both) {
      if (hidden) say(TWO_OWNERS)
      return view
    }
    if (unconfirmedRelease) say(TWO_OWNERS)
    twins(id => (!view.report || ended) && saved(id) ? { on: id, here: id } : {})
    if (!view.report && machines && machines.length) view.usual = 'Move to another machine'
    return view
  }

  if (ended && to === 'local' && from === owner && step !== 'release') {
    // projects.py refuses Continue for a source that does not count as owner (row 18a, contract 12.109).
    const denied = unreachable || answers.get(owner) === false
    if (hidden) view.reopen = true
    else {
      view.moveState = state
      view.report = { kind: 'ended', denied, text: texts.get(step) }
    }
  }
  // The process ended after it wrote the owner here and before it wrote its result.
  if (state === 'stopped' && step === 'release' && to === owner && !hidden) {
    view.moveState = 'lost'
    view.report = { kind: 'lost' }
  }
  if (unreachable) {
    view.ownerState = 'unreachable'
    say(`This machine cannot reach ${owner}, so the move must start there.`)
    return view
  }
  // Only row 18a allows a change of owner beside an open report.
  if (answers.get(owner) === false) {
    view.ownerState = owners.length ? 'mismatch' : 'none'
    owners.forEach(id => say(`${owner} does not count as owner now. ${id} does.`,
      (!view.report || view.report.denied) && saved(id) ? { on: id } : {}))
    if (!owners.length) {
      say(`${owner} does not count as owner now, and no machine that answered does. No PM works on this project.`)
      if (state !== 'running') say(`To name this machine, run here: projects.py set --slug ${slug} --owner local`)
    }
    return view
  }
  if (answers.get(owner) && owners.length) {
    view.ownerState = 'two'
    twins()
    if (!view.report) say('First use Bring to this machine. Then this page can name one owner.')
  }
  if (!view.report && saved(owner)) view.usual = 'Bring to this machine'
  return view
}

const REPLACED = new Map([['client', 'client'], ['discordChannel', 'Discord channel'], ['notifyTarget', 'notify target']])

function MoveEffect({ answer, confirm, cancel }) {
  const { dirty } = answer.left
  const files = dirty.reduce((n, tree) => n + (tree.count ?? tree.files.length), 0)
  // Older machines list at most LEFT_FILES names without a count.
  const lowerBound = dirty.some(tree => tree.count == null && tree.files.length === 50)
  const values = answer.replaces?.length
  const target = machineName(answer.to)
  const warning = files || values ? 'ifp-move-effects-' + answer.slug : undefined
  return div(S.group,
    warning ? h('div', { id: warning, style: S.group },
      files ? div(null, files === 1 ? '1 file that is not committed stays on the old machine.'
        : `${lowerBound ? 'At least ' : ''}${files} files that are not committed stay on the old machine.`) : null,
      values ? div(null, values === 1 ? `1 value on ${target} changes.` : `${values} values on ${target} change.`) : null) : null,
    div(null, answer.to === 'local'
      ? `The PM of this machine takes over. ${answer.from} then only shows the project.`
      : `The PM on ${target} takes over. This machine then only shows the project.`),
    div(S.row, h(Button, { onClick: confirm, 'aria-describedby': warning }, 'Confirm'), sbtn('Cancel', cancel)))
}

function MovePreview({ answer }) {
  const { slug, from, to, pushed, left, warnings, replaces } = answer
  const value = v => v === null || v === undefined ? 'no value' : v
  const target = to === 'local' ? 'this machine' : to
  return div(S.group,
    div(S.title, `${slug} moves from ${machineName(from)} to ${machineName(to)}.`),
    div(null, pushed.length ? 'Branches that will be pushed: ' + pushed.join(', ') : 'No branch has to be pushed.'),
    left.cards.length ? div(null, div(null, 'Cards that stay on the old board: ' + left.cards.join(', ')),
      div(null, 'They get a comment. The work goes on from the issues.')) : null,
    left.dirty.length ? div(null, 'Files that are not committed. They stay on the old machine:') : null,
    ...left.dirty.map(d => div(S.mono, d.worktree + ': ' + d.files.join(', '))),
    left.detached.length ? div(null, 'Commits on no branch. They stay on the old machine:') : null,
    ...left.detached.map(d => div(S.mono, d.worktree + ': ' + d.commit)),
    ...(replaces || []).map(r => h('div', { key: r.field },
      `On ${target}, the ${REPLACED.get(r.field) || r.field} changes from ${value(r.old)} to ${value(r.new)}.`)),
    ...warnings.map(w => div(null, w)),
    div(S.quiet, (answer.board ? 'The board moves with its cards.'
      : 'The new machine gets a new board, or it keeps the board that it has.')
      + ' A file such as .env is not copied.'),
    answer.board ? div(S.group,
      div(S.title, answer.board.open.length ? `Open cards that move: ${answer.board.open.length}` : 'No open card moves.'),
      ...answer.board.open.map(card => h('div', { key: card.id },
        div(null, card.title), div(S.quiet, `${card.lands} on ${target}`),
        card.assigneeHere === false ? div(null, `${target} has no profile ${card.assignee}. The card waits there.`) : null))) : null)
}

function openPoints(items) {
  return items?.length ? div(S.group, div(S.title, 'Still to do'),
    ...items.map(({ machine, who, what }, i) => h('div', { key: i }, `${machine}, ${who}: ${what}`))) : null
}

function MoveReport({ report, move, repeat, close }) {
  const { slug, step, state, message, result, at, lost, starting } = move
  const from = machineName(move.from), to = machineName(move.to)
  const restart = name => div(null, `Restart the gateway of ${name}.`)
  if (report.kind === 'lost') return div(moveStyle,
    div(S.title, `The project runs on ${to}. The report of the move was lost.`), restart(from), restart(to),
    div(S.row, sbtn('Close', close)))
  if (report.kind === 'done') {
    // The result has no list. The status read after the command can still name an older record.
    const last = move.run && move.last?.run === move.run ? move.last : null
    const todo = last?.state === 'done' ? last.todo : null
    const gateway = todo?.length ? {} : result.gateway || {}
    return div(moveStyle,
      div(S.title, `${slug} runs on ${to} now.`),
      at ? div(S.quiet, `Finished at ${at}.`) : null,
      ...(result.warnings || []).map((text, i) => h('div', { key: i }, text)),
      openPoints(todo),
      gateway.source ? restart(from) : null,
      gateway.target ? restart(to) : null,
      last?.state === 'running' ? div(null, 'The record of this move was not finished.') : null,
      // Without `at` the page could not remember that the report is closed.
      at ? div(S.row, sbtn('Close', close)) : null)
  }
  const steps = [['inspect', 'Check both machines'], ['push', 'Push the branches'], ['take', 'Set up on the new machine'], ['release', 'Hand over']]
  // `carriesBoard` is false until both machines answered. A file of an older version has no such key (contract 12.205).
  if ((move.carriesBoard ?? move.noCards === false) || step === 'board') steps.splice(2, 0, ['board', 'Move the cards'])
  const current = steps.findIndex(([name]) => name === step)
  return div(moveStyle,
    report.kind === 'running' || report.denied ? null : div(S.group,
      report.text ? div(null, report.text) : null,
      div(S.quiet, 'There is no way back from here. To undo a finished move, move the project again.'),
      div(S.row, btn('Continue', repeat), sbtn('Close', close))),
    h('div', { role: 'status' }, ...steps.map(([name, label], i) => h('div', { key: name, style: i === current ? S.title : S.quiet },
      label + ': ' + (i < current ? 'done' : i === current ? state : 'waiting')))),
    !message ? null : report.kind === 'running' ? div(S.text, message)
      : h('details', null, h('summary', null, 'Message'), div(S.text, message)),
    report.kind === 'running' && lost ? h('div', { role: 'status' }, 'The connection was lost. The move can still run.') : null,
    report.kind === 'running' ? (starting ? null : div(S.quiet, 'This can take minutes. You can close this page; the move goes on.'))
      : report.denied ? div(S.row, sbtn('Close', close)) : null)
}

// The detail when a route refused the request, or null when the request got no answer of its route.
// The backend answers 410 for a request that a restart of the gateway ended. The route can still have run.
function refusalOf(error) {
  if (error && error.unread) return null
  const { status, detail } = answerIn(String((error && error.message) || error || ''))
  return detail === null || !status || status === 410 ? null : detail
}

// The step of a failure. projects.py names each step but `inspect` in its text.
function stepOf(refusal, last) {
  const named = /^projects\.py: step (push|board|take|release) failed on the /.exec(refusal)
  return named ? named[1] : refusal.startsWith('projects.py: ') ? 'inspect' : last
}

const START_READS = 3 // so many answers in a row with the state from before a lost request mean that the move did not start
// Two states of the file are the same state of one run when this is equal. An older version wrote no `run`, and `startedAt`
// has whole seconds only (contract 12.106).
const reportTime = file => file.state === 'none' ? file.last?.at : file.at
const fileKey = file => [file.state, file.step, file.run ?? file.startedAt, reportTime(file), file.message].join('|')
// The page asks for the state every three seconds: a move that runs, and a success whose time is not known yet.
const isOpen = move => !!move && (move.state === 'running' || (move.state === 'done' && !move.at))

// Whether the machine of an answer counts as owner of the project with this slug and key: true, false, or null when the
// answer does not say it. Two machines can use one slug for two projects, and then the key differs (contract 12.106).
function ownerIn(answer, slug, key) {
  if (!answer.ok) return null
  const row = answer.projects.get(slug)
  if (!row) return false
  if (!row.key || !key) return null
  return row.key === key && row.owned
}

// One value for each project, or for each open form (`draftKey`). `get` also gives a request that began earlier the newest value.
// Each lookup by slug is a Map: a plain object already has a member `constructor`, and that is a valid slug.
// `box`: where the values are when they must stay after this part of the page is gone (contract 12.116).
function useBySlug(box) {
  const [, draw] = useState(null)
  const own = useRef(null)
  if (!box && !own.current) own.current = newBox()
  const { values, draws } = box || own.current
  useEffect(() => {
    const again = () => draw({})
    draws.add(again)
    again() // a value can come between the first drawing and this line
    return () => { draws.delete(again) }
  }, [draws])
  const changed = () => draws.forEach(again => again())
  return {
    get: slug => values.get(slug),
    set: (slug, value) => { values.set(slug, value); changed() },
    drop: slug => { values.delete(slug); changed() },
    all: () => [...values.values()],
    clear: () => { values.clear(); changed() }
  }
}

// The moves and the owners of the page. The owner of a row can change during a request, so this is kept above the rows.
// registry: { owner(slug), key(slug), name(slug, owner), again() }: read and change the owner that the page shows, and read the registry again.
//
// A move in `states` is the state file of projects.py (contract 12.91) with these fields of the page:
//   key       the state of the file that this move stands on
//   since     the time (`clock`) when the page first saw the end of the move. An older answer on the owners does not count
//   posting   the request of this page that still waits for its answer
//   misses    that request was lost, so the move can have started or not. This counts the answers without a change
//   lost      the last request had no answer
//   project   the key of the project of a request of this page, until the state is from the file
// `run` is of the file. Until the state is from the file, it is the run that a `Continue` belongs to, and a `Confirm` has none.
// An end without `at` is the answer to a request, and the page has not found it in the file. The file always wins:
// each other end that it has takes the place of that answer.
// `machines` is the answer of the source `machines`, or undefined. A kept answer of 12.99 never decides about an owner here.
// `kept` is the store of the host and profile of this page. A move that an older page sent, and that has no answer yet, starts in
// `states` (contract 12.124): the state file can be from before it, and then only this page knows of the move.
function useMoves(api, load, alive, registry, machines, kept) {
  const states = useBySlug()
  const starts = useBySlug() // a move whose request waits for the read before it
  const closed = useBySlug() // the operator closed the report that the row has now
  const notices = useBySlug() // why a click changed nothing, until the next click, the next end of a move or `Refresh`
  // { slug, key, text, seen }: ANOTHER_PLACE or PAGE_CLOSED. A later page shows it. `seen`: the `key` of the last move that the
  // row had at the click, or undefined when the page did not know it.
  const unsent = useBySlug(kept.unsent)
  useState(() => kept.sent.forEach((move, slug) => states.set(slug, { ...move, since: undefined }))) // `since` is of the clock of that page
  const clock = useRef(0)
  const newest = useRef(new Map()) // slug -> the time of the newest event of its state. The answer to an older read does not count
  const readAt = useRef(new Map()) // slug -> when (`now`) the state file came last
  const reading = useRef(new Map()) // slug -> the newest read that runs
  const [released, setReleased] = useState(new Map())
  // { slug, key, addedAt, list, stamp, texts, seen }: what the last choice of an owner said (contract 12.130), for one entry of
  // the registry (12.140). `list` and `stamp`: the source and its count at the end of the write. It has no control to close it, so
  // it goes away with the page that has shown it in the open project. `seen`: this page has.
  const named = useBySlug(kept.named)
  useEffect(() => () => named.all().forEach(note => { if (note.seen) named.drop(note.slug) }), [])
  const list = useRef(null)
  list.current = machines || null
  const [answers, setAnswers] = useState([])
  const asks = useRef(new Map())
  const [oldBackend, setOldBackend] = useState(false) // the last answer to a request on the moves was a 404 of an older backend
  // A lost connection says nothing about the backend.
  const heard = error => { if (alive.current && (!error || refusalOf(error) !== null || isOldBackend(error))) setOldBackend(!!error && isOldBackend(error)) }
  // Why a write must not follow the read before it, or ''. A new page shows only what it reads itself, so a write of a closed one
  // would start a move that no row shows (contract 12.124).
  const mustStop = () => api.sources.refusal(kept.place) || (alive.current ? '' : PAGE_CLOSED)

  // What a click says in the row, or '' for nothing. `project`: the key of the row at the click.
  function say(slug, project, text) {
    const later = text === ANOTHER_PLACE || text === PAGE_CLOSED
    notices.set(slug, later ? '' : text)
    if (!later) unsent.drop(slug)
    // The click of an older page can end after a newer page has sent a move.
    else if (!kept.sent.has(slug)) unsent.set(slug, { slug, key: project, text, seen: states.get(slug)?.key })
  }
  function noticeOf({ slug, key }) {
    const later = unsent.get(slug)
    return notices.get(slug) || (later && isSameProject(later, { slug, key }) && !hasNewer(later) ? later.text : '')
  }
  function namedNote(project) {
    const note = named.get(project.slug)
    return note && isSameEntry(note, project) ? note : null
  }
  // A list that is newer than the choice and does not have the entry takes the result away for good (contract 12.140). `source`:
  // the source of the list. An older list cannot say that the entry is gone.
  function checkNamed(source) {
    if (source.answer === undefined) return
    for (const note of named.all()) {
      const isNewer = note.list !== source || note.stamp !== source.stamp
      if (isNewer && !source.answer.some(p => isSameEntry(note, p))) named.drop(note.slug)
    }
  }
  // A newer state of the last move says more than the sentence of a click that sent nothing.
  function hasNewer({ slug, seen }) {
    const known = states.get(slug)?.key
    return seen !== undefined && known !== undefined && known !== seen
  }
  // A later page can fail to read the last move, and then it cannot compare. So the sentence leaves the store here. This is an
  // effect, because the click of an older page can store its sentence after this page has read the newer state.
  useEffect(() => { for (const later of unsent.all()) if (hasNewer(later)) unsent.drop(later.slug) })
  const clearNotices = () => { notices.clear(); unsent.clear() }

  const stamp = slug => { newest.current.set(slug, ++clock.current) }
  const forget = gone => setReleased(old => new Map([...old].filter(([slug, other]) => !gone(slug, other))))
  // The owner that the end of a move proves: take is done before release starts, and release writes the last owner.
  const provenOwner = move => move.state === 'done' || (move.step === 'release' && move.to === 'local') ? move.to : null
  // The page sees this end for the first time. `live`: it saw the move run.
  function end(slug, move, live) {
    states.set(slug, { ...move, since: ++clock.current })
    closed.set(slug, !!move.at && api.closedMoves.has(slug, move.at))
    notices.set(slug, '')
    if (move.state === 'done') forget(s => s === slug)
    else if (move.step === 'release') setReleased(old => new Map(old).set(slug, otherMachine(move)))
    ask(otherMachine(move), true)
    // The older answers of the other machines do not count for this row either.
    for (const { id } of list.current || []) if (id !== otherMachine(move)) ask(id, true)
    if (live) {
      unsent.drop(slug) // a new page finds each older end for the first time, and that is no new end
      if (provenOwner(move)) registry.name(slug, provenOwner(move))
      load()
      api.sources.changed('board:' + slug + '\n')
      return
    }
    // The registry can be older than this end, for example when another window moved the project.
    const owner = registry.owner(slug)
    const doubt = move.state === 'done' ? move.to !== owner : move.step === 'release' || (move.step === 'take' && move.to === 'local' && owner !== 'local')
    if (doubt) registry.again()
  }

  // Read the state file. The result is the file, null when the read failed, or undefined when an older backend answered.
  // `afterAnswer`: the read directly after the answer to a request. Only it can give a closed failure its `at`.
  async function read(slug, afterAnswer) {
    const asked = ++clock.current
    let file = null, refusal = null
    reading.current.set(slug, asked)
    try {
      file = await api.call('GET', '/projects/' + encodeURIComponent(slug) + '/transfer', undefined, LIST_MS)
      heard()
    } catch (e) {
      heard(e)
      if (isOldBackend(e)) file = undefined
      refusal = refusalOf(e)
    }
    if (reading.current.get(slug) === asked) reading.current.delete(slug)
    if (!alive.current || asked < (newest.current.get(slug) || 0)) return file
    if (file) {
      newest.current.set(slug, asked)
      readAt.current.set(slug, now())
      accept(slug, file, afterAnswer)
      return file
    }
    const before = states.get(slug), unasked = file === undefined
    // An older backend did not look. So the row says nothing about the last move, as before the first answer.
    if (unasked && (!before || before.state === 'unknown')) states.set(slug, undefined)
    else if (!before) states.set(slug, { state: 'unknown' })
    else if (before.state === 'running') states.set(slug, { ...before, lost: !unasked && refusal === null, message: unasked ? null : refusal })
    else if (isOpen(before)) states.set(slug, { ...before }) // a new object starts the next wait
    return file
  }

  function accept(slug, file, afterAnswer) {
    const before = states.get(slug), since = before?.since
    const key = fileKey(file), same = key === before?.key
    const live = before?.state === 'running'
    // The page of the click knew no move, so the first state after it is the one to compare with.
    const later = unsent.get(slug)
    if (later && later.seen === undefined) later.seen = key
    if (file.state === 'running') {
      unsent.drop(slug)
      states.set(slug, { ...file, key, since, posting: live ? before.posting : undefined })
      return
    }
    if (same) {
      if (before.state === 'done' && !before.at) states.set(slug, { ...before }) // a new object starts the next wait
      else if (live) {
        // The file is from before the request of this page. After a lost request, it alone says whether the move started.
        // The request of an older page counts as lost when it has ended, because its answer went to that page.
        const waits = before.misses === undefined && !before.posting?.ended
        const misses = waits ? undefined : (before.misses || 0) + 1
        states.set(slug, misses === START_READS
          ? { ...before, misses: undefined, lost: false, state: 'failed', step: 'inspect', message: 'The move did not start.' }
          : { ...before, misses, lost: false, message: null })
      } else if (reportTime(before)) closed.set(slug, api.closedMoves.has(slug, reportTime(before)))
      return
    }
    if (file.state === 'none') {
      // The project was removed, and another one can have its slug now. Or the other machine moved it later (contract 12.109).
      // Nothing of the last move counts any more.
      if (before?.at) forget(s => s === slug)
      closed.set(slug, !!file.last && api.closedMoves.has(slug, file.last.at))
      states.set(slug, { ...file, key, since })
      return
    }
    // The operator closed the answer to the request. This is its file, so the report stays closed.
    // A later read can find the same message from another window, and that is a new report.
    if (afterAnswer && hasEnded(before) && !before.at && closed.get(slug) && file.message && before.message.includes(file.message)) {
      api.closedMoves.set(slug, file.at, true)
    }
    // After `stopped` the answer can still come: the file can have the stop of another window.
    end(slug, { ...file, key, posting: live && file.state === 'stopped' ? before.posting : undefined }, live)
  }

  // A click belongs to the project whose key the row had then. The slug can be of another project now (contract 12.106).
  const isAnother = (slug, project) => (registry.key(slug) ?? null) !== (project ?? null)

  // Start a move. The result is the text that says why nothing was sent, or ''.
  // `plan`: the preview, or the report whose `Continue` was clicked. `project`: the key of the row at the first click.
  // `again`: the click was on `Continue`. The command then takes the options of the run in the report, when it has one.
  async function run(plan, project, again) {
    const { slug, from, to } = plan
    if (starts.get(slug) || states.get(slug)?.state === 'running') return ''
    starts.set(slug, { slug, from, to, state: 'running', step: 'inspect', starting: true, since: states.get(slug)?.since })
    const file = await read(slug)
    starts.set(slug, null)
    const away = mustStop()
    if (away) return away
    if (isAnother(slug, project)) return ANOTHER_PROJECT
    if (file === undefined) return 'Nothing was sent.' // the top of the tab says why
    if (!file) return 'The state of the last move is not known, so nothing was sent.'
    // The report on the screen can have changed during the read. Then the operator did not see what it says now, and the
    // command would refuse the POST. The newest state counts, not `file`: `send` takes its key from there.
    // A report without `run` is of an older version or of a refusal. Its `key` is the state that it stands on.
    const now = states.get(slug)
    if (again && (plan.run ? now?.run !== plan.run : now?.key !== plan.key)) return ''
    if (file.state !== 'running' && now?.state !== 'running') send(slug, from, to, project, again ? plan.run : undefined)
    return ''
  }

  // `ofRun`: the `run` that a `Continue` belongs to. A refused or lost `Continue` keeps it in its report,
  // so the next `Continue` belongs to the same run. projects.py compares it when it has the lock, because another
  // window can start a run after each read of the page. Without it the page asks for no stored options, because they
  // can be of another run.
  async function send(slug, from, to, project, ofRun) {
    const before = states.get(slug)
    const posting = {}
    named.drop(slug)
    closed.set(slug, false)
    const move = { slug, from, to, state: 'running', step: 'inspect', key: before?.key, run: ofRun, since: before?.since, posting, project }
    states.set(slug, move)
    kept.sent.set(slug, move)
    unsent.drop(slug) // the click of an older page can have said it during the read
    const mine = () => alive.current && states.get(slug)?.posting === posting
    const body = { ...(to === 'local' ? { from } : { to }), dryRun: false, ...(ofRun ? { continue: true, run: ofRun } : {}) }
    const ended = () => {
      posting.ended = true
      if (kept.sent.get(slug) === move) kept.sent.delete(slug)
    }
    try {
      const result = await api.call('POST', '/projects/' + encodeURIComponent(slug) + '/transfer', body, 5420000).finally(ended)
      if (!mine()) return
      const now = states.get(slug)
      stamp(slug)
      // Without a key, the next read counts also when the page has seen its end already.
      end(slug, { slug, from, to, state: 'done', result, key: now.state === 'running' ? now.key : undefined }, true)
    } catch (e) {
      const now = states.get(slug)
      if (!mine() || now.state !== 'running') return
      stamp(slug)
      const refusal = refusalOf(e)
      if (refusal === null) {
        states.set(slug, { ...now, posting: undefined, lost: true, misses: 0 })
        return
      }
      // A poll can have brought the run of another window during the request. This report is not of that run.
      end(slug, { slug, from, to, state: 'failed', step: stepOf(refusal, now.step), message: refusal, key: now.key, run: ofRun, project }, true)
    }
    read(slug, true) // the answer has no time, but the file has
  }

  // `Close` and `Show it` change only this. A read that runs still counts.
  function hide(slug, hidden) {
    closed.set(slug, hidden)
    const at = reportTime(states.get(slug))
    if (at) api.closedMoves.set(slug, at, hidden)
  }

  // Ask a machine which projects it owns. `again`: after the end of a move. Such requests to one machine wait for each other,
  // so many projects with an old move do not open many connections at once.
  // An answer that a newer request replaced counts nowhere: the caller then gets the answer to the newest one.
  function ask(id, again) {
    const silent = { machine: id, ok: false, projects: new Map() }
    if (list.current && !list.current.some(m => m.id === id)) return silent
    const last = asks.current.get(id)
    if (again && last?.again && last.open) {
      last.more = true
      return silent
    }
    const request = { again, open: true, asked: ++clock.current }
    asks.current.set(id, request)
    // The line under the table is about a read that failed, not about one that runs.
    setAnswers(old => old.filter(a => a.ok || a.machine !== id))
    request.answer = hear(id, request, silent)
    return request.answer
  }
  async function hear(id, request, silent) {
    const { asked } = request
    let unasked = false
    const reply = await api.call('GET', '/machines/' + encodeURIComponent(id) + '/projects', undefined, LIST_MS)
      .then(r => { heard(); return r }, e => { heard(e); unasked = isOldBackend(e); return null })
    const answer = { ...silent, ok: !!(reply && reply.ok), asked, unasked }
    if (answer.ok) answer.projects = new Map(reply.projects.map(p => [p.slug, p]))
    const newest = asks.current.get(id)
    if (newest !== request) return newest.answer
    request.open = false
    if (!alive.current) return answer
    // The list came during the request, and the machine is not saved any more.
    if (list.current && !list.current.some(m => m.id === id)) return answer
    request.at = answer.ok ? now() : null
    setAnswers(old => [...old.filter(a => a.machine !== id), answer])
    if (answer.ok) forget((slug, other) => other === id && ownerIn(answer, slug, registry.key(slug)) === false && asked > (states.get(slug)?.since || 0))
    return request.more ? ask(id, true) : answer
  }
  // The page has read the list of machines. `forced`: after `Refresh`, and then the newer request takes the place of one that runs
  // (12.96). Else a machine that answers now, or did so a moment ago, is not asked again (12.99). A move that runs changes the
  // owners, so each return to the tab asks then.
  function askAll(forced) {
    const saved = list.current
    if (!saved) return
    setAnswers(old => old.filter(a => saved.some(m => m.id === a.machine)))
    asks.current.forEach((last, id) => { if (!last.open && !saved.some(m => m.id === id)) asks.current.delete(id) })
    const always = forced || states.all().some(isOpen)
    for (const { id } of saved) {
      const last = asks.current.get(id)
      if (always || !last || !(last.open || isRecent(last.at))) ask(id)
    }
  }

  // Name another owner. The text says why nothing changed, or is '' after a change.
  // `project` and `addedAt`: the key and the time of the add of the row at the click on `It runs on <M>`.
  async function nameOwner(slug, owner, project, addedAt) {
    let answer
    do {
      answer = await ask(owner)
      const away = mustStop()
      if (away) return away
      // A move can end during the request. Then this answer does not count.
    } while (answer.ok && answer.asked <= (states.get(slug)?.since || 0))
    if (isAnother(slug, project)) return ANOTHER_PROJECT
    const owns = ownerIn(answer, slug, project)
    if (answer.unasked) return 'Nothing changed here.'
    if (owns === null) return `${owner} did not answer, so nothing changed here.`
    if (!owns) return `${owner} does not count as owner now, so nothing changed here.`
    named.drop(slug)
    // The next page can have read the list before this write ended. A write that failed can have worked.
    const result = await api.call('POST', '/projects/' + encodeURIComponent(slug) + '/owner', { owner }, 620000)
      .finally(() => { if (!alive.current) api.sources.changed('list') })
    const texts = [...(result.warnings || []), ...(result.gateway ? ['Restart the gateway of this machine.'] : [])]
    const source = api.sources.get('list')
    if (texts.length) named.set(slug, { slug, key: project, addedAt, list: source, stamp: source.stamp, texts, seen: false })
    if (!alive.current) return ''
    api.wanted = slug // the row of the new owner takes the place of this one, and gets the focus (contract 12.101)
    registry.name(slug, owner)
    load()
    return ''
  }

  // The registry names another owner, for example after `set --owner`: this machine does not count as owner any more.
  const checkOwners = projects => forget(slug => projects.some(p => p.slug === slug && p.owner && p.owner !== 'local'))
  const moveOf = slug => starts.get(slug) || states.get(slug)
  function viewOf({ slug, owner, key, addedAt }) {
    const move = moveOf(slug)
    // Without the state of the last move, the page does not know which answers are too old. So no answer counts.
    const known = !!move && move.state !== 'unknown'
    const counted = answers.filter(a => known && a.asked > (move.since || 0)).map(a => [a.machine, ownerIn(a, slug, key)]).filter(([, owns]) => owns !== null)
    return moveView({ slug, owner: owner || 'local', move, hidden: closed.get(slug), released: released.get(slug),
      answers: new Map(counted), machines: list.current, notice: noticeOf({ slug, key }) || namedNote({ slug, key, addedAt }) })
  }
  // The row appears, or its tab does, or `forced`: the operator clicked `Refresh`. The rule is that of `askAll`.
  const visit = (slug, forced) => { if (forced || !(reading.current.has(slug) || isRecent(readAt.current.get(slug)))) read(slug) }
  // `useLastMove` leaves a move that runs to its timer. A move of an older page is read at once, too.
  useEffect(() => { for (const slug of kept.sent.keys()) read(slug) }, [])
  return { states, namedNote, checkNamed, say, noticeOf, clearNotices, machines: list.current, answers, oldBackend, isAnother, read, visit, run, hide, askAll, nameOwner, checkOwners, moveOf, viewOf }
}

// Read the last move of a row when the row appears, on a return to the tab and on Refresh, and every three seconds while it is open.
function useLastMove(slug, moves, api, active, stamp) {
  const move = moves.states.get(slug)
  const open = isOpen(move)
  useVisits(active, stamp, forced => { if (!open) moves.visit(slug, forced) })
  useEffect(() => active && open ? api.delay(() => moves.read(slug), 3000) : undefined, [active, slug, move])
}

// `isCurrent`: the page shows this project, and not only its row in the list.
function ProjectBody({ project, api, moves, view, content, isCurrent }) {
  const { slug, owner } = project
  const named = moves.namedNote(project)
  useEffect(() => { if (isCurrent && named) named.seen = true }, [isCurrent, named])
  const [open, setOpen] = useState(null) // { kind: 'move' | 'take' | 'name', machine, project }: `project` and `addedAt` are of the row at the click
  // Kept above the rows: the owner of the row can change before the text is there.
  const notice = moves.noticeOf(project), setNotice = (text, key = project.key) => moves.say(slug, key, text)
  const kind = view.report ? view.report.kind : ''
  const running = kind === 'running'
  const move = moves.moveOf(slug)
  // A new report takes the place of an open preview or question. Another window can have made it.
  useEffect(() => { if (kind) setOpen(null) }, [kind, move?.since])
  const start = (kind, machine) => { setNotice(''); setOpen({ kind, machine, project: project.key, addedAt: project.addedAt }) }
  const stop = text => { setOpen(null); setNotice(text || '', open?.project) }
  const run = async (plan, key, again) => { stop(); setNotice(await moves.run(plan, key, again), key) }
  // The report of a refusal can stay when the slug goes to another project. It belongs to the project of its request.
  const repeat = () => run(move, 'project' in move ? move.project : project.key, true)
  const shown = !open || running ? null
    : open.kind === 'name' ? (view.says.some(s => s.on === open.machine) ? open : null)
      : open.kind === 'move' ? (view.usual ? open : null) : open
  const focus = useQuestionFocus(shown ? shown.kind + ':' + shown.machine : '')
  const last = view.record
  return h('div', { ref: focus.row, tabIndex: -1, style: { ...S.panel, gap: '8px' } },
    last && !shown ? div(moveStyle,
      div(S.title, `Moved${last.from ? ` from ${last.from}` : ''}${last.to ? ` to ${last.to}` : ''} at ${last.at}.`),
      last.state === 'running' ? div(null, 'The record of this move was not finished.') : openPoints(last.todo),
      div(S.row, sbtn('Close', () => moves.hide(slug, true)))) : null,
    view.report && !shown ? h(MoveReport, { report: view.report, move, repeat, close: () => { setNotice(''); moves.hide(slug, true) } }) : null,
    ...view.says.map(({ text, on, here }) => h('div', { key: text, style: on || here ? moveStyle : plainStyle },
      div(on || here ? S.title : null, text),
      !shown && (on || here) ? div(S.row,
        on ? sbtn(`It runs on ${on}`, () => start('name', on), false, 'name:' + on) : null,
        here ? sbtn('It runs here', () => start('take', here), false, 'take:' + here) : null) : null)),
    ...(named ? named.texts : []).map((text, i) => h('div', { key: 'note' + i, style: plainStyle }, text)),
    notice ? h('div', { role: 'status', style: plainStyle }, notice) : null,
    content,
    // The key: a sentence that comes or goes above the question must not start its form again.
    shown ? h('div', { key: 'question:' + shown.kind + ':' + shown.machine, ref: focus.question, tabIndex: -1 }, shown.kind === 'name'
      ? h(OwnerQuestion, { key: 'name:' + shown.machine, slug, project: shown.project, addedAt: shown.addedAt, machine: shown.machine, moves, close: stop })
      : h(MoveForm, { key: shown.kind + ':' + shown.machine, slug, project: shown.project, take: shown.kind === 'take', api, moves, run, close: stop, machines: moves.machines || [],
        source: shown.kind === 'take' ? shown.machine : owner && owner !== 'local' ? owner : '' }))
      : view.reopen || view.usual ? div(S.row,
        view.reopen ? sbtn('The move stopped. Show it', () => { setNotice(''); moves.hide(slug, false) }) : null,
        view.usual ? sbtn(view.usual, () => start('move', ''), false, 'move:') : null) : null)
}

function OwnerQuestion({ slug, project, addedAt, machine, moves, close }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef(false)
  async function confirm() {
    if (pending.current) return
    pending.current = true
    setSaving(true)
    setError('')
    try {
      close(await moves.nameOwner(slug, machine, project, addedAt))
    } catch (e) {
      pending.current = false
      setSaving(false)
      setError(messageOf(e, 620000))
    }
  }
  return div(moveStyle,
    div(S.title, `Name ${machine} as the owner of ${slug}? This machine then only shows it.`),
    h(ErrorBox, { text: error }),
    div(S.row, btn('Confirm', confirm, saving), sbtn('Cancel', () => close(), saving)))
}

// The preview of a move and its question. `source`: the other machine for a move to this one, or '' for a choice of the target.
// `take`: both machines count as owner, and this one keeps the project. The preview then starts at once.
function MoveForm({ slug, project, source, take, machines, api, moves, run, close }) {
  const [picked, pick] = useState('')
  const [phase, setPhase] = useState(take ? 'checking' : 'choose') // no control is ready while the first preview of `take` runs
  const [answer, setAnswer] = useState(null)
  const [error, setError] = useState('')
  const pending = useRef(false)
  const focus = useQuestionFocus(phase === 'question' ? 'move-question' : '')
  const target = machines.some(m => m.id === picked) || !machines.length ? picked : machines[0].id
  function reset(next) {
    setAnswer(null)
    setError('')
    setPhase(next)
  }
  function preview() {
    if (pending.current) return
    if (moves.isAnother(slug, project)) return close(ANOTHER_PROJECT)
    pending.current = true
    reset('checking')
    const body = source ? { from: source } : { to: target }
    api.call('POST', '/projects/' + encodeURIComponent(slug) + '/transfer', { ...body, dryRun: true }, 2020000).then(
      setAnswer, e => setError(messageOf(e, 2020000))
    ).then(() => { pending.current = false; setPhase('preview') })
  }
  useEffect(() => { if (take) preview() }, [])
  const checking = phase === 'checking'
  return h('div', { ref: focus.row, tabIndex: -1, style: moveStyle },
    !source && machines.length > 1 && phase !== 'question' ? div(S.fields,
      h(Choice, { id: 'ifp-move-' + slug, label: 'Destination machine', value: target, disabled: checking,
        onChange: id => { pick(id); reset('choose') }, options: machines.map(m => ({ value: m.id, label: m.label })) })) : null,
    h(ErrorBox, { text: error }),
    phase === 'question' ? h('div', { ref: focus.question, tabIndex: -1 },
      div(S.title, take ? `Take ${slug} from ${source}? Only this machine then counts as owner.`
        : `Move ${slug} to ${machineName(answer.to)}?`),
      h(MoveEffect, { answer, confirm: () => run(answer, project), cancel: () => setPhase('preview') })) :
      div(S.row, answer ? opens('move-question', h(Button, { onClick: () => setPhase('question'),
        'aria-description': 'Opens the confirmation question.' }, 'Move the project')) : null,
        sbtn(checking ? 'Checking' : phase === 'preview' ? 'Check again' : 'Show what will happen', preview, checking),
        sbtn('Close', () => close(), checking)),
    answer ? h('details', { key: phase, open: phase !== 'question' },
      h('summary', null, 'What will happen'), h(MovePreview, { answer })) : null)
}

// The number of the entry that this row shows. It changes only when another entry gets the slug. The row keeps the last `key` that
// a list gave, because the `key` can come later or go away for the same project (contract 12.132).
function useEntryNumber({ slug, key, addedAt }) {
  const seen = useRef({ number: 0, slug, key, addedAt })
  const before = seen.current, isSame = isSameEntry(before, { slug, key, addedAt })
  if (!isSame || (key && !before.key)) seen.current = { number: before.number + (isSame ? 0 : 1), slug, key, addedAt }
  return seen.current.number
}

function LocalProject(props) {
  const { project, channelNames, api, pmProfile, fresh, onChanged, drafts } = props
  const { call } = api
  const p = project
  const entryNumber = useEntryNumber(p)
  const spec = formOf(p, 'spec'), place = placeOf(p)
  const modes = ['channel', 'remove', 'hold', 'release']
  const mode = modes.find(kind => drafts.get(formOf(p, kind))) || ''
  const [manageOpen, setManageOpen] = useState(mode === 'remove')
  const draft = mode ? drafts.get(formOf(p, mode)) : {}
  const keep = change => drafts.keep(formOf(p, mode), change)
  const clicked = useRef(false) // the operator opened the form of this row (contract 12.101)
  const focus = useQuestionFocus(mode)
  function setMode(next) {
    clicked.current = !!next
    setError('')
    for (const kind of modes) drafts.close(formOf(p, kind))
    if (next) drafts.keep(formOf(p, next), {})
  }
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [usage, setUsage] = useState(null)
  const [specOpen, setSpecOpen] = useState(() => !!drafts.get(spec))
  const note = drafts.notes.get(place)
  const [pm, setPm] = useState(undefined) // undefined while the request runs, null without a conversation
  const alive = useRef(true)
  const pmAsk = useRef(0)
  const wantsPm = !!(p.state && (p.state.spec || ['plan', 'review', 'pm', 'resume'].includes(nextStepKind(p))))

  // The conversation is looked up when a control that opens it could be shown; an answer or a failure that is not the
  // newest request's is dropped. A failure is no session: the present controls stay.
  function loadPm() {
    setPm(undefined)
    const mine = ++pmAsk.current
    call('GET', '/projects/' + encodeURIComponent(p.slug) + '/pm-session', undefined, QUICK_MS).then(
      result => {
        const s = result && result.session
        if (alive.current && mine === pmAsk.current) setPm(s && typeof s.id === 'string' && s.id ? s : null)
      },
      () => {
        if (alive.current && mine === pmAsk.current) setPm(null)
      }
    )
  }
  useEffect(() => {
    alive.current = true
    if (wantsPm) loadPm()
    else pmAsk.current++
    return () => {
      alive.current = false
    }
  }, [p.slug, p.discordChannel, wantsPm])
  const session = wantsPm ? pm : null

  // `message`: what the row says when the request ended well. The result is true then.
  // A change of the channel can end well with warnings, and only this note shows them (contract 12.174).
  async function send(kind, message, request) {
    let answer
    const done = await drafts.send(formOf(p, kind), SLOW_MS, async take => (answer = await request(take)))
    if (!done) return false
    setError('')
    const warned = (answer?.warnings || []).map(text => ' Warning: ' + text).join('')
    // The gateway takes a route without a restart. The answer has `gateway` only when it did not (contract 12.180).
    const restart = answer?.gateway ? ' Restart the gateway of this machine.' : ''
    // The row of a removed project is gone, so the list says the warnings of its removal (contract 12.175).
    if (kind === 'remove') {
      if (restart || warned) drafts.removed.set(p.slug, { slug: p.slug, text: p.slug + ' was removed.' + restart + warned })
      else drafts.removed.drop(p.slug)
    }
    drafts.notes.set(place, message + (kind === 'channel' ? restart + warned : ''))
    onChanged()
    return true
  }
  const remove = () => send('remove', '', () =>
    call('DELETE', '/projects/' + encodeURIComponent(p.slug) + (draft.archive ? '?archive_board=true' : ''), undefined, SLOW_MS)
      .then(answer => {
        focus.leave(api.focusTab) // the row goes away with the project
        return answer
      }))
  function showUsage() {
    setBusy('usage')
    setError('')
    call('GET', '/projects/' + encodeURIComponent(p.slug) + '/usage', undefined, SLOW_MS).then(report => {
      setBusy('')
      setUsage(report)
    }, err => {
      setBusy('')
      setError(messageOf(err, SLOW_MS))
    })
  }

  const working = busy !== '' || !!draft.sending
  let actions
  if (mode === 'hold' || mode === 'release') {
    const release = mode === 'release', reason = draft.text || ''
    const invalid = !reason.trim() || [...reason].length > 300 || /[\0\n-\r\x1c-\x1e\x85\u2028\u2029]/.test(reason)
    async function submit() {
      const body = release ? { release: true } : { reason }
      const done = await drafts.send(formOf(p, mode), SLOW_MS, () =>
        api.call('POST', '/projects/' + encodeURIComponent(p.slug) + '/hold', body, SLOW_MS))
      if (done && drafts.isHere()) api.sources.changed('list')
    }
    actions = h('div', { ref: focus.question, tabIndex: -1, style: S.box },
      release ? div(null, 'Release the hold? The PM can start cards again.')
        // In a row: in the column of the box, the width of a field would be its height (12.192).
        : div(S.fields, h(Field, { id: 'ifp-hold-' + p.slug, label: 'Reason', value: reason, disabled: working,
          onChange: text => keep({ text }), hint: 'The pinned message of the channel shows the reason.',
          problem: reason && invalid ? 'Give one line of 1 to 300 characters.' : '' })),
      div(S.row, btn(release ? 'Confirm' : 'Hold', submit, working || !release && invalid),
        sbtn('Cancel', () => setMode(''), working)), h(ErrorBox, { text: draft.error }))
  } else if (mode === 'channel') {
    actions = h(ChannelEditor, { project: p, api, draft, focus: clicked.current, onKeep: keep, refusal: () => drafts.refusal(draft),
      onSend: request => send('channel', 'Channel changed.', request), onCancel: () => setMode('') })
  } else if (mode === 'remove') {
    actions = div(
      S.box,
      span(null, 'Remove ' + p.slug + ' from the registry and unbind its channel? ' + (draft.archive ? 'The clone stays. The board is archived.' : 'The clone and the board stay.') + (p.discordChannel ? ' The route of the channel goes, too.' : '')),
      h('label', { style: S.row },
        h('input', { type: 'checkbox', checked: !!draft.archive, disabled: working, onChange: e => keep({ archive: e.target.checked }) }),
        'Also archive the board'),
      div(S.row, dbtn('Confirm remove', remove, working), sbtn('Cancel', () => setMode(''), working),
        draft.sending ? span(S.quiet, 'Sending…') : null),
      h(ErrorBox, { text: draft.error })
    )
  } else {
    actions = div(
      S.row,
      p.state && p.state.spec ? sbtn('Spec', () => setSpecOpen(true), specOpen) : null,
      sbtn('Usage', showUsage, working),
      p.hold ? sbtn('Release the hold', () => setMode('release'), working, 'release')
        : sbtn('Hold the project', () => setMode('hold'), working, 'hold'),
      sbtn('Edit channel', () => setMode('channel'), working, 'channel')
    )
  }

  return h(ProjectRow, { ...props, row: focus.row,
    says: busy === 'usage' || note || error ? div(null,
      busy === 'usage' ? span(S.quiet, 'Loading usage. This can take up to a minute.') : null,
      note ? span(S.quiet, note) : null,
      h(ErrorBox, { text: error })) : null,
    // Its choice belongs to one entry. The row can stay when another entry gets the slug (contract 12.132).
    next: nextStepKind(p) === 'configured' ? null : h(NextStep, { key: entryNumber, project: p, pmProfile, channelNames, api, fresh, session }),
    manage: mode && mode !== 'remove' ? null : h('details', { style: { borderTop: S.line.borderBottom, paddingTop: '8px' },
      open: manageOpen, onToggle: e => setManageOpen(e.currentTarget.open) },
      h('summary', { style: { cursor: 'pointer' } }, 'Manage'),
      mode === 'remove' ? h('div', { ref: focus.question, tabIndex: -1 }, actions)
        : dbtn('Remove', () => { setManageOpen(true); setMode('remove') }, working, 'remove')),
    controls: mode === 'remove' ? null : actions,
    panels: specOpen || usage ? div(null,
      specOpen ? h(SpecView, { key: p.key || '', project: p, api, pmProfile, session, drafts, onReloadSession: () => {
        if (wantsPm) loadPm()
        // The state of the plan comes with the list, and it decides on "Approve the spec" (contract 12.52).
        if (p.state && p.state.planning) onChanged()
      }, onClose: () => { drafts.close(spec); setSpecOpen(false) } }) : null,
      usage ? h(UsagePanel, { slug: p.slug, report: usage, onClose: () => setUsage(null) }) : null) : null
  })
}

function cardAge(card) {
  const start = card.startedAt ?? card.createdAt
  // A date that is no number, for example a text of another version, gives no age (contract 12.101).
  if (!Number.isFinite(start)) return 'age unknown'
  const seconds = Math.max(0, Math.floor(now() / 1000 - start))
  if (seconds < 60) return seconds + ' s'
  if (seconds < 3600) return Math.floor(seconds / 60) + ' min'
  return Math.floor(seconds / 3600) + ' h'
}

// ---- the open forms (contract 12.99) ----
//
// A form is { slug, project, owner, card }: `project` is the `key` of the project that it was opened for. A form of a row of this
// machine has its name as the id of its card. The page keeps what is open above the rows, because a new answer of a source can
// take away the card or the whole row, and bring it back.
const FORMS = new Map([
  ['hold', { title: 'Hold ', label: 'Reason', there: 'Hold the project there.' }],
  ['release', { title: 'Release the hold of ', there: 'Release the hold there.' }],
  ['spec', { title: 'Comment on the spec of ', label: 'Comment', there: 'Add comments there.' }],
  ['channel', { title: 'Channel of ', label: 'Channel id', there: 'Change its channel there.' }],
  ['remove', { title: 'Remove ', there: 'Remove it there.' }]
])
const placeOf = ({ slug, key, owner }) => [slug, key || '', owner || 'local'].join('\n')
const formOf = ({ slug, key, addedAt, owner }, kind) =>
  ({ slug, project: key, addedAt, owner: owner || 'local', card: { id: kind, title: FORMS.get(kind).title + slug } })
// A form of an idea or of a client has `of` instead of a project. A later idea can get the slug, and it has another `createdAt`.
const ideaOf = idea => ['idea', idea.slug, idea.createdAt || ''].join('\n')
const ideaForm = (idea, kind) => ({ of: ideaOf(idea), idea: idea.slug, card: { id: kind } })
const clientForm = slug => ({ of: 'client\n' + slug, card: { id: 'edit' } })
const NEW_IDEA_FORM = { of: 'new idea', card: { id: 'new' } }
const NEW_CLIENT_FORM = { of: 'new client', card: { id: 'new' } }
const NEW_PROJECT_FORM = { of: 'new project', card: { id: 'new' } }
const draftKey = ({ of, slug, project, addedAt, owner, card }) =>
  JSON.stringify(of === undefined ? [slug, project || '', addedAt || '', owner, card.id] : [of, card.id])
// The `key` is null while the clone is missing (contract 12.106). A text must never come into the form of another project, so the
// slug alone is not enough here: the entry must be the same one, by its `addedAt` (contract 12.116).
function isOf(draft, project) {
  if (draft.slug !== project.slug) return false
  if (draft.project && project.key) return draft.project === project.key
  if (!draft.project && !project.key) return (draft.addedAt || '') === (project.addedAt || '')
  return !!draft.addedAt && draft.addedAt === project.addedAt
}
// The open project has no text to protect. So one missing `key` is enough to take it for the same one, as for an owner (12.106).
const isSameProject = (a, b) => a.slug === b.slug && (!a.key || !b.key || a.key === b.key)
// The answer of an add has no `key`, and the same clone can be added again. So the entry of the registry must be the same one,
// too (contract 12.132).
const isSameEntry = (added, project) => isSameProject(added, project) && (added.addedAt || '') === (project.addedAt || '')

const ANOTHER_IDEA = 'This is another idea now, so nothing changed here.'
const asText = value => (value === undefined || typeof value === 'string' ? value : JSON.stringify(value))

// The drafts: each open form with its `text`, `sending`, the `error` of its last request, and more fields of the form. A form with
// several fields has an object as its `text`. `kept`: the store of the host and profile (`api.sources.kept`). Without it the
// drafts go away with this part of the page.
// `list` holds the current rows. When another project has the slug, `send` sends nothing. The same holds for an idea,
// by `api.ideaIds`.
function useDrafts(api, kept, list) {
  const rowOf = slug => list?.answer?.find(p => p.slug === slug)
  const values = useBySlug(kept?.drafts)
  // By `placeOf`: what a row says after a request, also when the row was away at that moment.
  const notes = useBySlug(kept?.notes) // a channel or a client was changed
  const answered = useBySlug(kept?.answered) // an answer was sent
  const removed = useBySlug(kept?.removed) // by slug: what the list says after a removal with warnings (contract 12.175)
  const get = form => values.get(draftKey(form)) || (form.of === undefined
    ? values.all().find(d => d.of === undefined && d.owner === form.owner && d.card.id === form.card.id && isOf(d, { ...form, key: form.project })) : undefined)
  // Without a change, a refresh only supplies a missing key. The clone can change again before the next edit.
  const store = (draft, change) => {
    const row = draft.of === undefined && !draft.project && rowOf(draft.slug)
    if (row?.key && isOf(draft, row)) {
      values.drop(draftKey(draft))
      draft = { ...draft, project: row.key }
    } else if (!change) return
    values.set(draftKey(draft), { ...draft, ...change })
  }
  const keep = (form, change) => store(get(form) || form, change)
  useEffect(() => {
    if (list?.answer) for (const draft of values.all()) store(draft)
  }, [list?.answer])
  const drop = form => { const draft = get(form); if (draft) values.drop(draftKey(draft)) }
  // True while the sources and the page are those of these drafts, for what follows a request that ended. It says nothing about
  // the host that a request goes to now: `refusal` does.
  const isHere = () => !kept || api.sources.place() === kept.place
  // Why this form must not send, or ''.
  function refusal(form) {
    const away = kept && api.sources.refusal(kept.place)
    if (away) return away
    if (form.idea !== undefined) return api.ideaIds.get(form.idea) === form.of ? '' : ANOTHER_IDEA
    if (form.of !== undefined || !list) return ''
    const row = rowOf(form.slug)
    return row && isOf(get(form) || form, row) ? '' : ANOTHER_PROJECT
  }
  // The only place that sends a form. The result is true, false after a failure, or null when nothing was sent. A request that
  // gives false has sent nothing.
  // The operator can type during the request. So the text goes away only when it is still the one of the request.
  // `request` gets `take(text, more)`: what the first of two requests has made is the text of the form from then on.
  // `done` in the draft: what the first request did, while the second one was refused. The next send takes it away.
  async function send(form, ms, request) {
    const draft = get(form)
    let text = asText(draft?.text)
    if (draft?.sending || refusal(form)) return null
    keep(form, { sending: true, error: '', done: '' })
    try {
      if (await request((next, more) => {
        text = asText(next)
        keep(form, { ...more, text: next })
      }) === false) {
        keep(form, { sending: false })
        return null
      }
    } catch (err) {
      keep(form, { sending: false, error: messageOf(err, ms), done: err?.done || '' })
      return false
    }
    const now = asText(get(form)?.text)
    if (!now || now === text) drop(form)
    else keep(form, { sending: false })
    return true
  }
  return {
    get, keep, send, refusal, isHere, notes, answered, removed,
    ofProjects: () => values.all().filter(draft => draft.of === undefined),
    // A form whose request runs stays, so its end finds it.
    close: form => { if (!get(form)?.sending) drop(form) },
    // The idea is gone, and its forms with it.
    forget: of => values.all().filter(draft => draft.of === of).forEach(drop)
  }
}

// The drafts that the page shows alone when their form is away. A request on its way is not one of them: the card can be gone
// because of it. A comment without a text says nothing.
const canBeGone = draft => !draft.sending && !!(draft.text || draft.card.id !== 'spec')

// The drafts of this project whose card is not in its row any more. `board` is its last good answer, if it has one.
function goneDrafts(drafts, project, board) {
  const isThere = draft => draft.owner === (project.owner || 'local') && (FORMS.has(draft.card.id) || !board || board.cards.some(c => c.parked && c.id === draft.card.id))
  return drafts.ofProjects().filter(draft => isOf(draft, project) && canBeGone(draft) && !isThere(draft))
}

// `owner`: the machine that the project runs on now, or nothing when it is not in the registry. `another`: another project has
// its slug now.
function GoneCard({ draft, owner, another, close }) {
  const id = 'ifp-answer-' + draft.slug + '-' + draft.card.id
  const form = FORMS.get(draft.card.id)
  // With `made`, the form has a channel, so `nothing changed here` is not true. Without `done`, the second request went out, and
  // only its error says how it ended (contract 12.124).
  const taken = draft.made ? partDone(ANOTHER_PROJECT, draft.done || draft.error || '').trim() : ANOTHER_PROJECT
  return div(S.comment,
    span(S.title, draft.card.title),
    div(null, !form ? 'This card is not open any more.'
      : owner ? 'This project runs on ' + owner + '. ' + form.there
        : another ? taken : 'This project is not in the registry any more.'),
    draft.text ? h('label', { htmlFor: id }, form ? form.label : 'Your answer') : null,
    draft.text ? h('textarea', { id, style: { ...S.input, minHeight: '72px', minWidth: 0 }, readOnly: true, value: draft.text }) : null,
    div(S.row, sbtn('Close', close)))
}

// The draft holds the open card, too (`detail`), so a card that comes back is open as before.
function ParkedCard({ card, project, api, drafts, onSend, onSent, onRefused }) {
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const asking = useRef(false)
  const { slug } = project
  const projectId = encodeURIComponent(slug), cardId = encodeURIComponent(card.id)
  const id = 'ifp-answer-' + slug + '-' + card.id
  const form = { slug, project: project.key, addedAt: project.addedAt, owner: project.owner || 'local', card }
  const { text = '', detail, sending, error: refusal } = drafts.get(form) || {}
  const busy = loading || !!sending
  const count = Array.from(text).length
  const invalid = !text.trim() || count > 2000
  const field = useRef(null)
  const target = drafts.target
  useEffect(() => {
    if (target?.key !== placeOf(project) + '\n' + card.id) return
    if (detail) {
      const node = field.current
      // The detail can come late. The operator can have put the focus on another control meanwhile (contract 12.101).
      if (node && (mayFocus(node) || node.ownerDocument.activeElement === target.from)) {
        node.focus({ preventScroll: true })
        node.scrollIntoView({ block: 'nearest' })
      }
      drafts.aim(null)
    } else if (!asking.current) show()
  }, [target, detail])

  async function show() {
    if (asking.current) return
    asking.current = true
    setLoading(true)
    setError('')
    try {
      drafts.keep(form, { detail: await api.call('GET', '/projects/' + projectId + '/parked/' + cardId, undefined, QUICK_MS) })
    } catch (err) {
      setError(messageOf(err, QUICK_MS))
    }
    asking.current = false
    setLoading(false)
  }
  async function answer() {
    if (invalid) return
    const done = await drafts.send(form, QUICK_MS, () => {
      onSend()
      return api.call('POST', '/projects/' + projectId + '/parked/' + cardId + '/answer', { text }, QUICK_MS)
    })
    if (done) onSent(card.id)
    else if (done === false) onRefused() // the card can be done already, or the answer can be there after a lost connection
  }
  function hide() {
    if (text) drafts.keep(form, { detail: null })
    else drafts.close(form)
  }

  return div(S.comment,
    div(S.row,
      h('button', { type: 'button', style: { ...S.plain, textAlign: 'left', overflowWrap: 'anywhere', cursor: 'pointer' }, disabled: busy,
        'aria-expanded': !!detail, onClick: () => detail ? hide() : show() }, card.title),
      span(S.quiet, card.status + ' · ' + cardAge(card))),
    loading ? span(S.quiet, 'loading') : null,
    detail ? div({ ...S.panel, maxWidth: '68ch', gap: '8px', padding: '8px 0' },
      div(S.text, detail.body),
      ...detail.comments.map((comment, i) => h('div', { key: i, style: S.comment },
        span(S.quiet, comment.author), div(S.text, comment.body))),
      h('label', { htmlFor: id }, 'Your answer'),
      h('textarea', { id, ref: field, style: { ...S.input, maxWidth: '68ch', boxSizing: 'border-box', minHeight: '72px', minWidth: 0 },
        value: text, onChange: e => drafts.keep(form, { text: e.target.value }), 'aria-describedby': id + '-count', 'aria-invalid': count > 2000 || undefined }),
      div(S.row, btn('Send answer', answer, invalid || busy),
        h('span', { id: id + '-count', style: count > 2000 ? S.problem : S.quiet }, count + ' / 2000'),
        sending ? span(S.quiet, 'Sending…') : null)) : null,
    h(ErrorBox, { text: error || refusal }))
}

function ProjectRead({ source, name }) {
  if (!source.run && !source.error) return null
  const known = source.at !== null
  const props = { style: S.row, 'data-ifp-read': name }
  if (source.run) return h('div', props, span(S.quiet, known ? 'Updating' : 'loading…'))
  return h('div', props,
    h('span', { role: 'status', style: S.problem }, known ? 'Offline. Last checked ' + localTime(source.time) + '.' : name + ' unavailable.'),
    sbtn('Retry', () => readSource(source)),
    h('details', { style: S.problem }, h('summary', null, 'Reasons'), h('div', null, source.error)))
}

function Leftovers({ api, slug }) {
  const [list, setList] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function read() {
    setBusy(true)
    setError('')
    setList(null)
    try {
      setList(await api.call('GET', '/projects/' + encodeURIComponent(slug) + '/leftovers', undefined, 320000))
    } catch (err) {
      setError(messageOf(err, 320000))
    } finally {
      setBusy(false)
    }
  }
  // Match size_text in projects.py (12.191).
  function cloneSize(bytes) {
    const units = ['B', 'KB', 'MB', 'GB']
    let i = 0
    while (bytes >= 1000 && i < units.length - 1) {
      bytes /= 1000
      i++
    }
    return bytes.toFixed(i > 0 && bytes < 10 ? 1 : 0) + ' ' + units[i]
  }
  function details({ clone, worktrees, boards, only, warnings = [] }) {
    if (!clone && !worktrees.length && !boards.length && !warnings.length) return 'Nothing of this project is left on this machine.'
    return div(S.group,
      clone ? div(null, `Clone: ${clone.path} (${cloneSize(clone.bytes)})`) : null,
      ...worktrees.map(t => h('div', { key: t.path }, `Worktree: ${t.path}` + (t.branch ? ` (${t.branch})` : ''))),
      ...boards.map(b => h('div', { key: b.path }, `Old board: ${b.path} (${b.cards ?? 'unknown'} cards)`)),
      ...warnings.map(text => div(null, text)),
      div(S.title, 'Only on this machine'),
      ...(only.length ? only : ['Nothing here would be lost.']).map(text => div(null, text)),
      div(null, 'To remove it, run this on this machine:'),
      div(S.mono, `python3 ~/.hermes/issue-flow/projects.py leftovers --slug ${slug} --clear`))
  }
  return div(busy || list || error ? S.group : null, div(S.row, sbtn('What is still here', read, busy)),
    busy || list ? h('div', { role: 'status' }, busy ? 'Reading. This can take a minute.' : details(list)) : null,
    h(ErrorBox, { text: error }))
}

function ProjectRow({ project, api, active, stamp, moves, drafts, row: localRow, says, next, controls, panels, manage, channelNames, loading, navigation }) {
  const remoteRow = useRef(null)
  const row = localRow || remoteRow
  const { slug, owner, state, forge, discordChannel } = project
  const remote = owner && owner !== 'local'
  const machine = remote ? owner : 'this machine'
  const view = moves.viewOf(project)
  const line = [MOVE_LINE[view.moveState], MOVE_LINE[view.ownerState]].filter(Boolean).join(' ')
  const moving = !!view.report && view.report.kind === 'running'
  const board = useSource(api, boardKey(project), () => askBoard(api, slug, owner))
  const digest = useSource(api, digestKey(project), () => askDigest(api.call, slug))
  const [digestOpen, setDigestOpen] = useState(false)
  useEffect(() => {
    if (!digestOpen) return
    digest.open = true
    redraw(digest)
    return () => { digest.open = false; redraw(digest) }
  }, [digest, digestOpen])
  const [specOpen, setSpecOpen] = useState(false)
  const place = placeOf(project), sent = drafts.answered.get(place)
  useWantedRow(api, slug, row)
  useVisits(active, stamp, forced => {
    if (digestOpen) visitSource(digest, forced)
  }, project.key)

  const readBoardAgain = () => api.sources.changed(remote ? boardKey(project) : 'list')
  function onSent(id) {
    drafts.answered.set(place, true)
    if (!drafts.isHere()) return // the sources are those of another host now
    const without = cards => cards.filter(card => card.id !== id)
    if (remote) api.sources.edit(boardKey(project), old => ({ ...old, cards: without(old.cards) }))
    else api.sources.edit('list', old => old.map(p => placeOf(p) === place && p.openCards ? { ...p, openCards: without(p.openCards) } : p))
    readBoardAgain()
  }
  // The browser reports each change of `open`, also the one that this page made.
  function toggleDigest(open) {
    if (open === digestOpen) return
    setDigestOpen(open)
    if (open) readSource(digest)
  }
  const report = remote ? board.answer : project.openCards && { cards: project.openCards }
  const hold = remote && report ? report.hold : project.hold
  const parked = report ? report.cards.filter(card => card.parked) : []
  const work = report ? report.cards.filter(card => !card.parked) : []
  const questions = parked.filter(card => card.parked === 'WILL' && card.status === 'blocked').length
  const note = digest.answer

  const detail = (label, value, title) => value ? div(S.row, span(S.quiet, label),
    h('span', { title, style: { ...S.mono, wordBreak: 'normal' } }, value)) : null
  const channel = !remote && channelNames?.[discordChannel]
  const metadata = div(S.panel, span(S.title, 'Project details'), div({ ...S.row, columnGap: '20px' },
    detail('Repository', forge?.owner && forge.type + ' ' + forge.owner + '/' + forge.repo),
    detail('Folder', project.path), detail('Board', project.board),
    detail('Discord channel', channel ? '#' + channel : discordChannel, discordChannel || undefined),
    remote && (board.run || !board.error) ? detail('Read at', localTime(report?.fetchedAt)) : null))
  // Keep the forms mounted during a move so that the operator keeps each draft.
  const content = h('div', { key: 'content', style: moving ? { display: 'none' } : { ...S.panel, gap: '8px' } },
      sent ? h('div', { role: 'status' }, 'Answer sent to ' + machine + '.') : null,
      parked.length ? span(S.title, 'Waiting for you') : null,
      ...parked.map(card => h(ParkedCard, { key: placeOf(project) + card.id, card, project, api, drafts, onSend: () => drafts.answered.drop(place), onSent, onRefused: readBoardAgain })),
      ...goneDrafts(drafts, project, report).map(draft =>
        h(GoneCard, { key: 'gone:' + draftKey(draft), draft, owner, close: () => drafts.close(draft) })),
      work.length ? span(S.title, 'Work in progress') : null,
      ...work.map(card =>
        h('div', { key: card.id, style: S.line }, span(S.title, card.title), span(S.quiet, card.status + ' · ' + cardAge(card)))),
      // A new card must not mount the forms again or take the focus from them.
      h('div', { key: 'settings', style: { ...S.panel, gap: '8px' } },
      next,
      moving ? null : metadata,
      remote ? h('details', { key: 'digest', open: digestOpen, onToggle: e => toggleDigest(e.currentTarget.open) },
        h('summary', { style: { ...S.title, cursor: 'pointer' } }, 'PM digest'),
        digestOpen ? h(ProjectRead, { source: digest, name: 'PM digest' }) : null,
        digestOpen && note ? div(S.row, span(S.quiet, note.updatedAt), /^https?:\/\//i.test(note.url)
          ? h('a', { href: note.url, target: '_blank', rel: 'noopener noreferrer', style: { color: 'var(--ui-accent)' } }, 'Open issue') : null) : null,
        digestOpen && note ? div(S.text, note.text) : null,
        digestOpen && note === null ? span(S.quiet, 'This repository has no PM digest.') : null) : null,
      controls,
      moving ? null : says,
      panels,
      remote ? h(Leftovers, { key: place, api, slug }) : null,
      remote && state?.spec ? div(S.row, sbtn('Spec', () => setSpecOpen(true), specOpen)) : null,
      specOpen ? h(SpecView, { key: 'spec:' + (project.key || ''), project, api, onClose: () => setSpecOpen(false) }) : null))
  const part = 'ifp-row-' + slug + '-'
  return h('div', { ref: row, tabIndex: -1, 'data-ifp-row': slug,
    style: { ...S.panel, overflowWrap: 'anywhere', minWidth: 0, gap: '8px', padding: navigation.current ? '12px 0' : 0, borderBottom: S.line.borderBottom } },
    navigation.current ? null : h('button', { type: 'button', className: 'ifp-project',
      style: { ...S.plain, padding: '15px 10px', minHeight: 44, display: 'grid', alignItems: 'center', gap: '4px 12px',
        textAlign: 'left', overflowWrap: 'anywhere', cursor: 'pointer', border: 0, width: '100%' },
      'aria-label': slug + ', open project', ref: navigation.isReturn(project) ? navigation.row : null,
      'aria-describedby': [part + 'machine', part + 'counts', hold && part + 'hold', questions && part + 'questions', line && part + 'notice'].filter(Boolean).join(' '),
      onClick: () => navigation.open(project) },
      span({ ...S.title, textDecoration: 'underline' }, slug),
      h('span', { id: part + 'machine', style: S.quiet }, 'Runs on ' + machine),
      h('span', { id: part + 'counts' }, rowCounts(remote ? report?.counts : project.cards, remote ? board : navigation.list)),
      hold ? h('span', { id: part + 'hold', style: S.chip }, 'On hold') : null,
      questions ? h('span', { id: part + 'questions', style: { ...S.title, textAlign: 'right', gridArea: 'questions' } }, questions === 1 ? '1 question' : questions + ' questions') : null,
      line ? h('strong', { id: part + 'notice', style: { gridColumn: '1 / -1' } }, line) : null),
    // Keep the forms mounted while the operator visits the list.
    div(navigation.current ? { ...S.panel, gap: '8px' } : { display: 'none' },
      div(S.row, span(S.chip, 'Runs on ' + machine),
        hold ? span(S.chip, 'On hold') : null,
        remote && !report ? null : h(CardCounts, { cards: remote ? report.counts : project.cards, loading }),
        h(ProjectRead, { source: remote ? board : navigation.list, name: 'Board' })),
      hold ? div(null, `On hold: ${hold.reason}. Released by: ${hold.by}. Since ${hold.since}.`) : null,
      h(ProjectBody, { project, api, moves, view, content, isCurrent: navigation.current === project }),
      moving ? metadata : manage,
      moving ? says : null))
}

function Project(props) {
  const { project, moves, api, active, stamp } = props
  useLastMove(project.slug, moves, api, active, stamp)
  return h(project.owner && project.owner !== 'local' ? ProjectRow : LocalProject, props)
}

function ClientProjects({ client, projects, freshProject, ...props }) {
  const { current } = props.navigation
  return div({ overflowWrap: 'anywhere' },
    current ? null : h('h3', { style: { ...S.title, margin: 0 } }, client + ' (' + projects.length + ')'),
    ...projects.map(project => h('div', { key: project.slug + ':' + (project.owner || 'local'), style: current && current !== project ? { display: 'none' } : null },
      h(Project, { ...props, project, fresh: project === freshProject }))))
}

// ---- clients ---------------------------------------------------------------------------------

// The first field that the backend would refuse, with the text for it, or null.
function clientProblem(f) {
  if (f.slug !== undefined && !NAME.test(f.slug)) return { field: 'slug', text: 'Slug: lowercase letters, digits and -, at most 41 characters.' }
  if (f.name.length > 80) return { field: 'name', text: 'Name: at most 80 characters.' }
  if (f.githubOwner.trim() && !OWNER.test(f.githubOwner.trim())) return { field: 'githubOwner', text: 'GitHub owner: a user or organisation name.' }
  if (f.discordCategory.trim() && !CHANNEL.test(f.discordCategory.trim())) return { field: 'discordCategory', text: 'Discord category: an id of 17 to 20 digits.' }
  return null
}

// The fields of the client form, each with its name in the sentence on a change of another window (contract 12.101).
const CLIENT_FIELDS = [['name', 'name'], ['githubOwner', 'GitHub owner'], ['discordCategory', 'Discord category'], ['dataDir', 'data directory']]
const clientValues = c => Object.fromEntries(CLIENT_FIELDS.map(([key]) => [key, c[key] || '']))

// The open form is a draft (contract 12.116), with these fields beside its `text`, the values that it shows:
//   opened   the values when the form opened
//   named    the values that a sentence on another window has named, by field
//   others   those sentences
function ClientRow({ client, settings, categories, api, drafts, onChanged }) {
  const { call } = api
  const c = client
  const form = clientForm(c.slug), draft = drafts.get(form)
  const editing = !!draft
  const { text: f, opened, named, others, sending } = draft || {}
  const [confirm, setConfirm] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState('')
  const busy = !!sending || removing
  // What the last change of this client warned about, until the next action of this row (contract 12.175).
  const note = drafts.notes.get(form.of)
  const forget = () => drafts.notes.drop(form.of)
  const noted = note ? h('div', { role: 'status', style: S.quiet }, note) : null
  const focus = useQuestionFocus(editing ? 'edit' : confirm ? 'remove' : '')
  const set = key => value => drafts.keep(form, { text: { ...f, [key]: value } })
  // The values of the registry that the page has shown. A value that no sentence named is not shown, so it is not here.
  const seen = { ...opened, ...named }
  // A named field is compared with the named value: then the operator can write the value of before over it again.
  const changed = editing ? CLIENT_FIELDS.filter(([key]) => f[key].trim() !== seen[key].trim()) : []
  const problem = changed.length ? clientProblem(f) : null
  const problemOf = key => (problem && problem.field === key ? problem.text : '')
  function edit() {
    const values = clientValues(c)
    forget()
    setError('')
    drafts.keep(form, { text: values, opened: values, named: {}, others: [] })
  }
  // Another window can have changed the client since the form opened. So the page reads it first, sends only the changed
  // fields, and sends nothing while a changed field has a value that the operator has not seen (contract 12.101).
  async function save() {
    forget()
    drafts.keep(form, { others: [] })
    const done = await drafts.send(form, QUICK_MS, async () => {
      const data = await call('GET', '/clients/full', undefined, QUICK_MS)
      const why = drafts.refusal(form)
      if (why) throw new PageError(why)
      const list = (data && data.clients) || []
      const found = list.find(x => x.slug === c.slug)
      const current = found && clientValues(found)
      const moved = current ? changed.filter(([key]) => current[key] !== seen[key]) : []
      if (moved.length) {
        api.sources.edit('clients', () => list)
        drafts.keep(form, {
          named: { ...named, ...Object.fromEntries(moved.map(([key]) => [key, current[key]])) },
          others: moved.map(([key, label]) => 'Another window changed ' + label + ' to ' + (current[key] || 'no value') + '.')
        })
        return false
      }
      const body = Object.fromEntries(changed.map(([key]) => [key, f[key].trim() || null]))
      const answer = await call('PATCH', '/clients/' + encodeURIComponent(c.slug), body, QUICK_MS)
      // A new name writes the topics of the channels, and that can end with warnings. The note is stored here, so a
      // page that comes later shows it, too.
      const warned = (answer?.warnings || []).map(text => ' Warning: ' + text).join('')
      if (warned) drafts.notes.set(form.of, 'Client changed.' + warned)
    })
    if (done) onChanged()
  }
  function remove() {
    setRemoving(true)
    setError('')
    call('DELETE', '/clients/' + encodeURIComponent(c.slug), undefined, QUICK_MS).then(() => {
      focus.leave(api.focusTab) // the client goes away
      setRemoving(false)
      setConfirm(false)
      onChanged()
    }, err => {
      setRemoving(false)
      setError(messageOf(err, QUICK_MS))
    })
  }
  const cell = (label, value, fallback) =>
    span(null, span(S.quiet, label + ': '), value ? span(null, value) : span(S.quiet, fallback))
  const owner = settings && settings.github && settings.github.owner
  const dir = settings && settings.dataDir
  const head = div(S.row, span(S.title, c.slug), span(S.quiet, c.projects + (c.projects === 1 ? ' project' : ' projects')))
  const row = { ref: focus.row, tabIndex: -1, style: S.line }
  if (editing) {
    return h(
      'div',
      row,
      head,
      h('div', { ref: focus.question, tabIndex: -1, style: S.fields },
        h(Field, { id: 'ifp-c-name-' + c.slug, label: 'Name', value: f.name, onChange: set('name'), problem: problemOf('name'), disabled: busy }),
        h(Field, { id: 'ifp-c-owner-' + c.slug, label: 'GitHub owner', value: f.githubOwner, onChange: set('githubOwner'), placeholder: 'settings', problem: problemOf('githubOwner'), disabled: busy }),
        h(Field, { id: 'ifp-c-category-' + c.slug, label: 'Discord category id', value: f.discordCategory, onChange: set('discordCategory'), placeholder: 'made on first use', problem: problemOf('discordCategory'), disabled: busy }),
        h(Field, { id: 'ifp-c-dir-' + c.slug, label: 'Data directory', value: f.dataDir, onChange: set('dataDir'), placeholder: 'settings', disabled: busy })),
      ...others.map(text => h('div', { key: text, role: 'status', style: S.problem }, text)),
      div(S.row, btn('Save client', save, busy || !changed.length || !!problem), sbtn('Cancel', () => { forget(); drafts.close(form) }, busy)),
      noted,
      h(ErrorBox, { text: draft.error })
    )
  }
  return h(
    'div',
    row,
    head,
    cell('name', c.name && c.name !== c.slug ? c.name : '', c.slug),
    cell('GitHub owner', c.githubOwner, owner ? 'settings: ' + owner : 'settings'),
    cell('Discord category', c.discordCategory ? categories[c.discordCategory] || c.discordCategory : '', 'made on first use'),
    cell('data directory', c.dataDir, dir ? 'settings: ' + dir : 'settings'),
    confirm
      ? h('div', { ref: focus.question, tabIndex: -1, style: S.box }, span(null, 'Remove client ' + c.slug + '? Its Discord category and projects are not touched.'), div(S.row, dbtn('Confirm remove client', remove, busy), sbtn('Cancel', () => setConfirm(false), busy)))
      : div(
          S.row,
          sbtn('Edit', edit, false, 'edit'),
          c.projects > 0 ? span(S.quiet, 'In use: remove its projects first.') : dbtn('Remove client', () => { forget(); setConfirm(true) }, busy, 'remove')
        ),
    noted,
    h(ErrorBox, { text: error })
  )
}

const EMPTY_CLIENT = { slug: '', name: '', githubOwner: '', discordCategory: '', dataDir: '' }
function ClientsPanel({ source, settings, categories, api, drafts, onChanged }) {
  const { call } = api
  const clients = source.answer ?? null
  // The form is a draft (contract 12.116). `Hide the form` keeps it: `hidden`.
  const draft = drafts.get(NEW_CLIENT_FORM)
  const { text: f = EMPTY_CLIENT, sending: busy, error: formError } = draft || {}
  const adding = !!draft && !draft.hidden
  const [tried, setTried] = useState(false)
  // The error goes away only with a new request or a changed text, not with `Hide the form`.
  const set = key => value => drafts.keep(NEW_CLIENT_FORM, { text: { ...f, [key]: value }, error: '' })
  const problem = f.slug || tried ? clientProblem(f) : null
  const problemOf = key => (problem && problem.field === key ? problem.text : '')
  async function add() {
    if (clientProblem(f)) {
      setTried(true)
      return
    }
    const body = { slug: f.slug }
    if (f.name.trim()) body.name = f.name.trim()
    if (f.githubOwner.trim()) body.githubOwner = f.githubOwner.trim()
    if (f.discordCategory.trim()) body.discordCategory = f.discordCategory.trim()
    if (f.dataDir.trim()) body.dataDir = f.dataDir.trim()
    if (!await drafts.send(NEW_CLIENT_FORM, QUICK_MS, () => call('POST', '/clients', body, QUICK_MS))) return
    setTried(false)
    onChanged()
  }
  return div(
    S.box,
    div(S.row, span(S.title, 'Clients'), btn(adding ? 'Hide the form' : 'Add client', () => { drafts.keep(NEW_CLIENT_FORM, { hidden: adding }); setTried(false) })),
    h(SourceState, { source, label: 'Clients' }),
    adding
      ? div(
          S.box,
          div(S.fields,
            h(Field, { id: 'ifp-nc-slug', label: 'Slug', value: f.slug, onChange: set('slug'), placeholder: 'acme', problem: problemOf('slug'), disabled: busy }),
            h(Field, { id: 'ifp-nc-name', label: 'Name (optional)', value: f.name, onChange: set('name'), problem: problemOf('name'), disabled: busy }),
            h(Field, { id: 'ifp-nc-owner', label: 'GitHub owner (optional)', value: f.githubOwner, onChange: set('githubOwner'), problem: problemOf('githubOwner'), disabled: busy }),
            h(Field, { id: 'ifp-nc-category', label: 'Discord category id (optional)', value: f.discordCategory, onChange: set('discordCategory'), problem: problemOf('discordCategory'), disabled: busy }),
            h(Field, { id: 'ifp-nc-dir', label: 'Data directory (optional)', value: f.dataDir, onChange: set('dataDir'), disabled: busy })),
          h(ErrorBox, { text: formError }),
          div(S.row, btn('Save new client', add, busy))
        )
      : null,
    clients !== null && !clients.length
      ? span(S.quiet, 'No client yet. Adding a project makes its client, or use Add client to set its GitHub owner, Discord category and data directory first.')
      : null,
    clients !== null && clients.length
      ? div(null, ...clients.map(c => h(ClientRow, { key: c.slug, client: c, settings, categories: categories || {}, api, drafts, onChanged })))
      : null
  )
}

// ---- the settings page (Settings > Plugins) --------------------------------------------------

function settingsForm(settings) {
  const s = settings || {}
  return {
    dataDir: s.dataDir || '',
    pmProfile: s.pmProfile || '',
    boardPrefix: s.boardPrefix || '',
    owner: (s.github && s.github.owner) || '',
    visibility: (s.github && s.github.visibility) || 'private',
    guildId: (s.discord && s.discord.guildId) || '',
    freeResponse: !s.discord || s.discord.freeResponse !== false,
    notifyChannel: (s.ideas && s.ideas.notifyChannel) || '',
    notifyUser: (s.ideas && s.ideas.notifyUser) || ''
  }
}

function settingsProblems(f) {
  const out = {}
  if (!f.dataDir.trim()) out.dataDir = 'Give a directory.'
  if (!PROFILE.test(f.pmProfile)) out.pmProfile = 'Profile name: lowercase letters, digits, - and _.'
  if (!PREFIX.test(f.boardPrefix)) out.boardPrefix = 'Prefix: lowercase letters, digits, - and _, at most 22 characters.'
  if (f.owner.trim() && !OWNER.test(f.owner.trim())) out.owner = 'A GitHub user or organisation name.'
  if (f.guildId.trim() && !CHANNEL.test(f.guildId.trim())) out.guildId = 'A Discord server id has 17 to 20 digits.'
  if (f.notifyChannel.trim() && !CHANNEL.test(f.notifyChannel.trim())) out.notifyChannel = 'A Discord channel id has 17 to 20 digits.'
  if (f.notifyUser.trim() && !CHANNEL.test(f.notifyUser.trim())) out.notifyUser = 'A Discord user id has 17 to 20 digits.'
  return out
}

function SettingsPage({ api }) {
  const { call } = api
  const source = useSource(api, 'settings', () => askSettings(call))
  const [form, setForm] = useState(settingsForm(null))
  const [filled, setFilled] = useState(0) // the `stamp` of the answer that the form holds
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const alive = useRef(true)
  const set = key => value => { setForm(old => ({ ...old, [key]: value })); setNote('') }

  const load = useCallback(() => {
    setError('')
    readSource(source, true)
  }, [source])
  useEffect(() => {
    alive.current = true
    load()
    return () => { alive.current = false }
  }, [load])
  // The answer that the source has now, after a read that ended well. A failed or a running read gives the form nothing.
  const good = !source.run && !source.error && source.answer !== undefined
  useEffect(() => {
    if (!good) return
    setForm(settingsForm(source.answer))
    setFilled(source.stamp)
  }, [good, source.stamp])

  // Contract 12.101: no field is judged before the form holds the settings.
  const ready = good && filled === source.stamp
  const problems = ready ? settingsProblems(form) : {}
  function save() {
    if (!ready || Object.keys(problems).length) return
    setBusy(true)
    setError('')
    setNote('')
    const body = {
      dataDir: form.dataDir.trim(),
      pmProfile: form.pmProfile,
      boardPrefix: form.boardPrefix,
      'github.owner': form.owner.trim() || null,
      'github.visibility': form.visibility,
      'discord.guildId': form.guildId.trim() || null,
      'discord.freeResponse': form.freeResponse,
      'ideas.notifyChannel': form.notifyChannel.trim() || null,
      'ideas.notifyUser': form.notifyUser.trim() || null
    }
    call('PUT', '/settings', body, QUICK_MS).then(
      data => {
        api.sources.changed('channels') // the Discord server can be another one
        api.sources.edit('settings', () => (data && data.settings) || {})
        if (!alive.current) return
        setBusy(false)
        setForm(settingsForm(data && data.settings))
        setNote('Saved. These values are kept on the host: every browser and the scripts see them.')
      },
      err => {
        if (!alive.current) return
        setBusy(false)
        setError(messageOf(err, QUICK_MS))
      }
    )
  }
  const off = busy || !ready
  return div(
    S.root,
    div(
      S.box,
      span(S.title, 'Projects: settings'),
      source.error ? h(SourceState, { source, label: 'Settings' }) : source.run ? span(S.quiet, 'Loading the settings…') : null,
      h(ErrorBox, { text: error }),
      div(S.fields,
        h(Field, { id: 'ifs-dataDir', label: 'Data directory', value: form.dataDir, onChange: set('dataDir'), problem: problems.dataDir, hint: 'Clones go to <directory>/<client>/<project>. ~ is the home folder of the host.', disabled: off }),
        h(Field, { id: 'ifs-pmProfile', label: 'PM profile', value: form.pmProfile, onChange: set('pmProfile'), problem: problems.pmProfile, hint: 'Project channels are routed to this profile.', disabled: off }),
        h(Field, { id: 'ifs-boardPrefix', label: 'Board prefix', value: form.boardPrefix, onChange: set('boardPrefix'), problem: problems.boardPrefix, hint: 'Board name: <prefix><project>.', disabled: off })),
      div(S.fields,
        h(Field, { id: 'ifs-owner', label: 'GitHub owner for new repositories', value: form.owner, onChange: set('owner'), problem: problems.owner, hint: 'Empty: the first organisation of your GitHub account, else your login.', disabled: off }),
        h(Choice, { id: 'ifs-visibility', label: 'Visibility of new repositories', value: form.visibility, onChange: set('visibility'), options: ['private', 'internal', 'public'].map(v => ({ value: v, label: v })), disabled: off }),
        h(Field, { id: 'ifs-guildId', label: 'Discord server id', value: form.guildId, onChange: set('guildId'), problem: problems.guildId, hint: 'Empty: the only server the bot is in.', disabled: off })),
      h('label', { style: S.row },
        h('input', { id: 'ifs-freeResponse', type: 'checkbox', checked: form.freeResponse, disabled: off, onChange: e => set('freeResponse')(e.target.checked) }),
        'A bound project channel answers without an @mention'),
      div(S.fields,
        h(Field, { id: 'ifs-notifyChannel', label: 'Discord channel for idea notices', value: form.notifyChannel, onChange: set('notifyChannel'), problem: problems.notifyChannel, hint: 'Where `idea notify` says that a planning room waits for you. Empty: no notice.', disabled: off }),
        h(Field, { id: 'ifs-notifyUser', label: 'Discord user to mention', value: form.notifyUser, onChange: set('notifyUser'), problem: problems.notifyUser, hint: 'Empty: the notice mentions nobody.', disabled: off })),
      div(S.row, btn('Save settings', save, off || Object.keys(problems).length > 0), sbtn('Reload', load, busy || !!source.run)),
      note ? span(S.quiet, note) : null
    )
  )
}

// ---- the page --------------------------------------------------------------------------------

// The tab and the open idea, for the life of the app page: leaving for a conversation and coming back shows the same view.
// register() starts them again (a new app page). The open project belongs to one host and profile, so it is in `api.sources.kept`.
const VIEW = { tab: null, idea: '' }
const TABS = [{ key: 'projects', label: 'Projects' }, { key: 'ideas', label: 'Ideas' }, { key: 'clients', label: 'Clients' }]

const RESTART = 'Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: this page still runs the old version.'
const RESTART_DUE = 'Restart the gateway of this machine: a plugin of issue-flow still runs the old version.'

// What the operator must know about the version in use (contract 12.68 and 12.72), from GET /version.
function noticesOf(version) {
  const update = (version && version.update) || {}
  const open = Array.isArray(update.open) ? update.open : [] // an older update.json has no `open`
  const notices = []
  if (version && version.restart === true) notices.push(RESTART)
  // An older `projects.py` gives no `restartDue` (contract 12.185).
  else if (version && version.restartDue === true) notices.push(RESTART_DUE)
  if ((update.state === 'stopped' || update.state === 'failed') && update.message) notices.push(update.message)
  if (open.length) notices.push((open.length === 1 ? '1 point needs' : open.length + ' points need') + ' a person: ' + open.join('; ') + '.')
  return notices
}

// The quiet line at the foot of the list: the version, and why a new one waits.
function footOf(version) {
  const update = (version && version.update) || {}
  return [version && version.message, update.state === 'waiting' && update.message].filter(Boolean).join(' ')
}

// The summary and the source line follow the same boards, even when a filter hides a row.
function useRemoteSources(api, projects, withDigests) {
  const [, draw] = useState(null)
  const sources = []
  for (const p of projects || []) {
    if (!p.owner || p.owner === 'local') continue
    sources.push(['Board ' + p.slug, api.sources.get(boardKey(p))])
    if (withDigests) sources.push(['PM digest ' + p.slug, api.sources.get(digestKey(p)), true])
  }
  useEffect(() => {
    const again = () => draw({})
    sources.forEach(([, source]) => source.draws.add(again))
    again()
    return () => sources.forEach(([, source]) => source.draws.delete(again))
  }, [projects, withDigests])
  return sources
}

function ProjectSources({ api, list, machines, channels, settings, backendWarning }) {
  const remote = useRemoteSources(api, list.answer, true)
  const sources = [['Projects', list], ['Machines', machines], ['Channel names', channels],
    ['Settings', settings], ...remote.filter(([, source, digest]) => !digest || source.open)]
  const failed = [], states = []
  let oldest = null, updating = false
  for (const [name, source] of sources) {
    if (source.run) {
      if (source === settings) continue
      if (source.at !== null) updating = true
      else states.push(span(S.quiet, name + ': loading…'))
    } else if (source.error) {
      failed.push([name, source])
      // `time` and not `at`: a board shows its `fetchedAt`, and its answer can come later than a newer one.
      if (source.at !== null && (!oldest || Date.parse(source.time) < Date.parse(oldest.time))) oldest = source
    }
  }
  const line = h('div', { id: 'ifp-sources', style: S.row }, ...states,
    updating ? span(S.quiet, 'Updating') : null,
    failed.length ? h('span', { role: 'status', style: S.problem }, 'No answer: ',
      failed.map(([name]) => name).join(', ') + '.') : null,
    oldest ? span(S.quiet, 'Last checked ' + localTime(oldest.time) + '.') : null,
    failed.length ? sbtn('Retry', () => failed.forEach(([, source]) => readSource(source))) : null)
  return div(S.row, line, failed.length ? h('details', { style: S.problem },
    h('summary', null, 'Reasons'),
    ...failed.map(([name, source]) => h('div', { key: name },
      name + (source === machines ? ': The list of machines could not be read. ' : ': '),
      backendWarning ? source.error.replace('\n' + OLD_BACKEND, '') : source.error))) : null)
}

// `warns`: the page shows the warning on the older backend now. It names each error of that kind already, so only then
// `Needs you` leaves them out (contract 12.116).
function WorkSummary({ api, list, machines, ideas, ideasError, retryIdeas, moves, warns, answerCard, answerIdea, tab, refreshes }) {
  const { oldBackend } = moves
  const projects = list.answer
  useRemoteSources(api, projects, false)
  const remote = (projects || []).filter(p => p.owner && p.owner !== 'local')
  useVisits(true, refreshes, forced => {
    for (const p of remote) {
      const board = api.sources.get(boardKey(p))
      board.ask = () => askBoard(api, p.slug, p.owner)
      visitSource(board, forced)
    }
  }, JSON.stringify([tab, ...remote.map(boardKey)]))
  const questions = [], running = [], waiting = new Set(), failed = new Map(), missing = new Set()
  let checkingBoards = !!list.run, leftOut = false
  function check(machine, source) {
    if (source.run) checkingBoards = true
    if (warns && source.error.includes(OLD_BACKEND)) {
      leftOut = true
      return
    }
    if (source.error && !source.run) {
      if (!failed.has(machine)) failed.set(machine, [])
      failed.get(machine).push(source)
    } else if (source.answer === undefined) waiting.add(machine)
  }
  const summary = { ...S.panel, gap: 6, overflowWrap: 'anywhere' }
  const entry = { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', alignItems: 'center', gap: 12 }
  function question(key, title, label, where, onClick) {
    questions.push(h('div', { key, style: onClick ? entry : { ...entry, gridTemplateColumns: 'minmax(0, 1fr)' } },
      div({ ...S.panel, gap: 2 }, span(S.title, label), span(S.quiet, where)),
      onClick ? h('button', { type: 'button', style: { ...S.danger, minHeight: 44, cursor: 'pointer' }, 'aria-label': 'Answer: ' + title, onClick }, 'Answer')
        : span(S.quiet, 'A move of this project runs.')))
  }
  if (!(warns && oldBackend)) check('this machine', list)
  for (const project of projects || []) {
    const { slug, owner } = project
    const remote = owner && owner !== 'local'
    const where = slug + ' on ' + (remote ? owner : 'this machine')
    let cards = project.openCards
    if (!remote && cards == null && !(warns && oldBackend)) {
      if (list.run) waiting.add('this machine')
      else failed.set('this machine', [list])
    }
    if (remote) {
      const board = api.sources.get(boardKey(project))
      if (machines.answer && !machines.answer.some(m => m.id === owner)) missing.add(owner)
      else check(owner, board)
      cards = board.answer?.cards
    }
    for (const card of cards || []) {
      if (card.status === 'running') running.push({ card, where })
      if (card.parked !== 'WILL' || card.status !== 'blocked') continue
      const title = card.title.replace(/^WILL:\s*/, '')
      const key = placeOf(project) + '\n' + card.id
      const moving = moves.viewOf(project).report?.kind === 'running'
      question(key, title, title, where, moving ? null : () => answerCard(project, key))
    }
  }
  const notices = []
  if (ideasError) notices.push(div(S.row, span(S.problem, 'The ideas could not be read. A question there can be missing here.'), sbtn('Retry', retryIdeas)))
  for (const idea of ideas || []) {
    const n = api.ideaQuestions.get(idea.slug), title = idea.name || idea.slug
    if (n === undefined) notices.push(span(S.quiet, 'Asking the idea ' + title))
    if (n === null) notices.push(div(S.row, span(S.problem, 'The idea ' + title + ' did not answer. A question there can be missing here.'), sbtn('Retry', () => api.askIdea(idea.slug))))
    if (n > 0) question('idea:' + idea.slug, title, title + ': ' + plural(n, 'question', 'questions'), 'Idea', () => answerIdea(idea.slug))
  }
  const empty = !oldBackend && !leftOut && ideas && !questions.length && !waiting.size && !failed.size && !missing.size && !notices.length && !list.error
  const needs = h('div', { id: 'ifp-needs', style: summary },
    div(S.row, span(S.title, 'Needs you (' + questions.length + ')'), empty ? span(S.quiet, 'Nothing needs you.') : null),
    ...questions, ...notices,
    ...[...waiting].map(name => h('span', { key: 'ask:' + name, style: S.quiet }, 'Asking ' + name)),
    ...[...failed].map(([name, sources]) => h('div', { key: 'fail:' + name, style: S.row },
      span(S.problem, name + ' did not answer. A question there can be missing here.'), sbtn('Retry', () => sources.forEach(s => readSource(s))))),
    ...[...missing].map(name => h('span', { key: 'missing:' + name, style: S.problem }, 'This machine cannot read ' + name + '. A question there can be missing here.')))
  const boardNotice = oldBackend || leftOut || failed.size || missing.size ? span(S.problem, 'Some boards are unavailable.')
    : checkingBoards || waiting.size ? span(S.quiet, 'Checking boards…') : null
  return div({ ...S.panel, gap: 8 }, needs, h('div', { id: 'ifp-running', style: {
    ...summary, borderTop: '1px solid var(--ui-stroke-secondary)', paddingTop: 8 } },
    div(S.row, span(S.title, 'Running (' + running.length + ')'), !running.length && !boardNotice ? span(S.quiet, 'No card runs.') : null),
    ...running.slice(0, 5).map(({ card, where }) => h('div', { key: where + ':' + card.id, style: entry },
      div(S.row, span(null, card.title), span(S.quiet, where)), span(S.quiet, cardAge(card)))),
    running.length > 5 ? span(S.quiet, (running.length - 5) + ' more') : null, boardNotice))
}

function ProjectsPage({ api }) {
  const { call } = api
  const [kept] = useState(() => api.sources.kept())
  // The tab and the open project change only here, so they never contradict each other (contract 12.116): an open project shows on
  // the tab `Projects`, and another tab closes it. A request can end after another page took the place of this one. Then it changes
  // neither of the two.
  const viewOf = (tab, project) => {
    VIEW.tab = project ? 'projects' : tab
    kept.project = project
    return { tab: VIEW.tab || 'projects', selection: project }
  }
  const [{ tab, selection }, setView] = useState(() => viewOf(VIEW.tab, kept.project))
  const alive = useRef(true)
  const changeView = (tab, project) => { if (alive.current) setView(viewOf(tab, project)) }
  const setTab = key => changeView(key, key === 'projects' ? kept.project : null)
  const choose = project => changeView(project ? 'projects' : VIEW.tab, project)
  const [openSlug, setOpenSlug] = useState(VIEW.idea) // the idea of the idea view; '' is the list
  const [ideasStamp, setIdeasStamp] = useState(0) // the list's Refresh: each row reads its state again
  const [openMode, setOpenMode] = useState('') // 'remove': the idea view opens with the remove box open (the list row's Remove)
  const openIdea = (slug, mode) => { VIEW.idea = slug; setOpenMode(mode || ''); setOpenSlug(slug) }
  const [pendingProject, waitForProject] = useState(null)
  const [refreshes, setRefreshes] = useState(0) // counts the clicks on Refresh of the Projects tab
  const list = useSource(api, 'list', kept => askList(call, kept))
  const machines = useSource(api, 'machines', () => askMachines(call))
  const channels = useSource(api, 'channels', () => askChannels(call))
  const clientList = useSource(api, 'clients', () => askClients(call))
  const settingsSource = useSource(api, 'settings', () => askSettings(call))
  const projects = list.answer === undefined ? null : list.answer
  const [missingProject, reportMissing] = useState('')
  const current = selection && projects?.find(p => isSameProject(p, selection))
  useEffect(() => {
    if (!selection || !projects) return
    if (current) {
      // From now on the page knows the `key`, also when the clone goes away later.
      if (current.key && current.key !== selection.key) choose({ ...selection, key: current.key })
      return
    }
    reportMissing(selection.slug)
    api.focusTab()
    choose(null)
    aim(null)
    scroller.current.scrollTop = 0
  }, [selection, projects, current])
  // The notice speaks about the list, so it goes away when the list has a project with this slug again (contract 12.116).
  useEffect(() => {
    if (missingProject && projects?.some(p => p.slug === missingProject)) reportMissing('')
  }, [missingProject, projects])
  const heading = useRef(null), row = useRef(null), previous = useRef(null)
  const scroller = useRef(null)
  const returned = previous.current?.project
  const navigation = { current, row, list, isReturn: project => !!returned && isSameProject(returned, project), open(project) {
    waitForProject(null)
    // `visit`: one opening. The `key` can change during it.
    choose({ slug: project.slug, key: project.key, scroll: scroller.current.scrollTop, visit: {} })
  } }
  // The write can add a project. Take its key from the new registry, not the old list.
  function showProject(slug) {
    setTab('projects')
    waitForProject({ slug, stamp: list.stamp })
    load()
  }
  useEffect(() => {
    if (!pendingProject || list.stamp === pendingProject.stamp) return
    waitForProject(null)
    const project = projects.find(p => p.slug === pendingProject.slug)
    if (tab !== 'projects') return
    if (project) navigation.open(project)
    else reportMissing(pendingProject.slug)
  }, [list.stamp, pendingProject])
  function backToProjects() {
    aim(null)
    previous.current = { project: current, scroll: selection.scroll }
    choose(null)
  }
  useEffect(() => {
    if (current) {
      // The answer field can already have focus when the card text is in the draft.
      if (target) return
      scroller.current.scrollTop = 0
      heading.current?.focus({ preventScroll: true })
    } else if (previous.current) {
      scroller.current.scrollTop = previous.current.scroll
      row.current?.focus({ preventScroll: true })
      row.current?.scrollIntoView({ block: 'nearest' })
      previous.current = null
    }
  }, [current && selection.visit])
  // A late list must not change a tab the operator chose.
  useEffect(() => {
    if (!VIEW.tab && projects) setTab(projects.length ? 'projects' : 'ideas')
  }, [projects])
  const loading = !!list.run
  const clients = clientList.answer ?? null
  const settings = settingsSource.answer ?? null
  const [version, setVersion] = useState(null) // GET /version, or null
  const [adding, setAdding] = useState(false)
  // { slug, key, addedAt, list, stamp, fresh, gateway, warnings, handedOver }: the last add, until `Close`, the next add, or a list without its
  // project (contract 12.132). Its page can be closed when it ends. `list` and `stamp`: the source and its count at the end of the
  // add. The answer of that moment can be older than the add. Each later one is newer, because a write starts a new read.
  const addedBox = useBySlug(kept.added), lastAdd = addedBox.get('last')
  const addedRow = lastAdd && projects?.find(p => isSameEntry(lastAdd, p))
  const isAddGone = !!lastAdd && !!projects && !addedRow && (lastAdd.list !== list || lastAdd.stamp !== list.stamp)
  const added = isAddGone ? null : lastAdd
  useEffect(() => {
    if (addedBox.get('last') !== lastAdd) return // a new add ended after this drawing
    if (isAddGone) addedBox.clear()
    // As a draft, it keeps the first `key` that a list gives (contract 12.116).
    else if (addedRow?.key && !lastAdd.key) addedBox.set('last', { ...lastAdd, key: addedRow.key })
  }, [lastAdd, isAddGone, addedRow])
  const [ideas, setIdeas] = useState(null) // GET /ideas: null until it has answered
  const [ideasError, setIdeasError] = useState('')
  const [ideasLoading, setIdeasLoading] = useState(true)
  const [planning, setPlanning] = useState(false) // the "Plan an idea with the team" form is open
  const [planned, setPlanned] = useState(null) // { name, room } after a success
  const ideasGeneration = useRef(0)
  const channelInfo = channels.answer || channelInfoOf(null)
  const generation = useRef(0)

  // The ideas of the registry (no room state: each row asks for its own). Reloaded by Refresh, after an add and after a remove.
  // `summary`: `Needs you` reads each idea again. A newer read of the list can take the place of the one that was asked for it, so
  // `askEach` waits for the next list. After each other list, only an idea without a count is asked (contract 12.116).
  const askEach = useRef(false)
  const loadIdeas = useCallback((summary = false) => {
    const mine = ++ideasGeneration.current
    const current = () => alive.current && mine === ideasGeneration.current
    if (summary) askEach.current = true
    setIdeasLoading(true)
    call('GET', '/ideas', undefined, QUICK_MS).then(
      data => {
        if (!current()) return
        const entries = Array.isArray(data && data.ideas) ? data.ideas : []
        const each = askEach.current
        askEach.current = false
        entries.forEach(noteListed)
        // The visible Ideas list already asks for every row.
        if (!api.ideaListVisible) entries.filter(i => each || api.ideaQuestions.get(i.slug) === undefined).forEach(i => api.askIdea(i.slug))
        setIdeas(entries)
        setIdeasError('')
        setIdeasLoading(false)
      },
      err => {
        if (!current()) return
        setIdeasError('Ideas: ' + messageOf(err, QUICK_MS))
        setIdeasLoading(false)
      }
    )
  }, [call, api])

  // The parts of the page that a tab change reads nothing of.
  const loadRest = useCallback((summary = false) => {
    const mine = ++generation.current
    const current = () => alive.current && mine === generation.current
    // Each failure is shown beside its own part.
    readSource(clientList, true)
    readSource(settingsSource, true)
    loadIdeas(summary)
    // Once for each load, never in a loop. An older backend answers 404: then the page shows nothing (contract 12.68).
    call('GET', '/version', undefined, QUICK_MS).then(
      data => { if (current()) setVersion(data) },
      () => { if (current()) setVersion(null) }
    )
  }, [call, loadIdeas])
  // After a write: a read of the list from before it does not count any more.
  const load = useCallback(() => {
    api.sources.changed('list')
    loadRest()
  }, [api, loadRest])

  // No source waits for another one. The first read does not wait for the tab either.
  const visitAll = forced => [list, machines, channels].forEach(source => visitSource(source, forced))
  useEffect(() => {
    alive.current = true
    visitAll(false)
    loadRest(true)
    return () => { alive.current = false }
  }, [loadRest])
  useVisits(tab === 'projects', refreshes, visitAll)

  // The moves read and change the owner that the page shows. A registry that can be older than a move is read once more.
  const shownRows = useRef(new Map())
  shownRows.current = new Map((projects || []).map(p => [p.slug, p]))
  const doubted = useRef(false)
  const moves = useMoves(api, load, alive, {
    owner: slug => { const row = shownRows.current.get(slug); return row && (row.owner || 'local') },
    key: slug => shownRows.current.get(slug)?.key,
    name: (slug, owner) => api.sources.edit('list', old => old.map(p => p.slug === slug ? { ...p, owner } : p)),
    again: () => { if (list.run) doubted.current = true; else load() }
  }, machines.answer, kept)
  useEffect(() => moves.checkNamed(list))
  // `list` and not `shownRows`: a request can ask after its page is gone, and only the source has the newest list then.
  const drafts = useDrafts(api, kept, list)
  const ideaQuestions = api.ideaQuestions = useBySlug()
  const checkedIdeas = useRef(new Map()).current
  // A read in `pending` is { answer, start }. `start` is null when the read has begun.
  const queue = useRef({ pending: new Map(), waiting: [], running: 0 }).current
  api.ideaWrites = useRef(new Map()).current // slug -> { ended, done }: how many writes have ended, and how many of them well
  const startNext = () => { if (queue.running < 3) queue.waiting.shift()?.start() }
  // The identity of each idea (contract 12.116): slug -> `ideaOf` of the newest state that the page has read. Only the next two
  // functions change it. Another window can give the slug to a new idea, and then the list and the state differ until the page has
  // read the older one of them again. A form shows and sends only for the idea that stands here.
  api.ideaIds = useRef(new Map()).current
  const listedIds = useRef(new Map()).current // slug -> `ideaOf` of the entry of the newest list
  function noteState(slug, data) {
    const listed = listedIds.get(slug)
    const id = data?.idea ? ideaOf(data.idea) : listed // an older backend can give no entry
    api.ideaIds.set(slug, id)
    if (listed !== undefined && listed !== id) loadIdeas()
  }
  function noteListed(entry) {
    const { slug } = entry, id = ideaOf(entry), known = api.ideaIds.get(slug)
    // The same entry as before is older than the state, so only a new one makes the state old.
    const isNew = listedIds.get(slug) !== id
    listedIds.set(slug, id)
    if (!isNew || known === undefined || known === id) return
    api.ideaIds.delete(slug)
    readAgain(slug)
  }
  // The one read of the state of an idea. Its answer gives the number of questions, whoever asked. `counted`: one of the three.
  function newRead(slug, counted) {
    const read = {}
    read.answer = new Promise((resolve, reject) => {
      read.start = () => {
        read.start = null
        if (counted) queue.running++
        call('GET', '/ideas/' + encodeURIComponent(slug), undefined, LOOKUP_MS).then(resolve, reject)
      }
    })
    queue.pending.set(slug, read)
    function finish(count) {
      if (counted) queue.running--
      const counts = queue.pending.get(slug) === read // a write can have put a newer read in its place
      if (counts) queue.pending.delete(slug)
      if (!alive.current) return
      if (counts) {
        if (count === null) checkedIdeas.delete(slug)
        else checkedIdeas.set(slug, now())
        ideaQuestions.set(slug, count)
      }
      if (counted) startNext()
    }
    read.answer.then(data => {
      if (alive.current && queue.pending.get(slug) === read) noteState(slug, data)
      finish(questionCount(data))
    }, () => finish(null))
    return read
  }
  // For `Needs you`. `atOnce`: do not wait for the other reads.
  api.askIdea = (slug, atOnce = false) => {
    if (queue.pending.has(slug)) return
    ideaQuestions.drop(slug)
    const read = newRead(slug, true)
    if (atOnce) return read.start()
    queue.waiting.push(read)
    startNext()
  }
  // For a row or the view of an idea: the read that runs or waits already, or a new one at once.
  api.readIdea = slug => {
    const pending = queue.pending.get(slug)
    if (pending) return pending.answer
    const read = newRead(slug, false)
    read.start()
    return read.answer
  }
  // A read that began before now does not count, and a new one starts at once. One that still waits for its turn is new enough.
  function readAgain(slug) {
    const read = queue.pending.get(slug)
    if (read?.start) {
      queue.waiting = queue.waiting.filter(other => other !== read)
      return read.start()
    }
    queue.pending.delete(slug)
    api.askIdea(slug, true)
  }
  // A write ended, well or not, so the page reads the idea again (contract 12.100), also when no part of the page shows it
  // (contract 12.116). The window can show another host now, without this idea.
  api.ideaWritten = (slug, well) => {
    const { ended = 0, done = 0 } = api.ideaWrites.get(slug) || {}
    api.ideaWrites.set(slug, { ended: ended + 1, done: done + (well ? 1 : 0) })
    if (alive.current && (queue.pending.has(slug) || (ideas || []).some(i => i.slug === slug))) readAgain(slug)
  }
  // `POST /ideas` ended well. Only a page that is open and still shows the form opens the view of the new idea. Else the idea only
  // comes into the list. A page that was closed does nothing: the next one reads the list itself.
  api.ideaStarted = (result, body) => {
    if (!alive.current) return
    const formIsOpen = planning && !openSlug, formShows = formIsOpen && tab === 'ideas'
    if (formIsOpen) setPlanning(false)
    const idea = (result && result.idea) || {}
    if (body.interview) {
      // The entry is in the answer; the list reloads beside it.
      if (idea.slug) setIdeas(old => [...(old || []).filter(i => i.slug !== idea.slug), idea])
      if (formShows) openIdea(idea.slug || body.slug)
    } else {
      const opened = result && typeof result.open === 'string' && result.open.startsWith(OPEN_PREFIX) ? result.open.slice(OPEN_PREFIX.length) : (result && result.open) || roomNameOf({ client: body.client, name: body.name || body.slug, slug: body.slug }, clients)
      setPlanned({ name: idea.name || body.name || body.slug, room: opened })
    }
    loadIdeas()
  }
  api.ideaRemoved = slug => {
    if (openSlug === slug) openIdea('')
    setIdeas(old => (old ? old.filter(i => i.slug !== slug) : old))
    ideaQuestions.drop(slug) // a new idea can get the slug
    loadIdeas()
  }
  // `POST /projects` ended well. The project opens only in a page that still shows the form, and never over another project
  // (contract 12.116 and 12.119). The operator can have opened that one meanwhile, and only `kept` knows it here.
  api.projectAdded = slug => {
    if (alive.current) {
      setAdding(false)
      if (adding && !kept.project) showProject(slug)
      else load()
    } else api.sources.changed('list') // the next page reads it
    api.sources.changed('channels') // the form can make a channel
  }
  const [target, aim] = useState(null)
  drafts.target = target
  drafts.aim = aim
  function answerCard(project, key) {
    const from = tablist.current?.ownerDocument?.activeElement // `Answer`, in a browser that gives the focus to a clicked button
    navigation.open(project)
    setTab('projects')
    aim({ key, from })
  }
  function answerIdea(slug) {
    setPlanning(false)
    openIdea(slug)
    setTab('ideas')
  }
  useEffect(() => { if (tab !== 'projects') aim(null) }, [tab])
  // `Answer sent to <owner>.` stands until the next visit, also when its row comes back before that.
  useVisits(tab === 'projects', refreshes, () => drafts.answered.clear())
  // An older backend is named once: a source that never had an answer shows its whole error at the top already.
  const saysOldBackend = [list, channels].some(s => s.at === null && !s.run && s.error.includes(OLD_BACKEND))
  const backendWarning = moves.oldBackend || saysOldBackend // stands on the tab `Projects`
  useEffect(() => {
    if (!list.stamp) return
    if (!doubted.current) {
      moves.checkOwners(projects)
      return
    }
    doubted.current = false
    load()
  }, [list.stamp])
  // The owners need the list of machines, so they are asked when its read has ended, well or not (contract 12.92).
  const askedOwners = useRef(refreshes)
  useEffect(() => {
    if (tab !== 'projects' || machines.run) return
    const forced = askedOwners.current !== refreshes
    askedOwners.current = refreshes
    moves.askAll(forced)
  }, [tab, machines.ended, refreshes])
  const groups = new Map() // a client can have the name of a member of every object, for example `constructor`
  ;(projects || []).forEach(p => {
    groups.set(p.client, [...(groups.get(p.client) || []), p])
  })
  const names = [...groups.keys()].sort()
  const pmProfile = (settings && settings.pmProfile) || 'if-pm'

  // The idea view of an idea that is not in the list (any more) gives way to the list, once the list has been read.
  const openEntry = openSlug && ideas ? ideas.find(i => i.slug === openSlug) : null
  const lostIdea = !!openSlug && !openEntry && !ideasLoading
  useEffect(() => {
    if (lostIdea) openIdea('')
  }, [lostIdea])
  const ideasActive = tab === 'ideas'
  api.ideaListVisible = ideasActive && !openSlug
  useEffect(() => {
    if (api.ideaListVisible || ideasLoading) return
    for (const idea of ideas || []) {
      if (!isRecent(checkedIdeas.get(idea.slug))) api.askIdea(idea.slug)
    }
  }, [tab])
  // One tab stop, and the arrow keys with `Home` and `End` change the tab (contract 12.101).
  const tablist = useRef(null)
  const tabNode = key => tablist.current && tablist.current.querySelector('[id="ifp-tab-' + key + '"]')
  api.focusTab = () => { const node = tabNode(VIEW.tab); if (node) node.focus() }
  function onTabKey(event) {
    if (event.altKey || event.ctrlKey || event.metaKey) return
    const at = TABS.findIndex(t => t.key === tab)
    const to = event.key === 'ArrowLeft' ? at - 1 : event.key === 'ArrowRight' ? at + 1 : event.key === 'Home' ? 0 : event.key === 'End' ? TABS.length - 1 : null
    if (to === null) return
    event.preventDefault()
    const next = TABS[(to + TABS.length) % TABS.length].key
    setTab(next)
    const node = tabNode(next)
    if (node) node.focus()
  }
  const panel = (key, ...kids) => h('div', { key, id: 'ifp-panel-' + key, role: 'tabpanel', 'aria-labelledby': 'ifp-tab-' + key, style: tab === key ? S.panel : { ...S.panel, display: 'none' } }, ...kids)

  const refreshProjects = sbtn('Refresh', () => {
    moves.clearNotices()
    setRefreshes(n => n + 1)
    loadRest(true)
  }, loading)
  return h('div', { style: S.root, ref: scroller, className: 'ifp-page' },
    h('style', { style: { display: 'none' } }, `
      .ifp-page button:focus-visible { outline: 2px solid var(--ui-accent); outline-offset: 2px; }
      .ifp-project { grid-template: "name machine counts questions" auto / 1fr 1fr 1.5fr 8em; }
      .ifp-project > :first-child { grid-area: name; }
      .ifp-project > :nth-child(2) { grid-area: machine; }
      .ifp-project > :nth-child(3) { grid-area: counts; }
      @media (max-width: 760px) {
        .ifp-page button { min-height: 44px; }
        .ifp-project { grid-template: "name questions" auto "machine machine" auto "counts counts" auto / 1fr auto; }
      }`),
    h(
      'div',
      { ref: tablist, role: 'tablist', 'aria-label': 'Projects', style: current ? { display: 'none' } : S.tabs },
      ...TABS.map(t =>
        h('button', { key: t.key, id: 'ifp-tab-' + t.key, type: 'button', role: 'tab', 'aria-selected': tab === t.key, 'aria-controls': 'ifp-panel-' + t.key, tabIndex: tab === t.key ? 0 : -1, style: tab === t.key ? S.tabOn : S.tab, onClick: () => setTab(t.key), onKeyDown: onTabKey }, t.label)
      )
    ),
    div(current ? { display: 'none' } : null, h(WorkSummary, { api, list, machines, ideas, ideasError, retryIdeas: () => loadIdeas(true), moves, warns: backendWarning && tab === 'projects', answerCard, answerIdea, tab, refreshes })),
    // The panels stay mounted (the ones that are not shown are hidden), so a tab change keeps what was typed.
    // The state reads of the ideas run only while the Ideas tab shows (`active`), and the Projects tab reads its old sources again.
    panel(
      'ideas',
      openEntry
        ? h(IdeaView, {
            key: openEntry.slug, idea: openEntry, clients: clients || [], channelNames: channelInfo.names, api, drafts, active: ideasActive, startMode: openMode,
            onBack: () => openIdea(''),
            onProject: showProject
          })
        : openSlug && ideasLoading
          ? span(S.quiet, 'Loading the idea…')
          : h(IdeasList, {
              ideas, error: ideasError, loading: ideasLoading, clients: clients || [], settings, formOpen: planning, api, drafts, active: ideasActive, stamp: ideasStamp,
              notice: planned
                ? div(
                    S.box,
                    div(S.row, span(S.title, 'The team has started on the idea ' + planned.name + '.'), sbtn('Close', () => setPlanned(null))),
                    span(null, 'Open Bots in the sidebar and choose the room ' + planned.room + ' to answer its questions.')
                  )
                : null,
              onPlan: () => setPlanning(!planning),
              onRefresh: () => { setIdeasStamp(n => n + 1); loadIdeas() },
              onCloseForm: () => setPlanning(false),
              onOpen: (slug, mode) => { setPlanning(false); openIdea(slug, mode) }
            })
    ),
    panel(
      'projects',
      current ? div(S.panel,
        div({ ...S.row, justifyContent: 'space-between' },
          h('button', { type: 'button', style: { ...S.plain, minHeight: 44 }, onClick: backToProjects }, 'Back to projects'),
          refreshProjects),
        h('h2', { ref: heading, tabIndex: -1, style: { ...S.title, fontSize: '1.4em', margin: 0, overflowWrap: 'anywhere' } }, current.slug)) : null,
      div(
        current ? { display: 'none' } : { ...S.panel, gap: 8 },
        h(ProjectSources, { api, list, machines, channels, settings: settingsSource, backendWarning }),
        div(S.row,
          refreshProjects,
          !adding && projects?.length === 0 ? btn('Add project', () => setAdding(true))
            : sbtn(adding ? 'Hide the form' : 'Add project', () => setAdding(!adding))
        ),
        backendWarning ? h(ErrorBox, { text: OLD_BACKEND }) : null
      ),
      ...(current ? [] : noticesOf(version)).map(notice => h('div', { key: notice, role: 'status', style: S.box }, notice)),
      !current && missingProject ? h('div', { role: 'status', style: S.row },
        `Project ${missingProject} is not in the registry any more.`, sbtn('Close', () => reportMissing(''))) : null,
      added && (!current || current === addedRow)
        ? div(
            S.box,
            div(S.row, span(S.title, 'Project ' + added.slug + ' was added.'), sbtn('Close', addedBox.clear)),
            added.handedOver ? h('div', { 'data-ifp-handed-over': true }, handedOverText(added.handedOver, channelInfo.names)) : null,
            added.gateway ? span(S.quiet, 'A new Discord route applies after the gateway is restarted (' + added.gateway + ').') : null,
            added.warnings.map((w, i) => h('div', { key: i, style: S.quiet }, w))
          )
        : null,
      adding
        ? h('div', { key: 'add', style: current ? { display: 'none' } : null }, h(AddForm, {
            api, drafts, added: addedBox, clients: clients || [], settings, onCancel: () => { drafts.close(NEW_PROJECT_FORM); setAdding(false) }
          }))
        : null,
      projects !== null && !names.length
        ? span(S.quiet, 'No project yet. Use Add project: choose a client, name the project, and say where its code comes from.')
        : null,
      // An open form of a project that is not in the registry any more has no row. Another project can have the slug now.
      ...(projects && !current ? drafts.ofProjects().filter(d => canBeGone(d) && !projects.some(p => isOf(d, p))) : []).map(draft =>
        h('div', { key: 'gone:' + draftKey(draft), style: S.box }, span(S.quiet, draft.slug),
          h(GoneCard, { draft, another: projects.some(p => p.slug === draft.slug), close: () => drafts.close(draft) }))),
      ...(current ? [] : drafts.removed.all()).map(({ slug, text }) => h('div', { key: 'removed:' + slug, style: S.row },
        h('div', { role: 'status', style: S.quiet }, text), sbtn('Close', () => drafts.removed.drop(slug)))),
      ...names.map(client => h(ClientProjects, { key: client, client, navigation, projects: groups.get(client), loading: loading && list.at === null, channelNames: channelInfo.names, api, pmProfile,
        active: tab === 'projects', stamp: refreshes, moves, drafts, freshProject: added?.fresh ? addedRow : null, onChanged: load })),
      ...moves.answers.filter(r => !current && !r.ok && !r.unasked).map(r => h('div', { key: r.machine, style: S.quiet },
        `${r.machine} did not answer, so the page cannot say whether it has the same projects.`)),
      !current && footOf(version) ? span(S.quiet, footOf(version)) : null
    ),
    panel(
      'clients',
      h(ClientsPanel, { source: clientList, settings, categories: channelInfo.categories, api, drafts, onChanged: load }),
      span(S.quiet, 'The defaults for new projects (data directory, GitHub owner, PM profile, Discord) are in Settings > Plugins > Projects.')
    )
  )
}

// `host.state` is there for the life of the app or not at all, so each drawing calls the same hooks.
const useHostState = name => (host && host.state && host.state[name] ? useValue(host.state[name]) : undefined)

// The kept answers are those of the host and profile that the window is connected to. Another one gets a new page. The result
// is the name of that place.
function usePlace(api) {
  const connection = useHostState('connectionId'), profile = useHostState('gatewayProfile'), socket = useHostState('gateway')
  const last = useRef(api.sources.place())
  // Without an open connection the app can name no host. That is a pause, and not another host.
  if (socket === undefined || socket === 'open' || last.current === null) last.current = placeName(connection, profile)
  api.sources.enter(last.current)
  return last.current
}

function Page({ api }) {
  const place = usePlace(api)
  return h(ProjectsPage, { key: place, api })
}

// The settings page keeps its answer in the same place (contract 12.101).
function Settings({ api }) {
  const place = usePlace(api)
  return h(SettingsPage, { key: place, api })
}

export default {
  id: ID,
  name: 'Projects',
  register(ctx) {
    VIEW.tab = null
    VIEW.idea = ''
    // Every request goes through here. A throw or a rejection ends as a rejected promise that the
    // page turns into text; nothing leaves the plugin as an exception.
    const viaRest = (method, path, body, timeoutMs) => {
      try {
        const options = { method, timeoutMs }
        if (body !== undefined) options.body = body
        return Promise.resolve(ctx.rest(path, options))
      } catch (error) {
        return Promise.reject(error)
      }
    }
    // The same routes over plugin JSON-RPC (contract 12.15). host.request uses the window's own gateway socket, so
    // the answer comes from the agent Hermes was started for, whichever chat is in focus. The backend runs the
    // route in a thread and answers each RPC within 20 s: `done: false` means "ask again with the job".
    let rpc = !!(host && typeof host.request === 'function')
    const noSuchMethod = error => (error && error.code === -32601) || /unknown method|method not found|-32601/i.test(String((error && error.message) || error || ''))
    const viaRpc = async (method, path, body, timeoutMs) => {
      const deadline = now() + (timeoutMs || 30 * 1000)
      const first = { method, path }
      const from = appPlace() ?? api.sources.place()
      if (body !== undefined) first.body = body
      let answer
      try {
        answer = await host.request(RPC_CALL, first, RPC_MS)
      } catch (error) {
        if (!noSuchMethod(error)) throw error
        // The write goes out a second time, and the window can show another host since the first time (contract 12.119).
        const away = method !== 'GET' && from !== null && api.sources.refusal(from)
        if (away) throw new PageError(away)
        rpc = false // an older backend, or one that is switched off: nothing ran, so the HTTP route is asked
        return viaRest(method, path, body, timeoutMs)
      }
      // The last `wait` ended with a change of the host. One more goes out when the connection is open, also when the time is
      // over then (contract 12.144).
      let cut = false
      while (answer && answer.done === false && typeof answer.job === 'string') {
        if (cut || !isShown(from)) {
          // Another host does not know the job. The answer can be there after the return, also when the time is over then.
          await shownAgain(from)
          if (!isShown(from)) continue
        } else if (now() > deadline) {
          const late = new Error('aborted: no answer in time')
          late.name = 'AbortError'
          throw late
        }
        cut = false
        const watch = watchPlace(from)
        try {
          answer = await host.request(RPC_WAIT, { job: answer.job }, RPC_MS)
        } catch (error) {
          // A change of the host has ended this request, and not the job. The window can show the first host again.
          if (!watch.left() && isShown(from)) throw error
          cut = true
        } finally {
          watch.stop()
        }
      }
      if (!answer || answer.done !== true || typeof answer.status !== 'number') {
        // `unread`: this is no answer of the route, so nobody knows what the route did.
        throw Object.assign(new Error('502: ' + JSON.stringify({ detail: 'the backend gave an answer this page cannot read' })), { unread: true })
      }
      if (answer.status >= 400) throw new Error(answer.status + ': ' + JSON.stringify(answer.body === undefined ? null : answer.body))
      return answer.body
    }
    const call = (method, path, body, timeoutMs) => {
      const answer = rpc ? viaRpc(method, path, body, timeoutMs) : viaRest(method, path, body, timeoutMs)
      // Each write below an idea. Its remove has another path, and a dry run writes nothing. The view that sent it can be closed
      // before the write ends.
      const slug = method !== 'GET' && !body?.dryRun && /^\/ideas\/([^/]+)\//.exec(path)?.[1]
      if (!slug) return answer
      const ended = well => api.ideaWritten(decodeURIComponent(slug), well)
      return answer.then(result => { ended(true); return result }, error => { ended(false); throw error })
    }
    const copy = text => {
      try {
        return Promise.resolve(ctx.os.writeClipboard(text)).then(ok => !!ok, () => false)
      } catch (error) {
        return Promise.resolve(false)
      }
    }
    const canOpenChat = !!(host && typeof host.newChat === 'function' && host.composer && typeof host.composer.setDraft === 'function')
    // host.newChat(profile) gives a fresh chat draft; host.composer.setDraft('new', text) fills the draft that
    // has no session yet. Both are in the SDK reference; the answer says whether the text was placed.
    const openChat = async (text, profile) => {
      if (!canOpenChat) return { ok: false, message: 'This version of the app cannot open a chat from a plugin. Copy the text instead.' }
      try {
        await host.newChat(profile)
        for (let attempt = 0; attempt < 3; attempt++) {
          if (await host.composer.setDraft('new', text)) return { ok: true, message: 'The text is in the input of a new chat (profile ' + profile + '). Read it, then send it.' }
          await new Promise(resolve => ctx.setTimeout(resolve, 300))
        }
        return { ok: false, message: 'The new chat did not take the text. Copy it instead.' }
      } catch (error) {
        return { ok: false, message: 'Could not open a chat: ' + messageOf(error) }
      }
    }
    // The PM conversation (contract 11.8). host.openSession(id, { profile }) takes a stored session id (SDK reference,
    // Host API); host.composer.setDraft(id, text) takes a stored or runtime id and answers false while no mounted surface
    // owns that session, which is the case just after the session was opened: so it is asked again a few times. When it
    // never answers true, the text goes to the clipboard and a toast and the note say so (the page may be gone: the
    // conversation replaces it). Nothing is ever sent.
    const toast = (kind, message) => {
      try {
        if (host && typeof host.notify === 'function') host.notify({ kind, message })
      } catch (error) {
        /* the note in the page still says it */
      }
    }
    const openPm = async (session, text) => {
      const hasText = typeof text === 'string' && text !== ''
      const fallback = async why => {
        const copied = await copy(text)
        const message = why + (copied ? ' The text is copied: paste it into the message box and send it.' : ' The text could not be copied either: select it on the page and copy it by hand.')
        toast('warning', message)
        return { ok: false, message }
      }
      if (!host || typeof host.openSession !== 'function') {
        const why = 'This version of the app cannot open a conversation from a plugin.'
        if (hasText) return fallback(why)
        toast('warning', why)
        return { ok: false, message: why }
      }
      try {
        await host.openSession(session.id, { profile: session.profile })
      } catch (error) {
        const why = 'Could not open the PM conversation: ' + messageOf(error) + '.'
        if (hasText) return fallback(why)
        toast('warning', why)
        return { ok: false, message: why }
      }
      if (!hasText) return { ok: true, message: 'The PM conversation is open.' }
      try {
        if (host.composer && typeof host.composer.setDraft === 'function') {
          for (let attempt = 0; attempt < DRAFT_TRIES; attempt++) {
            if (await host.composer.setDraft(session.id, text)) return { ok: true, message: 'The text is in the message box of the PM conversation. Read it, then send it.' }
            await new Promise(resolve => ctx.setTimeout(resolve, DRAFT_WAIT_MS))
          }
        }
      } catch (error) {
        /* the same as a draft that was not taken */
      }
      return fallback('The message box of the PM conversation did not take the text.')
    }
    // The page's one door to a DOM event: scoped to this plugin, so it is removed with it.
    const win = typeof window !== 'undefined' ? window : null
    const listen = (target, type, listener) => {
      try {
        return target ? ctx.addEventListener(target, type, listener) : () => {}
      } catch (error) {
        return () => {}
      }
    }
    // The `at` of the report that the operator closed, for each project. The storage keeps it over a reload, and all windows
    // share it. `here` is only for a storage that did not take a change: it keeps that one until this page is closed.
    // Pairs, because an object has members like `constructor` already.
    const here = new Map()
    const stored = () => {
      try {
        const pairs = ctx.storage.get('closedMoves', [])
        return new Map(pairs.filter(pair => Array.isArray(pair) && pair.length === 2))
      } catch (error) {
        return new Map()
      }
    }
    const closedMoves = {
      has: (slug, at) => {
        const own = here.get(slug)
        return own && own.at === at ? own.closed : stored().get(slug) === at
      },
      set: (slug, at, closed) => {
        const all = stored() // another window can have added its own
        // Another window can have closed a newer report, and that one stays closed.
        if (closed && !(all.get(slug) > at)) all.set(slug, at)
        else if (!closed && all.get(slug) === at) all.delete(slug)
        try {
          ctx.storage.set('closedMoves', [...all])
        } catch (error) {
          /* the next lines see that it was not kept */
        }
        if ((stored().get(slug) === at) === closed) here.delete(slug)
        else here.set(slug, { at, closed })
      }
    }
    const api = { call, copy, openChat, openPm, canOpenChat, listen, win, closedMoves, sources: newSources(), delay: (fn, ms) => ctx.setTimeout(fn, ms),
      // The focus (contract 12.101): `focusTab` is set by the page; `wanted` is the slug of the row that gets the focus next.
      focusTab: () => {}, wanted: null,
      ideaWritten: () => {} } // set by the page (contract 12.100)
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PAGE_PATH }, render: () => h(Page, { api }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PAGE_PATH, label: 'Projects', codicon: 'project' } }
    ])
    // Settings > Plugins: registerSettingsPage where the host has it, else the same contribution spelled out.
    const settingsPage = { id: 'settings', title: 'Projects', icon: 'project', render: () => h(Settings, { api }) }
    if (typeof ctx.registerSettingsPage === 'function') ctx.registerSettingsPage(settingsPage)
    else ctx.register({ id: 'settings', area: SETTINGS_PLUGINS_AREA, title: 'Projects', render: settingsPage.render, data: { icon: 'project' } })
  }
}
