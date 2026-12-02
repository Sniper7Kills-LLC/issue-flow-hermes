// issue-flow-projects: the desktop half (Hermes desktop app and Webapp) of the issue-flow projects
// registry. One ESM file, no build step, no JSX, no external resource. Imports only what a disk
// plugin may import: @hermes/plugin-sdk, react, react/jsx-runtime.
//
// One page "Projects" and one sidebar nav entry. All data goes through ctx.rest to the routes of
// dashboard/plugin_api.py (mounted at /api/plugins/issue-flow-projects/); nothing else is called.
// The page shows the registry first (fast) and the card counts afterwards (one `hermes` call per
// board, seconds to half a minute): a count is "loading" until its request has ended.
import { Button, ROUTES_AREA, SIDEBAR_NAV_AREA } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'issue-flow-projects' // must match the folder name
const PAGE_PATH = '/issue-flow-projects'

const NAME = /^[a-z0-9][a-z0-9-]{0,40}$/
const CHANNEL = /^[0-9]{17,20}$/

// ctx.rest gives up after 30 s unless told otherwise; the backend allows these times.
const QUICK_MS = 60 * 1000 // registry only
const LIST_MS = 200 * 1000 // backend: 180 s for `list --cards`
const SLOW_MS = 620 * 1000 // backend: 600 s for add (clone), usage, set, remove

