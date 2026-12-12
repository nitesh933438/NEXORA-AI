/**
 * Streaming & Incremental Text-to-Speech (TTS) Engine for NEXORA AI (Phase 9.1B).
 *
 * Provides:
 * 1. Sentence-aware chunking during live SSE streaming.
 * 2. Balanced code-fence guard (never speaks code blocks or unclosed fences).
 * 3. FIFO SpeechQueue with sequential speech synthesis locking.
 * 4. Immediate barge-in / interruption handling (purging queue and stopping active utterance).
 * 5. Generation session ID tagging to reject stale responses.
 */

import { cleanTextForSpeech } from "../hooks/useBrowserVoice";
import { resolveLocaleForUtteranceSegment } from "./voicePipeline";

/**
 * Checks whether text currently resides inside an open, unclosed markdown code block.
 */
export function isInsideCodeFence(text: string): boolean {
  const codeBlockMarkers = (text.match(/```/g) || []).length;
  return codeBlockMarkers % 2 !== 0;
}

/**
 * Extracts all complete, speakable sentences from streaming text that are NOT inside code blocks.
 * Sentence terminators recognized: period (.), exclamation (!), question (?), Devanagari purna viram (।), or newline (\n\n).
 */
export function extractReadySentences(accumulatedText: string, lastProcessedIndex: number): {
  sentences: string[];
  newIndex: number;
} {
  if (lastProcessedIndex >= accumulatedText.length) {
    return { sentences: [], newIndex: lastProcessedIndex };
  }

  const unexamined = accumulatedText.slice(lastProcessedIndex);
  if (!unexamined.trim()) {
    return { sentences: [], newIndex: lastProcessedIndex };
  }

  // Regex matches sentences ending with ., !, ?, or । followed by space or newline, or double newline
  const sentenceEndRegex = /([^\n.!?।]+(?:[.!?।]|\n\n+))(?:\s+|$)/g;
  let match: RegExpExecArray | null;
  const sentences: string[] = [];
  let consumedLength = 0;

  while ((match = sentenceEndRegex.exec(unexamined)) !== null) {
    const rawMatch = match[1];
    const candidateText = accumulatedText.slice(0, lastProcessedIndex + match.index + rawMatch.length);

    // Stop extracting if sentence reaches inside an unclosed code block
    if (isInsideCodeFence(candidateText)) {
      break;
    }

    const cleaned = cleanTextForSpeech(rawMatch);
    if (cleaned) {
      sentences.push(cleaned);
    }
    consumedLength = match.index + match[0].length;
  }

  return {
    sentences,
    newIndex: lastProcessedIndex + consumedLength,
  };
}

export interface SpeechQueueItem {
  id: string;
  sessionId: string;
  text: string;
  language: string;
  rate: number;
  pitch: number;
  volume: number;
  voice?: SpeechSynthesisVoice;
  preferredVoiceName?: string;
  voicesList?: SpeechSynthesisVoice[];
  autoLocaleSwitch?: boolean;
}

export interface SpeechSynthesisLike {
  speaking?: boolean;
  speak: (utterance: any) => void;
  cancel: () => void;
}

export interface StreamingTtsOptions {
  onSpeakingChange?: (isSpeaking: boolean) => void;
  onSessionComplete?: (sessionId: string) => void;
  onSessionInterrupted?: (sessionId: string) => void;
  onError?: (err: Error) => void;
  synthesis?: SpeechSynthesisLike | null;
}

/**
 * High-reliability speech queue supporting sequential speech synthesis,
 * interruption, exact session completion signals, and stale-session cancellation.
 */
export class StreamingSpeechQueue {
  private queue: SpeechQueueItem[] = [];
  private activeItem: SpeechQueueItem | null = null;
  private currentSessionId: string = "";
  private completedStreamSessionId: string | null = null;
  private finishedEmittedSessions: Set<string> = new Set();
  private sessionEnqueuedCounts: Map<string, number> = new Map();
  private isBusy: boolean = false;
  private synthesis: SpeechSynthesisLike | null = null;
  private onSpeakingChange: ((isSpeaking: boolean) => void) | null = null;
  private onSessionComplete: ((sessionId: string) => void) | null = null;
  private onSessionInterrupted: ((sessionId: string) => void) | null = null;
  private onError: ((err: Error) => void) | null = null;

  constructor(options?: StreamingTtsOptions) {
    if (options && "synthesis" in options) {
      this.synthesis = options.synthesis ?? null;
    } else if (typeof window !== "undefined" && "speechSynthesis" in window) {
      this.synthesis = window.speechSynthesis;
    }
    this.onSpeakingChange = options?.onSpeakingChange || null;
    this.onSessionComplete = options?.onSessionComplete || null;
    this.onSessionInterrupted = options?.onSessionInterrupted || null;
    this.onError = options?.onError || null;
  }

  setSession(sessionId: string): void {
    this.currentSessionId = sessionId;
    if (this.completedStreamSessionId !== sessionId) {
      this.completedStreamSessionId = null;
    }
  }

  getSession(): string {
    return this.currentSessionId;
  }

  /**
   * Checks whether the queue is currently playing or holding pending utterances for a session.
   */
  hasPendingForSession(sessionId: string): boolean {
    if (!this.synthesis || !sessionId) return false;
    if (this.activeItem?.sessionId === sessionId) return true;
    return this.queue.some(item => item.sessionId === sessionId);
  }

  /**
   * Marks the text stream for `sessionId` as complete (no more chunks will arrive).
   * Returns `true` if TTS is actively speaking or queued for this session (completion callback
   * will fire when the final utterance finishes playing). Returns `false` if nothing remains to speak.
   */
  markStreamComplete(sessionId: string): boolean {
    if (!sessionId || !this.synthesis) return false;
    if (this.currentSessionId && this.currentSessionId !== sessionId) {
      return false;
    }
    this.completedStreamSessionId = sessionId;

    if (this.hasPendingForSession(sessionId)) {
      return true;
    }

    const totalQueued = this.sessionEnqueuedCounts.get(sessionId) || 0;
    if (totalQueued > 0 && !this.finishedEmittedSessions.has(sessionId)) {
      this.emitSessionComplete(sessionId);
    }
    return false;
  }

  private emitSessionComplete(sessionId: string): void {
    if (!sessionId || this.finishedEmittedSessions.has(sessionId)) return;
    this.finishedEmittedSessions.add(sessionId);
    if (this.finishedEmittedSessions.size > 50) {
      const oldest = this.finishedEmittedSessions.values().next().value;
      if (oldest) this.finishedEmittedSessions.delete(oldest);
    }
    if (this.onSessionComplete) {
      this.onSessionComplete(sessionId);
    }
  }

  /**
   * Enqueue a sentence for sequential speech synthesis.
   */
  enqueue(item: SpeechQueueItem): void {
    // Drop if item belongs to a superseded session
    if (this.currentSessionId && item.sessionId !== this.currentSessionId) {
      return;
    }
    this.sessionEnqueuedCounts.set(
      item.sessionId,
      (this.sessionEnqueuedCounts.get(item.sessionId) || 0) + 1
    );
    this.queue.push(item);
    this.processQueue();
  }

  /**
   * Interrupt speech immediately: cancel active utterance, purge pending queue,
   * and advance session ID to reject late arrivals.
   */
  interrupt(): void {
    const prevSession = this.currentSessionId;
    this.queue = [];
    this.activeItem = null;
    this.completedStreamSessionId = null;
    this.currentSessionId = `cancelled_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    if (this.synthesis) {
      try {
        this.synthesis.cancel();
      } catch {}
    }
    this.isBusy = false;
    if (this.onSpeakingChange) {
      this.onSpeakingChange(false);
    }
    if (prevSession && !prevSession.startsWith("cancelled_") && this.onSessionInterrupted) {
      this.onSessionInterrupted(prevSession);
    }
  }

  /**
   * Clear all queued items without triggering normal session completion.
   */
  clear(): void {
    this.queue = [];
    this.completedStreamSessionId = null;
    if (this.synthesis) {
      try {
        this.synthesis.cancel();
      } catch {}
    }
    this.activeItem = null;
    this.isBusy = false;
    if (this.onSpeakingChange) {
      this.onSpeakingChange(false);
    }
  }

  private processQueue(): void {
    if (this.isBusy || this.queue.length === 0 || !this.synthesis) {
      return;
    }

    const next = this.queue.shift();
    if (!next) return;

    // Check if session has changed while in queue
    if (this.currentSessionId && next.sessionId !== this.currentSessionId) {
      this.processQueue();
      return;
    }

    this.isBusy = true;
    this.activeItem = next;
    if (this.onSpeakingChange) {
      this.onSpeakingChange(true);
    }

    try {
      const utterance: any =
        typeof SpeechSynthesisUtterance !== "undefined"
          ? new SpeechSynthesisUtterance(next.text)
          : { text: next.text };
      const resolvedLang =
        next.autoLocaleSwitch === false
          ? next.language || "en-US"
          : resolveLocaleForUtteranceSegment(next.text, next.language, next.language);
      utterance.lang = resolvedLang;
      utterance.rate = Math.max(0.5, Math.min(2.0, next.rate));
      utterance.pitch = Math.max(0.5, Math.min(1.5, next.pitch));
      utterance.volume = Math.max(0.0, Math.min(1.0, next.volume));

      let selectedVoice = next.voice;
      if (next.voicesList && next.voicesList.length > 0) {
        const langPrefix = resolvedLang.slice(0, 2).toLowerCase();
        const exactPreferred = next.preferredVoiceName
          ? next.voicesList.find(v => v.name === next.preferredVoiceName)
          : undefined;
        // Use preferredVoiceName when its language matches resolved segment locale, otherwise match segment locale
        if (exactPreferred && exactPreferred.lang.toLowerCase().startsWith(langPrefix)) {
          selectedVoice = exactPreferred;
        } else {
          selectedVoice =
            next.voicesList.find(v => v.lang.toLowerCase() === resolvedLang.toLowerCase()) ||
            next.voicesList.find(v => v.lang.toLowerCase().startsWith(langPrefix)) ||
            exactPreferred ||
            selectedVoice;
        }
      }
      if (selectedVoice) {
        utterance.voice = selectedVoice;
      }

      const handleFinished = (isError: boolean, errEvent?: any) => {
        // Stale callback guard: ignore if item/session was already cancelled or superseded
        if (this.activeItem?.id !== next.id || this.currentSessionId !== next.sessionId) {
          return;
        }
        if (isError) {
          const errType = errEvent?.error;
          if (errType !== "interrupted" && errType !== "canceled" && this.onError) {
            this.onError(new Error(`TTS Error: ${errType || "speech synthesis error"}`));
          }
        }
        this.isBusy = false;
        this.activeItem = null;

        const hasMoreForSession = this.queue.some(q => q.sessionId === next.sessionId);
        if (this.queue.length === 0) {
          if (this.onSpeakingChange) {
            this.onSpeakingChange(false);
          }
          if (this.completedStreamSessionId === next.sessionId) {
            this.emitSessionComplete(next.sessionId);
          }
        } else {
          if (!hasMoreForSession && this.completedStreamSessionId === next.sessionId) {
            this.emitSessionComplete(next.sessionId);
          }
          this.processQueue();
        }
      };

      utterance.onend = () => handleFinished(false);
      utterance.onerror = (e: any) => handleFinished(true, e);

      this.synthesis.speak(utterance);
    } catch (err: any) {
      this.isBusy = false;
      this.activeItem = null;
      if (this.onError) {
        this.onError(err instanceof Error ? err : new Error(String(err)));
      }
      if (this.queue.length === 0) {
        if (this.onSpeakingChange) {
          this.onSpeakingChange(false);
        }
        if (this.completedStreamSessionId === next.sessionId) {
          this.emitSessionComplete(next.sessionId);
        }
      } else {
        this.processQueue();
      }
    }
  }

  isSpeaking(): boolean {
    return this.isBusy || (this.synthesis?.speaking ?? false);
  }

  getPendingCount(): number {
    return this.queue.length;
  }
}

