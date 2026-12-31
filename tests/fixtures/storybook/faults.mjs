// Runs the rules of storybook/faults.mjs for tests/test_storybook.py.
// stdin: { map: views.json, ids: the stories of the build, story: what the check saw in one story }.
import { readFileSync } from 'node:fs'

import { faultsOf, missingStories, viewsOf } from '../../../storybook/faults.mjs'

const { map, ids, story } = JSON.parse(readFileSync(0, 'utf8'))
console.log(JSON.stringify({ faults: faultsOf({ ...story, views: viewsOf(map, story.id) }), missing: missingStories(map, ids) }))
