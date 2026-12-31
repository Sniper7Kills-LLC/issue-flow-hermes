import { expect } from 'storybook/test'

import { changeAnswers, refusal } from '../host/backend.js'
import { showDesktop } from '../host/desktop.js'
import { choose, click, fill, mark, openIdea, openProject, openTab, sees } from '../host/person.js'
import { ALMANAC, LAB, MOVE_FAILED, PARKED, WIDGETS, registry } from '../samples/answers.js'

export default {
  title: 'Blocks/Desktop',
  render: showDesktop
}

const boxOf = async (story, title) => (await sees(story, title)).parentElement

async function fillProject(story) {
  await openTab(story, 'Projects')
  await click(story, 'Add project')
  await choose(story, 'Client', 'acme')
  return fill(story, 'Project name (slug)', 'shelf-labels')
}

export const AddProject = {
  play: async story => {
    await fillProject(story)
    await sees(story, 'Board: if-shelf-labels.')
    mark(await boxOf(story, 'Where does the code come from?'))
  }
}

// The form keeps the text and shows the error.
export const AddProjectFails = {
  parameters: { answers: { 'POST /projects': refusal(502, 'projects.py: the repository could not be created') } },
  play: async story => {
    const field = await fillProject(story)
    await click(story, 'Add project')
    mark(await sees(story, 'projects.py: the repository could not be created'))
    await expect(field).toHaveValue('shelf-labels')
  }
}

export const NextStep = {
  parameters: {
    answers: { 'GET /projects': registry([{ ...WIDGETS, state: { exists: true, configured: false, spec: false, openCards: 0 } }]) }
  },
  play: async story => {
    await openProject(story, 'widgets')
    mark(await boxOf(story, 'Next step'))
  }
}

export const ResumePlan = {
  parameters: {
    answers: {
      'GET /projects': registry([{
        ...WIDGETS,
        state: { exists: true, configured: false, spec: false, openCards: 0, planning: { skill: 'project-planner', stage: 'interview', waitingFor: 'answers', openQuestions: 2 } }
      }])
    }
  },
  play: async story => {
    await openProject(story, 'widgets')
    mark(await boxOf(story, 'Planning is at the stage "interview". 2 questions wait for your answer.'))
  }
}

export const Usage = {
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, 'Usage')
    mark((await boxOf(story, 'Usage of widgets (board if-widgets)')).parentElement)
  }
}

export const ChannelOfAProject = {
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, 'Edit channel')
    mark(await story.canvas.findByRole('group', { name: 'Discord channel of widgets' }))
    await sees(story, 'Unbind the channel')
  }
}

export const Specification = {
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, 'Spec')
    await sees(story, 'Name the shelves by their number.')
    mark((await boxOf(story, 'Spec of widgets (review)')).parentElement)
  }
}

async function previewMove(story) {
  await openProject(story, 'widgets')
  await click(story, 'Move to another machine')
  await choose(story, 'Destination machine', LAB)
  await click(story, 'Show what will happen')
  return sees(story, `widgets moves from this machine to ${LAB}.`)
}

export const MovePreview = {
  play: async story => { mark((await previewMove(story)).closest('details').parentElement) }
}

export const MoveQuestion = {
  play: async story => {
    await previewMove(story)
    await click(story, 'Move the project')
    mark(await boxOf(story, `Move widgets to ${LAB}?`))
    await sees(story, '2 files that are not committed stay on the old machine.')
  }
}

export const MoveFails = {
  parameters: { answers: { 'GET /projects/widgets/transfer': MOVE_FAILED } },
  play: async story => {
    await openProject(story, 'widgets')
    await sees(story, 'Push the branches: failed')
    mark((await story.canvas.findByRole('button', { name: 'Continue' })).parentElement.parentElement.parentElement)
  }
}

// Two machines count as owner of one project.
export const OwnerQuestion = {
  parameters: {
    answers: {
      'GET /machines/lab.example/projects': { machine: LAB, ok: true, error: null, projects: [{ slug: 'widgets', key: 'key-widgets', owned: true }, { slug: 'gadgets', key: 'key-gadgets', owned: true }] }
    }
  },
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, 'It runs on ' + LAB)
    mark(await boxOf(story, `Name ${LAB} as the owner of widgets? This machine then only shows it.`))
  }
}

// Another window answered the card while the operator wrote. The text stays.
export const AnswerWithoutItsCard = {
  parameters: { answers: { 'GET /projects': registry([{ ...WIDGETS, openCards: PARKED }, ALMANAC]) } },
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, PARKED[0].title)
    await fill(story, 'Your answer', 'The price of ten months.')
    changeAnswers({ 'GET /projects': registry([WIDGETS, ALMANAC]) })
    await click(story, 'Refresh')
    mark(await boxOf(story, 'This card is not open any more.'))
    await expect(await story.canvas.findByLabelText('Your answer')).toHaveValue('The price of ten months.')
  }
}

export const NewIdea = {
  play: async story => {
    await openTab(story, 'Ideas')
    await click(story, 'Plan an idea with the team')
    await fill(story, 'Working name', 'Night market')
    await expect(await story.canvas.findByLabelText('Slug')).toHaveValue('night-market')
  }
}

export const QuestionsOfAnIdea = {
  play: async story => {
    await openIdea(story, 'Tool rental', 'Answer 3 questions')
    await sees(story, 'Who rents the first tools?')
    await click(story, 'Choose all recommended')
    await sees(story, '2 of 3 answered; the others stay open.')
    mark(await boxOf(story, 'Questions'))
  }
}

export const HandOffOfAnIdea = {
  play: async story => {
    await openIdea(story, 'Price list', 'Open')
    await click(story, 'Show what will be made')
    await sees(story, 'acme-workshop/price-tags')
    mark((await story.canvas.findByRole('table')).parentElement)
  }
}

export const EditClient = {
  play: async story => {
    await openTab(story, 'Clients')
    const row = (await sees(story, 'corner-shop')).parentElement.parentElement
    await story.userEvent.click([...row.querySelectorAll('button')].find(button => button.textContent === 'Edit'))
    await fill(story, 'GitHub owner', 'corner-shop')
    mark(row)
  }
}
