import React, { useState, useEffect } from 'react';
import { Settings, MapPin, Mic, Rss, Palette, Check, Sparkles, Trash2, Plus } from 'lucide-react';
import { api } from '../../lib/api';
import { SectionHeading, StatusPulse } from '../ui/DashboardPrimitives';
import { cn } from '../../lib/utils';
import { useToast } from '../Toast';

interface Location {
  id: number;
  name: string;
  latitude: string;
  longitude: string;
  icon: string;
}

export function SettingsTab() {
  const { toast } = useToast();
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [isSaving, setIsSaving] = useState(false);
  const [isSwitchingWake, setIsSwitchingWake] = useState(false);
  const [isSwitchingTheme, setIsSwitchingTheme] = useState(false);
  const [isPreviewingVoice, setIsPreviewingVoice] = useState(false);

  const [locations, setLocations] = useState<Location[]>([]);
  const [locationsLoading, setLocationsLoading] = useState(true);

  const [isAddingLocation, setIsAddingLocation] = useState(false);
  const [newLocName, setNewLocName] = useState('');
  const [newLocLat, setNewLocLat] = useState('');
  const [newLocLng, setNewLocLng] = useState('');
  const [newLocIcon, setNewLocIcon] = useState('📍');

  useEffect(() => {
    Promise.all([
      api.getSettings()
        .then((data) => setSettings(data || {}))
        .catch((err) => {
          console.error('Erro ao carregar configurações:', err);
          setSettings({});
        }),
      api.getLocations()
        .then((data) => setLocations(Array.isArray(data) ? data as unknown as Location[] : []))
        .catch((err) => {
          console.error('Erro ao carregar locais:', err);
          setLocations([]);
        })
        .finally(() => setLocationsLoading(false)),
    ]);
  }, []);

  const handleChange = (key: string, value: string) => {
    setSettings((prev) => ({ ...prev, [key]: value }));
  };

  const handlePreviewVoice = async () => {
    if (isPreviewingVoice) return;
    setIsPreviewingVoice(true);
    try {
      const voice = settings.assistant_voice || 'pt-BR-FranciscaNeural';
      const assistantName = settings.assistant_name || 'Alfredo';
      const res = await fetch('/api/dashboard/voice/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice, assistant_name: assistantName }),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => {
        URL.revokeObjectURL(url);
        setIsPreviewingVoice(false);
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        setIsPreviewingVoice(false);
      };
      await audio.play();
    } catch (e) {
      console.error('Erro ao ouvir prévia:', e);
      toast('error', 'Erro na prévia de voz', e instanceof Error ? e.message : 'Tente novamente.');
      setIsPreviewingVoice(false);
    }
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      await api.saveSettings(settings);
      toast('success', 'Configurações salvas', 'Todas as alterações foram aplicadas.');
    } catch (e) {
      console.error('Erro ao salvar:', e);
      toast('error', 'Erro ao salvar', e instanceof Error ? e.message : 'Tente novamente.');
    } finally {
      setIsSaving(false);
    }
  };

  const WAKE_WORD_OPTIONS = [
    {
      id: 'alfredo',
      label: 'Alfredo',
      desc: 'Modelo PT-BR customizado',
      badge: 'PT-BR',
    },
    {
      id: 'alexa',
      label: 'Alexa',
      desc: 'Modelo padrão OpenWakeWord',
      badge: 'Clássico',
    },
    {
      id: 'both',
      label: 'Ambos',
      desc: 'Responde a Alfredo e Alexa',
      badge: 'Teste',
    },
  ] as const;

  const activeWakeWord = (settings.oww_wake_word || 'alfredo').toLowerCase();

  const handleSelectWakeWord = async (mode: 'alfredo' | 'alexa' | 'both') => {
    if (isSwitchingWake || activeWakeWord === mode) return;
    const prevMode = activeWakeWord;
    setSettings((prev) => ({ ...prev, oww_wake_word: mode }));
    setIsSwitchingWake(true);
    try {
      await api.saveSettings({ ...settings, oww_wake_word: mode });
      const label = mode === 'both' ? 'Alfredo + Alexa' : mode === 'alfredo' ? 'Alfredo' : 'Alexa';
      toast('success', `Wake word: ${label}`, 'Satélite atualizado em tempo real sem precisar reiniciar.');
    } catch (e) {
      setSettings((prev) => ({ ...prev, oww_wake_word: prevMode }));
      toast('error', 'Erro ao trocar wake word', e instanceof Error ? e.message : 'Tente novamente.');
    } finally {
      setIsSwitchingWake(false);
    }
  };

  const THEME_OPTIONS = [
    {
      id: 'brass',
      name: 'Brass',
      desc: 'Ouro clássico',
      swatchStyle: { backgroundColor: '#c9a24b' },
      accentText: 'text-[#e6c785]',
    },
    {
      id: 'sapphire',
      name: 'Safira',
      desc: 'Azul moderno',
      swatchStyle: { backgroundColor: '#3b82f6' },
      accentText: 'text-blue-400',
    },
    {
      id: 'ruby',
      name: 'Rubi',
      desc: 'Carmesim vibrante',
      swatchStyle: { backgroundColor: '#f43f5e' },
      accentText: 'text-rose-400',
    },
  ] as const;

  const activeTheme = (
    settings.dashboard_theme ||
    (typeof window !== 'undefined' ? localStorage.getItem('alfredo_theme') : null) ||
    'brass'
  ).toLowerCase();

  const handleSelectTheme = async (themeId: 'brass' | 'sapphire' | 'ruby') => {
    if (isSwitchingTheme || activeTheme === themeId) return;
    const prevTheme = activeTheme;
    document.documentElement.setAttribute('data-theme', themeId);
    try {
      localStorage.setItem('alfredo_theme', themeId);
    } catch {
      // ignore
    }
    setSettings((prev) => ({ ...prev, dashboard_theme: themeId }));
    setIsSwitchingTheme(true);
    try {
      await api.saveSettings({ ...settings, dashboard_theme: themeId });
      const label = THEME_OPTIONS.find((t) => t.id === themeId)?.name || themeId;
      toast('success', `Tema ${label} aplicado`, 'Paleta salva e aplicada em todo o dashboard.');
    } catch (e) {
      document.documentElement.setAttribute('data-theme', prevTheme);
      setSettings((prev) => ({ ...prev, dashboard_theme: prevTheme }));
      toast('error', 'Erro ao salvar tema', e instanceof Error ? e.message : 'Tente novamente.');
    } finally {
      setIsSwitchingTheme(false);
    }
  };

  const handleSaveNewLocation = async () => {
    if (!newLocName || !newLocLat || !newLocLng) return;
    const newLoc = { name: newLocName, latitude: newLocLat, longitude: newLocLng, icon: newLocIcon };
    try {
      const created = await api.createLocation(newLoc);
      setLocations([...locations, created as unknown as Location]);
      setIsAddingLocation(false);
      setNewLocName('');
      setNewLocLat('');
      setNewLocLng('');
      toast('success', 'Endereço adicionado');
    } catch (e) {
      console.error('Erro ao criar endereço:', e);
      toast('error', 'Erro ao criar endereço');
    }
  };

  const handleDeleteLocation = async (id: number) => {
    try {
      await api.deleteLocation(id);
      setLocations(locations.filter((l) => l.id !== id));
      toast('success', 'Endereço removido');
    } catch (e) {
      console.error('Erro ao excluir endereço:', e);
      toast('error', 'Erro ao excluir endereço');
    }
  };

  return (
    <div className="flex flex-col gap-4 md:gap-5 pb-28 md:pb-10">
      <div className="flex justify-end">
        <StatusPulse label="Persistência ativa" tone="success" />
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        <div className="flex min-h-0 flex-col gap-5">
          <div className="alfredo-card p-4 md:p-5">
            <div className="flex items-center gap-4 border-b border-white/5 pb-4">
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-brass-500/10 text-brass-400">
                <Mic className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-[18px] font-semibold text-[color:var(--text-primary)]">Assistente</h2>
                <p className="text-[13px] text-[color:var(--text-secondary)]">Palavra de ativação (OpenWakeWord) e voz</p>
              </div>
            </div>

            <div className="mt-5 flex flex-col gap-4">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <label className="alfredo-section-label">Palavra de ativação (OpenWakeWord)</label>
                  <span className="font-mono text-[10px] uppercase tracking-wider text-brass-400">
                    {isSwitchingWake ? 'Aplicando...' : 'Troca instantânea'}
                  </span>
                </div>
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
                  {WAKE_WORD_OPTIONS.map((opt) => {
                    const selected = activeWakeWord === opt.id;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        disabled={isSwitchingWake}
                        onClick={() => handleSelectWakeWord(opt.id)}
                        className={cn(
                          'group relative flex flex-col items-start rounded-2xl border p-3.5 text-left transition-all',
                          selected
                            ? 'border-brass-500/60 bg-brass-500/12 shadow-[0_0_24px_-12px_rgba(212,163,89,0.55)]'
                            : 'border-white/8 bg-white/[0.02] hover:border-white/15 hover:bg-white/[0.04]',
                          isSwitchingWake && 'cursor-wait opacity-70'
                        )}
                      >
                        <div className="flex w-full items-center justify-between gap-2">
                          <span className={cn(
                            'text-[14px] font-semibold',
                            selected ? 'text-brass-300' : 'text-[color:var(--text-primary)]'
                          )}>
                            {opt.label}
                          </span>
                          {selected ? (
                            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-brass-500 text-[color:var(--bg-base)]">
                              <Check className="h-3.5 w-3.5 stroke-[2.5]" />
                            </span>
                          ) : (
                            <span className="rounded-full border border-white/10 bg-white/[0.03] px-2 py-0.5 text-[10px] font-medium text-[color:var(--text-tertiary)]">
                              {opt.badge}
                            </span>
                          )}
                        </div>
                        <span className="mt-1 text-[11px] leading-snug text-[color:var(--text-secondary)]">
                          {opt.desc}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="alfredo-section-label">Nome do assistente</label>
                <input
                  type="text"
                  value={settings.assistant_name || 'Alfredo'}
                  onChange={(e) => handleChange('assistant_name', e.target.value)}
                  className="alfredo-input mt-1"
                />
              </div>
              <div>
                <label className="alfredo-section-label">Voz do assistente</label>
                <select
                  value={settings.assistant_voice || 'pt-BR-FranciscaNeural'}
                  onChange={(e) => handleChange('assistant_voice', e.target.value)}
                  className="alfredo-input mt-1 appearance-none cursor-pointer"
                >
                  <option value="pt-BR-FranciscaNeural">Francisca (Feminino BR)</option>
                  <option value="pt-BR-AntonioNeural">Antonio (Masculino BR)</option>
                </select>
              </div>
              <div className="flex gap-2 pt-2">
                <button
                  type="button"
                  onClick={handlePreviewVoice}
                  disabled={isPreviewingVoice}
                  className="alfredo-pill flex-1 justify-center border-white/10 bg-white/[0.03] text-[color:var(--text-primary)] hover:border-brass-500/40 hover:bg-white/[0.06] cursor-pointer disabled:cursor-wait disabled:opacity-60"
                >
                  {isPreviewingVoice ? 'Reproduzindo...' : 'Ouvir prévia'}
                </button>
                <button
                  onClick={handleSave}
                  disabled={isSaving}
                  className="alfredo-pill flex-1 justify-center border-brass-500/25 bg-brass-500 text-[color:var(--bg-base)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSaving ? 'Salvando...' : 'Salvar'}
                </button>
              </div>
            </div>
          </div>

          <div className="alfredo-card p-4 md:p-5">
            <div className="flex items-center gap-4 border-b border-white/5 pb-4">
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-brass-500/10 text-brass-400">
                <Rss className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-[18px] font-semibold text-[color:var(--text-primary)]">APIs e conteúdo</h2>
                <p className="text-[13px] text-[color:var(--text-secondary)]">Chaves externas e feeds</p>
              </div>
            </div>

            <div className="mt-5 flex flex-col gap-4">
              <div>
                <label className="alfredo-section-label">Chave API Google Maps</label>
                <input
                  type="password"
                  value={settings.google_maps_key || ''}
                  onChange={(e) => handleChange('google_maps_key', e.target.value)}
                  className="alfredo-input mt-1"
                />
                <p className="mt-1 text-[10px] text-[color:var(--text-tertiary)]">Opcional. Se vazio, usa OSRM gratuito.</p>
              </div>
              <div>
                <label className="alfredo-section-label">URL feed RSS notícias</label>
                <input
                  type="text"
                  value={settings.news_rss_url || 'https://g1.globo.com/rss/g1/'}
                  onChange={(e) => handleChange('news_rss_url', e.target.value)}
                  className="alfredo-input mt-1"
                />
              </div>
              <div>
                <label className="alfredo-section-label">Cidade (clima)</label>
                <input
                  type="text"
                  value={settings.weather_city || 'Rio de Janeiro'}
                  onChange={(e) => handleChange('weather_city', e.target.value)}
                  className="alfredo-input mt-1"
                />
              </div>
              <button
                onClick={handleSave}
                disabled={isSaving}
                className="alfredo-pill mt-2 justify-center border-brass-500/25 bg-brass-500 text-[color:var(--bg-base)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {isSaving ? 'Salvando...' : 'Salvar configurações'}
              </button>
            </div>
          </div>
        </div>

        <div className="flex min-h-0 flex-col gap-5">
          <div className="alfredo-card p-4 md:p-5">
            <SectionHeading
              eyebrow="Localização"
              title="Meus endereços"
              subtitle="Endereços salvos para consultas de trânsito e clima."
            />

            <div className="mt-5 flex flex-col gap-3">
              {locationsLoading ? (
                <div className="flex items-center gap-2 text-[color:var(--text-tertiary)] text-sm">
                  <span className="animate-spin">⟳</span> Carregando endereços...
                </div>
              ) : (
                <>
                  {locations.map((loc) => (
                    <div key={loc.id} className="flex items-center gap-4 rounded-2xl border border-white/5 bg-white/[0.02] p-4 transition-colors hover:bg-white/[0.04]">
                      <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-brass-500/10 text-xl">
                        {loc.icon}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="text-[14px] font-semibold text-[color:var(--text-primary)]">{loc.name}</div>
                        <div className="mt-0.5 font-mono text-[11px] text-[color:var(--text-tertiary)]">
                          {loc.latitude}, {loc.longitude}
                        </div>
                      </div>
                      <button
                        onClick={() => handleDeleteLocation(loc.id)}
                        className="text-[color:var(--text-tertiary)] transition-colors hover:text-rose-400"
                        title="Excluir endereço"
                      >
                        <Trash2 className="h-5 w-5" />
                      </button>
                    </div>
                  ))}
                  {isAddingLocation ? (
                    <div className="flex flex-col gap-3 rounded-2xl border border-brass-500/30 bg-brass-500/5 p-4 mt-2">
                      <div className="text-[13px] font-semibold text-brass-400">Novo Endereço</div>
                      
                      <div className="flex gap-2">
                        <input
                          type="text"
                          placeholder="Nome do local (ex: Casa, Trabalho)"
                          value={newLocName}
                          onChange={(e) => setNewLocName(e.target.value)}
                          className="alfredo-input flex-1 font-medium"
                        />
                      </div>
                      
                      <div className="flex gap-2">
                        <input
                          type="text"
                          placeholder="Latitude"
                          value={newLocLat}
                          onChange={(e) => setNewLocLat(e.target.value)}
                          className="alfredo-input flex-1 font-mono text-sm"
                        />
                        <input
                          type="text"
                          placeholder="Longitude"
                          value={newLocLng}
                          onChange={(e) => setNewLocLng(e.target.value)}
                          className="alfredo-input flex-1 font-mono text-sm"
                        />
                      </div>
                      
                      <div className="flex gap-2 mt-1">
                        <button
                          onClick={() => setIsAddingLocation(false)}
                          className="flex-1 rounded-xl border border-white/10 bg-transparent py-2.5 text-[11px] font-bold uppercase tracking-widest text-[color:var(--text-primary)] transition-colors hover:bg-white/5"
                        >
                          Cancelar
                        </button>
                        <button
                          onClick={handleSaveNewLocation}
                          disabled={!newLocName || !newLocLat || !newLocLng}
                          className="flex-1 rounded-xl bg-brass-600 py-2.5 text-[11px] font-bold uppercase tracking-widest text-[color:var(--bg-base)] transition-colors hover:bg-brass-500 disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          Salvar
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      onClick={() => setIsAddingLocation(true)}
                      className="alfredo-empty mt-2 border-dashed py-4 text-[14px] text-[color:var(--text-secondary)] hover:border-brass-500/30 hover:text-brass-300 flex items-center justify-center gap-2"
                    >
                      <Plus className="h-4 w-4" />
                      Adicionar endereço
                    </button>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="alfredo-card p-4 md:p-5">
            <SectionHeading
              eyebrow="Aparência"
              title="Tema do dashboard"
              subtitle="Altere a paleta de destaque em tempo real. A escolha fica salva para todos os dispositivos."
            />

            <div className="mt-5 grid gap-4 md:grid-cols-3">
              {THEME_OPTIONS.map((theme) => {
                const isActive = activeTheme === theme.id;
                return (
                  <button
                    key={theme.id}
                    type="button"
                    disabled={isSwitchingTheme}
                    onClick={() => handleSelectTheme(theme.id)}
                    className={cn(
                      'alfredo-card p-4 text-left transition-all cursor-pointer',
                      isActive
                        ? 'border-brass-500/50 bg-brass-500/12'
                        : 'border-white/5 bg-white/[0.02] hover:border-white/15 hover:bg-white/[0.04]',
                      isSwitchingTheme && 'cursor-wait opacity-70'
                    )}
                  >
                    <div className="flex items-center justify-between">
                      <div className="h-10 w-10 rounded-2xl shadow-inner" style={theme.swatchStyle} />
                      {isActive ? (
                        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-brass-500 text-[color:var(--bg-base)]">
                          <Check className="h-3.5 w-3.5 stroke-[2.5]" />
                        </span>
                      ) : (
                        <Palette className="h-4 w-4 text-[color:var(--text-tertiary)]" />
                      )}
                    </div>
                    <div className="mt-4 text-[15px] font-semibold text-[color:var(--text-primary)]">{theme.name}</div>
                    <div className="text-[11px] text-[color:var(--text-secondary)]">{theme.desc}</div>
                    <div className="mt-3 rounded-2xl border border-white/5 bg-black/20 p-3">
                      <div className="h-2 w-2/3 rounded-full opacity-80" style={theme.swatchStyle} />
                      <div className="mt-2 h-2 w-1/2 rounded-full bg-white/10" />
                      <div className="mt-3 flex items-center gap-2">
                        <Sparkles className={cn('h-3.5 w-3.5', theme.accentText)} />
                        <span className="text-[10px] uppercase tracking-[0.16em] text-[color:var(--text-tertiary)]">
                          {isActive ? 'Ativo' : 'Aplicar tema'}
                        </span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
