/**
 * Phase 26: Advanced Voice Intelligence & Natural Speech Experience Test Suite
 *
 * NOTE ON TEST BOUNDARY:
 * - All tests below execute against NEXORA's deterministic DSP engines,
 *   transcript sanitizers, voice pipeline coordinators, TTS queues (with
 *   explicitly mocked Web SpeechSynthesis objects), and Electron permission guards.
 * - Real hardware microphone capture, OS speaker playback, and physical Android /
 *   Windows audio hardware integration cannot be exercised inside a headless sandbox
 *   and are verified separately.
 */
import assert from "node:assert/strict";
import {
  detectSpeechLanguage,
  resolveLocaleForUtteranceSegment,
  sanitizeRecognizedTranscript,
  isExplicitInterruptPhrase,
  SpeechOnsetBargeInDetector,
  AudioFocusCoordinator,
  classifySpeechErrorForRecovery,
  DEFAULT_BARGE_IN_VAD_CONFIG,
} from "../frontend/src/utils/voicePipeline";
import {
  matchWakeKeyword,
  OfflineAcousticWakeEngine,
  classifyMicError,
} from "../frontend/src/utils/voiceEngines";
import { StreamingSpeechQueue } from "../frontend/src/utils/streamingTts";
import { VoiceConversationController } from "../frontend/src/utils/voiceConversationMachine";
import { extractTurnMetadata, resolveTurnTtsLocale } from "../frontend/src/utils/chatStream";

// ---------------------------------------------------------------------------
// 1. Multilingual Speech Detection & Segment Locale Selection (HI / EN / Hinglish)
// ---------------------------------------------------------------------------
{
  assert.equal(detectSpeechLanguage("आज की ब्रीफिंग बताओ"), "hi");
  assert.equal(detectSpeechLanguage("Aaj ki briefing batao bhai"), "hinglish");
  assert.equal(detectSpeechLanguage("Please check the backend system status"), "en");
  assert.equal(detectSpeechLanguage("नमस्ते, please check cloud status"), "hinglish");

  // Natural per-sentence voice locale preservation without forced translation
  assert.equal(
    resolveLocaleForUtteranceSegment("आपका अगला टास्क तैयार है।", "hi-IN", "hi-IN"),
    "hi-IN"
  );
  assert.equal(
    resolveLocaleForUtteranceSegment("Aaj aapke paas 3 high priority tasks hain.", "en-IN", "hi-IN"),
    "en-IN"
  );
  assert.equal(
    resolveLocaleForUtteranceSegment("Meeting scheduled at 10 AM.", "en-US", "en-US"),
    "en-US"
  );

  const sseLang = extractTurnMetadata({
    event: "start",
    data: { conversation_id: "c1", detected_language: "hi", tts_locale: "hi-IN" },
  });
  assert.equal(sseLang.detectedLanguage, "hindi");
  assert.equal(resolveTurnTtsLocale(sseLang.ttsLocale, "en-US"), "hi-IN");
}

// ---------------------------------------------------------------------------
// 2. Empty Audio, Filler Noise & Speaker Echo Filtering
// ---------------------------------------------------------------------------
{
  const emptyRes = sanitizeRecognizedTranscript("   ");
  assert.equal(emptyRes.accepted, false);
  assert.equal(emptyRes.reason, "empty");

  const fillerRes = sanitizeRecognizedTranscript("uh hmm umm");
  assert.equal(fillerRes.accepted, false);
  assert.equal(fillerRes.reason, "noise_or_filler");

  const symbolNoise = sanitizeRecognizedTranscript("... ? ! ");
  assert.equal(symbolNoise.accepted, false);
  assert.equal(symbolNoise.reason, "noise_or_filler");

  const lowConf = sanitizeRecognizedTranscript("hello", { confidence: 0.14 });
  assert.equal(lowConf.accepted, false);
  assert.equal(lowConf.reason, "low_confidence");

  const echoRes = sanitizeRecognizedTranscript("Your daily briefing has three tasks today", {
    confidence: 0.9,
    lastAssistantSpokenText: "Good morning! Your daily briefing has three tasks today.",
    isSpeakerActiveOrRecent: true,
  });
  assert.equal(echoRes.accepted, false);
  assert.equal(echoRes.reason, "duplicate_echo");

  const validHi = sanitizeRecognizedTranscript("  आज की ब्रीफिंग बताओ  ", { confidence: 0.92 });
  assert.equal(validHi.accepted, true);
  assert.equal(validHi.cleanedText, "आज की ब्रीफिंग बताओ");
  assert.equal(validHi.detectedLanguage, "hi");
  assert.equal(validHi.preferredLocale, "hi-IN");
}

