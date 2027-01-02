// The normal answers of the backend, in the forms of dashboard/plugin_api.py. Every name here is invented.
// A host ends in `.example`, a path starts with /home/someone/, and an id of Discord has one digit repeated.

export const LAB = 'lab.example'
export const ATTIC = 'attic.example'
export const LONG_NAME = 'sparepartscatalogueforworkshopsandgarages' // 41 characters, the longest slug

const minutesAgo = minutes => Date.now() / 1000 - minutes * 60
const SOURCE = '/home/someone/src'

export const card = (id, title, status, minutes, parked = null) =>
  ({ id, title, status, parked, createdAt: minutesAgo(minutes + 5), startedAt: status === 'running' ? minutesAgo(minutes) : null })

export const project = (slug, client, more = {}) => ({
  slug, client, path: `${SOURCE}/${client}/${slug}`, board: 'if-' + slug, key: 'key-' + slug, owner: 'local', addedAt: '2026-12-01T09:00:00Z',
  forge: { type: 'github', owner: client + '-workshop', repo: slug }, discordChannel: null,
  state: { exists: true, configured: true, spec: true, specStatus: 'approved', openCards: 2 },
  cards: { done: 12, review: 1, running: 1, todo: 3 }, openCards: [], ...more
})

export const WIDGETS = project('widgets', 'acme', {
  discordChannel: '222222222222222222',
  openCards: [card('t_11', '#45 Show the stock of each shelf', 'running', 12), card('t_12', '#46 Print a label', 'review', 50)]
})
export const GADGETS = project('gadgets', 'acme', { owner: LAB, cards: { done: 4, running: 1 }, openCards: undefined })
export const ALMANAC = project('almanac', 'borealis', { cards: { done: 30, todo: 2 } })
export const PROJECTS = [WIDGETS, GADGETS, ALMANAC]

// The parked cards of a project: a question for a person, a step of an operator and a step of a machine.
export const PARKED = [
  card('t_21', 'WILL: Which price does the yearly plan have?', 'blocked', 120, 'WILL'),
  card('t_22', 'OPS: Merge PR #12, then release', 'blocked', 1500, 'OPS'),
  card('t_23', 'AIBOX: Load the new speech model', 'blocked', 300, 'AIBOX')
]

// The page reads the registry without the counts first, or when the counts fail.
export const registry = projects => ({ query }) =>
  ({ projects: query.get('cards') === 'true' ? projects : projects.map(({ cards, openCards, ...rest }) => rest) })

export const board = (cards, counts) =>
  ({ ok: true, slug: 'gadgets', owner: LAB, fetchedAt: new Date().toISOString(), counts, digest: null, digestError: null, cards })

const idea = (slug, client, name, more = {}) => ({
  slug, client, name, path: `${SOURCE}/${client}/_planning/${slug}`, room: `ifp-idea-${client}-${slug}`,
  members: ['if-pm', 'if-product', 'if-architect', 'if-challenger'], status: 'planning', projects: [], createdAt: '2026-12-05T20:00:00Z', ...more
})
const ROOM = { working: false, blocked: false, pendingActions: 0, latestSeq: 9, messages: 4, lastActivity: 'settled', waitingForOperator: false, lastMessageAt: '2026-12-05T20:10:00Z' }
const stateOf = (entry, process, folder = {}) => ({
  idea: entry,
  state: { folder: { exists: true, spec: false, specStatus: null, repositories: null, ...folder }, room: ROOM, roomGone: false },
  process: { stage: 'idea', round: 0, waitingOn: 'you', action: 'none', openQuestions: 0, blockingOpen: 0, queueProblem: null, ...process }
})

const RENTAL = idea('tool-rental', 'acme', 'Tool rental')
const GUIDE = idea('repair-guide', 'borealis', 'Repair guide')
export const APPROVED = idea('price-list', 'acme', 'Price list', { status: 'approved' })
export const IDEAS = [RENTAL, GUIDE, APPROVED]

