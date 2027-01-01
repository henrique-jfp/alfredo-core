import React, { useEffect, useMemo, useState, useCallback } from 'react';
import { api } from '../../lib/api';
import { Stats, HistoryItem, ListItem, TimerItem, Weather } from '../../types';
import {
  Bell,
  CheckSquare,
  Clock,
  Lightbulb,
  MessageSquare,
  ShoppingCart,
  AlarmClock,
  TimerReset,
  Sparkles,
  Send,
  History,
  Trash2,
  Loader2,
  Zap,
  Plus,
} from 'lucide-react';
import { cn } from '../../lib/utils';
import { SpotifyCard } from '../SpotifyCard';
import { EmptyState } from '../ui/DashboardPrimitives';
import { Modal } from '../ui/Modal';
import { useToast } from '../Toast';
import { WeatherIconByCode } from '../WeatherDisplay';
import { useIsVisible } from '../../hooks/useIsVisible';
import { AlfredoHologram, AlfredoStateBadge } from '../AlfredoHologram';
import { useAlfredoState, emitAlfredoState } from '../../hooks/useAlfredoState';

type WidgetKey = 'compras' | 'tarefas' | 'lembretes';
const RIO_TIME_ZONE = 'America/Sao_Paulo';

interface QuickRoom {
  id: string;
  name: string;
  lightEntityId: string;
  state: string;
}

function formatRio(date: Date, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat('pt-BR', { timeZone: RIO_TIME_ZONE, ...options }).format(date);
}

function humanizeRoom(roomId?: string | null): string {
  if (!roomId) return 'Casa';
  const map: Record<string, string> = {
    ROOM_LIVING: 'Sala',
    ROOM_BEDROOM_MASTER: 'Quarto Casal',
    ROOM_BEDROOM_LAURA: 'Quarto Laura',
    ROOM_OFFICE: 'Escritório',
    ROOM_DINING: 'Sala de Jantar',
    ROOM_KITCHEN: 'Cozinha',
  };
  return map[roomId] || roomId.replace('ROOM_', '').replace(/_/g, ' ');
}

function humanizeDevice(deviceId?: string | null): string {
  if (!deviceId) return '';
  if (deviceId.startsWith('whatsapp:')) return `WhatsApp (${deviceId.split(':')[1]})`;
  if (deviceId === 'server-satellite-sala') return 'Satélite';
  if (deviceId === 'dashboard-virtual-mic' || deviceId === 'dashboard') return 'Dashboard';
  if (deviceId === 'routine_system') return 'Rotina';
  return deviceId;
}

function shortRoomLabel(name: string): string {
  return name
    .replace(/^Quarto Do /i, 'Q. ')
    .replace(/^Quarto Da /i, 'Q. ')
    .replace(/^Escritorio$/i, 'Escritório');
}

function getGreeting(date: Date): string {
  const hour = Number(formatRio(date, { hour: '2-digit', hour12: false }));
  if (hour < 12) return 'Bom dia';
  if (hour < 18) return 'Boa tarde';
  return 'Boa noite';
}

