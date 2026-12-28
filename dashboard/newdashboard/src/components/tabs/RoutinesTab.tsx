import React, { useState, useEffect } from 'react';
import { api } from '../../lib/api';
import {
  Clock,
  HelpCircle,
  X,
  Play,
  Trash2,
  Sparkles,
  Pencil,
  SkipForward,
  Repeat,
  CalendarOff,
  MessageCircle,
  Sunset,
  Volume2,
  Zap,
  ListChecks,
} from 'lucide-react';
import { Routine, DEFAULT_ROOM, ROOM_LABELS, ROOM_IDS, RoomId } from '../../types';
import { EmptyState, SectionHeading, StatusPulse } from '../ui/DashboardPrimitives';
import { Modal } from '../ui/Modal';
import { cn } from '../../lib/utils';

const DAYS = [
  { label: 'D', full: 'Dom', value: 0 },
  { label: 'S', full: 'Seg', value: 1 },
  { label: 'T', full: 'Ter', value: 2 },
  { label: 'Q', full: 'Qua', value: 3 },
  { label: 'Q', full: 'Qui', value: 4 },
  { label: 'S', full: 'Sex', value: 5 },
  { label: 'S', full: 'Sáb', value: 6 },
];

const HOUSE_DEVICES = {
  light: [ROOM_IDS.LIVING, ROOM_IDS.BEDROOM, ROOM_IDS.LAURA, ROOM_IDS.OFFICE],
  fan: [ROOM_IDS.LIVING, ROOM_IDS.BEDROOM, ROOM_IDS.LAURA],
  tv: [ROOM_IDS.LIVING, ROOM_IDS.BEDROOM],
};

type ActionCategory = 'tts' | 'checklist' | 'smart_home' | 'ai_skill';
type AISkillKind = 'climate' | 'news' | 'calendar' | 'music' | 'web_search' | 'safety' | 'custom_prompt';

export type ActionBlock = {
  id: string;
  category: ActionCategory;
  // TTS direto (sem LLM)
  tts_content?: string;
  // Lista / Checklist interativa
  list_name?: string;
  checklist_items_text?: string;
  reset_once_per_day?: boolean;
  send_link_whatsapp?: boolean;
  whatsapp_target?: string; // "all" ou String(resident.id)
  // Smart Home
  location?: RoomId | string;
  device_type?: 'light' | 'fan' | 'tv';
  action?: string;
  app_name?: string;
  color_name?: string;
  brightness_pct?: number;
  // Habilidades IA
  ai_kind?: AISkillKind;
  weather_type?: 'current' | 'forecast';
  music_query?: string;
  search_query?: string;
  safety_areas?: string;
  prompt_text?: string;
};

type FormState = {
  name: string;
  trigger_type: 'time' | 'sunset_offset';
  trigger_value: string;
  room_id: string;
  days_of_week: number[];
  repeat_enabled: boolean;
  repeat_value: number;
  repeat_unit: 'minutes' | 'hours';
  repeat_until: string;
  skip_holidays: boolean;
  notify_whatsapp: boolean;
  actions_list: ActionBlock[];
};

const INITIAL_FORM: FormState = {
  name: '',
  trigger_type: 'time',
  trigger_value: '07:00',
  room_id: DEFAULT_ROOM,
  days_of_week: [1, 2, 3, 4, 5],
  repeat_enabled: false,
  repeat_value: 2,
  repeat_unit: 'minutes',
  repeat_until: '07:12',
  skip_holidays: false,
  notify_whatsapp: false,
  actions_list: [],
};

function uid(): string {
  return Math.random().toString(36).substring(2, 9);
}

function formatRepeatBadge(minutes?: number | null, until?: string | null): string {
  if (!minutes || !until) return '';
  if (minutes >= 60 && minutes % 60 === 0) {
    return ` · a cada ${minutes / 60}h até ${until}`;
  }
  return ` · a cada ${minutes}m até ${until}`;
}

