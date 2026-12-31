import { expect, waitFor } from 'storybook/test'

import { noAnswer, refusal } from '../host/backend.js'
import { showDashboard } from '../host/dashboard.js'
import { sees } from '../host/person.js'
import { ALMANAC, GADGETS, LAB, LONG_NAME, WIDGETS, project, registry } from '../samples/answers.js'

export default {
  title: 'Pages/Dashboard',
  render: showDashboard
}

export const NoProjects = {
  parameters: { answers: { 'GET /projects': { projects: [] } } },
  play: async story => { await sees(story, 'No project yet. Use Add project.') }
}

export const SeveralProjects = {
  play: async story => {
    await sees(story, 'acme (2)')
    await sees(story, 'borealis (1)')
    await sees(story, 'done 30')
  }
}

export const Loading = {
  parameters: { answers: { 'GET /projects': noAnswer } },
  play: async story => { await sees(story, 'Loading') }
}

export const ReadFails = {
  parameters: { answers: { 'GET /projects': refusal(502, 'projects.py: no answer within 60 seconds') } },
  play: async story => { await sees(story, 'projects.py: no answer within 60 seconds') }
}

// The page does not read the board of another machine. It shows only the badge.
export const ProjectOnAnotherMachine = {
  parameters: { answers: { 'GET /projects': registry([GADGETS]) } },
  play: async story => {
    await sees(story, 'Runs on ' + LAB)
    await sees(story, 'on ' + LAB)
  }
}

export const BlockedCards = {
  parameters: { answers: { 'GET /projects': registry([{ ...WIDGETS, cards: { blocked: 3, done: 12, running: 1 } }, ALMANAC]) } },
  play: async story => { await sees(story, 'blocked 3') }
}

export const LongNames = {
  parameters: { answers: { 'GET /projects': registry([project(LONG_NAME, 'acme'), project('widgets', LONG_NAME)]) } },
  play: async story => {
    await sees(story, LONG_NAME)
    const page = document.scrollingElement
    await waitFor(() => expect(page.scrollWidth).toBeLessThanOrEqual(page.clientWidth))
  }
}
