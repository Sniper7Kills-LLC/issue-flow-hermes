// What `npm run check` finds wrong with one opened story. This file needs no package, so tests/test_storybook.py runs it.

// The views that views.json gives to a story: a list of [page, view].
export const viewsOf = (map, id) =>
  Object.entries(map).flatMap(([page, views]) => Object.keys(views).filter(view => views[view] === id).map(view => [page, view]))

const oneLine = text => String(text).trim().split('\n')[0]

// `asked`: each address that the story asked for. `base`: the address of the static build. A `data:` or `blob:` address asks nobody.
// `drawn`: the names of the views that are on the page at the end of the story.
export function faultsOf({ id, errors, asked, base, drawn, views }) {
  const foreign = asked.filter(address => !address.startsWith(base) && !/^(data|blob|about):/.test(address))
  return [
    ...errors.map(error => `${id}: the story fails: ${oneLine(error)}`),
    ...[...new Set(foreign)].map(address => `${id}: the story asks for something outside of the static build: ${address}`),
    ...views.filter(([, view]) => !drawn.includes(view)).map(([page, view]) => `${id}: the view ${view} of the ${page} page is not drawn`)
  ]
}

// The ids of views.json that the static build does not have.
export const missingStories = (map, ids) =>
  Object.values(map).flatMap(views => Object.values(views)).filter((id, i, all) => all.indexOf(id) === i && !ids.includes(id))
    .map(id => `${id}: the story is in storybook/views.json and not in the static build`)
