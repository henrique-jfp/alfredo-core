import React, { useEffect, useState } from 'react';
import { Lightbulb, Tv, Fan, Power, ArrowUp, ArrowDown, RadioTower, Loader2, Sun, Palette } from 'lucide-react';
import { EmptyState, StatusPulse } from '../ui/DashboardPrimitives';
import { cn } from '../../lib/utils';

interface Device {
  type: string;
  name: string;
  entity_id: string;
  state: string;
  stateKnown: boolean;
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

const RGB_PRESETS = [
  { name: 'Âmbar', rgb: [255, 140, 40], swatch: '#ff8c28' },
  { name: 'Azul', rgb: [60, 140, 255], swatch: '#3c8cff' },
  { name: 'Rosa', rgb: [255, 80, 160], swatch: '#ff50a0' },
  { name: 'Verde', rgb: [60, 220, 130], swatch: '#3cdc82' },
];

export function DevicesTab() {
  const [rooms, setRooms] = useState<Room[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionInProgress, setActionInProgress] = useState<string | null>(null);

  const fetchRooms = async () => {
    try {
      const res = await fetch('/api/dashboard/ambientes');
      if (!res.ok) throw new Error('Falha ao carregar ambientes');
      const data = await res.json();
      setRooms(data);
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
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightColor = async (device: Device, rgb: number[]) => {
    setActionInProgress(`${device.entity_id}_color`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entity_id: device.entity_id, action: 'set_color', rgb_color: rgb }),
      });
      await fetchRooms();
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightColorTemp = async (device: Device, kelvin: number) => {
    setActionInProgress(`${device.entity_id}_temp`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entity_id: device.entity_id, action: 'set_color_temp', color_temp: kelvin }),
      });
      await fetchRooms();
    } finally {
      setActionInProgress(null);
    }
  };

  const handleSetLightBrightness = async (device: Device, percentage: number) => {
    setActionInProgress(`${device.entity_id}_brightness`);
    try {
      await fetch('/api/smart-home/offline', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entity_id: device.entity_id,
          action: 'set_brightness',
          brightness: Math.round((percentage / 100) * 255),
        }),
      });
      await fetchRooms();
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

                  {!isUnavailable && (
                    <>
                      <div className="flex items-center gap-1.5">
                        <Sun className="h-3.5 w-3.5 text-brass-400/70 shrink-0" />
                        {[15, 40, 70, 100].map((pct) => (
                          <button
                            key={pct}
                            onClick={() => handleSetLightBrightness(dev, pct)}
                            className="flex-1 rounded-lg border border-white/[0.06] bg-white/[0.03] py-1.5 text-[11px] font-mono text-zinc-300 hover:border-brass-400/35 hover:text-brass-300"
                          >
                            {pct}%
                          </button>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Palette className="h-3.5 w-3.5 text-brass-400/70 shrink-0" />
                        {COLOR_PRESETS.map((c) => (
                          <button
                            key={c.name}
                            onClick={() => handleSetLightColorTemp(dev, c.kelvin)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.06] bg-white/[0.03] px-2 py-1 text-[11px] text-zinc-300 hover:border-white/20"
                          >
                            <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: c.swatch }} />
                            {c.name}
                          </button>
                        ))}
                        {RGB_PRESETS.map((c) => (
                          <button
                            key={c.name}
                            onClick={() => handleSetLightColor(dev, c.rgb)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.06] bg-white/[0.03] px-2 py-1 text-[11px] text-zinc-300 hover:border-white/20"
                          >
                            <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: c.swatch }} />
                            {c.name}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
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