const QUESTIONS = [
  { id: 'Q1', subject: 'Customers', text: 'Who rents the first tools?', why: 'It decides whether a customer needs an account.', blocking: true, status: 'open',
    options: [{ key: 'a', text: 'Workshops of the region', recommended: true, because: 'They ask for it already.' }, { key: 'b', text: 'Every person' }] },
  { id: 'Q2', subject: 'Customers', text: 'Does a customer pay in advance?', why: '', blocking: false, status: 'open',
    options: [{ key: 'a', text: 'Yes' }, { key: 'b', text: 'No, after the return' }] },
  { id: 'Q3', subject: 'Tools', text: 'Who checks a tool after its return?', why: 'The check needs a screen of its own.', blocking: false, status: 'open',
    options: [{ key: 'a', text: 'A person at the desk', recommended: true, because: 'No device is needed.' }, { key: 'b', text: 'The customer, with a list' }] }
]

const section = (id, title) => ({ id, title })
export const SPEC = {
  exists: true, status: 'review', title: 'Widgets', rendered: true, stale: false, commentsError: null, warnings: [], open: 1,
  pages: [
    { path: 'spec.html', id: 'index', title: 'Widgets', kind: 'index', rendered: true, sections: [section('overview', 'Overview'), section('terms', 'Terms')] },
    { path: 'html/feature-stock.html', id: 'feature-stock', title: 'Stock', kind: 'feature', rendered: true, sections: [section('purpose', 'Purpose')] },
    { path: 'mockups/stock.html', id: null, title: 'stock.html', kind: 'mockup', rendered: true, sections: [] }
  ],
  comments: [{ id: 'c-aaaaaaaaaa', page: 'index', section: 'overview', status: 'open', date: '2026-12-02', body: 'Name the shelves by their number.', removable: true }]
}

// What a move of `widgets` to another machine does (contract 12.91).
export const MOVE_PREVIEW = {
  slug: 'widgets', from: 'local', to: LAB, dryRun: true, pushed: ['issue/45-stock-of-a-shelf'], warnings: [],
  replaces: [{ field: 'client', old: 'workshop', new: 'acme' }],
  left: {
    cards: ['t_11', 't_12'],
    dirty: [{ worktree: `${SOURCE}/acme/widgets/.worktrees/worker_45`, count: 2, files: ['shelf.txt', 'label.txt'] }],
    detached: [{ worktree: `${SOURCE}/acme/widgets/.worktrees/check_44`, commit: 'abababababababababababababababababababab' }]
  }
}
export const MOVE_FAILED = {
  version: 1, slug: 'widgets', from: 'local', to: LAB, state: 'failed', step: 'push', side: 'source', run: 'run-1', key: 'key-widgets',
  startedAt: '2026-12-20T10:00:00Z', at: '2026-12-20T10:01:00Z', result: null, dest: null, as: null,
  message: 'step push failed on the source machine: the remote refused the branch; run the same command again to continue'
}

// The parts of a move, a hold and what is left (contract 12.192). The forms are those of tests/fixtures/projects/desktop/move.json.
export const HOLD = { reason: 'Wait for Jo', by: 'Jo', since: 'noon' }
export const MOVE_PREVIEW_WITH_CARDS = {
  slug: 'widgets', from: 'local', to: LAB, dryRun: true, pushed: [],
  board: {
    cards: 2,
    open: [
      { id: 'a', title: 'First', status: 'review', lands: 'review', assignee: 'if-pm', assigneeHere: true },
      { id: 'b', title: 'Second', status: 'triage', lands: 'triage', assignee: 'ops', assigneeHere: false }
    ],
    retired: { source: null, target: null }, leftOnOldBoard: []
  },
  left: { dirty: [], detached: [], cards: [] }, replaces: [], hold: null, warnings: []
}
export const MOVE_FAILED_AT_BOARD = {
  ...MOVE_FAILED, step: 'board', noCards: false, carriesBoard: true,
  message: 'step board failed on the target machine: the board could not be written; run the same command again to continue'
}

