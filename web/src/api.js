const BASE = (import.meta.env.VITE_API || '').replace(/\/$/, '')

async function call(path, options) {
  const res = await fetch(`${BASE}/${path}`, options)
  const text = await res.text()
  let body
  try {
    body = JSON.parse(text)
  } catch {
    throw new Error(`Server returned non-JSON (${res.status})`)
  }
  if (!res.ok) throw new Error(body.error || `Request failed (${res.status})`)
  return body
}

export function startJob({ ext, duration, frameCount }) {
  return call('?action=start', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ext, duration, frameCount }),
  })
}

export function processJob(jobId) {
  return call('?action=process', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ jobId }),
  })
}

export function getJob(jobId) {
  return call(`?action=job&id=${encodeURIComponent(jobId)}`)
}

async function put(url, blob, contentType) {
  const res = await fetch(url, {
    method: 'PUT',
    headers: { 'content-type': contentType },
    body: blob,
  })
  if (!res.ok) throw new Error(`Upload failed (${res.status})`)
}

export async function uploadAll({ videoUrl, frames }, file, frameBlobs, onProgress) {
  const total = frameBlobs.length + 1
  let done = 0
  const tick = () => onProgress?.(++done, total)

  const ext = file.name.split('.').pop().toLowerCase()
  await put(videoUrl, file, `video/${ext === 'mov' ? 'quicktime' : ext}`)
  tick()

  const byMs = new Map(frames.map((f) => [f.ms, f.url]))
  const queue = [...frameBlobs]
  const workers = Array.from({ length: 6 }, async () => {
    while (queue.length) {
      const item = queue.shift()
      const url = byMs.get(item.ms)
      if (url) await put(url, item.blob, 'image/jpeg')
      tick()
    }
  })
  await Promise.all(workers)
}

export function pollUntilDone(jobId, onStage, intervalMs = 2500) {
  return new Promise((resolve, reject) => {
    const started = Date.now()
    const tick = async () => {
      try {
        const job = await getJob(jobId)
        onStage?.(job.stage)
        if (job.status === 'done') return resolve(job)
        if (job.status === 'error') return reject(new Error(job.error || 'Processing failed'))
        if (Date.now() - started > 15 * 60 * 1000) {
          return reject(new Error('Timed out waiting for the recipe'))
        }
        setTimeout(tick, intervalMs)
      } catch (err) {
        reject(err)
      }
    }
    tick()
  })
}

export const hasBackend = Boolean(BASE)
