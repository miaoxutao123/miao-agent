// Downstream receives only short frames, no recording files.
class MiaoPcm extends AudioWorkletProcessor {
  process(inputs){
    const channel=inputs[0]?.[0]
    if(channel?.length)this.port.postMessage(channel)
    return true
  }
}
registerProcessor('miao-pcm',MiaoPcm)
