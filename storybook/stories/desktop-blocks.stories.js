import { expect } from 'storybook/test'

import { changeAnswers, noAnswer, refusal } from '../host/backend.js'
import { showDesktop } from '../host/desktop.js'
import { choose, click, fill, mark, openIdea, openProject, openTab, sees } from '../host/person.js'
import {
  ALMANAC, HOLD, LAB, LEFT_AFTER_A_STOPPED_CLEAR, LEFT_NOTHING, LEFT_NOTHING_ONLY_HERE, LEFT_ONLY_HERE, MOVE_DONE, MOVE_FAILED,
  MOVE_FAILED_AT_BOARD, MOVE_PREVIEW_WITH_CARDS, MOVE_RECORD, PARKED, WIDGETS, registry
} from '../samples/answers.js'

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

export const MovePreviewWithCards = {
  parameters: { answers: { 'POST /projects/widgets/transfer': MOVE_PREVIEW_WITH_CARDS } },
  play: async story => {
    const title = await previewMove(story)
    await sees(story, 'Open cards that move: 2')
    await sees(story, `${LAB} has no profile ops. The card waits there.`)
    mark(title.closest('details').parentElement)
  }
}

export const MoveStepsWithCards = {
  parameters: { answers: { 'GET /projects/widgets/transfer': MOVE_FAILED_AT_BOARD } },
  play: async story => {
    await openProject(story, 'widgets')
    await sees(story, 'Move the cards: failed')
    mark((await story.canvas.findByRole('button', { name: 'Continue' })).parentElement.parentElement.parentElement)
  }
}

export const MoveStillToDo = {
  parameters: { answers: { 'GET /projects/gadgets/transfer': MOVE_DONE } },
  play: async story => {
    await openProject(story, 'gadgets')
    await sees(story, `gadgets runs on ${LAB} now.`)
    mark((await sees(story, 'Still to do')).parentElement.parentElement)
  }
}

export const MoveRecord = {
  parameters: { answers: { 'GET /projects/widgets/transfer': MOVE_RECORD } },
  play: async story => {
    await openProject(story, 'widgets')
    await sees(story, 'Still to do')
    mark((await sees(story, /^Moved from .* at noon\.$/)).parentElement)
  }
}

export const HoldQuestion = {
  play: async story => {
    await openProject(story, 'widgets')
    await click(story, 'Hold the project')
    const field = await fill(story, 'Reason', HOLD.reason)
    await sees(story, 'The pinned message of the channel shows the reason.')
    mark(field.closest('div').parentElement.parentElement)
  }
}

export const ProjectOnHold = {
  parameters: { answers: { 'GET /projects': registry([{ ...WIDGETS, hold: HOLD }]) } },
  play: async story => {
    await openProject(story, 'widgets')
    await sees(story, 'On hold: Wait for Jo. Released by: Jo. Since noon.')
    await click(story, 'Release the hold')
    mark((await sees(story, 'Release the hold? The PM can start cards again.')).parentElement)
  }
}

// `gadgets` runs on another machine, so this one can list what is still here.
async function openLeftovers(story, { read = true } = {}) {
  await openProject(story, 'gadgets')
  await sees(story, 'What is still here')
  if (read) await click(story, 'What is still here')
}

// The block of the button and of what it has read.
const markLeftovers = async story => mark((await story.canvas.findByRole('button', { name: 'What is still here' })).parentElement.parentElement)

export const LeftoversNotRead = {
  play: async story => {
    await openLeftovers(story, { read: false })
    await markLeftovers(story)
  }
}

export const LeftoversReading = {
  parameters: { answers: { 'GET /projects/gadgets/leftovers': noAnswer } },
  play: async story => {
    await openLeftovers(story)
    await sees(story, 'Reading. This can take a minute.')
    await markLeftovers(story)
  }
}

export const LeftoversOnlyHere = {
  parameters: { answers: { 'GET /projects/gadgets/leftovers': LEFT_ONLY_HERE } },
  play: async story => {
    await openLeftovers(story)
    await sees(story, 'commits on branch issue/45-stock-of-a-shelf')
    await markLeftovers(story)
  }
}

export const LeftoversNothingOnlyHere = {
  parameters: { answers: { 'GET /projects/gadgets/leftovers': LEFT_NOTHING_ONLY_HERE } },
  play: async story => {
    await openLeftovers(story)
    await sees(story, 'Nothing here would be lost.')
    await markLeftovers(story)
  }
}

export const LeftoversNothingLeft = {
  parameters: { answers: { 'GET /projects/gadgets/leftovers': LEFT_NOTHING } },
  play: async story => {
    await openLeftovers(story)
    await sees(story, 'Nothing of this project is left on this machine.')
    await markLeftovers(story)
  }
}

export const LeftoversClearStopped = {
  parameters: { answers: { 'GET /projects/gadgets/leftovers': LEFT_AFTER_A_STOPPED_CLEAR } },
  play: async story => {
    await openLeftovers(story)
    await sees(story, /^an earlier clear stopped, /)
    await sees(story, 'python3 ~/.hermes/issue-flow/projects.py leftovers --slug gadgets --clear')
    await markLeftovers(story)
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