// ---------------------------------------------------------------------------
// 3. Wake Word Detection Reliability & False-Activation Suppression
// ---------------------------------------------------------------------------
{
  // Positive matches across English, Hinglish, Hindi
  assert.equal(matchWakeKeyword("hey nexora check status", "hey nexora").matched, true);
  assert.equal(matchWakeKeyword("arey nexora aaj ki briefing batao", "hey nexora").matched, true);
  assert.equal(matchWakeKeyword("अरे नेक्सोरा मेरे टास्क दिखाओ", "hey nexora").matched, true);
  assert.equal(matchWakeKeyword("सुनो नेक्सोरा", "hey nexora").matched, true);
  assert.equal(matchWakeKeyword("nexora", "hey nexora").matched, true);

  // False activation rejection: casual mid-sentence mention in a long utterance
  assert.equal(
    matchWakeKeyword(
      "we reviewed the nexora architecture roadmap yesterday with the whole team",
      "hey nexora"
    ).matched,
    false
  );
  assert.equal(matchWakeKeyword("   ", "hey nexora").matched, false);
  assert.equal(matchWakeKeyword("hey siri open notes", "hey nexora").matched, false);

  // Simulated empty & low-noise FFT frames do not trigger OfflineAcousticWakeEngine (Mocked DSP test)
  const silentFft = new Uint8Array(256).fill(0);
  const lowNoiseFft = new Uint8Array(256).fill(4);
  const engine = new OfflineAcousticWakeEngine();
  const silentMetrics = engine.processFrequencyData(silentFft, 44100, 100);
  const lowNoiseMetrics = engine.processFrequencyData(lowNoiseFft, 44100, 150);
  assert.equal(silentMetrics.detected, false);
  assert.equal(lowNoiseMetrics.detected, false);
  engine.cleanup();
}

// ---------------------------------------------------------------------------
// 4. Verbal Barge-In Speech-Onset VAD & Interrupt Phrases
// ---------------------------------------------------------------------------
{
  assert.equal(isExplicitInterruptPhrase("stop"), true);
  assert.equal(isExplicitInterruptPhrase("Ruko band karo"), false); // compound unknown
  assert.equal(isExplicitInterruptPhrase("band karo"), true);
  assert.equal(isExplicitInterruptPhrase("रुको"), true);

  const detector = new SpeechOnsetBargeInDetector(DEFAULT_BARGE_IN_VAD_CONFIG, 0.01);
  detector.markTtsPlaybackStarted(1000);

  // Within 450ms post-TTS guard window: even louder sound does not false-trigger barge-in
  const duringTransient = detector.evaluateFrame(0.18, 1200, { isSpeaking: true });
  assert.equal(duringTransient.shouldInterrupt, false);

  // Low ambient noise after guard window should adapt floor cleanly without triggering interrupt
  const ambient = detector.evaluateFrame(0.011, 1600, { isSpeaking: true });
  assert.equal(ambient.shouldInterrupt, false);

  // Emergency lock blocks interruption
  const locked = detector.evaluateFrame(0.25, 1700, { emergencyLocked: true, isSpeaking: true });
  assert.equal(locked.shouldInterrupt, false);

  // Sustained speech across 3 consecutive frames triggers immediate barge-in
  assert.equal(detector.evaluateFrame(0.14, 1750, { isSpeaking: true }).shouldInterrupt, false);
  assert.equal(detector.evaluateFrame(0.15, 1790, { isSpeaking: true }).shouldInterrupt, false);
  const frame3 = detector.evaluateFrame(0.16, 1830, { isSpeaking: true });
  assert.equal(frame3.shouldInterrupt, true);
}

