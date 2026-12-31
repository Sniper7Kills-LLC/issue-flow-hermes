import { refusal } from '../host/backend.js'
import { showDesktop } from '../host/desktop.js'
import { mark, openIdea, openProject, openTab, sees } from '../host/person.js'

export default {
  title: 'Components/Desktop',
  render: showDesktop
}

export const PlanningStages = {
  play: async story => {
    await openIdea(story, 'Price list', 'Open')
    mark(await story.canvas.findByRole('list', { name: 'Planning stages' }))
  }
}

export const CardCounts = {
  play: async story => {
    await openProject(story, 'widgets')
    mark((await sees(story, 'done 12')).parentElement)
  }
}

// A source whose first read failed.
export const SourceThatFails = {
  parameters: { answers: { 'GET /clients/full': refusal(502, 'projects.py: no answer within 60 seconds') } },
  play: async story => {
    await openTab(story, 'Clients')
    mark((await sees(story, 'projects.py: no answer within 60 seconds')).parentElement)
  }
}

export const BoardThatFails = {
  parameters: { answers: { 'GET /projects/*/remote': { ok: false, error: 'no answer within 20 seconds' } } },
  play: async story => {
    await openProject(story, 'gadgets')
    mark((await sees(story, 'Board unavailable.')).parentElement)
  }
}
