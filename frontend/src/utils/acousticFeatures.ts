/**
 * Dedicated Offline Acoustic Feature Extractor & Mel-Scale Filterbank (Phase 9.1C).
 *
 * Implements 100% offline client-side audio DSP (no network traffic, no proprietary keys):
 * 1. 32-band triangular Mel-scale filterbank spanning 200 Hz to 7500 Hz.
 * 2. Adaptive background noise floor estimation via exponential moving average (EMA).
 * 3. Spectral Signal-to-Noise Ratio (SNR) gating (>= 4.5 dB) to reject steady ambient noise.
 * 4. Spectral-contrast 3-stage trajectory matcher for "Hey Nexora":
 *    - Stage 1: Onset vowel formant peak (/h/+/eɪ/, mid-band dominant over low & high)
 *    - Stage 2: Sibilant burst (/k/+/s/, high-band >= mid-band & low-band)
 *    - Stage 3: Resonant vocalic coda (/ɔː/+/r/+/ə/, low-band dominant over high-band)
 *
 * Honest Classification: Rule-based Mel-spectrogram DSP trajectory detector,
 * NOT a trained deep neural network (e.g., ONNX openWakeWord / Porcupine .ppn).
 */

export function hzToMel(hz: number): number {
  return 2595 * Math.log10(1 + hz / 700);
}

export function melToHz(mel: number): number {
  return 700 * (10 ** (mel / 2595) - 1);
}

/**
 * Computes weights for triangular Mel-scale filterbank across FFT frequency bins.
 */
export function createMelFilterbank(
  numFilters: number = 32,
  fftSize: number = 512,
  sampleRate: number = 44100,
  minFreq: number = 200,
  maxFreq: number = 7500
): number[][] {
  const numBins = fftSize / 2;
  const minMel = hzToMel(minFreq);
  const maxMel = hzToMel(Math.min(maxFreq, sampleRate / 2));
  const melStep = (maxMel - minMel) / (numFilters + 1);

  const melPoints = new Float32Array(numFilters + 2);
  const binPoints = new Int32Array(numFilters + 2);

  for (let i = 0; i < numFilters + 2; i++) {
    melPoints[i] = minMel + i * melStep;
    const hz = melToHz(melPoints[i]);
    binPoints[i] = Math.floor(((fftSize + 1) * hz) / sampleRate);
  }

  const filterbank: number[][] = [];
  for (let m = 1; m <= numFilters; m++) {
    const filter: number[] = Array.from({ length: numBins }, () => 0);
    const left = binPoints[m - 1];
    const center = binPoints[m];
    const right = binPoints[m + 1];

    for (let k = left; k < center && k < numBins; k++) {
      if (center > left) {
        filter[k] = (k - left) / (center - left);
      }
    }
    for (let k = center; k < right && k < numBins; k++) {
      if (right > center) {
        filter[k] = (right - k) / (right - center);
      }
    }
    filterbank.push(filter);
  }

  return filterbank;
}

/**
 * Multiplies raw linear FFT magnitudes by the Mel filterbank to obtain log Mel-filterbank energies.
 * Returns values in range [-4, ~1.5].
 */
export function applyMelFilterbank(
  linearMagnitudes: Uint8Array | Float32Array,
  filterbank: number[][]
): Float32Array {
  const numFilters = filterbank.length;
  const melEnergies = new Float32Array(numFilters);

  for (let m = 0; m < numFilters; m++) {
    const filter = filterbank[m];
    let sum = 0;
    const len = Math.min(linearMagnitudes.length, filter.length);
    for (let k = 0; k < len; k++) {
      sum += (linearMagnitudes[k] / 255) * filter[k];
    }
    melEnergies[m] = Math.log10(Math.max(1e-4, sum));
  }

  return melEnergies;
}

/**
 * Adaptive noise floor estimation using exponential smoothing over quiet/steady frames.
 */
export function updateNoiseFloor(
  currentNoiseFloor: number,
  frameEnergyDb: number,
  smoothingFactor: number = 0.08
): number {
  if (currentNoiseFloor <= 0) return Math.max(5, frameEnergyDb);
  const isQuiet = frameEnergyDb <= currentNoiseFloor + 4.5;
  const alpha = isQuiet ? smoothingFactor : smoothingFactor * 0.06;
  return Math.max(5, (1 - alpha) * currentNoiseFloor + alpha * frameEnergyDb);
}

