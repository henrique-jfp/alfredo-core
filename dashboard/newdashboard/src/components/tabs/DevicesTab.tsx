import React, { useEffect, useState } from 'react';
import { Lightbulb, Tv, Fan, Power, ArrowUp, ArrowDown, RadioTower, Loader2, Sun, Palette, Pipette } from 'lucide-react';
import { EmptyState, StatusPulse } from '../ui/DashboardPrimitives';
import { useToast } from '../Toast';
import { cn } from '../../lib/utils';

interface Device {
  type: string;
  name: string;
  entity_id: string;
  state: string;
  stateKnown: boolean;
  brightness?: number | null;
  brightnessPct?: number | null;
  rgbColor?: [number, number, number] | null;
  colorTempKelvin?: number | null;
  colorMode?: string | null;
  minColorTempKelvin?: number;
  maxColorTempKelvin?: number;
}

interface Room {
  id: string;
  name: string;
  devices: Device[];
}

const COLOR_PRESETS = [
  { name: 'Quente', kelvin: 2700, swatch: '#ffbe76' },
  { name: 'Neutra', kelvin: 4000, swatch: '#fff5e4' },
  { name: 'Fria', kelvin: 6500, swatch: '#d6ecff' },
];

const RGB_PRESETS: Array<{ name: string; rgb: [number, number, number]; swatch: string }> = [
  { name: 'Vermelho', rgb: [255, 0, 0], swatch: '#ff2b2b' },
  { name: 'Laranja', rgb: [255, 100, 0], swatch: '#ff6400' },
  { name: 'Âmbar', rgb: [255, 140, 20], swatch: '#ff8c14' },
  { name: 'Amarelo', rgb: [255, 220, 0], swatch: '#ffdc00' },
  { name: 'Verde', rgb: [0, 255, 0], swatch: '#22c55e' },
  { name: 'Menta', rgb: [80, 255, 170], swatch: '#50ffaa' },
  { name: 'Ciano', rgb: [0, 255, 255], swatch: '#00e5ff' },
  { name: 'Azul', rgb: [0, 80, 255], swatch: '#3b82f6' },
  { name: 'Índigo', rgb: [75, 0, 180], swatch: '#6366f1' },
  { name: 'Roxo', rgb: [140, 0, 255], swatch: '#a855f7' },
  { name: 'Rosa', rgb: [255, 60, 150], swatch: '#ec4899' },
  { name: 'Magenta', rgb: [255, 0, 160], swatch: '#ff00a0' },
];

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '');
  const num = parseInt(clean, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function rgbToHex(rgb?: [number, number, number] | null): string {
  if (!rgb || rgb.length !== 3) return '#ff8c28';
  return (
    '#' +
    rgb
      .map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0'))
      .join('')
  );
}

export function DevicesTab() {
  const { toast } = useToast();
  const [rooms, setRooms] = useState<Room[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionInProgress, setActionInProgress] = useState<string | null>(null);
  const [brightnessMap, setBrightnessMap] = useState<Record<string, number>>({});
  const [customHexMap, setCustomHexMap] = useState<Record<string, string>>({});

  const fetchRooms = async () => {
    try {
      const res = await fetch('/api/dashboard/ambientes');
      if (!res.ok) throw new Error('Falha ao carregar ambientes');
      const data: Room[] = await res.json();
      setRooms(data);
      setBrightnessMap((prev) => {
        const next = { ...prev };
        for (const room of data) {
          for (const dev of room.devices) {
            if (dev.entity_id.startsWith('light.')) {
              if (dev.state === 'off') {
                next[dev.entity_id] = 0;
              } else if (typeof dev.brightnessPct === 'number') {
                next[dev.entity_id] = Math.max(0, Math.min(100, dev.brightnessPct));
              } else if (next[dev.entity_id] === undefined) {
                next[dev.entity_id] = 100;
              }
            }
          }
        }
        return next;
      });
      setCustomHexMap((prev) => {
        const next = { ...prev };
        for (const room of data) {
          for (const dev of room.devices) {
            if (dev.entity_id.startsWith('light.') && dev.rgbColor) {
              next[dev.entity_id] = rgbToHex(dev.rgbColor);
            }
          }
        }
        return next;
      });
      setError(null);
    } catch {
      setError('Falha ao carregar os ambientes.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchRooms();
  }, []);

  const handleToggleDevice = async (device: Device) => {
    setActionInProgress(device.entity_id);
    try {
      if (device.entity_id.startsWith('text_command:')) {
        const cmd = device.entity_id.split(':')[1];
        await fetch('/api/dashboard/command', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ command: cmd }),
        });
      } else {
        await fetch('/api/smart-home/offline', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ entity_id: device.entity_id, action: 'toggle' }),
        });
      }
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao acionar dispositivo');
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetFanSpeed = async (device: Device, speed: number) => {
    setActionInProgress(`${device.entity_id}_${speed}`);
    try {
      const cmd = device.entity_id.split(':')[1];
      const finalCmd = speed === 0 ? `desligar ${cmd}` : `${cmd} velocidade ${speed}`;
      await fetch('/api/dashboard/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: finalCmd }),
      });
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao ajustar velocidade do ventilador');
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetFanMode = async (device: Device, mode: 'ventilation' | 'exhaust') => {
    setActionInProgress(`${device.entity_id}_${mode}`);
    try {
      const cmd = device.entity_id.split(':')[1] || '';
      const roomStr = cmd.replace('ventilador ', '');
      const finalCmd = mode === 'ventilation' ? `ventilação ${roomStr}` : `exaustão ${roomStr}`;
      await fetch('/api/dashboard/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: finalCmd }),
      });
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao alterar modo do ventilador');
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightColor = async (device: Device, rgb: [number, number, number]) => {
    const rawPct = brightnessMap[device.entity_id] ?? 100;
    const pct = rawPct > 0 ? rawPct : 100;
    if (rawPct === 0) {
      setBrightnessMap((prev) => ({ ...prev, [device.entity_id]: 100 }));
    }
    setCustomHexMap((prev) => ({ ...prev, [device.entity_id]: rgbToHex(rgb) }));
    setActionInProgress(`${device.entity_id}_color`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entity_id: device.entity_id,
          action: 'set_color',
          rgb_color: rgb,
          brightness_pct: pct,
        }),
      });
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao alterar cor da luz');
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightColorTemp = async (device: Device, kelvin: number) => {
    const rawPct = brightnessMap[device.entity_id] ?? 100;
    const pct = rawPct > 0 ? rawPct : 100;
    if (rawPct === 0) {
      setBrightnessMap((prev) => ({ ...prev, [device.entity_id]: 100 }));
    }
    setActionInProgress(`${device.entity_id}_temp`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entity_id: device.entity_id,
          action: 'set_color_temp',
          color_temp: kelvin,
          brightness_pct: pct,
        }),
      });
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao alterar temperatura da luz');
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightBrightness = async (device: Device, percentage: number) => {
    const clamped = Math.max(0, Math.min(100, Math.round(percentage)));
    setBrightnessMap((prev) => ({ ...prev, [device.entity_id]: clamped }));
    setActionInProgress(`${device.entity_id}_brightness`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entity_id: device.entity_id,
          action: 'set_brightness',
          brightness_pct: clamped,
        }),
      });
      await fetchRooms();
    } catch {
      toast('error', 'Falha ao ajustar brilho da luz');
    } finally {
      setActionInProgress(null);
    }
  };

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <StatusPulse label="Carregando ambientes..." tone="success" />
      </div>
    );
  }

  if (error || rooms.length === 0) {
    return (
      <EmptyState
        icon={RadioTower}
        title={error || 'Nenhum ambiente encontrado'}
        description="Verifique a conexão com o Home Assistant."
        action={
          <button onClick={fetchRooms} className="mt-4 rounded-xl bg-white/10 px-4 py-2 text-sm font-medium hover:bg-white/20">
            Tentar Novamente
          </button>
        }
      />
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 md:gap-5 pb-28 md:pb-10">
      {rooms.map((room) => {
        const powerOffDevice = room.devices.find((d) => d.type === 'power_off');
        const simpleButtons = room.devices.filter((d) => (d.type === 'light' && !d.entity_id.startsWith('light.')) || d.type === 'tv');
        const advancedLights = room.devices.filter((d) => d.entity_id.startsWith('light.'));
        const fanDevice = room.devices.find((d) => d.type === 'fan_speed');

        return (
          <div key={room.id} className="alfredo-card p-4 md:p-5 flex flex-col gap-3.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-[16px] font-semibold tracking-tight text-[color:var(--text-primary)]">
                {room.name}
              </h3>
              {powerOffDevice && (
                <button
                  onClick={() => handleToggleDevice(powerOffDevice)}
                  disabled={actionInProgress === powerOffDevice.entity_id}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/25 bg-rose-500/10 px-3 py-1.5 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20 active:scale-95 transition"
                >
                  {actionInProgress === powerOffDevice.entity_id ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Power className="h-3.5 w-3.5" />
                  )}
                  Desligar Tudo
                </button>
              )}
            </div>

            {simpleButtons.length > 0 && (
              <div className={cn('grid gap-2.5', simpleButtons.length > 1 ? 'grid-cols-2' : 'grid-cols-1')}>
                {simpleButtons.map((dev) => {
                  const isWorking = actionInProgress === dev.entity_id;
                  const Icon = dev.type === 'tv' ? Tv : Lightbulb;
                  return (
                    <button
                      key={dev.entity_id}
                      onClick={() => handleToggleDevice(dev)}
                      disabled={isWorking}
                      className="flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-black/25 px-3.5 py-3 text-left hover:border-brass-400/35 hover:bg-brass-500/[0.08] active:scale-[0.98] transition"
                    >
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-brass-400/20 bg-brass-400/10 text-brass-300">
                        {isWorking ? <Loader2 className="h-4 w-4 animate-spin" /> : <Icon className="h-4 w-4" />}
                      </div>
                      <div className="min-w-0">
                        <div className="truncate text-[13.5px] font-semibold text-[color:var(--text-primary)]">
                          {dev.name}
                        </div>
                        <div className="text-[11px] text-[color:var(--text-tertiary)]">Alternar</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            {advancedLights.map((dev) => {
              const isWorking = actionInProgress?.startsWith(dev.entity_id);
              const isOn = dev.state === 'on';
              const isUnavailable = dev.state === 'unavailable';
              return (
                <div key={dev.entity_id} className="space-y-3 rounded-2xl border border-white/[0.07] bg-black/25 p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      <div className={cn('flex h-9 w-9 items-center justify-center rounded-xl border', isOn ? 'border-brass-400/40 bg-brass-400/20 text-brass-300' : 'border-white/10 bg-white/5 text-zinc-400')}>
                        <Lightbulb className="h-4 w-4" />
                      </div>
                      <div>
                        <div className="text-[13.5px] font-semibold text-[color:var(--text-primary)]">{dev.name}</div>
                        <div className="text-[11px] text-[color:var(--text-tertiary)]">
                          {isUnavailable ? 'Offline (verifique Wi-Fi/interruptor)' : isOn ? 'Acesa' : 'Apagada'}
                        </div>
                      </div>
                    </div>
                    <button
                      onClick={() => handleToggleDevice(dev)}
                      disabled={isWorking || isUnavailable}
                      className={cn(
                        'rounded-xl px-3.5 py-2 text-xs font-semibold transition active:scale-95 disabled:opacity-40',
                        isOn ? 'bg-brass-400 text-zinc-950' : 'border border-white/10 bg-white/5 text-white hover:bg-white/10'
                      )}
                    >
                      {isOn ? 'Desligar' : 'Ligar'}
                    </button>
                  </div>

                  {!isUnavailable && (() => {
                    const currentPct = brightnessMap[dev.entity_id] ?? (dev.state === 'off' ? 0 : dev.brightnessPct ?? 100);
                    const currentHex = customHexMap[dev.entity_id] ?? rgbToHex(dev.rgbColor);
                    const activeAccentColor =
                      dev.colorMode === 'color_temp'
                        ? (dev.colorTempKelvin ?? 4000) <= 3200
                          ? '#ffbe76'
                          : (dev.colorTempKelvin ?? 4000) >= 5200
                          ? '#a8d8ff'
                          : '#fff3db'
                        : currentHex;
                    return (
                      <div className="space-y-3 pt-1">
                        {/* Paleta contínua de força 0% a 100% (vale para quente, neutra, fria e todas as cores) */}
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="inline-flex items-center gap-1.5 text-zinc-400">
                              <Sun className="h-3.5 w-3.5 text-brass-400/80" />
                              Força / Brilho
                            </span>
                            <span className="font-mono font-semibold text-brass-300">
                              {currentPct === 0 ? '0% · Apagada' : `${currentPct}%`}
                            </span>
                          </div>
                          <div className="relative h-9 w-full overflow-hidden rounded-xl border border-white/10 bg-zinc-950/80 select-none">
                            <div
                              className="pointer-events-none absolute inset-y-0 left-0 transition-[width] duration-75"
                              style={{
                                width: `${currentPct}%`,
                                background: `linear-gradient(90deg, rgba(255,255,255,0.12) 0%, ${activeAccentColor}cc 100%)`,
                              }}
                            />
                            <div className="pointer-events-none absolute inset-0 flex items-center justify-between px-3 text-[10px] font-mono text-white/70">
                              <span>0%</span>
                              <span>50%</span>
                              <span>100%</span>
                            </div>
                            <input
                              type="range"
                              min={0}
                              max={100}
                              step={1}
                              value={currentPct}
                              onChange={(e) => {
                                const val = Number(e.target.value);
                                setBrightnessMap((prev) => ({ ...prev, [dev.entity_id]: val }));
                              }}
                              onMouseUp={(e) => handleSetLightBrightness(dev, Number((e.target as HTMLInputElement).value))}
                              onTouchEnd={(e) => handleSetLightBrightness(dev, Number((e.target as HTMLInputElement).value))}
                              onKeyUp={(e) => handleSetLightBrightness(dev, Number((e.target as HTMLInputElement).value))}
                              className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                              aria-label="Paleta de porcentagem de força da luz de 0 a 100%"
                            />
                          </div>
                        </div>

                        {/* Temperatura de cor: Quente / Neutra / Fria */}
                        <div className="grid grid-cols-3 gap-1.5">
                          {COLOR_PRESETS.map((c) => {
                            const active =
                              dev.colorMode === 'color_temp' &&
                              typeof dev.colorTempKelvin === 'number' &&
                              Math.abs(dev.colorTempKelvin - c.kelvin) <= 400;
                            return (
                              <button
                                key={c.name}
                                onClick={() => handleSetLightColorTemp(dev, c.kelvin)}
                                className={cn(
                                  'inline-flex items-center justify-center gap-1.5 rounded-lg border px-2 py-1.5 text-[11px] font-medium transition active:scale-95',
                                  active
                                    ? 'border-brass-400/60 bg-brass-500/15 text-white'
                                    : 'border-white/[0.06] bg-white/[0.03] text-zinc-300 hover:border-white/20'
                                )}
                              >
                                <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: c.swatch }} />
                                {c.name}
                              </button>
                            );
                          })}
                        </div>

                        {/* Paleta completa de cores + seletor livre RGB */}
                        <div className="space-y-2">
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="inline-flex items-center gap-1.5 text-zinc-400">
                              <Palette className="h-3.5 w-3.5 text-brass-400/80" />
                              Cores (aplica com {currentPct}%)
                            </span>
                            <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1 text-[11px] text-zinc-200 hover:border-brass-400/40 cursor-pointer transition">
                              <Pipette className="h-3 w-3 text-brass-300" />
                              <span>Qualquer cor</span>
                              <input
                                type="color"
                                value={currentHex}
                                onChange={(e) => {
                                  const hex = e.target.value;
                                  setCustomHexMap((prev) => ({ ...prev, [dev.entity_id]: hex }));
                                  handleSetLightColor(dev, hexToRgb(hex));
                                }}
                                className="h-4 w-4 cursor-pointer rounded border-0 bg-transparent p-0"
                                aria-label="Escolher qualquer cor"
                              />
                            </label>
                          </div>
                          <div className="grid grid-cols-4 sm:grid-cols-6 gap-1.5">
                            {RGB_PRESETS.map((c) => (
                              <button
                                key={c.name}
                                title={c.name}
                                onClick={() => handleSetLightColor(dev, c.rgb)}
                                className="group flex flex-col items-center justify-center gap-1 rounded-lg border border-white/[0.06] bg-white/[0.03] py-1.5 hover:border-white/25 active:scale-95 transition"
                              >
                                <span
                                  className="h-4 w-4 rounded-full ring-1 ring-white/20 group-hover:scale-110 transition-transform"
                                  style={{ backgroundColor: c.swatch }}
                                />
                                <span className="text-[9.5px] text-zinc-400 truncate max-w-full px-0.5">
                                  {c.name}
                                </span>
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>
                    );
                  })()}
                </div>
              );
            })}

            {fanDevice && (
              <div className="space-y-2.5 rounded-2xl border border-white/[0.07] bg-black/25 p-3.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-[13px] font-semibold text-[color:var(--text-primary)]">
                    <Fan className="h-4 w-4 text-sky-300" />
                    <span>Ventilador</span>
                  </div>
                  <button
                    onClick={() => handleSetFanSpeed(fanDevice, 0)}
                    disabled={actionInProgress === `${fanDevice.entity_id}_0`}
                    className="rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] text-zinc-300 hover:border-rose-400/30 hover:text-rose-300 transition"
                  >
                    Desligar
                  </button>
                </div>

                <div className="grid grid-cols-6 gap-1.5">
                  {[1, 2, 3, 4, 5, 6].map((speed) => {
                    const busy = actionInProgress === `${fanDevice.entity_id}_${speed}`;
                    return (
                      <button
                        key={speed}
                        onClick={() => handleSetFanSpeed(fanDevice, speed)}
                        disabled={busy}
                        className="flex h-10 items-center justify-center rounded-xl border border-white/[0.07] bg-white/[0.03] font-mono text-xs font-semibold text-zinc-200 hover:border-brass-400/40 hover:bg-brass-500/15 hover:text-brass-300 active:scale-95 transition"
                      >
                        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : speed}
                      </button>
                    );
                  })}
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => handleSetFanMode(fanDevice, 'ventilation')}
                    disabled={actionInProgress === `${fanDevice.entity_id}_ventilation`}
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.07] bg-white/[0.03] py-2 text-xs font-medium text-zinc-300 hover:border-sky-400/35 hover:text-sky-300 active:scale-95 transition"
                  >
                    <ArrowDown className="h-3.5 w-3.5" /> Ventilação
                  </button>
                  <button
                    onClick={() => handleSetFanMode(fanDevice, 'exhaust')}
                    disabled={actionInProgress === `${fanDevice.entity_id}_exhaust`}
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.07] bg-white/[0.03] py-2 text-xs font-medium text-zinc-300 hover:border-amber-400/35 hover:text-amber-300 active:scale-95 transition"
                  >
                    <ArrowUp className="h-3.5 w-3.5" /> Exaustão
                  </button>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
