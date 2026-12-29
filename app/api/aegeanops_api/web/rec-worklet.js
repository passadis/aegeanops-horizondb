// Voice intake: copies microphone samples (Float32, the AudioContext's rate) to the page, which resamples to 16 kHz and
// encodes a 16-bit mono WAV (MAI-Transcribe takes WAV, MP3, FLAC or Ogg-Opus; browsers record WebM). Nothing else.
class Rec extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage(ch.slice(0));
    return true;
  }
}
registerProcessor('rec', Rec);
