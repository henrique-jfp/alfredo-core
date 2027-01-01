import { useState, useEffect, useCallback } from 'react';
import type { AlfredoState } from '../components/AlfredoOrb';

export function emitAlfredoState(state: AlfredoState) {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('alfredo:state', { detail: { state } }));
  }
}

// Singleton WebSocket listener para sincronizar o estado do satélite da sala em todos os painéis
let sharedWsInitialized = false;
function ensureDashboardStateSocket() {
  if (sharedWsInitialized || typeof window === 'undefined') return;
  sharedWsInitialized = true;

  let ws: WebSocket | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const connect = () => {
    try {
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${protocol}//${window.location.host}/api/ws/dashboard`);
      ws.onmessage = (event) => {
        if (typeof event.data !== 'string') return;
        try {
          const msg = JSON.parse(event.data);
          if (msg?.type === 'alfredo_state' && msg.state) {
            emitAlfredoState(msg.state as AlfredoState);
          }
        } catch {
          // ignore malformed messages
        }
      };
      ws.onclose = () => {
        ws = null;
        if (!reconnectTimer) {
          reconnectTimer = setTimeout(() => {
            reconnectTimer = null;
            connect();
          }, 5000);
        }
      };
      ws.onerror = () => {
        ws?.close();
      };
    } catch {
      // ignore connection errors
    }
  };

  connect();
}

/**
 * Central hook for Alfredo's state machine.
 * Tracks the assistant's current state (idle/listening/thinking/speaking/executing/error)
 * from WebMic, UI commands and the room satellite WebSocket.
 */
export function useAlfredoState() {
  const [state, setState] = useState<AlfredoState>('idle');
  const [audioLevel, setAudioLevel] = useState(0);
  const [lastEvent, setLastEvent] = useState<{ type: string; timestamp: number } | null>(null);

  const transitionTo = useCallback((newState: AlfredoState) => {
    setState(newState);
    if (newState === 'idle' || newState === 'error') {
      setAudioLevel(0);
    }
    setLastEvent({ type: `state:${newState}`, timestamp: Date.now() });
  }, []);

  useEffect(() => {
    ensureDashboardStateSocket();
  }, []);

  // Auto-reset from transient states to idle after timeout
  useEffect(() => {
    if (state === 'thinking') {
      const timer = setTimeout(() => {
        setState((prev) => (prev === 'thinking' ? 'idle' : prev));
      }, 10000);
      return () => clearTimeout(timer);
    }
    if (state === 'speaking') {
      const timer = setTimeout(() => {
        setState('idle');
        setAudioLevel(0);
      }, 20000);
      return () => clearTimeout(timer);
    }
    if (state === 'executing') {
      const timer = setTimeout(() => {
        setState('idle');
      }, 5000);
      return () => clearTimeout(timer);
    }
    if (state === 'error') {
      const timer = setTimeout(() => {
        setState('idle');
      }, 6000);
      return () => clearTimeout(timer);
    }
  }, [state]);

  // Expose connection to WebMic & UI states via window events
  useEffect(() => {
    const handleMicStart = () => transitionTo('listening');
    const handleMicStop = () => transitionTo('thinking');
    const handleMicResponse = () => transitionTo('speaking');
    const handleMicDone = () => transitionTo('idle');
    const handleMicError = () => transitionTo('error');
    const handleGenericState = (e: Event) => {
      const next = (e as CustomEvent<{ state?: AlfredoState }>).detail?.state;
      if (next) transitionTo(next);
    };
    const handleAudioLevel = (e: Event) => {
      const lvl = (e as CustomEvent<{ level?: number }>).detail?.level;
      if (typeof lvl === 'number') setAudioLevel(lvl);
    };

    window.addEventListener('alfredo:mic:start', handleMicStart);
    window.addEventListener('alfredo:mic:stop', handleMicStop);
    window.addEventListener('alfredo:mic:response', handleMicResponse);
    window.addEventListener('alfredo:mic:done', handleMicDone);
    window.addEventListener('alfredo:mic:error', handleMicError);
    window.addEventListener('alfredo:state', handleGenericState);
    window.addEventListener('alfredo:audio-level', handleAudioLevel);

    return () => {
      window.removeEventListener('alfredo:mic:start', handleMicStart);
      window.removeEventListener('alfredo:mic:stop', handleMicStop);
      window.removeEventListener('alfredo:mic:response', handleMicResponse);
      window.removeEventListener('alfredo:mic:done', handleMicDone);
      window.removeEventListener('alfredo:mic:error', handleMicError);
      window.removeEventListener('alfredo:state', handleGenericState);
      window.removeEventListener('alfredo:audio-level', handleAudioLevel);
    };
  }, [transitionTo]);

  return { state, audioLevel, lastEvent, transitionTo };
}
