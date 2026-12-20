export function createDemoReader(setReading, browser = window) {
  const synth = browser.speechSynthesis
  let active = null

  function stopReading() {
    if (!active) return
    clearTimeout(active.timer)
    active = null
    synth.cancel()
  }

  function readQuote(step) {
    const stopping = active?.step === step
    stopReading()
    setReading(null)
    if (stopping) return

    if (!synth || !browser.SpeechSynthesisUtterance) {
      setReading({ step, error: 'Read-aloud is unavailable in this browser. Try Chrome or Edge.' })
      return
    }

    const voices = synth.getVoices()
    const hindi = step.quoteHi && voices.find(v => /^hi[-_]/i.test(v.lang))
    const local = voices.find(v => v.localService && /^en[-_]IN$/i.test(v.lang))
      || voices.find(v => v.localService && /^en[-_]/i.test(v.lang))

    function speak(voice, text, retry) {
      const utterance = new browser.SpeechSynthesisUtterance(text)
      if (voice) utterance.voice = voice
      utterance.lang = voice?.lang || 'en-IN'
      const current = { step, utterance }
      active = current
      setReading({ step })
      const fail = () => {
        if (active !== current) return
        stopReading()
        if (retry) speak(local, step.quote, false)
        else setReading({ step, error: 'Couldn’t play the quote. Check your device’s speech voices or try another browser.' })
      }
      current.timer = setTimeout(fail, 6000)
      utterance.onstart = () => clearTimeout(current.timer)
      utterance.onerror = fail
      utterance.onend = () => {
        if (active !== current) return
        clearTimeout(current.timer)
        active = null
        setReading(null)
      }
      try {
        synth.speak(utterance)
      } catch {
        fail()
      }
    }

    if (hindi) speak(hindi, step.quoteHi, true)
    else speak(local, step.quote, false)
  }

  return { readQuote, stopReading }
}
