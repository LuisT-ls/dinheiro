/**
 * Native browser Speech-to-Text helper (Web Speech API, pt-BR, zero external cost).
 * Gracefully detects support and returns clean Portuguese error messages.
 */

export interface VoiceCallbacks {
  onTranscript: (text: string, isFinal: boolean) => void;
  onError?: (message: string) => void;
  onEnd?: () => void;
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

interface SpeechRecognitionEventLike {
  results: {
    length: number;
    [index: number]: {
      isFinal: boolean;
      [alt: number]: { transcript: string };
    };
  };
}

type SpeechCtor = new () => SpeechRecognitionLike;

function getSpeechCtor(): SpeechCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as {
    SpeechRecognition?: SpeechCtor;
    webkitSpeechRecognition?: SpeechCtor;
  };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

export function isVoiceSupported(): boolean {
  return getSpeechCtor() !== null;
}

export interface VoiceSession {
  stop: () => void;
}

export function startVoiceRecognition(callbacks: VoiceCallbacks): VoiceSession | null {
  const Ctor = getSpeechCtor();
  if (!Ctor) {
    callbacks.onError?.('Seu navegador não suporta reconhecimento de voz (use Chrome, Edge ou Safari).');
    callbacks.onEnd?.();
    return null;
  }

  const recognition = new Ctor();
  recognition.lang = 'pt-BR';
  recognition.interimResults = true;
  recognition.continuous = false;
  recognition.maxAlternatives = 1;

  recognition.onresult = (event) => {
    let full = '';
    let isFinal = false;
    for (let i = 0; i < event.results.length; i++) {
      const res = event.results[i];
      if (res?.[0]?.transcript) {
        full += res[0].transcript;
      }
      if (res?.isFinal) isFinal = true;
    }
    const cleaned = full.trim();
    if (cleaned) callbacks.onTranscript(cleaned, isFinal);
  };

  recognition.onerror = (event) => {
    const code = event?.error || 'unknown';
    if (code === 'aborted') return;
    const msg =
      code === 'not-allowed' || code === 'service-not-allowed'
        ? 'Permissão do microfone negada. Libere o microfone nas configurações do navegador.'
        : code === 'no-speech'
          ? 'Nenhuma fala detectada. Tente falar novamente mais perto do microfone.'
          : code === 'audio-capture'
            ? 'Nenhum microfone encontrado neste dispositivo.'
            : 'Não foi possível transcrever o áudio agora. Tente novamente.';
    callbacks.onError?.(msg);
  };

  recognition.onend = () => {
    callbacks.onEnd?.();
  };

  try {
    recognition.start();
  } catch {
    callbacks.onError?.('Não foi possível iniciar o microfone.');
    callbacks.onEnd?.();
    return null;
  }

  return {
    stop() {
      try {
        recognition.stop();
      } catch {
        // ignore already stopped
      }
    },
  };
}

