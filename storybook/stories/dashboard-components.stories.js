import { showDashboard } from '../host/dashboard.js'
import { mark, sees } from '../host/person.js'
import { WIDGETS, registry } from '../samples/answers.js'

export default {
  title: 'Components/Dashboard',
  render: showDashboard
}

export const CardCounts = {
  parameters: { answers: { 'GET /projects': registry([WIDGETS]) } },
  play: async story => { mark((await sees(story, 'done 12')).parentElement) }
}

// The board could not be read.
export const CardCountsUnavailable = {
  parameters: { answers: { 'GET /projects': registry([{ ...WIDGETS, cards: null }]) } },
  play: async story => { mark(await sees(story, 'unavailable')) }
}