function formatLatency(ms?: number | null): string {
  if (typeof ms !== 'number' || ms <= 0) return '—';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1).replace('.', ',')}s`;
  return `${Math.round(ms)}ms`;
}

const LiveClock = React.memo(function LiveClock() {
  const [time, setTime] = useState(() => new Date());

  useEffect(() => {
    const id = setInterval(() => setTime(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="min-w-0">
      <div className="text-[10.5px] md:text-xs font-semibold uppercase tracking-[0.15em] text-brass-400/85 truncate">
        <span className="sm:hidden">{formatRio(time, { weekday: 'short', day: '2-digit', month: 'short' })}</span>
        <span className="hidden sm:inline">{formatRio(time, { weekday: 'long', day: '2-digit', month: 'short' })}</span>
      </div>
      <div className="mt-1 flex items-baseline gap-1.5 whitespace-nowrap">
        <h1
          className="text-[clamp(2.85rem,12.5vw,3.35rem)] md:text-6xl font-semibold leading-[0.95] tracking-[-0.03em] text-[color:var(--text-primary)]"
          style={{ fontVariantNumeric: 'tabular-nums' }}
        >
          {formatRio(time, { hour: '2-digit', minute: '2-digit' })}
        </h1>
        <span className="font-mono text-sm sm:text-base md:text-2xl text-[color:var(--text-tertiary)] opacity-60 shrink-0">
          {formatRio(time, { second: '2-digit' })}
        </span>
      </div>
    </div>
  );
});

const TimerPill = React.memo(function TimerPill({
  timer,
  onDelete,
  onSnooze,
}: {
  timer: TimerItem;
  onDelete: (t: TimerItem) => void;
  onSnooze: (t: TimerItem) => void;
}) {
  const [remaining, setRemaining] = useState('');
  const isAlarm = timer.timer_type === 'alarm' || (timer.message || '').toLowerCase().includes('despertar');

  useEffect(() => {
    const update = () => {
      const diff = new Date(timer.expires_at).getTime() - Date.now();
      if (diff <= 0) {
        setRemaining('Agora');
        return;
      }
      const totalSec = Math.floor(diff / 1000);
      const h = Math.floor(totalSec / 3600);
      const m = Math.floor((totalSec % 3600) / 60);
      const s = totalSec % 60;
      setRemaining(h > 0 ? `${h}h ${m}m` : `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`);
    };
    update();
    const id = setInterval(update, 1000);
    return () => clearInterval(id);
  }, [timer.expires_at]);

  return (
    <div className="flex items-center justify-between gap-2 rounded-xl border border-brass-500/20 bg-brass-500/[0.08] px-3 py-2 text-xs">
      <div className="flex items-center gap-2 min-w-0">
        {isAlarm ? <AlarmClock className="h-3.5 w-3.5 text-brass-300 shrink-0" /> : <TimerReset className="h-3.5 w-3.5 text-brass-300 shrink-0" />}
        <div className="min-w-0">
          <div className="truncate text-[color:var(--text-primary)] font-medium">{timer.message || (isAlarm ? 'Alarme' : 'Timer')}</div>
          {(timer.notify_whatsapp || timer.call_whatsapp) && (
            <div className="text-[10px] text-emerald-400/80">
              {timer.call_whatsapp ? 'Satélite + WhatsApp + Ligação' : 'Satélite + WhatsApp'}
            </div>
          )}
        </div>
      </div>
      <div className="flex items-center gap-1.5 shrink-0">
        <span className="font-mono text-brass-300 font-semibold">{remaining}</span>
        <button
          onClick={() => onSnooze(timer)}
          className="rounded-md border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[10px] font-medium text-zinc-300 hover:border-brass-400/40 hover:text-brass-200 transition-colors"
          title="Adiar +5 minutos"
        >
          +5m
        </button>
        <button
          onClick={() => onDelete(timer)}
          className="text-zinc-500 hover:text-rose-400 transition-colors"
          title="Remover"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
});

export function OverviewTab() {
  const { toast } = useToast();
  const { ref, isVisible } = useIsVisible<HTMLDivElement>();
  const { state: alfredoState, audioLevel } = useAlfredoState();

  const [stats, setStats] = useState<Stats | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [lists, setLists] = useState<{ compras: ListItem[]; tarefas: ListItem[] }>({ compras: [], tarefas: [] });
  const [timers, setTimers] = useState<TimerItem[]>([]);
  const [weather, setWeather] = useState<Weather | null>(null);
  const [quickRooms, setQuickRooms] = useState<QuickRoom[]>([]);
  const [roomsLoading, setRoomsLoading] = useState(true);
  const [togglingRoom, setTogglingRoom] = useState<string | null>(null);

  const [commandText, setCommandText] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [lastCommandLatencyMs, setLastCommandLatencyMs] = useState<number | null>(null);
  const [activeWidget, setActiveWidget] = useState<WidgetKey>('compras');
  const [isHistoryModalOpen, setIsHistoryModalOpen] = useState(false);
  const [commandError, setCommandError] = useState<string | null>(null);
  const [confirmDeleteTimer, setConfirmDeleteTimer] = useState<TimerItem | null>(null);
  const [isNewTimerModalOpen, setIsNewTimerModalOpen] = useState(false);
  const [newTimerType, setNewTimerType] = useState<'timer' | 'alarm'>('timer');
  const [newTimerMinutes, setNewTimerMinutes] = useState('5');
  const [newTimerTime, setNewTimerTime] = useState('07:30');
  const [newTimerLabel, setNewTimerLabel] = useState('');
  const [newTimerWhatsapp, setNewTimerWhatsapp] = useState(true);
  const [newTimerCallWhatsapp, setNewTimerCallWhatsapp] = useState(false);
  const [isCreatingTimer, setIsCreatingTimer] = useState(false);

  const fetchRooms = useCallback(async () => {
    try {
      const r = await fetch('/api/dashboard/ambientes');
      if (!r.ok) return;
      const rooms = await r.json();
      const mapped: QuickRoom[] = [];
      for (const rm of rooms) {
        const light = (rm.devices || []).find((d: any) => d.type === 'light');
        if (light) {
          mapped.push({
            id: rm.id,
            name: rm.name,
            lightEntityId: light.entity_id,
            state: light.state || 'unknown',
          });
        }
      }
      setQuickRooms(mapped);
    } catch {
    } finally {
      setRoomsLoading(false);
    }
  }, []);

  const fetchData = useCallback(async () => {
    api.getWeather().then((w) => { if (w) setWeather(w); }).catch(() => null);
    fetchRooms();

    const [statsData, historyData, listsData, timersData] = await Promise.all([
      api.getStats(),
      api.getHistory(),
      api.getLists(),
      api.getTimers(),
    ]);
    setStats(statsData);
    setHistory(historyData);
    setLists(listsData);
    setTimers(timersData);
  }, [fetchRooms]);

  useEffect(() => {
    fetchData();
    const dataInterval = setInterval(() => {
      if (isVisible && document.visibilityState === 'visible') fetchData();
    }, 12000);
    const handleVisibility = () => {
      if (document.visibilityState === 'visible' && isVisible) fetchData();
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => {
      clearInterval(dataInterval);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [fetchData, isVisible]);

  const handleQuickLight = async (room: QuickRoom) => {
    setTogglingRoom(room.id);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entity_id: room.lightEntityId, action: 'toggle' }),
      });
      toast('success', `Luz • ${shortRoomLabel(room.name)}`, 'Comando enviado');
      fetchRooms();
    } catch {
      toast('error', 'Falha ao acionar luz');
    } finally {
      setTogglingRoom(null);
    }
  };

  const handleCommandSubmit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!commandText.trim()) return;
    setIsSending(true);
    setCommandError(null);
    emitAlfredoState('executing');
    const startedAt = performance.now();
    try {
      await api.sendCommand(commandText);
      const latency = Math.max(0, Math.round(performance.now() - startedAt));
      setLastCommandLatencyMs(latency);
      setCommandText('');
      emitAlfredoState('idle');
      toast('success', 'Comando executado', `${latency}ms`);
      fetchData();
    } catch (error) {
      emitAlfredoState('error');
      setCommandError(error instanceof Error ? error.message : 'Erro ao enviar comando');
      toast('error', 'Erro ao enviar comando');
    } finally {
      setIsSending(false);
    }
  };

  const deleteTimer = useCallback(async (id: number) => {
    try {
      await api.deleteTimer(id);
      toast('success', 'Timer removido');
      setConfirmDeleteTimer(null);
      fetchData();
    } catch {
      toast('error', 'Erro ao remover timer');
    }
  }, [fetchData, toast]);

  const snoozeTimer = useCallback(async (t: TimerItem) => {
    try {
      await api.snoozeTimer(t.id, 5);
      toast('success', 'Adiado +5 minutos', t.message || 'Timer');
      fetchData();
    } catch {
      toast('error', 'Erro ao adiar timer');
    }
  }, [fetchData, toast]);

  const handleCreateTimer = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsCreatingTimer(true);
    try {
      if (newTimerType === 'alarm') {
        await api.createTimer({
          timer_type: 'alarm',
          target_time: newTimerTime,
          message: newTimerLabel.trim() || undefined,
          room_id: 'all',
          notify_whatsapp: newTimerWhatsapp || newTimerCallWhatsapp,
          call_whatsapp: newTimerCallWhatsapp,
        });
        toast('success', `Alarme criado para ${newTimerTime}`);
      } else {
        const mins = Math.max(0.5, Number(newTimerMinutes) || 5);
        await api.createTimer({
          timer_type: 'timer',
          duration_seconds: Math.round(mins * 60),
          message: newTimerLabel.trim() || undefined,
          room_id: 'all',
          notify_whatsapp: newTimerWhatsapp || newTimerCallWhatsapp,
          call_whatsapp: newTimerCallWhatsapp,
        });
        toast('success', `Timer de ${mins} min iniciado`);
      }
      setNewTimerLabel('');
      setIsNewTimerModalOpen(false);
      fetchData();
    } catch (err) {
      toast('error', err instanceof Error ? err.message : 'Erro ao criar timer');
    } finally {
      setIsCreatingTimer(false);
    }
  };

  const weatherCode = weather?.weather_code ?? 0;
  const avgLatency = useMemo(() => {
    if (lastCommandLatencyMs !== null) return formatLatency(lastCommandLatencyMs);
    const recent = history.slice(0, 5).filter((h) => typeof h.latency_ms === 'number' && h.latency_ms > 0);
    if (!recent.length) return '—';
    const avg = Math.round(recent.reduce((s, h) => s + (h.latency_ms || 0), 0) / recent.length);
    return formatLatency(avg);
  }, [history, lastCommandLatencyMs]);

  const groupedCompras = useMemo(() => {
    return lists.compras.reduce((acc, item) => {
      const raw = item.content || '';
      const match = raw.match(/^\[([^\]]+)\]\s*(.*)$/);
      const key = match ? match[1].trim() : ((item as any).list_name || 'Geral').trim();
      const label = match ? match[2].trim() : raw;
      if (!acc[key]) acc[key] = [];
      acc[key].push({ ...item, content: label });
      return acc;
    }, {} as Record<string, ListItem[]>);
  }, [lists.compras]);

  return (
    <div ref={ref} className="space-y-4 md:space-y-5 pb-32 md:pb-10">
      {/* 1. UNIFIED HERO HEADER */}
      <section className="alfredo-card p-4 md:p-6">
        {/* Mobile (< md): Grid 52% / 48% com Clima + Relógio + Estado na esquerda e Holograma full-height na direita */}
        <div className="grid grid-cols-[minmax(0,52fr)_minmax(0,48fr)] items-stretch gap-2 md:hidden">
          <div className="flex flex-col justify-between gap-3 min-w-0">
            {weather ? (
              <div className="flex items-center gap-2.5 rounded-2xl border border-white/[0.06] bg-white/[0.03] px-3 py-2 w-fit max-w-full">
                <WeatherIconByCode code={weatherCode} size="sm" />
                <div className="min-w-0">
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-lg font-semibold text-[color:var(--text-primary)] leading-none tabular-nums">
                      {Math.round(parseFloat(String(weather.temperature)))}°
                    </span>
                    <span className="text-[11px] text-[color:var(--text-secondary)] truncate">
                      {weather.description}
                    </span>
                  </div>
                  {(weather.max_temp || weather.min_temp) && (
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10px] font-mono text-[color:var(--text-tertiary)]">
                      <span className="text-rose-300/80">↑{Math.round(parseFloat(String(weather.max_temp || weather.temperature)))}°</span>
                      <span className="text-sky-300/80">↓{Math.round(parseFloat(String(weather.min_temp || weather.temperature)))}°</span>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="h-[54px] w-[144px] rounded-2xl border border-white/[0.05] bg-white/[0.02] animate-pulse" />
            )}

            <div className="flex flex-col gap-2">
              <LiveClock />
              <AlfredoStateBadge state={alfredoState} />
            </div>
          </div>

          <div className="flex items-center justify-center min-w-0">
            <AlfredoHologram state={alfredoState} audioLevel={audioLevel} size="md" variant="full" showBadge={false} className="w-full" />
          </div>
        </div>

        {/* Desktop (>= md): Card do Clima -> Relógio maior -> Holograma */}
        <div className="hidden md:flex items-center justify-between gap-6">
          <div className="flex items-center gap-6 min-w-0">
            {weather ? (
              <div className="flex items-center gap-3.5 rounded-2xl border border-white/[0.06] bg-white/[0.03] px-4 py-3 shrink-0">
                <WeatherIconByCode code={weatherCode} size="sm" />
                <div>
                  <div className="text-[10px] font-medium uppercase tracking-[0.16em] text-[color:var(--text-tertiary)]">
                    {getGreeting(new Date())}
                  </div>
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-2xl font-semibold text-[color:var(--text-primary)] leading-none tabular-nums">
                      {Math.round(parseFloat(String(weather.temperature)))}°
                    </span>
                    <span className="text-[11px] text-[color:var(--text-secondary)]">
                      {weather.description}
                    </span>
                  </div>
                  {(weather.max_temp || weather.min_temp) && (
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10px] font-mono text-[color:var(--text-tertiary)]">
                      <span className="text-rose-300/80">↑{Math.round(parseFloat(String(weather.max_temp || weather.temperature)))}°</span>
                      <span className="text-sky-300/80">↓{Math.round(parseFloat(String(weather.min_temp || weather.temperature)))}°</span>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="h-[68px] w-[172px] rounded-2xl border border-white/[0.05] bg-white/[0.02] animate-pulse shrink-0" />
            )}

            <LiveClock />
          </div>

          <AlfredoHologram state={alfredoState} audioLevel={audioLevel} size="md" variant="full" className="shrink-0" />
        </div>

        <form onSubmit={handleCommandSubmit} className="mt-4">
          <div className="flex items-center gap-2.5 rounded-xl border border-white/[0.08] bg-black/30 px-3.5 py-2.5 transition-all focus-within:border-brass-400/50 focus-within:bg-black/45">
            <Sparkles className="h-4 w-4 shrink-0 text-brass-400/75" />
            <input
              type="text"
              value={commandText}
              onChange={(e) => setCommandText(e.target.value)}
              disabled={isSending}
              placeholder="Pedir algo ao Alfredo..."
              className="flex-1 bg-transparent text-[14px] text-[color:var(--text-primary)] placeholder:text-[color:var(--text-tertiary)] outline-none min-w-0"
              aria-label="Comando para o Alfredo"
            />
            {commandText.trim() && (
              <button
                type="submit"
                disabled={isSending}
                className="inline-flex items-center gap-1.5 rounded-lg bg-brass-500/20 border border-brass-400/30 px-3 py-1.5 text-xs font-medium text-brass-300 hover:bg-brass-500/30 transition shrink-0"
              >
                {isSending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                <span className="hidden sm:inline">Enviar</span>
              </button>
            )}
          </div>
          {commandError && <p className="mt-1.5 px-1 text-xs text-rose-400">{commandError}</p>}
        </form>

        {timers.length > 0 && (
          <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2">
            {timers.slice(0, 2).map((t) => (
              <TimerPill key={t.id} timer={t} onDelete={setConfirmDeleteTimer} onSnooze={snoozeTimer} />
            ))}
          </div>
        )}
      </section>

      {/* 2. QUICK ROOM LIGHTS */}
      {(roomsLoading || quickRooms.length > 0) && (
        <section>
          <div className="mb-2 flex items-center justify-between px-0.5">
            <span className="text-[11px] font-semibold uppercase tracking-[0.18em] text-[color:var(--text-tertiary)]">
              Acesso Rápido • Luzes
            </span>
          </div>
          {roomsLoading && quickRooms.length === 0 ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="h-[66px] rounded-2xl border border-white/[0.05] bg-white/[0.02] animate-pulse" />
              ))}
            </div>
          ) : (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            {quickRooms.map((room) => {
              const isBusy = togglingRoom === room.id;
              const isUnavailable = room.state === 'unavailable';
              const isOn = room.state === 'on';
              return (
                <button
                  key={room.id}
                  onClick={() => handleQuickLight(room)}
                  disabled={isBusy || isUnavailable}
                  className={cn(
                    'group flex items-center gap-3 rounded-2xl border p-3.5 text-left transition-all active:scale-[0.98]',
                    isOn
                      ? 'border-brass-400/40 bg-brass-500/15 shadow-[0_0_20px_rgba(201,162,75,0.12)]'
                      : 'border-white/[0.07] bg-[color:var(--bg-surface)] hover:border-brass-400/25 hover:bg-white/[0.04]',
                    isUnavailable && 'opacity-45 cursor-not-allowed'
                  )}
                >
                  <div
                    className={cn(
                      'flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border transition-colors',
                      isOn
                        ? 'border-brass-400/40 bg-brass-400/20 text-brass-300'
                        : 'border-white/[0.07] bg-white/[0.04] text-brass-400/80 group-hover:text-brass-300'
                    )}
                  >
                    {isBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lightbulb className="h-4 w-4" />}
                  </div>
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-semibold text-[color:var(--text-primary)]">
                      {shortRoomLabel(room.name)}
                    </div>
                    <div className="text-[11px] text-[color:var(--text-tertiary)]">
                      {isUnavailable
                        ? 'Offline'
                        : room.lightEntityId.startsWith('light.')
                        ? isOn
                          ? 'Acesa'
                          : 'Apagada'
                        : 'Cena · Alternar'}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
          )}
        </section>
      )}

      {/* 3. COMPACT METRIC STRIP */}
      <section className="grid grid-cols-3 gap-2 md:gap-4">
        <div className="alfredo-card flex flex-col sm:flex-row items-start sm:items-center gap-1.5 sm:gap-3.5 p-3 md:p-4">
          <div className="flex h-7 w-7 md:h-10 md:w-10 shrink-0 items-center justify-center rounded-xl border border-sky-400/20 bg-sky-400/10 text-sky-300">
            <MessageSquare className="h-3.5 w-3.5 md:h-4 md:w-4" />
          </div>
          <div className="min-w-0">
            <div className="text-[9.5px] sm:text-[10px] font-medium uppercase tracking-[0.06em] sm:tracking-[0.14em] text-[color:var(--text-tertiary)]">
              Conversas
            </div>
            <div className="text-base sm:text-lg md:text-2xl font-semibold text-[color:var(--text-primary)] leading-tight tabular-nums">
              {stats?.interactions ?? '—'}
            </div>
          </div>
        </div>

        <div className="alfredo-card flex flex-col sm:flex-row items-start sm:items-center gap-1.5 sm:gap-3.5 p-3 md:p-4">
          <div className="flex h-7 w-7 md:h-10 md:w-10 shrink-0 items-center justify-center rounded-xl border border-brass-400/20 bg-brass-400/10 text-brass-300">
            <Clock className="h-3.5 w-3.5 md:h-4 md:w-4" />
          </div>
          <div className="min-w-0">
            <div className="text-[9.5px] sm:text-[10px] font-medium uppercase tracking-[0.06em] sm:tracking-[0.14em] text-[color:var(--text-tertiary)]">
              Timers
            </div>
            <div className="text-base sm:text-lg md:text-2xl font-semibold text-[color:var(--text-primary)] leading-tight tabular-nums">
              {stats?.active_timers ?? 0}
            </div>
          </div>
        </div>

        <div className="alfredo-card flex flex-col sm:flex-row items-start sm:items-center gap-1.5 sm:gap-3.5 p-3 md:p-4">
          <div className="flex h-7 w-7 md:h-10 md:w-10 shrink-0 items-center justify-center rounded-xl border border-emerald-400/20 bg-emerald-400/10 text-emerald-300">
            <Zap className="h-3.5 w-3.5 md:h-4 md:w-4" />
          </div>
          <div className="min-w-0">
            <div className="text-[9.5px] sm:text-[10px] font-medium uppercase tracking-[0.06em] sm:tracking-[0.14em] text-[color:var(--text-tertiary)]">
              Latência
            </div>
            <div className="text-base sm:text-lg md:text-2xl font-semibold text-[color:var(--text-primary)] leading-tight tabular-nums">
              {avgLatency}
            </div>
          </div>
        </div>
      </section>

      <SpotifyCard />

      {/* 4. MAIN TWO-COLUMN GRID */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-4 md:gap-5">
        <div className="lg:col-span-7 alfredo-card p-4 md:p-5 flex flex-col">
          <div className="mb-3.5 flex items-center justify-between gap-2">
            <div>
              <div className="text-[10px] font-semibold uppercase tracking-[0.2em] text-brass-400/75">
                Atividade
              </div>
              <h2 className="text-base md:text-lg font-semibold text-[color:var(--text-primary)]">
                Conversas recentes
              </h2>
            </div>
            <button
              onClick={() => setIsHistoryModalOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-1.5 text-[11px] font-medium text-[color:var(--text-secondary)] hover:border-brass-400/30 hover:text-brass-300 transition"
            >
              <History className="h-3.5 w-3.5" />
              Histórico
            </button>
          </div>

          <div className="space-y-2">
            {history.length === 0 ? (
              <EmptyState
                icon={MessageSquare}
                title="Sem conversas recentes"
                description="Seus comandos por voz, dashboard ou WhatsApp aparecem aqui."
              />
            ) : (
              history.slice(0, 6).map((item) => {
                const roomLabel = humanizeRoom(item.room_id);
                const srcLabel = humanizeDevice(item.device_id);
                const timeStr = item.timestamp ? formatRio(new Date(item.timestamp), { hour: '2-digit', minute: '2-digit' }) : '';
                return (
                  <div
                    key={item.id}
                    className="rounded-xl border border-white/[0.05] bg-black/20 px-3.5 py-2.5 transition-colors hover:border-white/[0.1]"
                  >
                    <div className="flex items-center justify-between gap-2 text-[11px] text-[color:var(--text-tertiary)]">
                      <span className="truncate font-medium">
                        {roomLabel}
                        {srcLabel ? ` · ${srcLabel}` : ''}
                      </span>
                      <div className="flex items-center gap-2 shrink-0 font-mono text-[10px]">
                        {item.latency_ms ? (
                          <span className="rounded-md bg-white/[0.04] px-1.5 py-0.5 text-brass-300/80">
                            {formatLatency(item.latency_ms)}
                          </span>
                        ) : null}
                        <span>{timeStr}</span>
                      </div>
                    </div>
                    <p className="mt-1 text-[13.5px] font-medium text-[color:var(--text-primary)] leading-snug">
                      {item.input_text}
                    </p>
                    {item.output_text && (
                      <p className="mt-1 text-[12.5px] text-[color:var(--text-secondary)]/85 leading-snug line-clamp-2">
                        {item.output_text}
                      </p>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="lg:col-span-5 alfredo-card p-4 md:p-5 flex flex-col">
          <div className="mb-3.5">
            <div className="text-[10px] font-semibold uppercase tracking-[0.2em] text-brass-400/75">
              Organização
            </div>
            <h2 className="text-base md:text-lg font-semibold text-[color:var(--text-primary)]">
              Compras, tarefas e lembretes
            </h2>
          </div>

          <div className="mb-4 grid grid-cols-3 gap-1 rounded-xl border border-white/[0.06] bg-black/30 p-1">
            {(
              [
                { key: 'compras', label: 'Compras', icon: ShoppingCart, count: lists.compras.length },
                { key: 'tarefas', label: 'Tarefas', icon: CheckSquare, count: lists.tarefas.length },
                { key: 'lembretes', label: 'Timers', icon: Bell, count: timers.length },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const active = activeWidget === tab.key;
              return (
                <button
                  key={tab.key}
                  onClick={() => setActiveWidget(tab.key)}
                  className={cn(
                    'flex items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-medium transition-all',
                    active
                      ? 'bg-brass-500/20 text-brass-300 border border-brass-400/25 shadow-sm'
                      : 'text-[color:var(--text-tertiary)] hover:text-[color:var(--text-secondary)]'
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{tab.label}</span>
                  <span className={cn('rounded-full px-1.5 py-0.2 text-[10px] font-mono', active ? 'bg-brass-400/20 text-brass-200' : 'bg-white/5')}>
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="flex-1 space-y-3">
            {activeWidget === 'compras' && (
              lists.compras.length === 0 ? (
                <EmptyState icon={ShoppingCart} title="Lista vazia" description="Peça ao Alfredo para adicionar itens à lista de compras." />
              ) : (
                Object.entries(groupedCompras).map(([group, items]) => (
                  <div key={group} className="space-y-1.5">
                    <div className="px-1 text-[10px] font-semibold uppercase tracking-[0.18em] text-brass-400/75">
                      {group}
                    </div>
                    <div className="space-y-1.5">
                      {items.map((item) => (
                        <div
                          key={item.id}
                          className="flex items-center gap-2.5 rounded-xl border border-white/[0.05] bg-black/20 px-3 py-2 text-[13px] text-[color:var(--text-primary)]"
                        >
                          <span className="h-1.5 w-1.5 rounded-full bg-brass-400 shrink-0" />
                          <span className="truncate">{item.content}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))
              )
            )}

            {activeWidget === 'tarefas' && (
              lists.tarefas.length === 0 ? (
                <EmptyState icon={CheckSquare} title="Nenhuma tarefa pendente" description="Tudo em dia por aqui." />
              ) : (
                <div className="space-y-1.5">
                  {lists.tarefas.map((item) => (
                    <div
                      key={item.id}
                      className="flex items-center gap-2.5 rounded-xl border border-white/[0.05] bg-black/20 px-3 py-2 text-[13px] text-[color:var(--text-primary)]"
                    >
                      <CheckSquare className="h-3.5 w-3.5 text-brass-400/70 shrink-0" />
                      <span className="truncate">{item.content}</span>
                    </div>
                  ))}
                </div>
              )
            )}

            {activeWidget === 'lembretes' && (
              <div className="space-y-2.5">
                <button
                  onClick={() => setIsNewTimerModalOpen(true)}
                  className="w-full flex items-center justify-center gap-1.5 rounded-xl border border-dashed border-brass-400/35 bg-brass-500/[0.06] py-2 text-xs font-medium text-brass-300 hover:bg-brass-500/[0.12] transition-colors"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Novo Timer ou Alarme</span>
                </button>
                {timers.length === 0 ? (
                  <EmptyState icon={Bell} title="Sem timers ativos" description="Alarmes e timers em andamento aparecem aqui." />
                ) : (
                  <div className="space-y-2">
                    {timers.map((t) => (
                      <TimerPill key={t.id} timer={t} onDelete={setConfirmDeleteTimer} onSnooze={snoozeTimer} />
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </section>

      <Modal open={isHistoryModalOpen} onClose={() => setIsHistoryModalOpen(false)} title="Histórico de Conversas" maxWidth="max-w-2xl">
        <div className="max-h-[65vh] space-y-2 overflow-y-auto pr-1">
          {history.map((item) => (
            <div key={item.id} className="rounded-xl border border-white/[0.06] bg-black/25 p-3">
              <div className="flex items-center justify-between text-[11px] text-[color:var(--text-tertiary)]">
                <span>{humanizeRoom(item.room_id)} · {humanizeDevice(item.device_id)}</span>
                <span className="font-mono">{item.timestamp ? formatRio(new Date(item.timestamp), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''}</span>
              </div>
              <p className="mt-1 text-sm font-medium text-[color:var(--text-primary)]">{item.input_text}</p>
              {item.output_text && <p className="mt-1 text-xs text-[color:var(--text-secondary)]">{item.output_text}</p>}
            </div>
          ))}
        </div>
      </Modal>

      <Modal open={isNewTimerModalOpen} onClose={() => setIsNewTimerModalOpen(false)} title="Novo Timer ou Alarme" maxWidth="max-w-sm">
        <form onSubmit={handleCreateTimer} className="space-y-4">
          <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-white/[0.08] bg-black/30 p-1">
            <button
              type="button"
              onClick={() => setNewTimerType('timer')}
              className={cn(
                'flex items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-medium transition-colors',
                newTimerType === 'timer' ? 'bg-brass-500/25 text-brass-200 border border-brass-400/30' : 'text-zinc-400 hover:text-zinc-200'
              )}
            >
              <TimerReset className="h-3.5 w-3.5" /> Timer
            </button>
            <button
              type="button"
              onClick={() => setNewTimerType('alarm')}
              className={cn(
                'flex items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-medium transition-colors',
                newTimerType === 'alarm' ? 'bg-brass-500/25 text-brass-200 border border-brass-400/30' : 'text-zinc-400 hover:text-zinc-200'
              )}
            >
              <AlarmClock className="h-3.5 w-3.5" /> Alarme
            </button>
          </div>

          {newTimerType === 'timer' ? (
            <div className="space-y-2">
              <label className="block text-[11px] font-medium text-zinc-400">Duração (minutos)</label>
              <div className="grid grid-cols-4 gap-1.5">
                {['5', '10', '15', '30'].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => setNewTimerMinutes(preset)}
                    className={cn(
                      'rounded-lg border py-1.5 text-xs font-mono transition-colors',
                      newTimerMinutes === preset
                        ? 'border-brass-400/50 bg-brass-500/20 text-brass-200'
                        : 'border-white/10 bg-white/[0.03] text-zinc-300 hover:bg-white/[0.07]'
                    )}
                  >
                    {preset}m
                  </button>
                ))}
              </div>
              <input
                type="number"
                min="1"
                step="1"
                value={newTimerMinutes}
                onChange={(e) => setNewTimerMinutes(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-black/30 px-3 py-2 text-sm text-white focus:border-brass-400/50 focus:outline-none"
                placeholder="Ex: 20"
                required
              />
            </div>
          ) : (
            <div className="space-y-1.5">
              <label className="block text-[11px] font-medium text-zinc-400">Horário do Alarme</label>
              <input
                type="time"
                value={newTimerTime}
                onChange={(e) => setNewTimerTime(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-black/30 px-3 py-2 text-sm text-white focus:border-brass-400/50 focus:outline-none"
                required
              />
            </div>
          )}

          <div className="space-y-1.5">
            <label className="block text-[11px] font-medium text-zinc-400">Descrição (opcional)</label>
            <input
              type="text"
              value={newTimerLabel}
              onChange={(e) => setNewTimerLabel(e.target.value)}
              className="w-full rounded-xl border border-white/10 bg-black/30 px-3 py-2 text-sm text-white focus:border-brass-400/50 focus:outline-none"
              placeholder={newTimerType === 'alarm' ? 'Ex: Acordar para reunião' : 'Ex: Tirar o bolo do forno'}
            />
          </div>

          <label className="flex items-center gap-2.5 rounded-xl border border-white/[0.07] bg-black/20 px-3 py-2.5 text-xs text-zinc-300 cursor-pointer">
            <input
              type="checkbox"
              checked={newTimerWhatsapp}
              onChange={(e) => {
                setNewTimerWhatsapp(e.target.checked);
                if (!e.target.checked) setNewTimerCallWhatsapp(false);
              }}
              className="h-4 w-4 rounded accent-amber-500"
            />
            <span>Também avisar no WhatsApp quando tocar</span>
          </label>

          <label className="flex items-center gap-2.5 rounded-xl border border-white/[0.07] bg-black/20 px-3 py-2.5 text-xs text-zinc-300 cursor-pointer">
            <input
              type="checkbox"
              checked={newTimerCallWhatsapp}
              onChange={(e) => {
                setNewTimerCallWhatsapp(e.target.checked);
                if (e.target.checked) setNewTimerWhatsapp(true);
              }}
              className="h-4 w-4 rounded accent-amber-500"
            />
            <span>Tocar alarme alto no celular (App Home Assistant)</span>
          </label>

          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => setIsNewTimerModalOpen(false)}
              className="rounded-xl border border-white/10 px-4 py-2 text-xs text-zinc-300 hover:bg-white/5"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={isCreatingTimer}
              className="rounded-xl bg-brass-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-brass-400 disabled:opacity-50"
            >
              {isCreatingTimer ? 'Criando...' : newTimerType === 'alarm' ? 'Criar Alarme' : 'Iniciar Timer'}
            </button>
          </div>
        </form>
      </Modal>

      <Modal open={!!confirmDeleteTimer} onClose={() => setConfirmDeleteTimer(null)} title="Remover timer?" maxWidth="max-w-sm">
        <div className="space-y-4">
          <p className="text-sm text-[color:var(--text-secondary)]">
            Deseja cancelar <strong className="text-white">{confirmDeleteTimer?.message || 'este timer'}</strong>?
          </p>
          <div className="flex justify-end gap-2">
            <button onClick={() => setConfirmDeleteTimer(null)} className="rounded-xl border border-white/10 px-4 py-2 text-xs text-zinc-300 hover:bg-white/5">
              Cancelar
            </button>
            <button
              onClick={() => confirmDeleteTimer && deleteTimer(confirmDeleteTimer.id)}
              className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-medium text-white hover:bg-rose-500"
            >
              Remover
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
