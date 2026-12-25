// Mounts dashboard/dist/index.js with a small React stand-in and prints what the page shows.
// Usage: node driver.js <index.js> <JSON list of projects>. No browser and no network.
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
const names = ['Card', 'CardHeader', 'CardTitle', 'CardContent', 'Badge', 'Button', 'Input', 'Label']
let page = null
global.window = {
  __HERMES_PLUGIN_SDK__: {
    React: { createElement: element, Fragment: 'fragment' },
    hooks,
    components: Object.fromEntries(names.map(n => [n, n])),
    fetchJSON: url => Promise.resolve({
      projects: url.endsWith('cards=true') ? projects : projects.map(({ cards, ...rest }) => rest)
    })
  },
  __HERMES_PLUGINS__: { register: (name, component) => { page = component } }
}
eval(fs.readFileSync(process.argv[2], 'utf8'))

async function main() {
  let tree = []
  for (let round = 0; round < 20; round++) {
    dirty = false
    tree = render(element(page), 'root')
    effects.splice(0).forEach(fn => fn())
    await new Promise(resolve => setImmediate(resolve))
    if (!dirty) break
  }
  const tables = findAll(tree, 'Card').filter(card => findAll([card], 'table').length).map(card => ({
    rows: findAll(findAll([card], 'tbody'), 'tr').map(row => ({
      cells: findAll(row.children, 'td').map(textOf),
      buttons: findAll([row], 'Button').map(textOf)
    })),
    lines: findAll([card], 'p').map(textOf)
  }))
  console.log(JSON.stringify({ tables, text: textOf({ children: tree }) }))
}
main()
