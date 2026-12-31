import { expect } from 'storybook/test'

import { refusal } from '../host/backend.js'
import { showDashboard } from '../host/dashboard.js'
import { click, fill, mark, sees } from '../host/person.js'
import { WIDGETS, registry } from '../samples/answers.js'

const ONE_PROJECT = { 'GET /projects': registry([WIDGETS]) }

export default {
  title: 'Blocks/Dashboard',
  render: showDashboard,
  parameters: { answers: ONE_PROJECT }
}

async function fillProject(story) {
  await click(story, 'Add project')
  await fill(story, 'Client', 'acme')
  await fill(story, 'Path of the clone', '/home/someone/src/acme/shelf-labels')
  return fill(story, 'Project slug', 'shelf-labels')
}

export const AddProject = {
  play: async story => { mark((await fillProject(story)).closest('section')) }
}

// The form keeps the text and shows the error.
export const AddProjectFails = {
  parameters: { answers: { 'POST /projects': refusal(502, 'projects.py: the folder is no git repository') } },
  play: async story => {
    const field = await fillProject(story)
    const form = field.closest('section')
    await story.userEvent.click([...form.querySelectorAll('button')].find(button => button.textContent === 'Add project'))
    mark(await sees(story, 'projects.py: the folder is no git repository'))
    await expect(field).toHaveValue('shelf-labels')
  }
}

export const Usage = {
  play: async story => {
    await click(story, 'Usage')
    mark((await sees(story, 'Usage of widgets (board if-widgets)')).closest('.ifp-panel'))
  }
}

export const ChannelOfAProject = {
  play: async story => {
    await click(story, 'Edit channel')
    mark((await story.canvas.findByPlaceholderText('channel id, empty to unbind')).parentElement)
  }
}

export const RemoveProject = {
  play: async story => {
    await click(story, 'Remove')
    mark((await sees(story, 'Remove widgets from the registry and unbind its channel? The clone and the board stay.')).parentElement)
  }
}
