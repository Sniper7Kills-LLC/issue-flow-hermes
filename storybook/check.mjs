// `npm run check`: opens each story of the static build in Chromium and names each story that is wrong (contract 12.172).
import { createReadStream, existsSync, readFileSync, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { extname, join, normalize, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium } from 'playwright-core'

import { faultsOf, missingStories, viewsOf } from './faults.mjs'

const FOLDER = fileURLToPath(new URL('storybook-static', import.meta.url))
const SUB_PATH = '/review/storybook/' // the build must work below any path
const TIME = 30 * 1000 // for one story
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.svg': 'image/svg+xml', '.woff2': 'font/woff2' }

const readJson = path => JSON.parse(readFileSync(path, 'utf8'))

function stop(message) {
  console.error(message)
  process.exit(1)
}

function serve() {
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url, 'http://127.0.0.1')
    const file = normalize(join(FOLDER, decodeURIComponent(pathname.slice(SUB_PATH.length)) || 'index.html'))
    if (!pathname.startsWith(SUB_PATH) || !file.startsWith(FOLDER + sep) || !existsSync(file) || !statSync(file).isFile()) {
      response.writeHead(404).end()
      return
    }
    response.writeHead(200, { 'Content-Type': TYPES[extname(file)] || 'application/octet-stream' })
    createReadStream(file).pipe(response)
  })
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(server)))
}

// Open one address in a new page. `work` waits for the end and gives { errors, drawn }.
async function look(browser, base, address, work) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const asked = [], thrown = []
  // A request to another host is noted here and does not go out.
  await context.route(url => !url.href.startsWith(base), route => route.abort())
  await context.routeWebSocket(/.*/, socket => { asked.push(socket.url()); socket.close() })
  context.on('request', request => asked.push(request.url()))
  const page = await context.newPage()
  page.on('pageerror', error => thrown.push(error.message))
  try {
    await page.goto(base + address)
    const { errors, drawn } = await work(page)
    await page.waitForLoadState('networkidle')
    return { asked, drawn, errors: [...new Set([...errors, ...thrown])] }
  } catch (error) {
    return { asked, drawn: [], errors: [...thrown, error.message] }
  } finally {
    await context.close()
  }
}

async function endOfStory(page) {
  await page.waitForFunction(() => window.__STORY_REVIEW__?.finished, null, { timeout: TIME })
  return page.evaluate(() => ({ errors: window.__STORY_REVIEW__.errors, drawn: window.__STORY_REVIEW__.drawnViews() }))
}

async function sidebar(page) {
  await page.waitForSelector('#storybook-explorer-tree', { timeout: TIME })
  return { errors: [], drawn: [] }
}

const program = process.env.STORYBOOK_CHROMIUM
if (!program) stop('STORYBOOK_CHROMIUM is not set. Set it to the path of a Chromium program.')
if (!existsSync(join(FOLDER, 'index.json'))) stop('There is no static build. Run npm run build first.')

const views = readJson(fileURLToPath(new URL('views.json', import.meta.url)))
const ids = Object.values(readJson(join(FOLDER, 'index.json')).entries).filter(entry => entry.type === 'story').map(entry => entry.id)
const server = await serve()
const base = `http://127.0.0.1:${server.address().port}${SUB_PATH}`
const browser = await chromium.launch({ executablePath: program })
const faults = missingStories(views, ids)
const report = found => {
  faults.push(...found)
  return found.length ? 'FAIL' : 'ok  '
}

// The page around the stories must ask no other host either.
const frame = await look(browser, base, 'index.html', sidebar)
console.log(report(faultsOf({ id: 'index.html', ...frame, base, views: [] })), 'index.html')
for (const id of ids) {
  const seen = await look(browser, base, 'iframe.html?viewMode=story&id=' + id, endOfStory)
  console.log(report(faultsOf({ id, ...seen, base, views: viewsOf(views, id) })), id)
}
await browser.close()
server.close()

faults.forEach(fault => console.error(fault))
console.log(`${ids.length} stories, ${faults.length} faults`)
process.exitCode = faults.length || !ids.length ? 1 : 0
