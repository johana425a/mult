import { useState, useRef, useCallback, useEffect } from 'react';
import { ASR_PROVIDERS } from '@/lib/audio/constants';
import { getASRServerDisabledError } from '@/lib/audio/asr-enablement';
import { normalizeASRUploadAudio } from '@/lib/audio/wav-utils';
import { createLogger } from '@/lib/logger';
import i18n from '@/lib/i18n/config';

const log = createLogger('AudioRecorder');

// Window.SpeechRecognition / webkitSpeechRecognition have minimal constructor
// declarations in types/web-speech.d.ts; this hook casts the richer instance.

export interface UseAudioRecorderOptions {
  onTranscription?: (text: string) => void;
  onError?: (error: string) => void;
  /** When true and using browser-native ASR, recognition stays active until explicitly stopped. */
  continuous?: boolean;
}

export function useAudioRecorder(options: UseAudioRecorderOptions = {}) {
  const { onTranscription, onError, continuous = false } = options;

  const [isRecording, setIsRecording] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [recordingTime, setRecordingTime] = useState(0);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- Web Speech API not typed
  const speechRecognitionRef = useRef<any>(null);
  // Synchronous lock to prevent rapid re-entry (React state updates are async)
  const busyRef = useRef(false);
  // DeepSteam modification: retirement fence. End (cancelRecording) and unmount
  // bump this epoch; every async step (microphone grant, recognition callback,
  // transcription upload/response) captured the epoch it started in and stops
  // publishing once it changed, so nothing from a retired run reaches a later
  // recording or classroom.
  const epochRef = useRef(0);
  const micStreamRef = useRef<MediaStream | null>(null);
  const transcriptionAbortsRef = useRef(new Set<AbortController>());

  const clearTimer = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  /**
   * Retire everything in flight: invalidate captured callbacks, abort pending
   * transcription uploads, discard the recorder without transcribing, release
   * the microphone and abort browser recognition. Idempotent; reads refs only.
   */
  const retire = useCallback(() => {
    epochRef.current += 1;

    for (const controller of transcriptionAbortsRef.current) controller.abort();
    transcriptionAbortsRef.current.clear();

    const recognition = speechRecognitionRef.current;
    speechRecognitionRef.current = null;
    if (recognition) {
      recognition.onresult = null; // Prevent transcription callback
      recognition.onerror = null; // Suppress browser abort error events
      try {
        // abort() discards pending results (stop() would still deliver them).
        recognition.abort();
      } catch (error) {
        log.warn('Speech recognition abort failed:', error);
      }
    }

    const recorder = mediaRecorderRef.current;
    mediaRecorderRef.current = null;
    if (recorder) {
      // Stop recording without transcription
      recorder.ondataavailable = null;
      recorder.onstop = null;
      if (recorder.state !== 'inactive') {
        try {
          recorder.stop();
        } catch (error) {
          log.warn('MediaRecorder stop failed:', error);
        }
      }
    }
    audioChunksRef.current = [];

    // Release the microphone even when the recorder never started.
    micStreamRef.current?.getTracks().forEach((track) => track.stop());
    micStreamRef.current = null;

    clearTimer();
    busyRef.current = false;
  }, [clearTimer]);

  // Unmount retires the run, so a late transcript never lands in a later view.
  useEffect(() => () => retire(), [retire]);

  // Send audio to server for transcription
  const transcribeAudio = useCallback(
    async (audioBlob: Blob) => {
      const epoch = epochRef.current;
      const isCurrent = () => epochRef.current === epoch;
      const controller = new AbortController();
      transcriptionAbortsRef.current.add(controller);
      setIsProcessing(true);

      try {
        const formData = new FormData();

        // Get current ASR configuration from settings store
        // Note: This requires importing useSettingsStore in browser context
        if (typeof window !== 'undefined') {
          const { useSettingsStore } = await import('@/lib/store/settings');
          const { asrProviderId, asrLanguage, asrProvidersConfig } = useSettingsStore.getState();
          const uploadAudio = await normalizeASRUploadAudio(asrProviderId, audioBlob);
          formData.append('audio', uploadAudio.blob, uploadAudio.fileName);

          formData.append('providerId', asrProviderId);
          formData.append(
            'modelId',
            asrProvidersConfig?.[asrProviderId]?.modelId ||
              ASR_PROVIDERS[asrProviderId as keyof typeof ASR_PROVIDERS]?.defaultModelId ||
              '',
          );
          formData.append('language', asrLanguage);

          // Append API key and base URL if configured
          const providerConfig = asrProvidersConfig?.[asrProviderId];
          if (providerConfig?.apiKey?.trim()) {
            formData.append('apiKey', providerConfig.apiKey);
          }
          const effectiveBaseUrl =
            providerConfig?.baseUrl?.trim() || providerConfig?.customDefaultBaseUrl || '';
          if (effectiveBaseUrl) {
            formData.append('baseUrl', effectiveBaseUrl);
          }
        } else {
          formData.append('audio', audioBlob, 'recording.webm');
        }

        // Ended while the upload was being prepared: never submit it.
        if (!isCurrent()) return;

        const response = await fetch('/api/transcription', {
          method: 'POST',
          body: formData,
          signal: controller.signal,
        });

        if (!response.ok) {
          const error = await response.json();
          throw new Error(error.error || 'Transcription failed');
        }

        const result = await response.json();
        // A response that still arrives after End/unmount is dropped.
        if (!isCurrent() || controller.signal.aborted) return;
        onTranscription?.(result.text);
      } catch (error) {
        // Cancellation is the user's own End, not a recognition failure.
        if (!isCurrent() || controller.signal.aborted) return;
        log.error('Transcription error:', error);
        onError?.(error instanceof Error ? error.message : '语音识别失败，请重试');
      } finally {
        transcriptionAbortsRef.current.delete(controller);
        if (isCurrent()) {
          setIsProcessing(false);
          setRecordingTime(0);
        }
      }
    },
    [onTranscription, onError],
  );

  // Start recording
  const startRecording = useCallback(async () => {
    // Synchronous lock — React state is async so isRecording may be stale
    if (busyRef.current) return;
    busyRef.current = true;
    const epoch = epochRef.current;
    const isCurrent = () => epochRef.current === epoch;
    try {
      // Get current ASR configuration
      if (typeof window !== 'undefined') {
        const { useSettingsStore } = await import('@/lib/store/settings');
        if (!isCurrent()) return;
        const { asrProviderId, asrLanguage, asrProvidersConfig } = useSettingsStore.getState();

        // Browser-native ASR never reaches the server route, so enforce the
        // operator force-off locally before invoking the Web Speech API.
        const serverDisabledError = getASRServerDisabledError(asrProvidersConfig[asrProviderId]);
        if (serverDisabledError) {
          busyRef.current = false;
          onError?.(serverDisabledError);
          return;
        }

        // Use browser native ASR if configured
        if (asrProviderId === 'browser-native') {
          // Check if Speech Recognition is supported
          if (!window.SpeechRecognition && !window.webkitSpeechRecognition) {
            busyRef.current = false;
            onError?.('您的浏览器不支持语音识别功能');
            return;
          }

          const SpeechRecognitionCtor = (window.SpeechRecognition ||
            window.webkitSpeechRecognition)!;
          // eslint-disable-next-line @typescript-eslint/no-explicit-any -- Web Speech API instance shape isn't in lib.dom
          const recognition: any = new SpeechRecognitionCtor();

          recognition.lang = asrLanguage || 'zh-CN';
          recognition.continuous = continuous;
          recognition.interimResults = false;

          recognition.onstart = () => {
            if (!isCurrent()) return;
            setIsRecording(true);
            setRecordingTime(0);

            // Start timer
            timerRef.current = setInterval(() => {
              setRecordingTime((prev) => prev + 1);
            }, 1000);
          };

          recognition.onresult = (event: {
            resultIndex: number;
            results: {
              [index: number]: {
                isFinal: boolean;
                [index: number]: { transcript: string };
              };
              length: number;
            };
          }) => {
            // A callback captured before End must not publish afterwards.
            if (!isCurrent()) return;
            let transcript = '';
            for (let i = event.resultIndex; i < event.results.length; i++) {
              const result = event.results[i];
              if (result.isFinal && result[0]?.transcript) {
                transcript += result[0].transcript;
              }
            }
            if (transcript) {
              onTranscription?.(transcript);
            }
          };

          recognition.onerror = (event: { error: string }) => {
            if (!isCurrent()) return;
            log.error('Speech recognition error:', event.error);
            let errorMessage = '语音识别失败';

            switch (event.error) {
              case 'aborted':
                // Non-fatal: caused by our own cancel/stop logic or rapid toggle
                busyRef.current = false;
                setIsRecording(false);
                setRecordingTime(0);
                if (timerRef.current) {
                  clearInterval(timerRef.current);
                  timerRef.current = null;
                }
                return;
              case 'no-speech':
                errorMessage = '未检测到语音输入';
                break;
              case 'audio-capture':
                errorMessage = '无法访问麦克风';
                break;
              case 'not-allowed':
                errorMessage = '麦克风权限被拒绝';
                break;
              case 'network':
                // DeepSteam modification: Electron has the interface but no
                // recognition service behind it, so this is not about the network.
                errorMessage = i18n.t('deepsteam.speechNeedsService');
                break;
              default:
                errorMessage = `语音识别错误: ${event.error}`;
            }

            onError?.(errorMessage);
            busyRef.current = false;
            setIsRecording(false);
            setRecordingTime(0);
            if (timerRef.current) {
              clearInterval(timerRef.current);
              timerRef.current = null;
            }
          };

          recognition.onend = () => {
            if (!isCurrent()) return;
            busyRef.current = false;
            setIsRecording(false);
            setRecordingTime(0);
            if (timerRef.current) {
              clearInterval(timerRef.current);
              timerRef.current = null;
            }
          };

          recognition.start();
          speechRecognitionRef.current = recognition;
          return;
        }
      }

      // Use MediaRecorder for server-side ASR
      // Request microphone permission
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!isCurrent()) {
        // The grant arrived after End/unmount: release the microphone at once.
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      micStreamRef.current = stream;

      // Create MediaRecorder
      const mediaRecorder = new MediaRecorder(stream, {
        mimeType: 'audio/webm',
      });

      mediaRecorderRef.current = mediaRecorder;
      // This recording's own chunks: a quick restart before the browser fires
      // onstop must not mix or drop them.
      const chunks: Blob[] = [];
      audioChunksRef.current = chunks;

      mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunks.push(event.data);
        }
      };

      mediaRecorder.onstop = async () => {
        // Stop all audio tracks
        stream.getTracks().forEach((track) => track.stop());
        if (micStreamRef.current === stream) micStreamRef.current = null;
        if (mediaRecorderRef.current === mediaRecorder) {
          mediaRecorderRef.current = null;
          busyRef.current = false;
        }
        if (!isCurrent()) return;

        // Merge audio chunks
        const audioBlob = new Blob(chunks, {
          type: 'audio/webm',
        });
        if (audioChunksRef.current === chunks) audioChunksRef.current = [];

        // Send to server for transcription
        await transcribeAudio(audioBlob);
      };

      // Start recording
      mediaRecorder.start();
      setIsRecording(true);
      setRecordingTime(0);

      // Start timer
      timerRef.current = setInterval(() => {
        setRecordingTime((prev) => prev + 1);
      }, 1000);
    } catch (error) {
      // A failure that lands after End belongs to a retired run.
      if (!isCurrent()) return;
      // Never leave the microphone open when the recorder could not start.
      micStreamRef.current?.getTracks().forEach((track) => track.stop());
      micStreamRef.current = null;
      mediaRecorderRef.current = null;
      busyRef.current = false;
      log.error('Failed to start recording:', error);
      onError?.('无法访问麦克风，请检查权限设置');
    }
  }, [onTranscription, onError, transcribeAudio, continuous]);

  // Stop recording (keeps the run: its transcript is still delivered)
  const stopRecording = useCallback(() => {
    // Stop Speech Recognition if active; stop() still delivers final results.
    if (speechRecognitionRef.current) {
      speechRecognitionRef.current.stop();
      speechRecognitionRef.current = null;
      busyRef.current = false;
      setIsRecording(false);
      clearTimer();
      return;
    }

    // Stop MediaRecorder if active. Read the recorder's own state rather than
    // React state, which a callback may have captured stale.
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== 'inactive') {
      recorder.stop();
      mediaRecorderRef.current = null;
      busyRef.current = false;
      setIsRecording(false);
      clearTimer();
    }
  }, [clearTimer]);

  // Cancel recording (End): retire the run without transcribing it.
  const cancelRecording = useCallback(() => {
    retire();
    setIsRecording(false);
    setIsProcessing(false);
    setRecordingTime(0);
  }, [retire]);

  return {
    isRecording,
    isProcessing,
    recordingTime,
    startRecording,
    stopRecording,
    cancelRecording,
  };
}