/** Converte os blocos visuais da UI para o JSON estruturado `multi_action` do scheduler. */
function blocksToMultiAction(blocks: ActionBlock[]): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = [];
  for (const b of blocks) {
    if (b.category === 'tts') {
      if (b.tts_content?.trim()) {
        out.push({ device_type: 'tts', content: b.tts_content.trim() });
      }
    } else if (b.category === 'checklist') {
      const items = (b.checklist_items_text || '')
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean);
      if (b.list_name?.trim() && items.length > 0) {
        out.push({
          device_type: 'checklist',
          list_name: b.list_name.trim(),
          items,
          reset_daily: true,
          reset_once_per_day: b.reset_once_per_day !== false,
          send_link_whatsapp: b.send_link_whatsapp !== false,
          whatsapp_target: b.whatsapp_target || 'all',
        });
      }
    } else if (b.category === 'smart_home') {
      if (b.device_type === 'light') {
        const entry: Record<string, unknown> = {
          device_type: 'light',
          location: b.location || ROOM_IDS.LIVING,
          action: b.action || 'power_on',
          state: b.action === 'power_off' ? 'off' : 'on',
        };
        if (b.action === 'change_color' && b.color_name) entry.color_name = b.color_name;
        if (typeof b.brightness_pct === 'number' && b.location === ROOM_IDS.OFFICE) {
          entry.brightness_pct = b.brightness_pct;
        }
        out.push(entry);
      } else if (b.device_type === 'fan') {
        out.push({
          device_type: 'fan',
          location: b.location || ROOM_IDS.LIVING,
          action: b.action || 'power_on',
          state: b.action === 'power_off' ? 'off' : 'on',
        });
      } else if (b.device_type === 'tv') {
        const entry: Record<string, unknown> = {
          device_type: 'tv',
          location: b.location || ROOM_IDS.LIVING,
          action: b.action || 'power_on',
        };
        if (b.action === 'open_app') entry.app_name = b.app_name || 'Netflix';
        out.push(entry);
      }
    } else if (b.category === 'ai_skill') {
      const kind = b.ai_kind || 'climate';
      if (kind === 'climate') {
        out.push({
          device_type: 'command',
          category: 'climate',
          weather_type: b.weather_type || 'current',
          text:
            b.weather_type === 'forecast'
              ? 'Me dê a previsão do tempo para o dia todo.'
              : 'Me dê a previsão do tempo atual.',
        });
      } else if (kind === 'news') {
        out.push({
          device_type: 'command',
          category: 'news',
          text: 'Me dê um resumo das principais notícias de hoje.',
        });
      } else if (kind === 'calendar') {
        out.push({
          device_type: 'command',
          category: 'calendar',
          text: 'Faça um resumo dos meus eventos e compromissos do calendário para hoje.',
        });
      } else if (kind === 'music') {
        out.push({
          device_type: 'command',
          category: 'music',
          music_query: b.music_query || '',
          text: `Toque ${b.music_query || 'alguma música boa'} no Spotify.`,
        });
      } else if (kind === 'web_search') {
        if (b.search_query?.trim()) {
          out.push({
            device_type: 'command',
            category: 'web_search',
            search_query: b.search_query.trim(),
            text: `Pesquise na internet sobre: ${b.search_query.trim()} e me resuma os resultados.`,
          });
        }
      } else if (kind === 'safety') {
        out.push({
          device_type: 'command',
          category: 'safety',
          safety_areas: b.safety_areas || '',
          text: b.safety_areas?.trim()
            ? `Verifique alertas de segurança, tiroteios e trânsito nas áreas: ${b.safety_areas.trim()}.`
            : 'Verifique alertas gerais de segurança e trânsito no Rio de Janeiro.',
        });
      } else if (kind === 'custom_prompt') {
        if (b.prompt_text?.trim()) {
          out.push({
            device_type: 'command',
            category: 'custom_prompt',
            text: b.prompt_text.trim(),
          });
        }
      }
    }
  }
  return out;
}

/** Reconstrói os blocos visuais a partir de uma rotina salva. */
function routineToBlocks(rt: Routine): ActionBlock[] {
  if (rt.action_type === 'multi_action') {
    try {
      const parsed = JSON.parse(rt.action_value);
      if (Array.isArray(parsed)) {
        return parsed.map((a: any): ActionBlock => {
          if (a.device_type === 'tts') {
            return { id: uid(), category: 'tts', tts_content: a.content || '' };
          }
          if (a.device_type === 'checklist') {
            const itemsArr = Array.isArray(a.items) ? a.items : [];
            return {
              id: uid(),
              category: 'checklist',
              list_name: a.list_name || rt.name,
              checklist_items_text: itemsArr.join('\n'),
              reset_once_per_day: a.reset_once_per_day !== false,
              send_link_whatsapp: a.send_link_whatsapp !== false,
              whatsapp_target: a.whatsapp_target || 'all',
            };
          }
          if (a.device_type === 'light' || a.device_type === 'fan' || a.device_type === 'tv') {
            return {
              id: uid(),
              category: 'smart_home',
              device_type: a.device_type,
              location: a.location || rt.room_id,
              action: a.action || (a.state === 'off' ? 'power_off' : 'power_on'),
              app_name: a.app_name,
              color_name: a.color_name,
              brightness_pct: a.brightness_pct,
            };
          }
          const aiKind: AISkillKind =
            a.category && ['climate', 'news', 'calendar', 'music', 'web_search', 'safety', 'custom_prompt'].includes(a.category)
              ? a.category
              : 'custom_prompt';
          return {
            id: uid(),
            category: 'ai_skill',
            ai_kind: aiKind,
            weather_type: a.weather_type || 'current',
            music_query: a.music_query || '',
            search_query: a.search_query || '',
            safety_areas: a.safety_areas || '',
            prompt_text: a.text || a.content || '',
          };
        });
      }
    } catch {
      // Fallback abaixo
    }
  }
  return [{ id: uid(), category: 'ai_skill', ai_kind: 'custom_prompt', prompt_text: rt.action_value || '' }];
}

function summarizeRoutineActions(rt: Routine): string {
  if (rt.action_type === 'multi_action') {
    try {
      const parsed = JSON.parse(rt.action_value);
      if (Array.isArray(parsed) && parsed.length > 0) {
        return parsed
          .map((a: any) => {
            if (a.device_type === 'tts') return `🔊 "${a.content}"`;
            if (a.device_type === 'checklist') {
              const count = Array.isArray(a.items) ? a.items.length : 0;
              return `📋 Checklist "${a.list_name}" (${count} itens)`;
            }
            if (a.device_type === 'light') {
              const room = ROOM_LABELS[a.location as RoomId] || a.location || '';
              if (a.color_name) return `💡 Luz ${room} → ${a.color_name}`;
              return `💡 ${a.action === 'power_off' || a.state === 'off' ? 'Desligar' : 'Ligar'} luz ${room}`;
            }
            if (a.device_type === 'fan') {
              const room = ROOM_LABELS[a.location as RoomId] || a.location || '';
              return `🌀 Ventilador ${room} (${a.action || a.state || 'on'})`;
            }
            if (a.device_type === 'tv') {
              const room = ROOM_LABELS[a.location as RoomId] || a.location || '';
              return `📺 TV ${room} (${a.action === 'open_app' ? a.app_name || 'App' : a.action || 'on'})`;
            }
            return `✨ ${a.text || ''}`;
          })
          .filter(Boolean)
          .join(' · ');
      }
    } catch {
      // fallback
    }
  }
  return rt.action_value;
}

