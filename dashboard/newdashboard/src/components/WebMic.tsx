import React, { useState, useRef, useEffect } from 'react';
import { Mic, Square, Loader2, Volume2, MonitorSpeaker, Smartphone } from 'lucide-react';
import { cn } from '../lib/utils';
import { AlfredoHologram } from './AlfredoHologram';
import { useAlfredoState } from '../hooks/useAlfredoState';

/** Dispatch a custom event so useAlfredoState (and the AlfredoOrb) stays in sync */
function emitAlfredoEvent(type: string) {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(type));
  }
}

export function WebMic() {
  const [isRecording, setIsRecording] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [targetDevice, setTargetDevice] = useState<string | null>(null);
  const [availableSatellites, setAvailableSatellites] = useState<{device_id: string, name: string}[]>([]);
  const [showDropdown, setShowDropdown] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const { state: alfredoState, audioLevel } = useAlfredoState();
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);
  const lastLevelEmitRef = useRef<number>(0);

  useEffect(() => {
    // Fetch online satellites initially and every 30s
    const fetchSatellites = async () => {
      try {
        const res = await fetch('/api/dashboard/satellites/online');
        if (res.ok) {
          const data = await res.json();
          setAvailableSatellites(data);
        }
      } catch (e) {
        console.error("Failed to fetch satellites", e);
      }
    };
    fetchSatellites();
    const interval = setInterval(fetchSatellites, 30000);
    return () => clearInterval(interval);
  }, []);

  const isInitializingRef = useRef(false);
  const audioContextRef = useRef<AudioContext | null>(null);
  const playbackContextRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const isRecordingRef = useRef(false); // For sync in callbacks

  const startRecording = async (e?: React.TouchEvent | React.MouseEvent) => {
    if (e && e.type === 'touchstart') {
      if (e.cancelable) e.preventDefault();
    }
    
    if (isRecording || isInitializingRef.current) return;
    
    try {
      isInitializingRef.current = true;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      
      const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
      const audioContext = new AudioCtx({ sampleRate: 16000 });
      audioContextRef.current = audioContext;
      
      const source = audioContext.createMediaStreamSource(stream);
      const processor = audioContext.createScriptProcessor(4096, 1, 1);
      processorRef.current = processor;
      
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const host = window.location.host; 
      let wsUrl = `${protocol}//${host}/api/ws/satellite/dashboard-virtual-mic`;
      if (targetDevice) {
        wsUrl += `?target_device_id=${encodeURIComponent(targetDevice)}`;
      }
      const ws = new WebSocket(wsUrl);
      ws.binaryType = "blob";
      wsRef.current = ws;

      ws.onopen = () => {
        setIsRecording(true);
        isRecordingRef.current = true;
        isInitializingRef.current = false;
        emitAlfredoEvent('alfredo:mic:start');
        
        processor.onaudioprocess = (e) => {
          if (!isRecordingRef.current) return;
          const inputData = e.inputBuffer.getChannelData(0);
          const pcmData = new Int16Array(inputData.length);
          let sumSq = 0;
          for (let i = 0; i < inputData.length; i++) {
            const sample = inputData[i];
            sumSq += sample * sample;
            let s = Math.max(-1, Math.min(1, sample));
            pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
          }
          const nowTs = performance.now();
          if (nowTs - lastLevelEmitRef.current > 90) {
            lastLevelEmitRef.current = nowTs;
            const rms = Math.sqrt(sumSq / Math.max(1, inputData.length));
            const normalized = Math.min(1, rms * 6);
            window.dispatchEvent(new CustomEvent('alfredo:audio-level', { detail: { level: normalized } }));
          }
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(pcmData.buffer);
          }
        };
        source.connect(processor);
        processor.connect(audioContext.destination);
      };

      ws.onmessage = async (event) => {
        if (event.data instanceof Blob) {
          // Received TTS audio. Stop capture, but keep the playback context
          // alive until the response finishes.
          stopCapture();
          emitAlfredoEvent('alfredo:mic:response');

          try {
            setIsPlaying(true);
            const blobUrl = URL.createObjectURL(event.data);

            if (audioPlayerRef.current) {
              audioPlayerRef.current.src = blobUrl;
              await audioPlayerRef.current.play();
              audioPlayerRef.current.onended = () => {
                URL.revokeObjectURL(blobUrl);
                setIsPlaying(false);
                emitAlfredoEvent('alfredo:mic:done');
                cleanupAfterPlayback();
              };
            } else {
              const playbackContext = playbackContextRef.current ?? new AudioCtx();
              playbackContextRef.current = playbackContext;
              const arrayBuffer = await event.data.arrayBuffer();
              const audioBuffer = await playbackContext.decodeAudioData(arrayBuffer.slice(0));
              const playSource = playbackContext.createBufferSource();
              playSource.buffer = audioBuffer;
              playSource.connect(playbackContext.destination);
              playSource.onended = () => {
                setIsPlaying(false);
                emitAlfredoEvent('alfredo:mic:done');
                cleanupAfterPlayback();
              };
              playSource.start();
            }
          } catch (err) {
            console.error("Erro ao tocar áudio", err);
            setIsPlaying(false);
            cleanupAfterPlayback();
          }
        } else if (typeof event.data === 'string') {
          try {
            const data = JSON.parse(event.data);
            if (data.type === 'play_audio' && data.url) {
              const bgAudio = new Audio(data.url);
              bgAudio.play().catch(e => console.error("Error playing background audio:", e));
            }
          } catch (e) {
            console.error("Erro ao fazer parse do WS JSON:", e);
          }
        }
      };

      ws.onerror = (err) => {
        console.error("WebSocket error:", err);
        emitAlfredoEvent('alfredo:mic:error');
        stopRecording();
      };

    } catch (error) {
      console.error("Error accessing microphone:", error);
      emitAlfredoEvent('alfredo:mic:error');
      setMicError("Microfone não disponível. Verifique as permissões.");
      setTimeout(() => setMicError(null), 5000);
      isInitializingRef.current = false;
    }
  };

  const cleanupEverything = () => {
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
      streamRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    if (playbackContextRef.current) {
      playbackContextRef.current.close();
      playbackContextRef.current = null;
    }
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.close();
      wsRef.current = null;
    }
    setIsProcessing(false);
    setIsRecording(false);
    isRecordingRef.current = false;
    emitAlfredoEvent('alfredo:mic:done');
  };

  const stopCapture = () => {
    if (isRecordingRef.current) {
      setIsRecording(false);
      isRecordingRef.current = false;
    }
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
      streamRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    setIsProcessing(true);
  };

  const cleanupAfterPlayback = () => {
    if (playbackContextRef.current) {
      playbackContextRef.current.close();
      playbackContextRef.current = null;
    }
    setIsProcessing(false);
  };

  const stopRecording = (e?: React.TouchEvent | React.MouseEvent) => {
    if (e && e.type === 'touchend') {
      if (e.cancelable) e.preventDefault();
    }
      if (isRecording) {
        setIsRecording(false);
        isRecordingRef.current = false;
        setIsProcessing(true); // Wait for TTS to come back via WS
        emitAlfredoEvent('alfredo:mic:stop');
        
        if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({ type: "stop_recording" }));
        }

      if (processorRef.current) {
        processorRef.current.disconnect();
        processorRef.current = null;
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach(track => track.stop());
        streamRef.current = null;
      }
      if (audioContextRef.current) {
        audioContextRef.current.close();
        audioContextRef.current = null;
      }
      // DO NOT close WS yet! We need to receive the TTS audio!
      setTimeout(() => {
        if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
          wsRef.current.close();
          wsRef.current = null;
        }
        setIsProcessing(false);
      }, 10000); // 10s max wait time
    }
  };

  return (
    <>
      {/* Indicadores visuais com holograma flutuante — só aparecem quando o microfone está ativo ou com erro */}
      {(micError || isRecording || isProcessing || isPlaying) && (
        <div className="fixed bottom-[5.8rem] left-1/2 z-[60] flex -translate-x-1/2 flex-col items-center gap-2 md:bottom-24 md:right-7 md:left-auto md:translate-x-0">
          {micError && (
            <div className="alfredo-card whitespace-nowrap px-4 py-2.5 text-[12.5px] text-rose-400 border-rose-500/20 shadow-[0_0_24px_rgba(248,113,113,0.18)]">
              {micError}
            </div>
          )}

          {(isRecording || isProcessing || isPlaying) && (
            <div className="alfredo-card flex flex-col items-center px-3 pt-2.5 pb-1.5 shadow-2xl border-white/15">
              <AlfredoHologram
                state={isRecording ? 'listening' : isProcessing ? 'thinking' : isPlaying ? 'speaking' : alfredoState}
                audioLevel={audioLevel}
                size="sm"
              />
            </div>
          )}
        </div>
      )}

      {/* Output Target Selector — canto superior direito no mobile, ao lado do mic no desktop */}
      <div className="fixed top-3.5 right-4 z-[60] md:top-auto md:bottom-8 md:right-[5.5rem]">
        <div className="relative">
          <button 
            onClick={() => setShowDropdown(!showDropdown)}
            className="flex h-10 w-10 md:h-[42px] md:w-[42px] items-center justify-center rounded-full border border-white/10 bg-[rgba(15,16,20,0.92)] text-[color:var(--text-secondary)] shadow-[0_8px_24px_rgba(0,0,0,0.45)] backdrop-blur-md transition-all hover:bg-white/[0.06] active:scale-95"
            title="Onde o Alfredo vai falar?"
            aria-label="Selecionar onde o Alfredo vai falar"
          >
            {targetDevice ? (
              <MonitorSpeaker className="h-[18px] w-[18px] text-brass-400" />
            ) : (
              <Smartphone className="h-[18px] w-[18px] text-emerald-400" />
            )}
          </button>

          {showDropdown && (
            <>
              <div className="fixed inset-0 z-40" onClick={() => setShowDropdown(false)} />
              <div className="absolute top-full right-0 mt-2 md:top-auto md:bottom-full md:mt-0 md:mb-3 z-50 w-52 rounded-2xl border border-white/10 bg-[rgba(15,16,20,0.97)] backdrop-blur-xl p-2 shadow-2xl animate-in fade-in">
                <div className="px-2.5 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[color:var(--text-tertiary)]">
                  Responder em
                </div>
                <div className="flex flex-col gap-1">
                  <button
                    onClick={() => { setTargetDevice(null); setShowDropdown(false); }}
                    className={cn("flex items-center gap-3 rounded-xl px-3 py-2 text-left text-[13px] transition-colors", targetDevice === null ? "bg-white/10 text-white" : "text-zinc-400 hover:bg-white/5 hover:text-white")}
                  >
                    <Smartphone className="h-4 w-4 text-emerald-400" />
                    <span>Este Celular</span>
                  </button>
                  
                  {availableSatellites.length > 0 && <div className="my-1 h-px w-full bg-white/5" />}
                  
                  {availableSatellites.map(sat => (
                    <button
                      key={sat.device_id}
                      onClick={() => { setTargetDevice(sat.device_id); setShowDropdown(false); }}
                      className={cn("flex items-center gap-3 rounded-xl px-3 py-2 text-left text-[13px] transition-colors", targetDevice === sat.device_id ? "bg-brass-500/15 text-brass-300" : "text-zinc-400 hover:bg-white/5 hover:text-white")}
                    >
                      <MonitorSpeaker className="h-4 w-4" />
                      <span className="truncate">{sat.name}</span>
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Main Mic Button - Centralizado no Mobile (um pouco acima da bottom bar), Direita no Desktop */}
      <div className="fixed bottom-[18px] left-1/2 z-[70] -translate-x-1/2 md:bottom-7 md:right-7 md:left-auto md:translate-x-0 flex items-center gap-3">
        <button
          onClick={() => {
            if (isRecording) {
              stopRecording();
            } else {
              startRecording();
            }
          }}
          disabled={isProcessing || isPlaying}
          className={cn(
            "flex h-[58px] w-[58px] md:h-14 md:w-14 shrink-0 ring-4 ring-[#0b0c0e] items-center justify-center rounded-full text-white transition-all duration-300 shadow-[0_8px_32px_rgba(0,0,0,0.5)]",
            isRecording
              ? "bg-rose-600 shadow-[0_0_30px_rgba(225,29,72,0.42)] scale-110"
              : isProcessing
              ? "bg-brass-600 cursor-not-allowed"
              : isPlaying
              ? "bg-blue-600 shadow-[0_0_30px_rgba(59,130,246,0.35)]"
              : "bg-gradient-to-br from-brass-400 to-brass-600 text-[color:var(--bg-base)] shadow-[0_8px_24px_rgba(212,162,78,0.35)] hover:scale-105"
          )}
        >
          {isRecording ? (
            <Square className="w-6 h-6 md:w-5 md:h-5 fill-current" />
          ) : isProcessing ? (
            <Loader2 className="w-6 h-6 md:w-5 md:h-5 animate-spin" />
          ) : isPlaying ? (
            <Volume2 className="w-6 h-6 md:w-5 md:h-5 animate-pulse" />
          ) : (
            <Mic className="w-6 h-6 md:w-5 md:h-5" />
          )}
        </button>

        {/* Hidden Audio Player */}
        <audio 
          ref={audioPlayerRef} 
          onEnded={() => setIsPlaying(false)}
          className="hidden" 
        />
      </div>
    </>
  );
}
