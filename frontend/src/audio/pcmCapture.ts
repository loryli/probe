import captureUrl from './pcm-capture.worklet.js?url'

const modules = new WeakMap<AudioContext, Promise<void>>()

export function preparePcmCapture(context: AudioContext): Promise<void> {
  let loading = modules.get(context)
  if (!loading) {
    loading = context.audioWorklet.addModule(captureUrl).catch((error: unknown) => {
      modules.delete(context)
      throw error
    })
    modules.set(context, loading)
  }
  return loading
}

export interface PcmCapture {
  stop: () => Promise<void>
}

export async function createPcmCapture(
  context: AudioContext,
  stream: MediaStream,
  onChunk: (bytes: Uint8Array, level: number) => void,
  onLimit: () => void,
  onError: () => void,
  signal?: AbortSignal,
): Promise<PcmCapture> {
  if (signal?.aborted) throw new Error('本次录音已取消。')
  await preparePcmCapture(context)
  if (signal?.aborted) throw new Error('本次录音已取消。')
  const source = context.createMediaStreamSource(stream)
  const node = new AudioWorkletNode(context, 'probe-pcm-capture', {
    numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1],
  })
  let stopped = false
  let flushDone: (() => void) | undefined
  node.port.onmessage = (event: MessageEvent<{
    type: string; buffer?: ArrayBuffer; level?: number
  }>) => {
    const message = event.data
    if (message.type === 'pcm' && message.buffer) {
      // TypedArray 使用设备字节序；协议明确写成 PCM16 little-endian。
      const input = new Int16Array(message.buffer)
      const bytes = new Uint8Array(input.length * 2)
      const view = new DataView(bytes.buffer)
      for (let i = 0; i < input.length; i++) view.setInt16(i * 2, input[i], true)
      onChunk(bytes, message.level ?? 0)
    } else if (message.type === 'flushed') flushDone?.()
    else if (message.type === 'limit') onLimit()
  }
  node.onprocessorerror = onError
  source.connect(node)
  node.connect(context.destination) // worklet 输出静音，保持采集图运行，不回放麦克风。

  return {
    async stop() {
      if (stopped) return
      stopped = true
      source.disconnect()
      let timer: number | undefined
      try {
        await new Promise<void>((resolve, reject) => {
          flushDone = resolve
          timer = window.setTimeout(() => reject(new Error('录音尾部未收齐，请核对字幕。')), 750)
          node.port.postMessage({ type: 'flush' })
        })
      } finally {
        window.clearTimeout(timer)
        node.onprocessorerror = null
        node.port.onmessage = null
        node.disconnect()
        node.port.close()
      }
    },
  }
}
