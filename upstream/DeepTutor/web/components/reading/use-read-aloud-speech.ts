"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { readReadingAloudAudio } from "@/lib/reading-api";

/** Voices stop without a word somewhere past this length. */
const UTTERANCE_CHARS = 900;

/** The text in pieces that end where a voice would pause anyway. */
export function speechPieces(text: string, limit = UTTERANCE_CHARS): string[] {
  const pieces: string[] = [];
  let piece = "";
  for (const sentence of text.match(/[^.!?。！？；\n]*(?:[.!?。！？；\n]+|$)/g) ?? []) {
    if (piece && piece.length + sentence.length > limit) {
      pieces.push(piece);
      piece = "";
    }
    piece += sentence;
    while (piece.length > limit) {
      pieces.push(piece.slice(0, limit));
      piece = piece.slice(limit);
    }
  }
  pieces.push(piece);
  return pieces.map((row) => row.trim()).filter(Boolean);
}

type Playback = { audio: HTMLAudioElement; url: string; disposed: boolean };

/** Play verified server speech, falling back to browser speech when unavailable. */
export function useReadAloudSpeech() {
  const [speaking, setSpeaking] = useState(false);
  const tokenRef = useRef(0);
  const playbackRef = useRef<Playback | null>(null);

  const disposeAudio = useCallback((playback = playbackRef.current) => {
    if (!playback) return;
    if (!playback.disposed) {
      playback.disposed = true;
      playback.audio.onended = null;
      playback.audio.onerror = null;
      playback.audio.pause();
      URL.revokeObjectURL(playback.url);
    }
    if (playbackRef.current === playback) playbackRef.current = null;
  }, []);

  const stop = useCallback(() => {
    tokenRef.current += 1;
    disposeAudio();
    window.speechSynthesis?.cancel();
    setSpeaking(false);
  }, [disposeAudio]);

  useEffect(() => () => {
    tokenRef.current += 1;
    disposeAudio();
    window.speechSynthesis?.cancel();
  }, [disposeAudio]);

  const speak = useCallback(
    async ({ materialId, locator, locale, fallbackText }: {
      materialId: string;
      locator: number;
      locale: string;
      fallbackText: string;
    }) => {
      const token = ++tokenRef.current;
      disposeAudio();
      window.speechSynthesis?.cancel();
      setSpeaking(false);
      let playback: Playback | null = null;
      try {
        const blob = await readReadingAloudAudio(materialId, { locator });
        if (tokenRef.current !== token || !blob.size) return false;
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        playback = { audio, url, disposed: false };
        playbackRef.current = playback;
        const finished = () => {
          disposeAudio(playback);
          if (tokenRef.current === token) setSpeaking(false);
        };
        audio.onended = finished;
        audio.onerror = finished;
        await audio.play();
        if (tokenRef.current !== token) {
          disposeAudio(playback);
          return true;
        }
        if (!playback.disposed) setSpeaking(true);
        return true;
      } catch {
        disposeAudio(playback);
        if (tokenRef.current !== token) return true;
      }

      if (!("speechSynthesis" in window) || !fallbackText) return false;
      const pieces = speechPieces(fallbackText);
      pieces.forEach((piece, index) => {
        const utterance = new SpeechSynthesisUtterance(piece);
        utterance.lang = locale;
        const finished = () => {
          if (tokenRef.current === token) setSpeaking(false);
        };
        if (index === pieces.length - 1) utterance.onend = finished;
        utterance.onerror = finished;
        window.speechSynthesis.speak(utterance);
      });
      setSpeaking(true);
      return true;
    },
    [disposeAudio],
  );

  return { speak, speaking, stop };
}
