/** Pleasant, zero-dependency Web Audio API completion chime. */

const SOUND_KEY = 'videoredoc.notifySound'
let sharedCtx: AudioContext | null = null

function getAudioContext(): AudioContext | null {
  if (typeof window === 'undefined') return null
  const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  if (!Ctor) return null
  if (!sharedCtx) {
    sharedCtx = new Ctor()
  }
  if (sharedCtx.state === 'suspended') {
    void sharedCtx.resume().catch(() => {})
  }
  return sharedCtx
}

export function loadSoundEnabled(): boolean {
  try {
    const saved = localStorage.getItem(SOUND_KEY)
    return saved === null ? true : saved === '1'
  } catch {
    return true
  }
}

export function saveSoundEnabled(enabled: boolean): void {
  try {
    localStorage.setItem(SOUND_KEY, enabled ? '1' : '0')
  } catch {
    // Ignore storage failures
  }
}

export function unlockAudioOnGesture(): void {
  const ctx = getAudioContext()
  if (ctx && ctx.state === 'suspended') {
    void ctx.resume().catch(() => {})
  }
}

/** Play a warm, pleasant ascending major-triad bell chime (C5 -> E5 -> G5 -> C6). */
export function playCompletionChime(): void {
  const ctx = getAudioContext()
  if (!ctx) return
  try {
    const now = ctx.currentTime + 0.02
    const notes: [number, number, number][] = [
      [523.25, 0.0, 0.14],   // C5
      [659.25, 0.11, 0.14],  // E5
      [783.99, 0.22, 0.15],  // G5
      [1046.5, 0.34, 0.18],  // C6
    ]
    for (const [freq, offset, peak] of notes) {
      const osc = ctx.createOscillator()
      const harmonic = ctx.createOscillator()
      const gain = ctx.createGain()
      const harmGain = ctx.createGain()

      osc.type = 'sine'
      osc.frequency.setValueAtTime(freq, now + offset)
      harmonic.type = 'triangle'
      harmonic.frequency.setValueAtTime(freq * 2, now + offset)

      gain.gain.setValueAtTime(0.0001, now + offset)
      gain.gain.exponentialRampToValueAtTime(peak, now + offset + 0.022)
      gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.72)

      harmGain.gain.setValueAtTime(0.0001, now + offset)
      harmGain.gain.exponentialRampToValueAtTime(peak * 0.18, now + offset + 0.018)
      harmGain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.32)

      osc.connect(gain)
      harmonic.connect(harmGain)
      harmGain.connect(gain)
      gain.connect(ctx.destination)

      osc.start(now + offset)
      harmonic.start(now + offset)
      osc.stop(now + offset + 0.76)
      harmonic.stop(now + offset + 0.36)
    }
  } catch {
    // Ignore audio playback errors when browser blocks autoplay
  }
}
