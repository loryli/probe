/** 有界 PCM16 LE 单声道播放；以设备 ended 事件确认进度。 */
export class PcmPlayback {
  private nodes = new Map<number, AudioBufferSourceNode>()
  private ended = new Set<number>()
  private received = 0
  private acknowledged = 0
  private totalSamples = 0
  private nextAt = 0
  private finished = false
  private cancelled = false

  constructor(
    private context: AudioContext,
    private sampleRate: number,
    private onProgress: (seq: number) => void,
    private onDrained: (seq: number) => void,
  ) {}

  push(seq: number, bytes: Uint8Array) {
    if (this.cancelled || this.finished || seq !== this.received + 1 || !bytes.length
      || bytes.length % 2 || bytes.length > 8192 || this.context.state !== 'running') {
      throw new Error('播放音频顺序、格式或设备状态异常。')
    }
    const samples = bytes.length / 2
    this.totalSamples += samples
    const startAt = Math.max(this.nextAt, this.context.currentTime + 0.04)
    const endAt = startAt + samples / this.sampleRate
    if (this.nodes.size >= 32 || endAt - this.context.currentTime > 4
      || this.totalSamples > this.sampleRate * 120) throw new Error('播放队列或音频长度超出上限，已停止。')
    const buffer = this.context.createBuffer(1, samples, this.sampleRate)
    const output = buffer.getChannelData(0)
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    for (let index = 0; index < samples; index++) output[index] = view.getInt16(index * 2, true) / 32768
    const source = this.context.createBufferSource()
    source.buffer = buffer
    source.connect(this.context.destination)
    source.onended = () => {
      if (this.cancelled) return
      this.nodes.delete(seq)
      source.onended = null
      source.disconnect()
      source.buffer = null
      this.ended.add(seq)
      const previousAck = this.acknowledged
      while (this.ended.delete(this.acknowledged + 1)) this.acknowledged++
      if (this.acknowledged > previousAck) this.onProgress(this.acknowledged)
      this.checkDrained()
    }
    this.nodes.set(seq, source)
    this.received = seq
    this.nextAt = endAt
    source.start(startAt)
  }

  finish(lastSeq: number) {
    if (!this.received || lastSeq !== this.received || this.finished) throw new Error('本题音频尚未收齐。')
    this.finished = true
    this.checkDrained()
  }

  private checkDrained() {
    if (this.finished && !this.cancelled && !this.nodes.size && this.acknowledged === this.received) {
      this.onDrained(this.received)
    }
  }

  cancel() {
    this.cancelled = true
    for (const node of this.nodes.values()) {
      node.onended = null
      try { node.stop() } catch { /* 节点可能已结束。 */ }
      node.disconnect()
      node.buffer = null
    }
    this.nodes.clear()
    this.ended.clear()
  }
}