function formatDaysLabel(daysStr: string): string {
  const arr = (daysStr || '0,1,2,3,4,5,6')
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)
    .sort();
  if (arr.join(',') === '0,1,2,3,4,5,6') return 'Todos os dias';
  if (arr.join(',') === '1,2,3,4,5') return 'Seg–Sex';
  if (arr.join(',') === '0,6') return 'Fim de semana';
  return arr.map((d) => DAYS.find((x) => String(x.value) === d)?.full || d).join(', ');
}

export function RoutinesTab() {
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [residents, setResidents] = useState<Array<{ id: number; name: string; phone: string }>>([]);
  const [showHelp, setShowHelp] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [formData, setFormData] = useState<FormState>(INITIAL_FORM);

  const fetchRoutines = async () => {
    try {
      const data = await api.getRoutines();
      setRoutines(data);
    } catch (e) {
      console.error(e);
    }
  };

  useEffect(() => {
    fetchRoutines();
    fetch('/api/whatsapp/residents')
      .then((r) => (r.ok ? r.json() : []))
      .then((data) => {
        if (Array.isArray(data)) {
          setResidents(data.filter((m: any) => m && m.phone));
        }
      })
      .catch(() => {});
  }, []);

  const handleEdit = (rt: Routine) => {
    setEditingId(rt.id);
    const days = (rt.days_of_week || '0,1,2,3,4,5,6')
      .split(',')
      .map((s) => Number(s.trim()))
      .filter((n) => !Number.isNaN(n));
    const mins = rt.repeat_interval_minutes || 2;
    const isHours = mins >= 60 && mins % 60 === 0;
    setFormData({
      name: rt.name,
      trigger_type: rt.trigger_type === 'sunset_offset' ? 'sunset_offset' : 'time',
      trigger_value: rt.trigger_value || '07:00',
      room_id: rt.room_id || DEFAULT_ROOM,
      days_of_week: days.length ? days : [0, 1, 2, 3, 4, 5, 6],
      repeat_enabled: Boolean(rt.repeat_interval_minutes && rt.repeat_until),
      repeat_value: isHours ? mins / 60 : mins,
      repeat_unit: isHours ? 'hours' : 'minutes',
      repeat_until: rt.repeat_until || '07:12',
      skip_holidays: Boolean(rt.skip_holidays),
      notify_whatsapp: Boolean(rt.notify_whatsapp),
      actions_list: routineToBlocks(rt),
    });
  };

  const handleCancelEdit = () => {
    setEditingId(null);
    setFormData(INITIAL_FORM);
  };

  const handleDelete = async (id: number) => {
    if (!window.confirm('Tem certeza que deseja excluir esta rotina?')) return;
    try {
      await api.deleteRoutine(id);
      setRoutines((prev) => prev.filter((r) => r.id !== id));
      if (editingId === id) handleCancelEdit();
    } catch (e) {
      console.error(e);
    }
  };

  const handleToggle = async (id: number) => {
    try {
      const updated = await api.toggleRoutine(id);
      setRoutines((prev) => prev.map((r) => (r.id === id ? updated : r)));
    } catch (e) {
      console.error(e);
    }
  };

  const handleSkipToday = async (id: number) => {
    try {
      const updated = await api.skipRoutineToday(id);
      setRoutines((prev) => prev.map((r) => (r.id === id ? updated : r)));
    } catch (e) {
      console.error(e);
    }
  };

  const handleTest = async (id: number) => {
    try {
      await api.testRoutine(id);
      alert('Rotina disparada para teste!');
    } catch (e) {
      console.error(e);
    }
  };

  const handleSave = async () => {
    const actionsPayload = blocksToMultiAction(formData.actions_list);
    if (!formData.name.trim() || !formData.trigger_value.trim() || actionsPayload.length === 0) return;

    const intervalMinutes = formData.repeat_enabled
      ? Math.max(1, formData.repeat_value * (formData.repeat_unit === 'hours' ? 60 : 1))
      : null;

    setSaving(true);
    try {
      const payload = {
        name: formData.name.trim(),
        trigger_type: formData.trigger_type,
        trigger_value: formData.trigger_value.trim(),
        room_id: formData.room_id,
        action_type: 'multi_action',
        action_value: JSON.stringify(actionsPayload),
        days_of_week: formData.days_of_week.sort((a, b) => a - b).join(','),
        repeat_interval_minutes: intervalMinutes,
        repeat_until: formData.repeat_enabled ? formData.repeat_until : null,
        skip_holidays: formData.skip_holidays,
        notify_whatsapp: formData.notify_whatsapp,
      };

      if (editingId !== null) {
        const updated = await api.updateRoutine(editingId, payload);
        setRoutines((prev) => prev.map((r) => (r.id === editingId ? updated : r)));
        setEditingId(null);
      } else {
        const created = await api.createRoutine(payload);
        setRoutines((prev) => [created, ...prev]);
      }
      setFormData(INITIAL_FORM);
    } catch (e) {
      console.error(e);
    } finally {
      setSaving(false);
    }
  };

  const addAction = (category: ActionCategory) => {
    const block: ActionBlock = {
      id: uid(),
      category,
      tts_content: category === 'tts' ? '' : undefined,
      list_name: category === 'checklist' ? formData.name || 'Rotina do Têtê' : undefined,
      checklist_items_text: category === 'checklist' ? '' : undefined,
      reset_once_per_day: category === 'checklist' ? true : undefined,
      send_link_whatsapp: category === 'checklist' ? true : undefined,
      whatsapp_target: category === 'checklist' ? 'all' : undefined,
      device_type: category === 'smart_home' ? 'light' : undefined,
      location: category === 'smart_home' ? formData.room_id : undefined,
      action: category === 'smart_home' ? 'power_on' : undefined,
      ai_kind: category === 'ai_skill' ? 'climate' : undefined,
      weather_type: category === 'ai_skill' ? 'current' : undefined,
    };
    setFormData((prev) => ({ ...prev, actions_list: [...prev.actions_list, block] }));
  };

  const updateAction = (id: string, updates: Partial<ActionBlock>) => {
    setFormData((prev) => ({
      ...prev,
      actions_list: prev.actions_list.map((a) => {
        if (a.id !== id) return a;
        const merged = { ...a, ...updates };
        if (updates.device_type) {
          const dt = updates.device_type as keyof typeof HOUSE_DEVICES;
          if (HOUSE_DEVICES[dt] && !HOUSE_DEVICES[dt].includes(merged.location as any)) {
            merged.location = HOUSE_DEVICES[dt][0];
          }
        }
        return merged;
      }),
    }));
  };

  const removeAction = (id: string) => {
    setFormData((prev) => ({
      ...prev,
      actions_list: prev.actions_list.filter((a) => a.id !== id),
    }));
  };

  const fillEvery3HoursItems = (blockId: string, label: string) => {
    const hours = ['00:00', '03:00', '06:00', '09:00', '12:00', '15:00', '18:00', '21:00'];
    const lines = hours.map((h) => `${h} — ${label || 'Têtê'}`).join('\n');
    updateAction(blockId, { checklist_items_text: lines });
  };

  const canSave =
    formData.name.trim().length > 0 &&
    formData.trigger_value.trim().length > 0 &&
    blocksToMultiAction(formData.actions_list).length > 0 &&
    !saving;

  return (
    <div className="relative flex flex-col gap-4 md:gap-5 pb-28 md:pb-10">
      <Modal open={showHelp} onClose={() => setShowHelp(false)} title="Como funciona o motor de rotinas?" maxWidth="max-w-md">
        <ul className="space-y-3 text-sm text-[color:var(--text-secondary)]">
          <li>
            <strong className="text-[color:var(--text-primary)]">📋 Lista / Checklist Diária:</strong> Cria ou reseta
            automaticamente uma lista com checkboxes (ex.: <em>Rotina do Têtê</em> de 3 em 3h) e manda o link no
            WhatsApp para ir dando check ao longo do dia.
          </li>
          <li>
            <strong className="text-[color:var(--text-primary)]">🔁 Repetição em Minutos ou Horas:</strong> Uma única
            rotina pode repetir a cada 2 minutos (até 07:12) ou a cada 3 horas (de 00:00 até 23:59).
          </li>
          <li>
            <strong className="text-[color:var(--text-primary)]">⚡ Execução Direta:</strong> Fala no satélite,
            Checklists e Casa Inteligente rodam direto sem depender do Gemini.
          </li>
        </ul>
      </Modal>

      <SectionHeading
        eyebrow="Automação"
        title="Motor de Rotinas Inteligentes"
        subtitle="Checklists diárias sincronizadas, repetição em minutos ou horas, feriados BR/RJ e execução direta."
        action={<StatusPulse label="Scheduler v2 ativo" tone="success" />}
      />

      <div className="grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        {/* ── COLUNA ESQUERDA: LISTA DE ROTINAS ── */}
        <div className="alfredo-card flex min-h-0 flex-col p-5 md:p-6">
          <SectionHeading
            eyebrow="Minhas rotinas"
            title={`Rotinas (${routines.length})`}
            subtitle="Edite, teste, pause ou pule apenas o disparo de hoje."
            action={
              <button onClick={() => setShowHelp(true)} className="alfredo-pill border-white/10 bg-white/[0.03] text-[color:var(--text-secondary)]">
                <HelpCircle className="h-3.5 w-3.5" />
                AJUDA
              </button>
            }
          />

          <div className="mt-5 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
            {routines.length === 0 ? (
              <EmptyState
                icon={Sparkles}
                tone="brass"
                title="Crie sua primeira rotina"
                description="O Alfredo passa a agir sozinho nos horários certos assim que você salva a primeira automação."
                className="flex-1"
              />
            ) : (
              routines.map((rt) => (
                <div
                  key={rt.id}
                  className={cn(
                    'alfredo-card p-4 transition-all',
                    !rt.is_active && 'opacity-55 grayscale',
                    editingId === rt.id && 'ring-1 ring-brass-400/60 bg-brass-500/[0.06]'
                  )}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-3">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-brass-500/10 text-brass-300">
                          {rt.trigger_type === 'sunset_offset' ? <Sunset className="h-5 w-5" /> : <Clock className="h-5 w-5" />}
                        </div>
                        <div className="min-w-0">
                          <h3 className="truncate text-[15px] font-semibold text-[color:var(--text-primary)]">{rt.name}</h3>
                          <p className="mt-0.5 text-[12px] text-[color:var(--text-secondary)]">
                            {ROOM_LABELS[rt.room_id as keyof typeof ROOM_LABELS] || rt.room_id} ·{' '}
                            {rt.trigger_type === 'sunset_offset' ? `Pôr do sol (${rt.trigger_value})` : rt.trigger_value}
                            {formatRepeatBadge(rt.repeat_interval_minutes, rt.repeat_until)}
                          </p>
                        </div>
                      </div>

                      <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="rounded-lg border border-white/10 bg-white/[0.03] px-2 py-0.5 text-zinc-300">
                          {formatDaysLabel(rt.days_of_week)}
                        </span>
                        {rt.next_run_label && (
                          <span className="rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                            Próximo: {rt.next_run_label}
                          </span>
                        )}
                        {rt.skip_holidays && (
                          <span className="inline-flex items-center gap-1 rounded-lg border border-sky-500/25 bg-sky-500/10 px-2 py-0.5 text-sky-300">
                            <CalendarOff className="h-3 w-3" /> Sem feriados
                          </span>
                        )}
                        {rt.notify_whatsapp && (
                          <span className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                            <MessageCircle className="h-3 w-3" /> WhatsApp
                          </span>
                        )}
                        {rt.is_skipped_today && (
                          <span className="rounded-lg border border-amber-500/35 bg-amber-500/15 px-2 py-0.5 font-semibold text-amber-300">
                            Pulada hoje
                          </span>
                        )}
                      </div>

                      <p className="mt-3 rounded-xl border border-white/5 bg-black/20 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-brass-200/80 line-clamp-2">
                        {summarizeRoutineActions(rt)}
                      </p>
                    </div>

                    <div className="flex shrink-0 flex-col gap-1.5">
                      <button onClick={() => handleToggle(rt.id)} className="w-full" title="Pausar/Ativar rotina">
                        <StatusPulse label={rt.is_active ? 'Ativa' : 'Pausada'} tone={rt.is_active ? 'success' : 'warning'} />
                      </button>
                      <div className="grid grid-cols-2 gap-1.5">
                        <button
                          onClick={() => handleEdit(rt)}
                          title="Editar rotina"
                          className="alfredo-pill justify-center border-white/10 bg-white/[0.03] px-2.5 text-zinc-200 hover:border-brass-400/40 hover:text-brass-300"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={() => handleTest(rt.id)}
                          title="Testar agora"
                          className="alfredo-pill justify-center border-white/10 bg-white/[0.03] px-2.5 text-zinc-200 hover:border-emerald-400/40 hover:text-emerald-300"
                        >
                          <Play className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <button
                        onClick={() => handleSkipToday(rt.id)}
                        title={rt.is_skipped_today ? 'Desfazer pulo de hoje' : 'Pular somente hoje'}
                        className={cn(
                          'alfredo-pill justify-center text-[11px] px-2.5',
                          rt.is_skipped_today
                            ? 'border-amber-400/40 bg-amber-500/15 text-amber-200'
                            : 'border-white/10 bg-white/[0.03] text-zinc-300 hover:border-amber-400/40 hover:text-amber-300'
                        )}
                      >
                        <SkipForward className="h-3.5 w-3.5" />
                        {rt.is_skipped_today ? 'Reativar hoje' : 'Pular hoje'}
                      </button>
                      <button
                        onClick={() => handleDelete(rt.id)}
                        title="Excluir rotina"
                        className="alfredo-pill justify-center border-rose-500/20 bg-rose-500/10 text-rose-400 hover:bg-rose-500/20"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* ── COLUNA DIREITA: CRIAR / EDITAR ROTINA ── */}
        <div className="flex min-h-0 flex-col gap-5">
          <div className="alfredo-card p-5 md:p-6">
            <div className="flex items-center justify-between gap-4">
              <div>
                <div className="alfredo-section-label">{editingId ? `EDITANDO #${editingId}` : 'NOVA ROTINA'}</div>
                <h2 className="mt-1 text-[18px] font-semibold text-[color:var(--text-primary)]">
                  {editingId ? 'Editar Rotina' : 'Construtor de Rotinas'}
                </h2>
              </div>
              {editingId && (
                <button
                  onClick={handleCancelEdit}
                  className="alfredo-pill border-white/10 bg-white/[0.04] text-xs text-zinc-300 hover:text-white"
                >
                  <X className="h-3.5 w-3.5" /> Cancelar
                </button>
              )}
            </div>

            <div className="mt-5 flex flex-col gap-4">
              <div>
                <label className="alfredo-section-label">NOME DA ROTINA</label>
                <input
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  type="text"
                  placeholder="Ex: Rotina do Têtê"
                  className="alfredo-input mt-1"
                />
              </div>

              {/* Gatilho + Horário + Satélite */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="alfredo-section-label">GATILHO</label>
                  <select
                    value={formData.trigger_type}
                    onChange={(e) => {
                      const t = e.target.value as 'time' | 'sunset_offset';
                      setFormData({
                        ...formData,
                        trigger_type: t,
                        trigger_value: t === 'sunset_offset' ? '-15m' : '00:00',
                      });
                    }}
                    className="alfredo-input mt-1 cursor-pointer"
                  >
                    <option value="time">Horário fixo</option>
                    <option value="sunset_offset">Pôr do sol</option>
                  </select>
                </div>
                <div>
                  <label className="alfredo-section-label">
                    {formData.trigger_type === 'sunset_offset' ? 'OFFSET (EX: -15m)' : 'HORÁRIO INICIAL'}
                  </label>
                  {formData.trigger_type === 'sunset_offset' ? (
                    <input
                      value={formData.trigger_value}
                      onChange={(e) => setFormData({ ...formData, trigger_value: e.target.value })}
                      type="text"
                      placeholder="-15m ou +10m"
                      className="alfredo-input mt-1"
                    />
                  ) : (
                    <input
                      value={formData.trigger_value}
                      onChange={(e) => setFormData({ ...formData, trigger_value: e.target.value })}
                      type="time"
                      className="alfredo-input mt-1"
                    />
                  )}
                </div>
                <div>
                  <label className="alfredo-section-label">SATÉLITE</label>
                  <select
                    value={formData.room_id}
                    onChange={(e) => setFormData({ ...formData, room_id: e.target.value })}
                    className="alfredo-input mt-1 cursor-pointer"
                  >
                    <option value={ROOM_IDS.LIVING}>Sala de Estar</option>
                    <option value={ROOM_IDS.BEDROOM}>Quarto</option>
                    <option value={ROOM_IDS.LAURA}>Quarto da Laura</option>
                    <option value={ROOM_IDS.OFFICE}>Escritório</option>
                  </select>
                </div>
              </div>

              {/* Dias da semana + Presets */}
              <div>
                <div className="flex items-center justify-between gap-2">
                  <label className="alfredo-section-label">DIAS DA SEMANA</label>
                  <div className="flex gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, days_of_week: [0, 1, 2, 3, 4, 5, 6] })}
                      className="rounded-md border border-white/10 bg-white/[0.03] px-2 py-0.5 text-zinc-300 hover:border-brass-400/40"
                    >
                      Todos
                    </button>
                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, days_of_week: [1, 2, 3, 4, 5] })}
                      className="rounded-md border border-white/10 bg-white/[0.03] px-2 py-0.5 text-zinc-300 hover:border-brass-400/40"
                    >
                      Seg–Sex
                    </button>
                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, days_of_week: [0, 6] })}
                      className="rounded-md border border-white/10 bg-white/[0.03] px-2 py-0.5 text-zinc-300 hover:border-brass-400/40"
                    >
                      Fim de sem.
                    </button>
                  </div>
                </div>
                <div className="mt-2 grid grid-cols-7 gap-1.5">
                  {DAYS.map((day) => {
                    const active = formData.days_of_week.includes(day.value);
                    return (
                      <button
                        key={day.value}
                        type="button"
                        onClick={() => {
                          const next = active
                            ? formData.days_of_week.filter((d) => d !== day.value)
                            : [...formData.days_of_week, day.value];
                          if (next.length > 0) setFormData({ ...formData, days_of_week: next });
                        }}
                        className={cn(
                          'h-9 rounded-xl border text-xs font-semibold transition',
                          active
                            ? 'border-brass-400/60 bg-brass-500/20 text-brass-200'
                            : 'border-white/10 bg-white/[0.02] text-zinc-500 hover:text-zinc-300'
                        )}
                      >
                        {day.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Opções: Repetição em minutos ou horas, Feriados, WhatsApp */}
              <div className="space-y-2.5 rounded-2xl border border-white/[0.07] bg-black/20 p-3.5">
                <label className="flex items-center justify-between gap-3 cursor-pointer text-xs text-zinc-200">
                  <span className="inline-flex items-center gap-2">
                    <Repeat className="h-3.5 w-3.5 text-brass-300" />
                    Repetir ao longo do dia (ex.: a cada 2 min ou 3 horas)
                  </span>
                  <input
                    type="checkbox"
                    checked={formData.repeat_enabled}
                    onChange={(e) => setFormData({ ...formData, repeat_enabled: e.target.checked })}
                    className="h-4 w-4 accent-amber-400"
                  />
                </label>
                {formData.repeat_enabled && (
                  <div className="grid grid-cols-3 gap-2.5 pt-1">
                    <div>
                      <label className="text-[10px] uppercase tracking-wider text-zinc-400">A cada</label>
                      <input
                        type="number"
                        min={1}
                        max={formData.repeat_unit === 'hours' ? 23 : 720}
                        value={formData.repeat_value}
                        onChange={(e) =>
                          setFormData({ ...formData, repeat_value: Math.max(1, Number(e.target.value) || 1) })
                        }
                        className="alfredo-input mt-1 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-[10px] uppercase tracking-wider text-zinc-400">Unidade</label>
                      <select
                        value={formData.repeat_unit}
                        onChange={(e) =>
                          setFormData({ ...formData, repeat_unit: e.target.value as 'minutes' | 'hours' })
                        }
                        className="alfredo-input mt-1 py-1.5 text-xs cursor-pointer"
                      >
                        <option value="minutes">Minutos</option>
                        <option value="hours">Horas</option>
                      </select>
                    </div>
                    <div>
                      <label className="text-[10px] uppercase tracking-wider text-zinc-400">Repetir até</label>
                      <input
                        type="time"
                        value={formData.repeat_until}
                        onChange={(e) => setFormData({ ...formData, repeat_until: e.target.value })}
                        className="alfredo-input mt-1 py-1.5 text-xs"
                      />
                    </div>
                  </div>
                )}

                <label className="flex items-center justify-between gap-3 cursor-pointer text-xs text-zinc-200 pt-1 border-t border-white/5">
                  <span className="inline-flex items-center gap-2">
                    <CalendarOff className="h-3.5 w-3.5 text-sky-300" />
                    Ignorar feriados (Brasil + RJ)
                  </span>
                  <input
                    type="checkbox"
                    checked={formData.skip_holidays}
                    onChange={(e) => setFormData({ ...formData, skip_holidays: e.target.checked })}
                    className="h-4 w-4 accent-amber-400"
                  />
                </label>

                <label className="flex items-center justify-between gap-3 cursor-pointer text-xs text-zinc-200 pt-1 border-t border-white/5">
                  <span className="inline-flex items-center gap-2">
                    <MessageCircle className="h-3.5 w-3.5 text-emerald-300" />
                    Também enviar aviso falado no WhatsApp
                  </span>
                  <input
                    type="checkbox"
                    checked={formData.notify_whatsapp}
                    onChange={(e) => setFormData({ ...formData, notify_whatsapp: e.target.checked })}
                    className="h-4 w-4 accent-amber-400"
                  />
                </label>
              </div>

              {/* Blocos de Ação — cada botão cria o seu bloco específico sem dropdown repetido */}
              <div>
                <label className="alfredo-section-label">ADICIONAR AÇÃO</label>
                <div className="mt-2 grid grid-cols-2 sm:grid-cols-4 gap-1.5">
                  <button
                    type="button"
                    onClick={() => addAction('tts')}
                    className="alfredo-pill justify-center border-emerald-500/25 bg-emerald-500/10 py-2 text-[11px] text-emerald-300 hover:bg-emerald-500/20"
                  >
                    <Volume2 className="h-3.5 w-3.5" /> Falar
                  </button>
                  <button
                    type="button"
                    onClick={() => addAction('checklist')}
                    className="alfredo-pill justify-center border-violet-500/25 bg-violet-500/10 py-2 text-[11px] text-violet-300 hover:bg-violet-500/20"
                  >
                    <ListChecks className="h-3.5 w-3.5" /> Checklist
                  </button>
                  <button
                    type="button"
                    onClick={() => addAction('smart_home')}
                    className="alfredo-pill justify-center border-brass-500/25 bg-brass-500/10 py-2 text-[11px] text-brass-300 hover:bg-brass-500/20"
                  >
                    <Zap className="h-3.5 w-3.5" /> Casa
                  </button>
                  <button
                    type="button"
                    onClick={() => addAction('ai_skill')}
                    className="alfredo-pill justify-center border-sky-500/25 bg-sky-500/10 py-2 text-[11px] text-sky-300 hover:bg-sky-500/20"
                  >
                    <Sparkles className="h-3.5 w-3.5" /> IA
                  </button>
                </div>

                <div className="mt-3 flex flex-col gap-2.5">
                  {formData.actions_list.length === 0 && (
                    <div className="rounded-xl border border-dashed border-white/10 p-4 text-center text-xs text-zinc-400">
                      Clique em uma ação acima para montar sua rotina.
                    </div>
                  )}

                  {formData.actions_list.map((action) => (
                    <div key={action.id} className="rounded-2xl border border-white/10 bg-black/25 p-3.5 space-y-2.5">
                      {/* Cabeçalho específico do bloco */}
                      <div className="flex items-center justify-between gap-2">
                        <div className="inline-flex items-center gap-2 text-xs font-semibold text-zinc-200">
                          {action.category === 'tts' && (
                            <>
                              <Volume2 className="h-3.5 w-3.5 text-emerald-300" />
                              <span>Falar no Satélite (direto)</span>
                            </>
                          )}
                          {action.category === 'checklist' && (
                            <>
                              <ListChecks className="h-3.5 w-3.5 text-violet-300" />
                              <span>Criar / Resetar Checklist Interativa</span>
                            </>
                          )}
                          {action.category === 'smart_home' && (
                            <>
                              <Zap className="h-3.5 w-3.5 text-brass-300" />
                              <span>Casa Inteligente (direto)</span>
                            </>
                          )}
                          {action.category === 'ai_skill' && (
                            <>
                              <Sparkles className="h-3.5 w-3.5 text-sky-300" />
                              <span>Habilidade IA</span>
                            </>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => removeAction(action.id)}
                          className="rounded-lg p-1 text-zinc-400 hover:bg-rose-500/15 hover:text-rose-400"
                          title="Remover bloco"
                        >
                          <X className="h-4 w-4" />
                        </button>
                      </div>

                      {/* 1. FALA DIRETA */}
                      {action.category === 'tts' && (
                        <input
                          type="text"
                          value={action.tts_content || ''}
                          onChange={(e) => updateAction(action.id, { tts_content: e.target.value })}
                          placeholder="Ex: Está na hora do têtê do bebê!"
                          className="alfredo-input py-2 text-xs"
                        />
                      )}

                      {/* 2. CHECKLIST DIÁRIA */}
                      {action.category === 'checklist' && (
                        <div className="space-y-2.5">
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                            <input
                              type="text"
                              value={action.list_name || ''}
                              onChange={(e) => updateAction(action.id, { list_name: e.target.value })}
                              placeholder="Nome da lista (ex: Rotina do Têtê)"
                              className="alfredo-input py-1.5 text-xs"
                            />
                            <select
                              value={action.whatsapp_target || 'all'}
                              onChange={(e) =>
                                updateAction(action.id, { whatsapp_target: e.target.value })
                              }
                              className="alfredo-input py-1.5 text-xs cursor-pointer"
                            >
                              <option value="all">Todos os moradores</option>
                              {residents.map((res) => (
                                <option key={res.id} value={String(res.id)}>
                                  {res.name}
                                </option>
                              ))}
                            </select>
                          </div>

                          <div>
                            <div className="flex items-center justify-between gap-2 mb-1">
                              <span className="text-[10px] uppercase tracking-wider text-zinc-400">
                                Itens da checklist (1 por linha)
                              </span>
                              <button
                                type="button"
                                onClick={() => fillEvery3HoursItems(action.id, 'Têtê')}
                                className="rounded-md border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 text-[10px] text-violet-200 hover:bg-violet-500/20"
                              >
                                + Preencher 3 em 3h (8 itens)
                              </button>
                            </div>
                            <textarea
                              rows={4}
                              value={action.checklist_items_text || ''}
                              onChange={(e) => updateAction(action.id, { checklist_items_text: e.target.value })}
                              placeholder={'00:00 — Têtê\n03:00 — Têtê\n06:00 — Têtê\n...'}
                              className="alfredo-input py-2 text-xs font-mono"
                            />
                          </div>

                          <div className="flex flex-col gap-1.5 text-[11px] text-zinc-300">
                            <label className="flex items-center justify-between gap-2 cursor-pointer">
                              <span>Recriar itens zerados só no 1º horário do dia</span>
                              <input
                                type="checkbox"
                                checked={action.reset_once_per_day !== false}
                                onChange={(e) => updateAction(action.id, { reset_once_per_day: e.target.checked })}
                                className="h-3.5 w-3.5 accent-amber-400"
                              />
                            </label>
                            <label className="flex items-center justify-between gap-2 cursor-pointer">
                              <span>Enviar link da checklist interativa no WhatsApp</span>
                              <input
                                type="checkbox"
                                checked={action.send_link_whatsapp !== false}
                                onChange={(e) => updateAction(action.id, { send_link_whatsapp: e.target.checked })}
                                className="h-3.5 w-3.5 accent-amber-400"
                              />
                            </label>
                          </div>
                        </div>
                      )}

                      {/* 3. CASA INTELIGENTE */}
                      {action.category === 'smart_home' && (
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                          <select
                            value={action.location || formData.room_id}
                            onChange={(e) => updateAction(action.id, { location: e.target.value })}
                            className="alfredo-input py-1.5 text-xs"
                          >
                            <option value={ROOM_IDS.LIVING}>Sala de Estar</option>
                            <option value={ROOM_IDS.BEDROOM}>Quarto</option>
                            <option value={ROOM_IDS.LAURA}>Quarto da Laura</option>
                            <option value={ROOM_IDS.OFFICE}>Escritório</option>
                          </select>
                          <select
                            value={action.device_type || 'light'}
                            onChange={(e) => updateAction(action.id, { device_type: e.target.value as any })}
                            className="alfredo-input py-1.5 text-xs"
                          >
                            {HOUSE_DEVICES.light.includes((action.location as any) || formData.room_id) && (
                              <option value="light">Luz</option>
                            )}
                            {HOUSE_DEVICES.fan.includes((action.location as any) || formData.room_id) && (
                              <option value="fan">Ventilador</option>
                            )}
                            {HOUSE_DEVICES.tv.includes((action.location as any) || formData.room_id) && (
                              <option value="tv">TV</option>
                            )}
                          </select>
                          <select
                            value={action.action || 'power_on'}
                            onChange={(e) => updateAction(action.id, { action: e.target.value })}
                            className="alfredo-input py-1.5 text-xs"
                          >
                            <option value="power_on">Ligar</option>
                            <option value="power_off">Desligar</option>
                            {action.device_type === 'light' && (action.location || formData.room_id) === ROOM_IDS.OFFICE && (
                              <option value="change_color">Mudar cor / temp</option>
                            )}
                            {action.device_type === 'fan' && (
                              <>
                                <option value="set_speed_1">Velocidade 1</option>
                                <option value="set_speed_3">Velocidade 3</option>
                                <option value="set_speed_6">Velocidade 6</option>
                                <option value="ventilation">Ventilação</option>
                                <option value="exhaustion">Exaustão</option>
                              </>
                            )}
                            {action.device_type === 'tv' && <option value="open_app">Abrir App</option>}
                          </select>

                          {action.device_type === 'light' && action.action === 'change_color' && (
                            <input
                              type="text"
                              value={action.color_name || ''}
                              onChange={(e) => updateAction(action.id, { color_name: e.target.value })}
                              placeholder="Ex: quente, fria, azul, roxo"
                              className="alfredo-input py-1.5 text-xs sm:col-span-2"
                            />
                          )}
                          {action.device_type === 'light' &&
                            (action.location || formData.room_id) === ROOM_IDS.OFFICE &&
                            action.action !== 'power_off' && (
                              <input
                                type="number"
                                min={1}
                                max={100}
                                value={action.brightness_pct ?? ''}
                                onChange={(e) =>
                                  updateAction(action.id, {
                                    brightness_pct: e.target.value ? Number(e.target.value) : undefined,
                                  })
                                }
                                placeholder="Força % (opcional)"
                                className="alfredo-input py-1.5 text-xs"
                              />
                            )}
                          {action.device_type === 'tv' && action.action === 'open_app' && (
                            <input
                              type="text"
                              value={action.app_name || ''}
                              onChange={(e) => updateAction(action.id, { app_name: e.target.value })}
                              placeholder="Ex: Netflix, YouTube"
                              className="alfredo-input py-1.5 text-xs sm:col-span-3"
                            />
                          )}
                        </div>
                      )}

                      {/* 4. HABILIDADE IA (somente skills de IA, sem duplicar Falar/Casa/Checklist) */}
                      {action.category === 'ai_skill' && (
                        <div className="space-y-2">
                          <select
                            value={action.ai_kind || 'climate'}
                            onChange={(e) => updateAction(action.id, { ai_kind: e.target.value as AISkillKind })}
                            className="alfredo-input py-1.5 text-xs"
                          >
                            <option value="climate">🌤️ Clima / Previsão</option>
                            <option value="news">📰 Notícias do dia</option>
                            <option value="calendar">📅 Resumo da Agenda</option>
                            <option value="music">🎵 Tocar no Spotify</option>
                            <option value="web_search">🔎 Pesquisa na Web</option>
                            <option value="safety">🚨 Alertas / Trânsito RJ</option>
                            <option value="custom_prompt">💬 Prompt livre para IA</option>
                          </select>

                          {action.ai_kind === 'climate' && (
                            <select
                              value={action.weather_type || 'current'}
                              onChange={(e) => updateAction(action.id, { weather_type: e.target.value as any })}
                              className="alfredo-input py-1.5 text-xs"
                            >
                              <option value="current">Clima atual</option>
                              <option value="forecast">Previsão do dia todo</option>
                            </select>
                          )}
                          {action.ai_kind === 'music' && (
                            <input
                              type="text"
                              value={action.music_query || ''}
                              onChange={(e) => updateAction(action.id, { music_query: e.target.value })}
                              placeholder="Ex: playlist relaxante ou artista"
                              className="alfredo-input py-1.5 text-xs"
                            />
                          )}
                          {action.ai_kind === 'web_search' && (
                            <input
                              type="text"
                              value={action.search_query || ''}
                              onChange={(e) => updateAction(action.id, { search_query: e.target.value })}
                              placeholder="O que pesquisar?"
                              className="alfredo-input py-1.5 text-xs"
                            />
                          )}
                          {action.ai_kind === 'safety' && (
                            <input
                              type="text"
                              value={action.safety_areas || ''}
                              onChange={(e) => updateAction(action.id, { safety_areas: e.target.value })}
                              placeholder="Áreas (ex: Copacabana, Linha Vermelha)"
                              className="alfredo-input py-1.5 text-xs"
                            />
                          )}
                          {action.ai_kind === 'custom_prompt' && (
                            <textarea
                              rows={2}
                              value={action.prompt_text || ''}
                              onChange={(e) => updateAction(action.id, { prompt_text: e.target.value })}
                              placeholder="Escreva qualquer instrução para o Alfredo..."
                              className="alfredo-input py-2 text-xs"
                            />
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <button
                type="button"
                onClick={handleSave}
                disabled={!canSave}
                className="w-full rounded-2xl bg-brass-400 px-5 py-3 text-sm font-bold text-zinc-950 transition hover:bg-brass-300 active:scale-[0.99] disabled:opacity-40"
              >
                {saving ? 'Salvando...' : editingId ? 'Salvar Alterações' : 'Criar Rotina'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