// Colours come from theme variables only; the page leaves the background alone.
const S = {
  root: { display: 'flex', flexDirection: 'column', gap: '16px', padding: '16px', height: '100%', overflow: 'auto', fontSize: '0.875rem' },
  box: { display: 'flex', flexDirection: 'column', gap: '8px', padding: '12px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '6px' },
  row: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' },
  title: { fontWeight: 600 },
  quiet: { color: 'var(--ui-text-tertiary)' },
  mono: { fontFamily: 'var(--font-mono, monospace)', fontSize: '0.8125rem', wordBreak: 'break-all' },
  error: { padding: '8px', border: '1px solid var(--ui-accent)', borderRadius: '6px', color: 'var(--ui-text-secondary)', whiteSpace: 'pre-wrap' },
  table: { width: '100%', borderCollapse: 'collapse' },
  th: { textAlign: 'left', padding: '4px 8px', color: 'var(--ui-text-tertiary)', fontWeight: 500, borderBottom: '1px solid var(--ui-stroke-secondary)' },
  td: { textAlign: 'left', padding: '6px 8px', verticalAlign: 'top', borderBottom: '1px solid var(--ui-stroke-secondary)' },
  field: { display: 'flex', flexDirection: 'column', gap: '2px', minWidth: '180px', flex: '1 1 180px' },
  input: { padding: '4px 6px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '4px', background: 'transparent', color: 'inherit', font: 'inherit' },
  chip: { display: 'inline-block', marginRight: '4px', padding: '0 6px', border: '1px solid var(--ui-stroke-secondary)', borderRadius: '999px', fontSize: '0.75rem' }
}

// Plain elements: h(type, props, ...children). `key` goes to jsx's third argument.
function h(type, props, ...kids) {
  const { key, ...rest } = props || {}
  if (kids.length === 0) return jsx(type, rest, key)
  if (kids.length === 1) return jsx(type, { ...rest, children: kids[0] }, key)
  return jsxs(type, { ...rest, children: kids }, key)
}

const div = (style, ...kids) => h('div', { style }, ...kids)
const span = (style, ...kids) => h('span', { style }, ...kids)

function btn(label, onClick, disabled) {
  return h(Button, { disabled: !!disabled, onClick }, label)
}

function show(value) {
  return value === null || value === undefined || value === '' ? '-' : String(value)
}

// What ctx.rest throws: Error("<status>: <body>"), the body being {"detail": "<one line>"}. The
// Electron bridge may wrap that in its own prefix; a request that ran out of time is an abort.
function messageOf(error, ms) {
  const raw = String((error && error.message) || error || 'unknown error')
  if ((error && error.name === 'AbortError') || /\baborted\b/i.test(raw)) {
    return 'No answer within ' + Math.round((ms || QUICK_MS) / 1000) + ' seconds. The request may still be running on the host: reload the page in a while.'
  }
  const cut = raw.replace(/^Error invoking remote method '[^']*':\s*/, '').replace(/^(Error:\s*)+/, '')
  const body = cut.replace(/^\d{3}:\s*/, '')
  let text = body
  try {
    const parsed = JSON.parse(body)
    if (parsed && typeof parsed.detail === 'string') text = parsed.detail
    else if (parsed && Array.isArray(parsed.detail)) text = parsed.detail.map(d => (d && d.msg) || String(d)).join('; ')
  } catch (ignored) {
    /* not JSON: show it as it is */
  }
  if (/^404\b/.test(cut) && /not found/i.test(text) && !/slug/.test(text)) {
    text += '\nThe backend of this plugin is not running. Switch on the Agent half of issue-flow-projects (or run `hermes plugins enable issue-flow-projects`), then restart the gateway.'
  }
  return text
}

function Field({ id, label, value, onChange, placeholder, hint }) {
  return div(
    S.field,
    h('label', { htmlFor: id }, label),
    h('input', { id, style: S.input, value, placeholder: placeholder || '', onChange: e => onChange(e.target.value) }),
    hint ? span(S.quiet, hint) : null
  )
}

function ErrorBox({ text }) {
  return text ? h('div', { style: S.error, role: 'alert' }, text) : null
}

function CardCounts({ cards, state }) {
  if (state === 'loading') return span(S.quiet, 'loading…')
  if (cards === null || cards === undefined) return span(S.quiet, 'unavailable')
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
    div(S.row, span(S.title, 'Usage of ' + slug + ' (board ' + show(report.board) + ')'), btn('Close', onClose)),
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

function AddForm({ call, onAdded, onCancel }) {
  const [form, setForm] = useState({ client: '', slug: '', mode: 'path', path: '', clone: '', dest: '', channel: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const set = key => value => setForm(old => ({ ...old, [key]: value }))

  function submit() {
    const channel = form.channel.trim()
    const problem = !NAME.test(form.client) ? 'Client: lowercase letters, digits and -, at most 41 characters.'
      : !NAME.test(form.slug) ? 'Slug: lowercase letters, digits and -, at most 41 characters.'
      : form.mode === 'path' && !form.path.trim() ? 'Give the path of an existing clone.'
      : form.mode === 'clone' && !form.clone.trim() ? 'Give the clone URL.'
      : channel && !CHANNEL.test(channel) ? 'Discord channel id: 17 to 20 digits.'
      : ''
    if (problem) {
      setError(problem)
      return
    }
    const body = { client: form.client, slug: form.slug }
    if (form.mode === 'path') body.path = form.path.trim()
    else {
      body.clone = form.clone.trim()
      if (form.dest.trim()) body.dest = form.dest.trim()
    }
    if (channel) body.discordChannel = channel
    setBusy(true)
    setError('')
    call('POST', '/projects', body, SLOW_MS).then(
      () => {
        setBusy(false)
        onAdded()
      },
      err => {
        setBusy(false)
        setError(messageOf(err, SLOW_MS))
      }
    )
  }

  return div(
    S.box,
    span(S.title, 'Add project'),
    div(
      S.row,
      h(Field, { id: 'ifp-client', label: 'Client', value: form.client, onChange: set('client'), placeholder: 'acme', hint: "The client's category in Discord." }),
      h(Field, { id: 'ifp-slug', label: 'Project slug', value: form.slug, onChange: set('slug'), placeholder: 'widgets', hint: 'Board name: if-<slug>.' }),
      h(Field, { id: 'ifp-channel', label: 'Discord channel id (optional)', value: form.channel, onChange: set('channel'), placeholder: '123456789012345678' })
    ),
    div(
      S.row,
      btn('Existing clone', () => set('mode')('path'), form.mode === 'path'),
      btn('Clone a URL', () => set('mode')('clone'), form.mode === 'clone')
    ),
    form.mode === 'path'
      ? h(Field, { id: 'ifp-path', label: 'Path of the clone', value: form.path, onChange: set('path'), placeholder: '/home/me/src/acme/widgets', hint: 'A git repository with a remote named origin.' })
      : div(
          S.row,
          h(Field, { id: 'ifp-clone', label: 'Clone URL', value: form.clone, onChange: set('clone'), placeholder: 'git@github.com:acme/widgets.git' }),
          h(Field, { id: 'ifp-dest', label: 'Destination (optional)', value: form.dest, onChange: set('dest'), hint: 'Default: ~/src/<client>/<slug>.' })
        ),
    h(ErrorBox, { text: error }),
    busy ? span(S.quiet, 'Working. Cloning and creating the board can take a minute.') : null,
    div(S.row, btn('Add project', submit, busy), btn('Cancel', onCancel, busy))
  )
}

function ProjectRow({ project, cardsState, call, onChanged }) {
  const p = project
  const forge = p.forge || {}
  const [mode, setMode] = useState('') // '', 'channel', 'remove'
  const [channel, setChannel] = useState('')
  const [archive, setArchive] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [usage, setUsage] = useState(null)

  function done() {
    setBusy('')
    setMode('')
    setError('')
    onChanged()
  }
  const failed = ms => err => {
    setBusy('')
    setError(messageOf(err, ms))
  }

  function saveChannel() {
    const value = channel.trim()
    if (value && !CHANNEL.test(value)) {
      setError('Discord channel id: 17 to 20 digits, or empty to unbind.')
      return
    }
    setBusy('save')
    setError('')
    call('PATCH', '/projects/' + encodeURIComponent(p.slug), { discordChannel: value || null }, SLOW_MS).then(done, failed(SLOW_MS))
  }

  function remove() {
    setBusy('remove')
    setError('')
    call('DELETE', '/projects/' + encodeURIComponent(p.slug) + (archive ? '?archive_board=true' : ''), undefined, SLOW_MS).then(done, failed(SLOW_MS))
  }

  function showUsage() {
    setBusy('usage')
    setError('')
    call('GET', '/projects/' + encodeURIComponent(p.slug) + '/usage', undefined, SLOW_MS).then(report => {
      setBusy('')
      setUsage(report)
    }, failed(SLOW_MS))
  }

  const working = busy !== ''
  let actions
  if (mode === 'channel') {
    actions = div(
      S.row,
      h('input', { style: S.input, value: channel, placeholder: 'channel id, empty to unbind', onChange: e => setChannel(e.target.value) }),
      btn('Save', saveChannel, working),
      btn('Cancel', () => { setMode(''); setError('') }, working)
    )
  } else if (mode === 'remove') {
    actions = div(
      S.box,
      span(null, 'Remove ' + p.slug + ' from the registry and unbind its channel? The clone and the board stay.'),
      h('label', { style: S.row },
        h('input', { type: 'checkbox', checked: archive, onChange: e => setArchive(e.target.checked) }),
        'Also archive the board'),
      div(S.row, btn('Confirm remove', remove, working), btn('Cancel', () => { setMode(''); setError('') }, working))
    )
  } else {
    actions = div(
      S.row,
      btn('Edit channel', () => { setChannel(p.discordChannel || ''); setMode('channel') }, working),
      btn('Usage', showUsage, working),
      btn('Remove', () => { setArchive(false); setMode('remove') }, working)
    )
  }

  return [
    h(
      'tr',
      { key: p.slug },
      h('td', { style: S.td }, span(S.title, p.slug)),
      h('td', { style: S.td }, div(null, forge.owner ? forge.type + ' ' + forge.owner + '/' + forge.repo : '-'), div(S.mono, show(p.path))),
      h('td', { style: { ...S.td, ...S.mono } }, show(p.board)),
      h('td', { style: S.td }, h(CardCounts, { cards: p.cards, state: cardsState })),
      h('td', { style: { ...S.td, ...S.mono } }, show(p.discordChannel)),
      h(
        'td',
        { style: S.td },
        actions,
        busy === 'usage' ? span(S.quiet, 'Loading usage. This can take up to a minute.') : null,
        h(ErrorBox, { text: error })
      )
    ),
    usage
      ? h('tr', { key: p.slug + ':usage' }, h('td', { style: S.td, colSpan: 6 }, h(UsagePanel, { slug: p.slug, report: usage, onClose: () => setUsage(null) })))
      : null
  ]
}

function ClientTable({ client, projects, cardsState, call, onChanged }) {
  return div(
    S.box,
    span(S.title, client + ' (' + projects.length + ')'),
    h(
      'table',
      { style: S.table },
      h('thead', null, h('tr', null, ...['Project', 'Repository', 'Board', 'Cards by status', 'Discord channel', ''].map((n, i) => h('th', { key: i, style: S.th }, n)))),
      h('tbody', null, ...projects.map(p => h(ProjectRow, { key: p.slug, project: p, cardsState, call, onChanged })))
    )
  )
}

function ProjectsPage({ call }) {
  const [projects, setProjects] = useState(null)
  const [cardsState, setCardsState] = useState('loading') // 'loading' | 'done' | 'failed'
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [adding, setAdding] = useState(false)
  const generation = useRef(0)
  const alive = useRef(true)

  const load = useCallback(() => {
    const mine = ++generation.current
    const current = () => alive.current && mine === generation.current
    setLoading(true)
    setCardsState('loading')
    setError('')
    // First the registry alone (fast), then again with the card counts (one `hermes` call per board).
    call('GET', '/projects?cards=false', undefined, QUICK_MS)
      .then(quick => {
        if (!current()) return null
        setProjects(Array.isArray(quick && quick.projects) ? quick.projects : [])
        return call('GET', '/projects?cards=true', undefined, LIST_MS).then(
          full => {
            if (!current()) return
            setProjects(Array.isArray(full && full.projects) ? full.projects : [])
            setCardsState('done')
            setLoading(false)
          },
          err => {
            if (!current()) return
            setCardsState('failed')
            setError('Card counts could not be read: ' + messageOf(err, LIST_MS))
            setLoading(false)
          }
        )
      })
      .catch(err => {
        if (!current()) return
        setCardsState('failed')
        setError(messageOf(err, QUICK_MS))
        setLoading(false)
      })
  }, [call])

  useEffect(() => {
    alive.current = true
    load()
    return () => { alive.current = false }
  }, [load])

  const groups = {}
  ;(projects || []).forEach(p => {
    (groups[p.client] = groups[p.client] || []).push(p)
  })
  const clients = Object.keys(groups).sort()

  return div(
    S.root,
    div(
      S.box,
      span(S.title, 'Projects'),
      div(
        S.row,
        btn(loading ? 'Loading' : 'Refresh', load, loading),
        btn(adding ? 'Hide the form' : 'Add project', () => setAdding(!adding)),
        span(S.quiet, 'Registry, boards and Discord channels of issue-flow. Cards by status come from each board and can take up to a minute.')
      ),
      loading && projects === null ? span(S.quiet, 'Loading the registry…') : null,
      loading && projects !== null ? span(S.quiet, 'Loading card counts…') : null,
      h(ErrorBox, { text: error })
    ),
    adding ? h(AddForm, { call, onAdded: () => { setAdding(false); load() }, onCancel: () => setAdding(false) }) : null,
    projects !== null && !clients.length ? span(S.quiet, 'No project yet. Use Add project.') : null,
    ...clients.map(client => h(ClientTable, { key: client, client, projects: groups[client], cardsState, call, onChanged: load }))
  )
}

export default {
  id: ID,
  name: 'Projects',
  register(ctx) {
    // Every request goes through here. A throw or a rejection ends as a rejected promise that the
    // page turns into text; nothing leaves the plugin as an exception.
    const call = (method, path, body, timeoutMs) => {
      try {
        const options = { method, timeoutMs }
        if (body !== undefined) options.body = body
        return Promise.resolve(ctx.rest(path, options))
      } catch (error) {
        return Promise.reject(error)
      }
    }
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PAGE_PATH }, render: () => h(ProjectsPage, { call }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PAGE_PATH, label: 'Projects', codicon: 'project' } }
    ])
  }
}
