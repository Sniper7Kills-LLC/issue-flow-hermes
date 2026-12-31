import { expect, waitFor } from 'storybook/test'

import { noAnswer, refusal } from '../host/backend.js'
import { showDesktop } from '../host/desktop.js'
import { click, openIdea, openProject, openTab, sees } from '../host/person.js'
import { ALMANAC, GADGETS, LAB, LONG_NAME, PARKED, WIDGETS, project, registry } from '../samples/answers.js'

export default {
  title: 'Pages/Desktop',
  render: showDesktop
}

export const NoProjects = {
  parameters: { answers: { 'GET /projects': { projects: [] }, 'GET /ideas': { ideas: [] }, 'GET /clients/full': { clients: [] } } },
  play: async story => {
    await openTab(story, 'Projects')
    await sees(story, 'No project yet. Use Add project: choose a client, name the project, and say where its code comes from.')
  }
}

// The tab `Projects`, with two clients and three projects.
export const SeveralProjects = {
  play: async story => {
    await sees(story, 'acme (2)')
    await sees(story, 'borealis (1)')
    await sees(story, 'Runs on ' + LAB)
  }
}

export const Loading = {
  parameters: { answers: { 'GET /projects': noAnswer } },
  play: async story => { await sees(story, 'Projects: loading…') }
}

export const ReadFails = {
  parameters: { answers: { 'GET /projects': refusal(502, 'projects.py: no answer within 60 seconds') } },
  play: async story => {
    await sees(story, 'No answer: Projects.')
    await story.userEvent.click(await sees(story, 'Reasons'))
    await sees(story, 'Projects: projects.py: no answer within 60 seconds')
  }
}

export const MachineDoesNotAnswer = {
  parameters: { answers: { 'GET /projects/*/remote': { ok: false, error: 'no answer within 20 seconds' } } },
  play: async story => {
    await sees(story, LAB + ' did not answer. A question there can be missing here.')
    await sees(story, 'No answer: Board gadgets.')
  }
}

export const ParkedCards = {
  parameters: {
    answers: { 'GET /projects': registry([{ ...WIDGETS, openCards: PARKED, cards: { blocked: 3, done: 12 } }, GADGETS, ALMANAC]) }
  },
  play: async story => {
    await openProject(story, 'widgets')
    for (const { title } of PARKED) await sees(story, title)
    await click(story, PARKED[0].title)
    await sees(story, 'I recommend option 1.')
  }
}

export const LongNames = {
  parameters: {
    answers: {
      'GET /projects': registry([project(LONG_NAME, 'acme'), project('widgets', LONG_NAME), GADGETS])
    }
  },
  play: async story => {
    await sees(story, LONG_NAME)
    const page = story.canvasElement.querySelector('.ifp-page')
    await waitFor(() => expect(page.scrollWidth).toBeLessThanOrEqual(page.clientWidth))
  }
}

export const OneProject = {
  play: async story => {
    await openProject(story, 'widgets')
    await sees(story, 'Project details')
    await sees(story, 'Work in progress')
  }
}

export const ProjectOnAnotherMachine = {
  play: async story => {
    await openProject(story, 'gadgets')
    await sees(story, '#7 Count the screws')
    await story.userEvent.click(await sees(story, 'PM digest'))
    await sees(story, /In work: one issue\./)
  }
}

// The tab `Ideas`.
export const Ideas = {
  play: async story => {
    await openTab(story, 'Ideas')
    await sees(story, 'Tool rental')
    await sees(story, 'Clarifications, round 1')
  }
}

export const OneIdea = {
  play: async story => {
    await openIdea(story, 'Repair guide', 'Open the interview')
    await sees(story, 'One agent interviews you about the idea. Start the team when the brief is written.')
    await click(story, 'Start the team')
    await sees(story, 'The interview has not written a brief yet. Start the team with what is in idea.md?')
  }
}

// The tab `Clients`.
export const Clients = {
  play: async story => {
    await openTab(story, 'Clients')
    await sees(story, 'corner-shop')
  }
}

// The page of the plugin in the settings of the app.
export const Settings = {
  parameters: { part: 'settings' },
  play: async ({ canvas }) => {
    const field = await canvas.findByLabelText('Data directory')
    await waitFor(() => expect(field).toHaveValue('/home/someone/src'))
  }
}
