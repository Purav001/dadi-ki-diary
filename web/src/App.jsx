import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import golden from './golden.json'
import { createDemoReader } from './demoReader.js'
import { extractFrames, plannedFrameCount, probe } from './frames.js'
import { hasBackend, processJob, pollUntilDone, startJob, uploadAll } from './api.js'

const CONF_LABEL = {
  high: 'Clearly shown',
  medium: 'Inferred from the frames',
  low: "Dadi's call",
}

function Stage({ label, note }) {
  return (
    <div className="stage">
      <div className="spinner" aria-hidden="true" />
      <div>
        <p className="stage-label">{label}</p>
        {note && <p className="stage-note">{note}</p>}
      </div>
    </div>
  )
}

function Grounding({ g }) {
  const [open, setOpen] = useState(false)
  if (!g) return null

  return (
    <div className={`grounding ${open ? 'open' : ''}`}>
      <button className="chip-vague" onClick={() => setOpen(!open)}>
        <span className="vague-phrase">&ldquo;{g.phrase}&rdquo;</span>
        <span className="arrow">&rarr;</span>
        <span className="vague-amount">{g.amount || 'not measurable'}</span>
        <span className="chevron">{open ? '\u2212' : '+'}</span>
      </button>

      {open && (
        <dl className="grounding-body">
          <div>
            <dt>What the camera saw</dt>
            <dd>{g.observation || '\u2014'}</dd>
          </div>
          <div>
            <dt>How that became a number</dt>
            <dd>
              {g.why
                ? `${g.why} \u2192 ${g.amount}`
                : 'No measuring implement was visible, so no amount was claimed.'}
            </dd>
          </div>
        </dl>
      )}
    </div>
  )
}

function DemoReader({ step, reading, onRead }) {
  const active = reading?.step === step
  return (
    <>
      <button className="replay" onClick={() => onRead(step)}>
        {active && !reading.error ? '■ Stop reading' : '▶ Read quote aloud'}
      </button>
      {active && reading.error && <span role="alert">{reading.error}</span>}
    </>
  )
}

function Step({ step, frameUrl, playback }) {
  return (
    <li className={`step ${step.isCheckpoint ? 'checkpoint' : ''}`}>
      <div className="step-n">{step.n}</div>
      <div className="step-body">
        <p className="instruction">{step.instruction}</p>

        {step.visualCue && (
          <div className="cue">
            {frameUrl ? (
              <img src={frameUrl} alt={`What step ${step.n} should look like`} />
            ) : (
              <div className="cue-noframe" aria-hidden="true" />
            )}
            <p>
              <strong>Look for this:</strong> {step.visualCue}
            </p>
          </div>
        )}

        <Grounding g={step.grounding} />

        <div className="step-foot">
          {playback}
          <span className={`conf conf-${step.confidence}`}>
            {CONF_LABEL[step.confidence] || step.confidence}
          </span>
        </div>

        <p className="quote">
          <span>Dadi said:</span> &ldquo;{step.quote}&rdquo;
        </p>
      </div>
    </li>
  )
}

