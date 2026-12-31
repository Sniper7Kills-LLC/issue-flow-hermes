// What a person does and sees on a page, for the `play` functions.
import { expect, waitFor } from 'storybook/test'

// Wait until a visible element has the text. The desktop page keeps the parts of its other tabs and hides them.
export async function sees({ canvas }, text) {
  let found
  await waitFor(() => {
    found = canvas.queryAllByText(text).find(element => element.checkVisibility())
    expect(found, 'nothing visible has the text ' + text).toBeTruthy()
  })
  return found
}

// `getByRole` leaves out a hidden control. A control can be off while a request runs, so the click waits for it.
export async function click({ canvas, userEvent }, name, role = 'button') {
  const control = await canvas.findByRole(role, { name })
  await waitFor(() => expect(control).toBeEnabled())
  await userEvent.click(control)
}

export async function fill({ canvas, userEvent }, label, text) {
  const field = await canvas.findByLabelText(label)
  await waitFor(() => expect(field).toBeEnabled())
  await userEvent.clear(field)
  await userEvent.type(field, text)
  return field
}

export async function choose({ canvas, userEvent }, label, option) {
  const list = await canvas.findByLabelText(label)
  await waitFor(() => expect(list).toBeEnabled())
  await userEvent.selectOptions(list, option)
}

export const openTab = (story, name) => click(story, name, 'tab')
export const openProject = (story, slug) => click(story, slug + ', open project')

export async function openIdea(story, name, control) {
  await openTab(story, 'Ideas')
  const row = (await sees(story, name)).closest('[data-ifp-idea-row]')
  await waitFor(() => expect([...row.querySelectorAll('button')].map(button => button.textContent)).toContain(control))
  await story.userEvent.click([...row.querySelectorAll('button')].find(button => button.textContent === control))
}

// Mark the part that a story of `Blocks/` or `Components/` is about, and scroll to it.
export function mark(element) {
  element.classList.add('host-shown')
  element.scrollIntoView({ block: element.offsetHeight > window.innerHeight ? 'start' : 'center' })
}
