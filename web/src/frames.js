// Frame extraction runs in the browser: no ffmpeg, no Lambda layer, no cost.
// We seek a hidden <video> and paint each frame onto a canvas.

const FRAME_INTERVAL_MS = 2000
const MAX_FRAMES = 120
const TARGET_WIDTH = 640
const JPEG_QUALITY = 0.72

export function probe(file) {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video')
    video.preload = 'metadata'
    video.muted = true
    video.src = URL.createObjectURL(file)
    video.onloadedmetadata = () => {
      resolve({
        duration: video.duration,
        width: video.videoWidth,
        height: video.videoHeight,
        url: video.src,
      })
    }
    video.onerror = () => reject(new Error('Could not read that video file.'))
  })
}

function seek(video, seconds) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('seek timed out')), 8000)
    const done = () => {
      clearTimeout(timer)
      video.removeEventListener('seeked', done)
      // Give the decoder a beat to actually paint the new frame.
      requestAnimationFrame(() => requestAnimationFrame(resolve))
    }
    video.addEventListener('seeked', done)
    video.currentTime = seconds
  })
}

export function plannedFrameCount(duration) {
  return Math.max(1, Math.min(MAX_FRAMES, Math.floor((duration * 1000) / FRAME_INTERVAL_MS)))
}

export async function extractFrames(file, duration, onProgress) {
  const count = plannedFrameCount(duration)
  const video = document.createElement('video')
  video.preload = 'auto'
  video.muted = true
  video.playsInline = true
  video.src = URL.createObjectURL(file)

  await new Promise((resolve, reject) => {
    video.onloadeddata = resolve
    video.onerror = () => reject(new Error('Could not decode that video.'))
  })

  const scale = Math.min(1, TARGET_WIDTH / (video.videoWidth || TARGET_WIDTH))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round((video.videoWidth || TARGET_WIDTH) * scale)
  canvas.height = Math.round((video.videoHeight || 360) * scale)
  const ctx = canvas.getContext('2d')

  const out = []
  for (let i = 0; i < count; i += 1) {
    const ms = i * FRAME_INTERVAL_MS
    try {
      await seek(video, Math.min(ms / 1000, Math.max(0, duration - 0.05)))
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
      const blob = await new Promise((r) => canvas.toBlob(r, 'image/jpeg', JPEG_QUALITY))
      if (blob) out.push({ ms, blob })
    } catch {
      // A single unreadable frame is not worth failing the whole run over.
    }
    onProgress?.(i + 1, count)
  }

  URL.revokeObjectURL(video.src)
  return out
}