// ---------------------------------------------------------------------------
// 5. Mocked Streaming TTS Playback, Multilingual Voice Switching & Cancellation
// ---------------------------------------------------------------------------
{
  const spokenUtterances: Array<{ text: string; lang: string; voiceName?: string; volume: number }> = [];
  let cancelCount = 0;
  let interruptedSession = "";

  const mockSynthesis = {
    speaking: false,
    speak(u: any) {
      spokenUtterances.push({
        text: u.text,
        lang: u.lang,
        voiceName: u.voice?.name,
        volume: u.volume,
      });
    },
    cancel() {
      cancelCount += 1;
    },
  };

  const mockVoices = [
    { name: "Microsoft Madhur - Hindi", lang: "hi-IN" },
    { name: "Microsoft Neerja - English (India)", lang: "en-IN" },
    { name: "Microsoft Aria - English (US)", lang: "en-US" },
  ] as any[];

  const queue = new StreamingSpeechQueue({
    synthesis: mockSynthesis,
    onSessionInterrupted: (sid) => {
      interruptedSession = sid;
    },
  });

  queue.setSession("tts_multi_1");
  queue.enqueue({
    id: "u1",
    sessionId: "tts_multi_1",
    text: "आज मौसम अच्छा है।",
    language: "en-IN",
    rate: 1.0,
    pitch: 1.0,
    volume: 0.8,
    voicesList: mockVoices,
    autoLocaleSwitch: true,
  });

  assert.equal(spokenUtterances.length, 1);
  assert.equal(spokenUtterances[0].lang, "hi-IN");
  assert.equal(spokenUtterances[0].voiceName, "Microsoft Madhur - Hindi");
  assert.equal(spokenUtterances[0].volume, 0.8);

  // Queue another item while busy, then interrupt immediately
  queue.enqueue({
    id: "u2",
    sessionId: "tts_multi_1",
    text: "Aaj aapke 2 tasks pending hain.",
    language: "hi-IN",
    rate: 1.1,
    pitch: 1.0,
    volume: 0.8,
    voicesList: mockVoices,
    autoLocaleSwitch: true,
  });
  assert.equal(queue.getPendingCount(), 1);

  queue.interrupt();
  assert.equal(interruptedSession, "tts_multi_1");
  assert.ok(cancelCount >= 1);
  assert.equal(queue.getPendingCount(), 0);
  assert.equal(queue.isSpeaking(), false);
}

// ---------------------------------------------------------------------------
// 6. Audio Focus Coordinator, Permission Denial, Lifecycle & Network Recovery
// ---------------------------------------------------------------------------
{
  const focus = new AudioFocusCoordinator();
  assert.equal(focus.acquire("wake_standby").granted, true);
  // Active command dictation preempts wake standby cleanly
  const cmdAcq = focus.acquire("command_capture");
  assert.equal(cmdAcq.granted, true);
  assert.equal(cmdAcq.preemptedOwner, "wake_standby");
  // TTS cannot cut off active dictation
  assert.equal(focus.acquire("tts_playback").granted, false);
  focus.release("command_capture");
  assert.equal(focus.acquire("tts_playback").granted, true);
  // Barge-in preempts TTS immediately
  const bargePreempt = focus.preemptForBargeIn();
  assert.equal(bargePreempt.preemptedTts, true);
  assert.equal(bargePreempt.owner, "command_capture");
  // Emergency lock immediately drops focus and rejects re-acquisition
  focus.setEmergencyLocked(true);
  assert.equal(focus.getOwner(), "none");
  assert.equal(focus.acquire("wake_standby").granted, false);

  // Permission denial & network recovery decisions
  const permDenied = classifySpeechErrorForRecovery("not-allowed", 0);
  assert.equal(permDenied.fatalForPermission, true);
  assert.equal(permDenied.shouldRetry, false);

  const micDeniedWake = classifyMicError({ name: "NotAllowedError" });
  assert.equal(micDeniedWake.code, "permission_denied");

  const netRetry0 = classifySpeechErrorForRecovery("network", 0, 2);
  assert.equal(netRetry0.shouldRetry, true);
  assert.equal(netRetry0.delayMs, 1000);
  const netRetry2 = classifySpeechErrorForRecovery("network", 2, 2);
  assert.equal(netRetry2.shouldRetry, false);

  // Foreground / Background lifecycle on VoiceConversationController
  const ctrl = new VoiceConversationController();
  ctrl.setWakeEnabled(true);
  assert.equal(ctrl.getSnapshot().phase, "wake_standby");
  const bg = ctrl.setTabHidden(true);
  assert.equal(bg.snapshot.phase, "paused");
  // Cannot trigger wake while backgrounded
  assert.equal(ctrl.onWakeDetected().accepted, false);
  const fg = ctrl.setTabHidden(false);
  assert.equal(fg.snapshot.phase, "wake_standby");
}

console.log("[PASS] Phase 26 Voice Intelligence frontend unit & simulated audio tests passed.");
