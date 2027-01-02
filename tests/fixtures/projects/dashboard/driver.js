// Mounts dashboard/dist/index.js with a small React stand-in and prints what the page shows.
// Usage: node driver.js <index.js> <JSON list of projects> [<JSON list of answers of GET /version> [<usage report> [<JSON list of machines>]]].
// No browser and no network. Each answer belongs to one load: the page is mounted, then Refresh is used. null is a 404.
// With a usage report, each Usage button is used after the loads.
// With steps (contract 12.174), each step runs after that: {"click": label} or {"type": value, "answer": the answer of PATCH}.
// After each step, the output has the text of each element with role="status" in the tables.
// Contract 12.175: a step can also be {"click": label, "nth": which, "answer": the answer of the next POST or DELETE} or
// {"fill": {id: value}}. The output `after` then has, for each step, the text of each role="status" element outside the tables,
// whether the add form is open, and the paths that the step asked.
const fs = require('fs')

const states = new Map()
let current = null
let effects = []
let dirty = false

const element = (type, props, ...children) => ({ type, props: props || {}, children })
const same = (a, b) => a && b && a.length === b.length && a.every((x, i) => Object.is(x, b[i]))

function slot(init) {
  const list = states.get(current.id) || []
  states.set(current.id, list)
  const index = current.next++
  if (index >= list.length) list.push(init())
  return [list, index]
}

const hooks = {
  useState(value) {
    const [list, i] = slot(() => (typeof value === 'function' ? value() : value))
    return [list[i], next => { list[i] = typeof next === 'function' ? next(list[i]) : next; dirty = true }]
  },
  useCallback(fn, deps) {
    const [list, i] = slot(() => ({ fn, deps }))
    if (!same(list[i].deps, deps)) list[i] = { fn, deps }
    return list[i].fn
  },
  useEffect(fn, deps) {
    const [list, i] = slot(() => ({ deps: null }))
    if (!same(list[i].deps, deps)) { list[i] = { deps }; effects.push(fn) }
  }
}

// Turns function components into host nodes {type, props, children}; a text is a string.
function render(node, id) {
  if (node === null || node === undefined || typeof node === 'boolean') return []
  if (Array.isArray(node)) return node.flatMap((n, i) => render(n, id + '.' + ((n && n.props && n.props.key) || i)))
  if (typeof node !== 'object') return [String(node)]
  if (typeof node.type === 'function') {
    const outer = current
    current = { id: id + '/' + node.type.name, next: 0 }
    const out = node.type({ ...node.props, children: node.children })
    const own = current.id
    current = outer
    return render(out, own)
  }
  const children = render(node.children, id)
  return node.type === 'fragment' ? children : [{ type: node.type, props: node.props, children }]
}

const textOf = n => (typeof n === 'string' ? n : n.children.map(textOf).filter(Boolean).join(' '))
const findAll = (nodes, type) => nodes.flatMap(n =>
  typeof n === 'string' ? [] : [...(n.type === type ? [n] : []), ...findAll(n.children, type)])

const projects = JSON.parse(process.argv[3])
const versions = JSON.parse(process.argv[4] || '[null]')
const usage = JSON.parse(process.argv[5] || 'null')   // the answer of each GET .../usage
const machines = JSON.parse(process.argv[6] || '[]')  // the saved machines of GET /machines
const steps = JSON.parse(process.argv[7] || '[]')
let patched = null
let written = null
const asked = []
let version = null
const names = ['Card', 'CardHeader', 'CardTitle', 'CardContent', 'Badge', 'Button', 'Input', 'Label']
let page = null
global.window = {
  __HERMES_PLUGIN_SDK__: {
    React: { createElement: element, Fragment: 'fragment' },
    hooks,
    components: Object.fromEntries(names.map(n => [n, n])),
    fetchJSON: (url, init) => {
      asked.push(url.replace('/api/plugins/issue-flow-projects', ''))
      if (init && init.method === 'PATCH') return Promise.resolve(patched)
      if (init && (init.method === 'POST' || init.method === 'DELETE')) return Promise.resolve(written)
      if (url.endsWith('/machines')) return Promise.resolve({ machines })
      if (url.endsWith('/version')) return version ? Promise.resolve(version) : Promise.reject(new Error('404: {"detail":"Not Found"}'))
      if (url.endsWith('/usage')) return Promise.resolve(usage)
      return Promise.resolve({
        projects: url.endsWith('cards=true') ? projects : projects.map(({ cards, ...rest }) => rest)
      })
    }
  },
  __HERMES_PLUGINS__: { register: (name, component) => { page = component } }
}
eval(fs.readFileSync(process.argv[2], 'utf8'))

async function settle() {
  let tree = []
  for (let round = 0; round < 20; round++) {
    dirty = false
    tree = render(element(page), 'root')
    effects.splice(0).forEach(fn => fn())
    await new Promise(resolve => setImmediate(resolve))
    if (!dirty) return tree
  }
  throw new Error('the page does not settle')
}

const blocks = tree => tree[0].children.map(n => ({ type: n.type, props: n.props, text: textOf(n) }))

async function main() {
  const loads = []
  let tree = []
  for (const answer of versions) {
    version = answer
    asked.length = 0
    if (loads.length) findAll(tree, 'Button').find(n => textOf(n) === 'Refresh').props.onClick()
    tree = await settle()
    loads.push({ asked: [...asked], blocks: blocks(tree) })
  }
  const tables = findAll(tree, 'Card').filter(card => findAll([card], 'table').length).map(card => ({
    rows: findAll(findAll([card], 'tbody'), 'tr').map(row => ({
      cells: findAll(row.children, 'td').map(textOf),
      buttons: findAll([row], 'Button').map(textOf)
    })),
    lines: findAll([card], 'p').map(textOf)
  }))
  const out = { tables, text: textOf({ children: tree }), loads }
  out.holds = findAll(tree, 'Badge').filter(n => textOf(n) === 'On hold').map(n => [textOf(n), n.props.title])
  if (usage) {
    for (const button of findAll(tree, 'Button').filter(n => textOf(n) === 'Usage')) button.props.onClick()
    out.usage = findAll(await settle(), 'div').filter(n => n.props.className === 'ifp-panel' && !n.props.role)
      .map(panel => findAll(findAll([panel], 'tbody'), 'tr').map(row => findAll(row.children, 'td').map(textOf)))
  }
  if (steps.length) { out.steps = []; out.after = [] }
  for (const step of steps) {
    asked.length = 0
    if (step.click) {
      if ('answer' in step) written = step.answer
      findAll(tree, 'Button').filter(n => textOf(n) === step.click)[step.nth || 0].props.onClick()
    } else if (step.fill) {
      for (const [id, value] of Object.entries(step.fill)) {
        findAll(tree, 'Input').find(n => n.props.id === id).props.onChange({ target: { value } })
        tree = await settle()
      }
    } else {
      patched = step.answer
      findAll(findAll(tree, 'tbody'), 'Input')[0].props.onChange({ target: { value: step.type } })
    }
    tree = await settle()
    const rows = findAll(findAll(tree, 'tbody'), 'div').filter(n => n.props.role === 'status')
    out.steps.push(rows.map(textOf))
    out.after.push({
      lines: findAll(tree, 'div').filter(n => n.props.role === 'status' && !rows.includes(n)).map(textOf),
      form: findAll(tree, 'Input').some(n => n.props.id === 'ifp-client'),
      asked: [...asked]
    })
  }
  console.log(JSON.stringify(out))
}
main()