export interface AcousticTrajectoryMatchResult {
  detected: boolean;
  confidence: number;
  snrDb: number;
  stageProgress: number; // 0 to 3
  processTimeMs: number;
}

export interface AcousticTelemetrySnapshot {
  noiseFloor: number;
  lastSnrDb: number;
  stageProgress: number;
  framesProcessed: number;
  avgFrameTimeMs: number;
}

/**
 * Acoustic Trajectory Matcher for "Hey Nexora".
 * Uses spectral-contrast gating across 32 Mel bands so steady noise, single impulses/claps,
 * and flat tonal audio cannot trivially satisfy all three ordered phonetic stages.
 */
export class AcousticTrajectoryMatcher {
  private buffer: Float32Array[] = [];
  private maxFrames: number = 32; // ~1.3s at 25 fps
  private noiseFloor: number = 22;
  private stage1MatchedFrames: number = 0;
  private stage2MatchedFrames: number = 0;
  private stage3MatchedFrames: number = 0;
  private lastTriggerTime: number = 0;
  private lastSnrDb: number = 0;
  private framesProcessed: number = 0;
  private totalProcessTimeMs: number = 0;

  constructor(windowSeconds: number = 1.3, fps: number = 25) {
    this.maxFrames = Math.max(15, Math.floor(windowSeconds * fps));
  }

  reset(): void {
    this.buffer = [];
    this.stage1MatchedFrames = 0;
    this.stage2MatchedFrames = 0;
    this.stage3MatchedFrames = 0;
    this.lastTriggerTime = 0;
  }

  getTelemetry(): AcousticTelemetrySnapshot {
    const stageProgress =
      this.stage3MatchedFrames > 0
        ? 3
        : this.stage2MatchedFrames > 0
        ? 2
        : this.stage1MatchedFrames > 0
        ? 1
        : 0;
    return {
      noiseFloor: Number(this.noiseFloor.toFixed(2)),
      lastSnrDb: Number(this.lastSnrDb.toFixed(2)),
      stageProgress,
      framesProcessed: this.framesProcessed,
      avgFrameTimeMs:
        this.framesProcessed > 0
          ? Number((this.totalProcessTimeMs / this.framesProcessed).toFixed(4))
          : 0,
    };
  }

