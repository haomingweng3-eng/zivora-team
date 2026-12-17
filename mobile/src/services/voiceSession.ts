import { unifiedBridge } from './bridge'
import { cloudClient } from './cloudClient'

export type Phase = 'listening' | 'transcribing' | 'thinking' | 'speaking' | 'paused'

function wav(samples: Int16Array) {
  const header = new DataView(new ArrayBuffer(44))
  const tag = (offset: number, name: string) => {
    for (let i = 0; i < name.length; i++) header.setUint8(offset + i, name.charCodeAt(i))
  }
  tag(0, 'RIFF')
  header.setUint32(4, 36 + samples.byteLength, true)
  tag(8, 'WAVEfmt ')
  header.setUint32(16, 16, true)
  header.setUint16(20, 1, true)
  header.setUint16(22, 1, true)
  header.setUint32(24, 16000, true)
  header.setUint32(28, 32000, true)
  header.setUint16(32, 2, true)
  header.setUint16(34, 16, true)
  tag(36, 'data')
  header.setUint32(40, samples.byteLength, true)
  return new Blob([header.buffer, new Uint8Array(samples)], { type: 'audio/wav' })
}

async function bounded<T>(ms: number, job: Promise<T>, cancel?: () => void) {
  let timer: number | undefined
  try {
    return await Promise.race([job, new Promise<never>((_, reject) => {
      timer = window.setTimeout(() => { reject(new Error('语音请求超时')); cancel?.() }, ms)
    })])
  } finally { window.clearTimeout(timer) }
}

export class VoiceSession {
  private phase: Phase = 'listening'
  private muted = false
  private lifetime = new AbortController()
  private segment = new AbortController()
  private onPause: () => void
  private playback?: AbortController
  private stream?: MediaStream
  private context?: AudioContext
  private processor?: ScriptProcessorNode
  private frames: Int16Array[] = []
  private silence = 0
  private voiced = 0
  private dictation = false
  private deviceOnly = false
  private timer?: number
  private micGeneration = 0
  private thread: string
  private bot: string
  private update: (phase: Phase, caption: string) => void

  constructor(thread: string, bot: string, update: (phase: Phase, caption: string) => void, pause: () => void) {
    this.onPause = pause
    this.thread = thread
    this.bot = bot
    this.update = update
  }

  private get closed() { return this.lifetime.signal.aborted }

  private show(phase: Phase, caption: string) {
    if (this.closed) return
    this.phase = phase
    this.update(phase, caption)
  }

