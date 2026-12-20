import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { createDemoReader } from '../src/demoReader.js'

const { steps } = JSON.parse(readFileSync(new URL('../src/golden.json', import.meta.url)))

function setup() {
  const state = { cancelled: 0 }
  const browser = {
    SpeechSynthesisUtterance: class {
      constructor(text) { this.text = text }
    },
    speechSynthesis: {
      getVoices: () => [{ lang: 'en-IN', localService: true }, { lang: 'hi-IN' }],
      speak(utterance) { state.audio = utterance; utterance.onstart() },
      cancel() { state.cancelled++ },
    },
  }
  const reader = createDemoReader(value => { state.reading = value }, browser)
  return { ...reader, state }
}

test('plays each sample in Hindi and resets on completion', () => {
  const { readQuote, state } = setup()
  for (const step of steps) {
    readQuote(step)
    assert.equal(state.audio.lang, 'hi-IN')
    assert.equal(state.audio.text, step.quoteHi)
    state.audio.onend()
    assert.equal(state.reading, null)
  }
})

test('switching steps cancels the old voice and a second click stops the new one', () => {
  const { readQuote, state } = setup()
  readQuote(steps[0])
  const first = state.audio
  readQuote(steps[1])
  first.onerror()
  first.onend()
  assert.equal(state.reading.step, steps[1])
  readQuote(steps[1])
  assert.equal(state.cancelled, 2)
  assert.equal(state.reading, null)
})

test('retries with local speech and reports playback failure', () => {
  const { readQuote, state } = setup()
  readQuote(steps[0])
  state.audio.onerror()
  assert.equal(state.audio.text, steps[0].quote)
  assert.equal(state.audio.lang, 'en-IN')
  state.audio.onerror()
  assert.ok(state.reading.error)
})

test('reports missing browser support', () => {
  let reading
  createDemoReader(value => { reading = value }, {}).readQuote(steps[0])
  assert.match(reading.error, /unavailable/)
})