  processFrame(
    melEnergies: Float32Array,
    sensitivity: number = 0.75,
    cooldownMs: number = 2500,
    nowMs: number = Date.now()
  ): AcousticTrajectoryMatchResult {
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    this.framesProcessed += 1;

    // 1. Convert log10 Mel energies [-4, ~1.5] to positive decibel scale [0, ~82 dB]
    let lowDb = 0;
    let midDb = 0;
    let highDb = 0;
    let totalDb = 0;
    const midEnd = Math.min(22, melEnergies.length);
    for (let i = 0; i < melEnergies.length; i++) {
      const bandDb = Math.max(0, (melEnergies[i] + 4) * 15);
      totalDb += bandDb;
      if (i < 11) lowDb += bandDb;
      else if (i < midEnd) midDb += bandDb;
      else highDb += bandDb;
    }

    const frameEnergyDb = totalDb / Math.max(1, melEnergies.length);
    lowDb /= 11;
    midDb /= Math.max(1, midEnd - 11);
    highDb /= Math.max(1, melEnergies.length - 22);

    const maxBand = Math.max(lowDb, midDb, highDb);
    const minBand = Math.min(lowDb, midDb, highDb);

    // 2. Adaptive noise floor & single-log dB SNR computation
    this.noiseFloor = updateNoiseFloor(this.noiseFloor, frameEnergyDb);
    const snrDb = Math.max(0, maxBand - this.noiseFloor);
    this.lastSnrDb = snrDb;

    // Ring buffer for trajectory window
    this.buffer.push(new Float32Array(melEnergies));
    if (this.buffer.length > this.maxFrames) {
      this.buffer.shift();
    }

    // 3. SNR Gating: reject ambient noise / silence
    if (snrDb < 5.5) {
      this.stage1MatchedFrames = Math.max(0, this.stage1MatchedFrames - 0.5);
      this.stage2MatchedFrames = Math.max(0, this.stage2MatchedFrames - 0.5);
      this.stage3MatchedFrames = 0;
      const dt = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
      this.totalProcessTimeMs += dt;
      return { detected: false, confidence: 0, snrDb, stageProgress: 0, processTimeMs: dt };
    }

    // Cooldown suppression
    if (this.lastTriggerTime > 0 && nowMs - this.lastTriggerTime < cooldownMs) {
      const dt = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
      this.totalProcessTimeMs += dt;
      return { detected: false, confidence: 0, snrDb, stageProgress: 0, processTimeMs: dt };
    }

    // 4. Flat/broadband rejection: reject white noise & wideband clap impulses
    const spectralContrast = maxBand - minBand;
    if (spectralContrast < 3.0) {
      this.stage1MatchedFrames = Math.max(0, this.stage1MatchedFrames - 0.5);
      this.stage2MatchedFrames = Math.max(0, this.stage2MatchedFrames - 0.5);
      this.stage3MatchedFrames = 0;
      const dt = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
      this.totalProcessTimeMs += dt;
      return { detected: false, confidence: 0, snrDb, stageProgress: 0, processTimeMs: dt };
    }

    // Stage 1: "Hey" (/h/+/eɪ/) — mid-band formant peak clearly above high-band fricatives
    const hasStage1 = midDb >= lowDb - 2.0 && midDb >= highDb + 3.0 && snrDb >= 5.5;
    if (hasStage1) {
      this.stage1MatchedFrames = Math.min(10, this.stage1MatchedFrames + 1);
    } else if (this.stage1MatchedFrames > 0) {
      const decay = (this.stage2MatchedFrames > 0 || (highDb >= lowDb + 3.0 && this.stage1MatchedFrames >= 2)) ? 0.1 : 0.35;
      this.stage1MatchedFrames = Math.max(0, this.stage1MatchedFrames - decay);
    }

    // Stage 2: "Nex-" (/k/+/s/ fricative burst) — high-band dominates mid & low after Stage 1 onset
    const hasStage2 =
      this.stage1MatchedFrames >= 2 && highDb >= midDb - 0.8 && highDb >= lowDb + 3.0;
    if (hasStage2) {
      this.stage2MatchedFrames = Math.min(10, this.stage2MatchedFrames + 1);
    } else if (this.stage2MatchedFrames > 0 && this.stage1MatchedFrames < 0.5) {
      this.stage2MatchedFrames = Math.max(0, this.stage2MatchedFrames - 0.35);
    }

    // Stage 3: "-ora" (/ɔː/+/r/+/ə/) — low-mid vowel coda dominates high fricatives after Stage 2
    const hasStage3 =
      this.stage2MatchedFrames >= 2 && lowDb >= highDb + 3.5 && lowDb >= midDb - 2.0;
    if (hasStage3) {
      this.stage3MatchedFrames = Math.min(8, this.stage3MatchedFrames + 1);
    } else if (this.stage3MatchedFrames > 0 && this.stage2MatchedFrames < 0.5) {
      this.stage3MatchedFrames = Math.max(0, this.stage3MatchedFrames - 0.5);
    }

    const stageProgress =
      this.stage3MatchedFrames > 0 ? 3 : this.stage2MatchedFrames > 0 ? 2 : this.stage1MatchedFrames > 0 ? 1 : 0;

    // Confidence calculation scaled by user sensitivity
    const requiredConfidence = 0.88 - Math.max(0.1, Math.min(1.0, sensitivity)) * 0.28;
    const rawConfidence =
      (this.stage1MatchedFrames * 0.3 + this.stage2MatchedFrames * 0.4 + this.stage3MatchedFrames * 0.4) / 5.5;
    const confidence = Math.min(1.0, Math.max(0, rawConfidence));

    const dt = (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
    this.totalProcessTimeMs += dt;

    if (
      this.stage1MatchedFrames >= 2 &&
      this.stage2MatchedFrames >= 2 &&
      this.stage3MatchedFrames >= 2 &&
      confidence >= requiredConfidence
    ) {
      this.lastTriggerTime = nowMs;
      this.reset();
      // Preserve lastTriggerTime across reset for cooldown enforcement
      this.lastTriggerTime = nowMs;
      return { detected: true, confidence, snrDb, stageProgress: 3, processTimeMs: dt };
    }

    return { detected: false, confidence, snrDb, stageProgress, processTimeMs: dt };
  }
}