  async start() {
    if (this.closed || this.muted) return
    if (!cloudClient.isConfigured()) return this.show('paused', '请先在设置中连接云端电脑')
    const generation = ++this.micGeneration
    this.show('listening', '请说话…')
    try {
      const ready = await bounded(2500, unifiedBridge.beginVoiceCall()).catch(() => false)
      if (this.closed || this.muted || generation !== this.micGeneration) return
      if (!ready) return this.onPause()
      this.dictation = false
      const pending = navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      }).then(stream => {
        if (this.closed || this.muted || generation !== this.micGeneration) {
          stream.getTracks().forEach(t => t.stop())
          return null
        }
        return stream
      })
      const stream = await bounded(12000, pending)
      if (!stream) return
      this.stream = stream
      for (const track of stream.getAudioTracks()) {
        track.onended = track.onmute = () => {
          if (!this.closed && generation === this.micGeneration) this.onPause()
        }
      }
      const ctx = this.context = new AudioContext({ sampleRate: 16000 })
      const processor = this.processor = ctx.createScriptProcessor(1024, 1, 1)
      ctx.createMediaStreamSource(stream).connect(processor)
      processor.connect(ctx.destination)
      processor.onaudioprocess = (event) => this.capture(event.inputBuffer.getChannelData(0))
      ctx.onstatechange = () => {
        if (generation === this.micGeneration && ctx.state === 'suspended') this.onPause()
      }
      await bounded(3000, ctx.resume())
    } catch {
      if (this.closed || generation !== this.micGeneration) return
      this.useDictation()
    }
  }

  private clearFrames() {
    this.frames = []
    this.silence = this.voiced = 0
  }

  private capture(frame: Float32Array) {
    if (this.closed || this.muted || !['listening', 'speaking'].includes(this.phase)) return
    const energy = Math.sqrt(frame.reduce((n, s) => n + s * s, 0) / frame.length)
    const loud = energy > (this.phase === 'speaking' ? 0.055 : 0.016)
    const pcm = Int16Array.from(frame, (n) => Math.max(-1, Math.min(1, n)) * 32767)
    this.frames.push(pcm)
    if (loud) {
      this.voiced++
      this.silence = 0
      if (this.phase === 'speaking' && this.voiced >= 3) this.interrupt()
    } else {
      this.silence++
      if (this.voiced < 3 && this.silence >= 4) {
        this.frames = this.frames.slice(-4)
        this.voiced = 0
      }
    }
    // 64 ms per frame. Keep a short pre-roll and stop after 700 ms of quiet.
    if (this.phase !== 'listening' || this.voiced < 3 || (this.silence < 11 && this.frames.length < 310)) return
    const samples = new Int16Array(this.frames.length * 1024)
    this.frames.forEach((f, i) => samples.set(f, i * 1024))
    this.clearFrames()
    void this.transcribe(samples)
  }

  private async transcribe(samples: Int16Array) {
    this.show('transcribing', '正在识别…')
    const generation = this.micGeneration
    const asr = new AbortController()
    const abort = () => asr.abort()
    const segment = this.segment.signal
    let text = ''
    if (!this.deviceOnly) {
      segment.addEventListener('abort', abort, { once: true })
      const result = await bounded(4200, cloudClient.transcribe(wav(samples), asr.signal), abort).catch(() => null)
      segment.removeEventListener('abort', abort)
      if (this.closed || generation !== this.micGeneration) return
      text = result?.text || ''
    }
    if (!text) {
      this.show('transcribing', '正在使用设备识别…')
      text = await bounded(5000, unifiedBridge.offlineText(samples)).catch(() => '')
      this.deviceOnly = !!text
    }
    if (this.closed || generation !== this.micGeneration) return
    if (text.trim()) await this.turn(text)
    else this.useDictation()
  }

  private releaseMic() {
    ++this.micGeneration
    window.clearTimeout(this.timer)
    if (this.processor) {
      this.processor.onaudioprocess = null
      this.processor.disconnect()
    }
    this.stream?.getTracks().forEach(t => { t.onended = t.onmute = null; t.stop() })
    if (this.context) this.context.onstatechange = null
    void this.context?.close().catch(() => {})
    this.processor = this.stream = this.context = undefined
    this.clearFrames()
    if (this.dictation) unifiedBridge.stopListening()
  }

  private useDictation() {
    this.releaseMic()
    this.dictation = true
    this.listen('已切换设备听写，请说话…')
  }

  private listen(caption: string) {
    if (this.closed || this.muted) return
    this.show('listening', caption)
    if (!this.dictation) {
      if (!this.stream) void this.start()
      return
    }
    const generation = this.micGeneration
    window.clearTimeout(this.timer)
    this.timer = window.setTimeout(async () => {
      const result = await unifiedBridge.dictateOnce(true)
      if (this.closed || generation !== this.micGeneration) return
      if (result.text?.trim()) await this.turn(result.text)
      else if (result.error?.includes('未听清')) this.listen('请再说一次…')
      else this.show('paused', result.error || '无法收音，请检查麦克风权限后点击波形重试')
    }, 400)
  }

  private async turn(text: string) {
    this.show('thinking', '你说：' + text)
    const signal = this.segment.signal
    const poll = new AbortController()
    const abort = () => poll.abort()
    signal.addEventListener('abort', abort, { once: true })
    try {
      let result = await bounded(12000, cloudClient.voiceTurn(this.thread, this.bot, text, poll.signal), abort)
      let previous = ''
      while (!signal.aborted && ['running', 'queued'].includes(result.status)) {
        const step = result.steps.at(-1)?.label
        if (step && previous !== step) {
          previous = step
          this.show('thinking', step)
          void unifiedBridge.speakText(step).catch(() => false)
        }
        await new Promise((resolve) => setTimeout(resolve, 850))
        if (signal.aborted) return
        result = await bounded(10000, cloudClient.voiceResult(result.run_id, poll.signal), abort)
      }
      if (signal.aborted) return
      unifiedBridge.stopSpeaking()
      if (result.status.startsWith('waiting_')) {
        const prompt = result.status === 'waiting_approval' ? '请挂断后返回对话审批' : '请点击查看电脑完成接管'
        this.show('paused', prompt)
        void unifiedBridge.speakText(prompt).catch(() => false)
        return
      }
      if (!result.summary) return this.listen('任务已停止')
      await this.speak(result.summary)
    } catch (error) {
      if (!signal.aborted) unifiedBridge.stopSpeaking()
      if (!signal.aborted) this.show('paused', String(error).includes('409')
        ? '对话中还有任务，请返回聊天查看' : '连接中断，请先在聊天核对任务，再点击波形恢复')
    } finally { signal.removeEventListener('abort', abort) }
  }

  private async speak(text: string) {
    this.show('speaking', text)
    this.clearFrames()
    const control = this.playback = new AbortController()
    const request = new AbortController()
    const timer = setTimeout(() => request.abort(), unifiedBridge.isNativeAndroid() ? 3400 : 6000)
    control.signal.onabort = () => request.abort()
    try {
      const blob = await cloudClient.speech(text, request.signal)
      if (control.signal.aborted) return
      const url = URL.createObjectURL(blob)
      const audio = new Audio(url)
      try {
        await bounded(90000, new Promise<void>((resolve, reject) => {
          control.signal.onabort = () => { audio.pause(); resolve() }
          audio.onended = () => resolve()
          audio.onerror = reject
          void audio.play().catch(reject)
        }), () => { audio.pause(); control.abort(); this.listen(text) })
      } finally {
        audio.onended = audio.onerror = null
        audio.pause()
        audio.removeAttribute('src')
        audio.load()
        URL.revokeObjectURL(url)
      }
    } catch {
      if (!control.signal.aborted) {
        const spoken = await bounded(90000, unifiedBridge.speakText(text), () => unifiedBridge.stopSpeaking()).catch(() => false)
        if (!spoken && !control.signal.aborted) text = '朗读不可用，请查看文字。' + text
      }
    } finally {
      clearTimeout(timer)
      if (!control.signal.aborted) {
        this.clearFrames()
        this.listen(text)
      }
    }
  }

  interrupt() {
    if (this.closed || this.muted || !['speaking', 'paused'].includes(this.phase)) return
    this.playback?.abort()
    unifiedBridge.stopSpeaking()
    this.listen('请说话…')
  }

  mute(value: boolean) {
    if (this.closed || this.muted === value) return
    this.muted = value
    if (value) {
      this.segment.abort()
      this.playback?.abort()
      this.releaseMic()
      unifiedBridge.endVoiceCall()
      this.show('paused', '收音与播放已暂停，已提交的任务可在聊天查看')
    } else {
      this.segment = new AbortController()
      void this.start()
    }
  }

  stop() {
    if (this.closed) return
    this.lifetime.abort()
    this.segment.abort()
    this.playback?.abort()
    this.releaseMic()
    unifiedBridge.endVoiceCall()
  }
}
