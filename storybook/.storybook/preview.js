import {
  PLAY_FUNCTION_THREW_EXCEPTION, STORY_ERRORED, STORY_FINISHED, STORY_MISSING, STORY_THREW_EXCEPTION, UNHANDLED_ERRORS_WHILE_PLAYING
} from 'storybook/internal/core-events'
import { addons } from 'storybook/preview-api'

import { drawnViews } from '../host/drawn.js'
import '../host/host.css'

// What `npm run check` reads from the page of a story.
const review = (window.__STORY_REVIEW__ = { finished: false, errors: [], drawnViews })
const channel = addons.getChannel()
const textOf = error => String(error?.message || error?.description || error?.title || error)

channel.on(STORY_FINISHED, ({ status }) => {
  if (status === 'error' && !review.errors.length) review.errors.push('the story ended with an error')
  review.finished = true
})
for (const event of [STORY_THREW_EXCEPTION, STORY_ERRORED, PLAY_FUNCTION_THREW_EXCEPTION]) {
  channel.on(event, error => { review.errors.push(textOf(error)); review.finished = true })
}
channel.on(UNHANDLED_ERRORS_WHILE_PLAYING, errors => { review.errors.push(...errors.map(textOf)); review.finished = true })
channel.on(STORY_MISSING, () => { review.errors.push('the story is missing'); review.finished = true })

export default {
  parameters: {
    layout: 'fullscreen',
    controls: { disable: true },
    options: { storySort: { order: ['Pages', 'Blocks', 'Components'] } }
  }
}