export default function App() {
  const [phase, setPhase] = useState('idle')
  const [stage, setStage] = useState('')
  const [note, setNote] = useState('')
  const [recipe, setRecipe] = useState(null)
  const [error, setError] = useState('')
  const [videoUrl, setVideoUrl] = useState(null)
  const [frameUrls, setFrameUrls] = useState({})
  const videoRef = useRef(null)
  const [reading, setReading] = useState(null)
  const { readQuote, stopReading } = useMemo(() => createDemoReader(setReading), [])

  useEffect(() => {
    // Browsers may load the list asynchronously on the first request.
    window.speechSynthesis?.getVoices()
    return stopReading
  }, [stopReading])

  const reset = () => {
    stopReading()
    setReading(null)
    setPhase('idle')
    setRecipe(null)
    setError('')
    setStage('')
    setNote('')
  }

  const loadDemo = () => {
    setVideoUrl(null)
    setFrameUrls({})
    setRecipe(golden)
    setPhase('done')
    setError('')
  }

  const onReplay = useCallback(
    (step) => {
      const el = videoRef.current
      if (!el || !videoUrl) return
      el.currentTime = step.tStart
      el.play()
      const stop = () => {
        if (el.currentTime >= step.tEnd) {
          el.pause()
          el.removeEventListener('timeupdate', stop)
        }
      }
      el.addEventListener('timeupdate', stop)
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    },
    [videoUrl],
  )

  async function handleFile(file) {
    if (!file) return
    setError('')

    if (!hasBackend) {
      setError('No API URL is configured. Run infra/deploy.sh, then set VITE_API in web/.env.')
      setPhase('error')
      return
    }
    if (file.size > 80 * 1024 * 1024) {
      setError('Please choose a video of up to 80 MB.')
      setPhase('error')
      return
    }

    try {
      setPhase('reading')
      setStage('Reading the video')
      const meta = await probe(file)
      setVideoUrl(meta.url)

      const count = plannedFrameCount(meta.duration)
      setNote(`${Math.round(meta.duration)}s of video \u2192 ${count} frames`)

      const blobs = await extractFrames(file, meta.duration, (i, n) => {
        setStage(`Pulling frames from the video (${i}/${n})`)
      })

      // Show checkpoint stills straight from the local blobs - no round trip.
      const urls = {}
      blobs.forEach((b) => {
        urls[b.ms] = URL.createObjectURL(b.blob)
      })
      setFrameUrls(urls)

      setPhase('uploading')
      setStage('Uploading to S3')
      const ext = file.name.split('.').pop().toLowerCase()
      const job = await startJob({ ext, duration: meta.duration, frameCount: blobs.length })

      await uploadAll(job, file, blobs, (i, n) => {
        setStage(`Uploading to S3 (${i}/${n})`)
      })

      setPhase('processing')
      setStage('Listening to Dadi')
      setNote('Transcribing Hinglish, then matching every sentence to what the camera saw')
      await processJob(job.jobId)

      const finished = await pollUntilDone(job.jobId, (s) => s && setStage(s))
      setRecipe(finished.recipe)
      setPhase('done')
    } catch (err) {
      setError(err.message || String(err))
      setPhase('error')
    }
  }

  const stats = useMemo(() => {
    if (!recipe) return null
    return [
      [recipe.steps.length, 'steps'],
      [recipe.groundedCount ?? 0, 'vague amounts measured'],
      [recipe.checkpointCount ?? 0, 'visual checkpoints'],
    ]
  }, [recipe])

  return (
    <div className="page">
      <header className="hero">
        <p className="kicker">Amazon Winter Hacks &middot; Andaaz Se</p>
        <h1>Dadi Ki Diary</h1>
        <p className="tagline">A recipe that remembers who taught it.</p>
      </header>

      {phase === 'idle' && (
        <section className="intro">
          <p className="pitch">
            Every winter she makes gajar ka halwa. Nobody ever wrote it down &mdash; and
            &ldquo;thoda sa&rdquo; comes with a gesture no microphone can hear.
            Record her once. We line up <em>what she says</em> with{' '}
            <em>what she does</em>, and give you a recipe a first-timer can actually cook.
          </p>

          <label className="dropzone">
            <input
              type="file"
              accept="video/*"
              onChange={(e) => handleFile(e.target.files?.[0])}
            />
            <span className="dz-icon">&#127909;</span>
            <span className="dz-main">Choose a cooking video</span>
            <span className="dz-sub">Up to 80 MB &middot; 3 minutes or less works best &middot; hands and pan in frame</span>
          </label>

          <button className="link-btn" onClick={loadDemo}>
            or see a finished recipe &rarr;
          </button>

          <ol className="how">
            <li>
              <strong>Transcribe</strong> her Hinglish commentary with word-level timing
            </li>
            <li>
              <strong>Watch</strong> the frames at those exact seconds
            </li>
            <li>
              <strong>Ground</strong> every vague amount in the utensil she actually used
            </li>
          </ol>
        </section>
      )}

      {['reading', 'uploading', 'processing'].includes(phase) && (
        <section className="working">
          <Stage label={stage} note={note} />
        </section>
      )}

      {phase === 'error' && (
        <section className="working">
          <div className="error-box">
            <p className="err-title">That didn&rsquo;t work</p>
            <p className="err-body">{error}</p>
            <div className="err-actions">
              <button onClick={reset}>Try another video</button>
              <button className="ghost" onClick={loadDemo}>
                See a finished recipe
              </button>
            </div>
          </div>
        </section>
      )}

      {phase === 'done' && recipe && (
        <section className="recipe">
          <div className="recipe-head">
            <h2>{recipe.title}</h2>
            <p>{videoUrl ? recipe.subtitle : 'Sample recipe · Quotes are read by a computer voice. No original recording is included.'}</p>
            {stats && (
              <ul className="stats">
                {stats.map(([n, label]) => (
                  <li key={label}>
                    <strong>{n}</strong>
                    <span>{label}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {videoUrl && (
            <video ref={videoRef} className="source-video" src={videoUrl} controls playsInline />
          )}

          <ol className="steps">
            {recipe.steps.map((s) => (
              <Step
                key={s.n}
                step={s}
                frameUrl={s.frameMs != null ? frameUrls[s.frameMs] : null}
                playback={videoUrl ? (
                  <button className="replay" onClick={() => onReplay(s)}>
                    &#9654; Hear Dadi say it
                  </button>
                ) : (
                  <DemoReader step={s} reading={reading} onRead={readQuote} />
                )}
              />
            ))}
          </ol>

          <button className="link-btn" onClick={reset}>
            &larr; Capture another recipe
          </button>
        </section>
      )}

      <footer className="foot">
        S3 &middot; Amazon Transcribe &middot; Claude on Amazon Bedrock &middot; Lambda &middot;
        DynamoDB &middot; Amplify Hosting
      </footer>
    </div>
  )
}
