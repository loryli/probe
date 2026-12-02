// 连续低通重采样：跨 process 块保留历史与相位，不把设备采样率当成 16 kHz。
class ProbePcmCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.history = new Float32Array(64)
    this.position = -1
    this.nextOutput = 0
    this.step = sampleRate / 16000
    this.samples = new Int16Array(1600)
    this.used = 0
    this.produced = 0
    this.peak = 0
    this.active = true
    const cutoff = 0.45 * Math.min(1, 16000 / sampleRate)
    this.kernels = Array.from({ length: 64 }, (_, phase) => {
      const coefficients = new Float32Array(48)
      let sum = 0
      for (let k = 0; k < 48; k++) {
        const distance = phase / 64 + 24 - k
        const x = 2 * Math.PI * cutoff * distance
        const sinc = Math.abs(x) < 1e-8 ? 1 : Math.sin(x) / x
        coefficients[k] = 2 * cutoff * sinc * (0.5 - 0.5 * Math.cos(2 * Math.PI * k / 47))
        sum += coefficients[k]
      }
      for (let k = 0; k < 48; k++) coefficients[k] /= sum
      return coefficients
    })
    this.port.onmessage = (event) => {
      if (event.data?.type === 'flush') {
        this.active = false
        this.flush()
        this.port.postMessage({ type: 'flushed' })
      }
    }
  }

  flush() {
    if (!this.used) return
    const buffer = this.samples.slice(0, this.used).buffer
    this.port.postMessage({ type: 'pcm', buffer, level: this.peak }, [buffer])
    this.used = 0
    this.peak = 0
  }

  process(inputs, outputs) {
    for (const channel of outputs[0] || []) channel.fill(0)
    const channels = inputs[0]
    if (!this.active || !channels?.length) return true
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0
      for (const channel of channels) value += channel[i] / channels.length
      this.position++
      this.history[this.position % 64] = value
      while (this.position >= this.nextOutput && this.active) {
        const phase = Math.min(63, Math.floor((this.position - this.nextOutput) * 64))
        const coefficients = this.kernels[phase]
        let filtered = 0
        for (let k = 0; k < 48; k++) {
          if (this.position >= k) filtered += this.history[(this.position - k) % 64] * coefficients[k]
        }
        filtered = Math.max(-1, Math.min(1, filtered))
        this.peak = Math.max(this.peak, Math.abs(filtered))
        this.samples[this.used++] = Math.round(filtered * (filtered < 0 ? 32768 : 32767))
        this.nextOutput += this.step
        this.produced++
        if (this.used === this.samples.length) this.flush()
        if (this.produced >= 180 * 16000) {
          this.active = false
          this.flush()
          this.port.postMessage({ type: 'limit' })
        }
      }
    }
    return true
  }
}

registerProcessor('probe-pcm-capture', ProbePcmCapture)