const todo = [
  { machine: ATTIC, who: 'operator', what: 'restart the gateway: hermes -p default gateway restart' },
  { machine: LAB, who: 'operator', what: 'restart the gateway: hermes -p default gateway restart' },
  { machine: ATTIC, who: 'operator', what: 'copy the files that git does not hold, such as .env' }
]
const record = (slug, from, to) => ({
  version: 1, slug, run: 'run-2', from, to, startedAt: 'morning', at: 'noon', state: 'done',
  steps: { take: 'morning', release: 'noon', back: 'noon' }, warnings: [], todo, key: 'key-' + slug,
  board: { retired: `/home/someone/.hermes/kanban/boards/_archived/if-${slug}-1`, leftOnOldBoard: [] }
})
// A finished move of `gadgets` from this machine, as the source reads it.
export const MOVE_DONE = {
  version: 1, slug: 'gadgets', from: 'local', to: LAB, state: 'done', step: 'release', side: 'source', run: 'run-2', key: 'key-gadgets',
  startedAt: 'morning', at: 'noon', dest: null, as: null, noCards: false, carriesBoard: true, message: null,
  result: {
    slug: 'gadgets', from: 'local', to: LAB, pushed: [], warnings: [], replaces: [], hold: null,
    left: { dirty: [], detached: [], cards: [] }
  },
  last: record('gadgets', ATTIC, LAB)
}
// The machine that got `widgets` has only the record of the move.
export const MOVE_RECORD = { state: 'none', last: record('widgets', LAB, ATTIC) }

const OLD_CLONE = `${SOURCE}/acme/gadgets`
const OLD_TREE = OLD_CLONE + '/.worktrees/worker_45'
const OLD_BOARD = '/home/someone/.hermes/kanban/boards/_archived/if-gadgets-1'
const leftovers = more => ({
  slug: 'gadgets', owner: LAB, clone: { path: OLD_CLONE, bytes: 72000000 },
  worktrees: [{ path: OLD_TREE, branch: 'dev', changed: 0, onOrigin: true }],
  branches: [{ name: 'dev', commit: 'abababababababababababababababababababab', onOrigin: true }], stashes: 0, changed: [],
  boards: [{ path: OLD_BOARD, bytes: 673, cards: 2, workspaces: [] }], only: [], ...more
})
export const LEFT_NOTHING_ONLY_HERE = leftovers()
export const LEFT_ONLY_HERE = leftovers({
  worktrees: [{ path: OLD_TREE, branch: 'issue/45-stock-of-a-shelf', changed: 2, onOrigin: false }],
  branches: [{ name: 'issue/45-stock-of-a-shelf', commit: 'abababababababababababababababababababab', onOrigin: false }],
  changed: ['ignored: .env'],
  boards: [{ path: OLD_BOARD, bytes: 1873, cards: 2, workspaces: [{ card: 't_11', bytes: 1200 }] }],
  only: ['commits on branch issue/45-stock-of-a-shelf', `2 changed files in ${OLD_TREE}`, `1 ignored files in ${OLD_CLONE}`,
    'the workspace of card t_11 (1.2 KB)']
})
export const LEFT_NOTHING = leftovers({ clone: null, worktrees: [], branches: [], boards: [] })
export const LEFT_AFTER_A_STOPPED_CLEAR = {
  ...LEFT_NOTHING, warnings: [`an earlier clear stopped, and the rest of a folder is at ${SOURCE}/acme/.gadgets.issue-flow-clear`]
}

