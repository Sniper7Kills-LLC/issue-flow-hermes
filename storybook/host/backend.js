// The stand-in for the backend of both pages. It answers from sample data and asks no host.
import { NORMAL } from '../samples/answers.js'

let answers = NORMAL

// A story gives only the answers that differ from the normal ones. The key is `<method> <path>`. A `*` is one part of a path.
export const startBackend = own => { answers = { ...NORMAL, ...own } }

// Change answers while the story runs, for example before a click on `Refresh`.
export const changeAnswers = own => { answers = { ...answers, ...own } }

// The two answers that are no data.
export const noAnswer = () => new Promise(() => {})
export const refusal = (status, detail) => () => { throw new Error(status + ': ' + JSON.stringify({ detail })) }

function answerFor(method, path) {
  const exact = answers[method + ' ' + path]
  if (exact !== undefined) return exact
  const parts = path.split('/')
  const key = Object.keys(answers).find(name => {
    const [ownMethod, ownPath] = name.split(' ')
    const own = ownPath.split('/')
    return ownMethod === method && own.length === parts.length && own.every((part, i) => part === '*' || part === parts[i])
  })
  return answers[key]
}

// The errors have the form that both hosts give: `<status>: <body>`.
export async function askBackend(method, address, body) {
  const { pathname, searchParams } = new URL(address, 'http://backend.test')
  const answer = answerFor(method, pathname)
  if (answer === undefined) refusal(404, 'The sample data has no answer for ' + method + ' ' + pathname)()
  const value = typeof answer === 'function' ? await answer({ body, query: searchParams, parts: pathname.split('/') }) : answer
  return structuredClone(value)
}
