/** Browser speech recognition (Chrome/Edge `SpeechRecognition`).
 *
 * The JINX Microphone class only measures volume to show listening and
 * detect pauses; transcription is this recogniser's job. Privacy note:
 * Chrome sends the audio to Google's speech service. Where the API is
 * unavailable (Firefox, non-HTTPS preview hosts without permission),
 * `supported` is false and the session falls back to ctl.speechEnd(),
 * i.e. the Edna server answers that it heard nothing and suggests typing.
 */
interface RecognitionResultLike { isFinal: boolean; item(index: number): { transcript: string } }
interface RecognitionEventLike { resultIndex: number; results: ArrayLike<RecognitionResultLike> }
interface RecognitionLike {
  lang: string; interimResults: boolean; continuous: boolean; maxAlternatives: number;
  onresult: ((e: RecognitionEventLike) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
type RecognitionCtor = new () => RecognitionLike;

export class WebSpeech {
  private rec: RecognitionLike | null = null;
  private want = false;
  private finalText = '';
  get supported(): boolean { return !!this.ctor(); }
  private ctor(): RecognitionCtor | null {
    const w = globalThis as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
    return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
  }
  /** Begin (or keep) listening. Restarts itself after each automatic
   *  end while `want` is set, which suits hands-free mode. */
  start() {
    const C = this.ctor(); if (!C) return;
    this.want = true; this.finalText = '';
    if (!this.rec) {
      const r = this.rec = new C();
      r.lang = globalThis.navigator?.language || 'en-IN';
      r.interimResults = true; r.continuous = false; r.maxAlternatives = 1;
      r.onresult = e => {
        let fin = '';
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const res = e.results[i];
          if (res?.isFinal) fin += res.item(0)?.transcript ?? '';
        }
        if (fin.trim()) this.finalText = fin.trim();
      };
      r.onerror = () => { /* 'not-allowed' / 'no-speech' / …: finalText stays empty, caller falls back */ };
      r.onend = () => { if (this.want) { try { r.start(); } catch { /* already started */ } } };
    }
    try { this.rec.start(); } catch { /* already started */ }
  }
  /** Stop and return the final transcript ('' when nothing final was heard). */
  stop(): string {
    this.want = false;
    try { this.rec?.stop(); } catch { /* not running */ }
    const t = this.finalText; this.finalText = '';
    return t;
  }
  abort() {
    this.want = false; this.finalText = '';
    try { this.rec?.abort(); } catch { /* not running */ }
  }
}