export const NORMAL = {
  'GET /version': { message: 'Version 1.0.0.', restart: false, update: null },
  'GET /projects': registry(PROJECTS),
  'GET /projects/*/remote': () => board([card('t_31', '#7 Count the screws', 'running', 60)], { done: 4, running: 1 }),
  'GET /projects/*/digest': { digest: { text: 'In work: one issue.\nNext: the check of the batch.', url: 'https://forge.example/acme-workshop/gadgets/issues/20', updatedAt: '2026-12-20T04:30:00Z' } },
  'GET /projects/*/transfer': { state: 'none' },
  'GET /projects/*/pm-session': { session: null },
  'GET /projects/*/usage': {
    board: 'if-widgets', total: { runs: 5, requests: 90, inputTokens: 120000, outputTokens: 9000, costUsd: 3.5, missing: 1 },
    byRole: {
      'if-checker': { runs: 2, requests: 20, inputTokens: 20000, outputTokens: 1000, costUsd: 0.5 },
      'if-worker': { runs: 3, requests: 70, inputTokens: 100000, outputTokens: 8000, costUsd: 3 }
    }
  },
  'GET /projects/*/parked/*': ({ parts }) => {
    const { id, title, status } = PARKED.find(parked => parked.id === parts[4])
    return { id, title, status, body: 'The specification names 10 for each month.\n\nOptions:\n1. The price of ten months.\n2. The price of twelve months.', comments: [{ author: 'if-pm', body: 'I recommend option 1.' }] }
  },
  'GET /projects/*/spec': SPEC,
  'GET /projects/*/spec/page': ({ query }) => ({
    path: query.get('path'), warnings: [], html: '<!doctype html><title>Widgets</title><h1>Widgets</h1><p>The project shows the stock of each shelf.</p>'
  }),
  'GET /machines': { machines: [{ id: LAB, label: 'Lab' }, { id: ATTIC, label: 'Attic' }] },
  'GET /machines/*/projects': ({ parts }) =>
    ({ machine: parts[2], ok: true, error: null, projects: parts[2] === LAB ? [{ slug: 'gadgets', key: 'key-gadgets', owned: true }] : [] }),
  'GET /clients/full': {
    clients: [
      { slug: 'acme', name: 'Acme Workshop', githubOwner: 'acme-workshop', discordCategory: '444444444444444444', dataDir: null, projects: 2 },
      { slug: 'borealis', name: 'Borealis', githubOwner: null, discordCategory: null, dataDir: '/home/someone/borealis', projects: 1 },
      { slug: 'corner-shop', name: 'Corner shop', githubOwner: null, discordCategory: null, dataDir: null, projects: 0 }
    ]
  },
  'GET /settings': {
    settings: {
      dataDir: SOURCE, pmProfile: 'if-pm', boardPrefix: 'if-', github: { owner: 'acme-workshop', visibility: 'private' },
      discord: { guildId: '555555555555555555', freeResponse: true }, ideas: { notifyChannel: '666666666666666666', notifyUser: null }
    },
    file: {}
  },
  'GET /discord/channels': {
    guild: { id: '555555555555555555', name: 'Workshops' },
    categories: [{ id: '444444444444444444', name: 'Acme Workshop' }],
    channels: [
      { id: '222222222222222222', name: 'widgets', category: '444444444444444444', boundTo: 'widgets' },
      { id: '333333333333333333', name: 'shelves', category: '444444444444444444', boundTo: null }
    ]
  },
  'GET /github/owners': { login: 'someone', orgs: ['acme-workshop'], default: 'acme-workshop' },
  'GET /ideas': { ideas: IDEAS },
  'GET /ideas/tool-rental': stateOf(RENTAL, { stage: 'clarifications', round: 1, action: 'answer', openQuestions: 3, blockingOpen: 1 }),
  'GET /ideas/repair-guide': {
    ...stateOf(GUIDE, { stage: 'interview', action: 'interview' }),
    interview: { profile: 'if-interviewer', prompt: 'Load the skill and hold the interview on the repair guide.', ideaFile: true, brief: false }
  },
  'GET /ideas/price-list': stateOf(APPROVED, { stage: 'approved', round: 2, action: 'hand-off' }, { spec: true, specStatus: 'approved', repositories: 2 }),
  'GET /ideas/*/questions': { questions: QUESTIONS, answered: 0, problem: null },
  'POST /ideas/price-list/hand-off': {
    clients: [{ slug: 'acme', new: false }], warnings: [],
    repositories: [
      { repository: 'acme-workshop/price-list', client: 'acme', visibility: 'private', state: 'create', reason: null, sendTo: null },
      { repository: 'acme-workshop/price-tags', client: 'acme', visibility: 'private', state: 'empty', reason: null, sendTo: null }
    ]
  },
  'POST /projects/widgets/transfer': MOVE_PREVIEW
}
