import React, { useState, useEffect, useCallback } from 'react';
import {
  Music2,
  HelpCircle,
  ExternalLink,
  Calendar,
  AlertCircle,
  RefreshCw,
  Home,
  MessageSquare,
} from 'lucide-react';
import { api } from '../../lib/api';
import { StatusPulse, SkeletonBlock, EmptyState } from '../ui/DashboardPrimitives';
import { Modal } from '../ui/Modal';
import { useToast } from '../Toast';
import { TVIntegrationCard } from '../TVIntegrationCard';
import type { IntegrationsData } from '../../types';

export function IntegrationsTab() {
  const { toast } = useToast();
  const [data, setData] = useState<IntegrationsData | null>(null);
  const [waStatus, setWaStatus] = useState<{ status: string; instance: string; owner_jid?: string } | null>(null);
  const [haCount, setHaCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);

  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState('');
  const [showHelp, setShowHelp] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setLoadError(false);
    try {
      const [intData, waRes, haRes] = await Promise.all([
        api.getIntegrations(),
        fetch('/api/whatsapp/instance/status').then((r) => (r.ok ? r.json() : null)).catch(() => null),
        fetch('/api/dashboard/ambientes').then((r) => (r.ok ? r.json() : null)).catch(() => null),
      ]);
      setData(intData);
      setClientId(intData?.spotify?.is_configured ? '••••••••' : '');
      setClientSecret(intData?.spotify?.is_configured ? '••••••••' : '');
      if (waRes) setWaStatus(waRes);
      if (Array.isArray(haRes)) setHaCount(haRes.length);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleSaveSpotify = async () => {
    if (clientId === '••••••••' || clientSecret === '••••••••' || !clientId || !clientSecret) {
      setSaveMsg('Preencha o Client ID e o Client Secret.');
      return;
    }
    setSaving(true);
    setSaveMsg('');
    try {
      await api.saveSpotifyCredentials(clientId, clientSecret);
      setSaveMsg('✓ Credenciais salvas com sucesso!');
      setData((prev) => (prev ? { ...prev, spotify: { ...prev.spotify, is_configured: true } } : prev));
    } catch (e) {
      setSaveMsg('Erro ao salvar: ' + (e instanceof Error ? e.message : 'desconhecido'));
    } finally {
      setSaving(false);
    }
  };

  const handleTestSpotify = async () => {
    try {
      const result = await api.testSpotify();
      if (result.status === 'success') {
        toast('success', 'Spotify OK!', 'Conexão testada com sucesso.');
      } else {
        toast('error', 'Erro no Spotify', result.error || 'Token pode estar expirado.');
      }
    } catch {
      toast('error', 'Erro de rede', 'Não foi possível testar o Spotify.');
    }
  };

  if (loadError) {
    return (
      <div className="pb-28 md:pb-10">
        <EmptyState
          icon={AlertCircle}
          tone="danger"
          title="Erro ao carregar integrações"
          description="Não foi possível buscar os dados de integrações no servidor."
          action={
            <button
              onClick={loadAll}
              className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.05] px-4 py-2 text-xs font-medium text-white hover:bg-white/10 transition"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Tentar novamente
            </button>
          }
        />
      </div>
    );
  }

  if (loading) {
    return (
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 md:gap-5 pb-28 md:pb-10">
        <SkeletonBlock className="h-64 rounded-2xl" />
        <SkeletonBlock className="h-64 rounded-2xl" />
        <SkeletonBlock className="h-48 rounded-2xl" />
        <SkeletonBlock className="h-48 rounded-2xl" />
      </div>
    );
  }

  const sp = data?.spotify;
  const gc = data?.google_calendar;
  const localIp = data?.local_ip || '192.168.0.56';

  return (
    <>
      <div className="space-y-4 md:space-y-5 pb-28 md:pb-10">
        {/* Top Live Status Strip: Home Assistant + WhatsApp Evolution */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div className="alfredo-card p-4 md:p-5 flex items-center justify-between gap-3">
            <div className="flex items-center gap-3 min-w-0">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-sky-400/25 bg-sky-500/15 text-sky-300">
                <Home className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <h3 className="text-[15px] font-semibold text-[color:var(--text-primary)]">Home Assistant</h3>
                <p className="text-xs text-[color:var(--text-tertiary)] truncate">
                  {haCount !== null ? `${haCount} ambientes integrados · ${localIp}` : localIp}
                </p>
              </div>
            </div>
            <StatusPulse label={haCount !== null ? 'Conectado' : 'Verificar'} tone={haCount !== null ? 'success' : 'warning'} />
          </div>

          <div className="alfredo-card p-4 md:p-5 flex items-center justify-between gap-3">
            <div className="flex items-center gap-3 min-w-0">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-emerald-400/25 bg-emerald-500/15 text-emerald-300">
                <MessageSquare className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <h3 className="text-[15px] font-semibold text-[color:var(--text-primary)]">
                  WhatsApp ({waStatus?.instance || 'alfredo_core'})
                </h3>
                <p className="text-xs text-[color:var(--text-tertiary)] truncate">
                  {waStatus?.owner_jid ? `+${waStatus.owner_jid.split('@')[0]}` : 'Gerencie na aba Moradores'}
                </p>
              </div>
            </div>
            <StatusPulse
              label={waStatus?.status === 'open' ? 'Conectado' : waStatus?.status || 'Offline'}
              tone={waStatus?.status === 'open' ? 'success' : 'warning'}
            />
          </div>
        </div>

        {/* Main 2-column grid */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 md:gap-5 items-start">
          {/* Spotify */}
          <div className="alfredo-card p-4 md:p-5 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-[#1DB954] to-[#169c46] text-white">
                  <Music2 className="h-5 w-5" />
                </div>
                <div>
                  <div className="flex items-center gap-1.5">
                    <h2 className="text-[16px] font-semibold text-[color:var(--text-primary)]">Spotify</h2>
                    <button
                      onClick={() => setShowHelp(true)}
                      className="text-[color:var(--text-tertiary)] hover:text-brass-300 transition"
                      title="Como configurar"
                    >
                      <HelpCircle className="h-4 w-4" />
                    </button>
                  </div>
                  <p className="text-xs text-[color:var(--text-tertiary)]">Músicas e playlists por voz</p>
                </div>
              </div>
              {sp?.is_connected ? (
                <StatusPulse label="Conectado" tone="success" />
              ) : (
                <StatusPulse label={sp?.is_configured ? 'Reconectar' : 'Inativo'} tone="danger" />
              )}
            </div>

            <div className="space-y-2.5">
              <div>
                <label className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[color:var(--text-tertiary)]">
                  Client ID
                </label>
                <input
                  type="text"
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  placeholder="Client ID do Spotify"
                  className="alfredo-input mt-1 !py-2.5 !text-[13.5px]"
                />
              </div>
              <div>
                <label className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[color:var(--text-tertiary)]">
                  Client Secret
                </label>
                <input
                  type="password"
                  value={clientSecret}
                  onChange={(e) => setClientSecret(e.target.value)}
                  placeholder="Client Secret do Spotify"
                  className="alfredo-input mt-1 !py-2.5 !text-[13.5px]"
                />
              </div>

              {saveMsg && (
                <p className={`text-xs ${saveMsg.startsWith('✓') ? 'text-emerald-400' : 'text-rose-400'}`}>{saveMsg}</p>
              )}

              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  onClick={handleSaveSpotify}
                  disabled={saving}
                  className="flex-1 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-xs font-medium text-white hover:bg-white/[0.08] transition"
                >
                  {saving ? 'Salvando...' : 'Salvar'}
                </button>
                <button
                  onClick={api.connectSpotify}
                  disabled={!sp?.is_configured}
                  className="flex-1 rounded-xl bg-brass-500 px-3 py-2 text-xs font-semibold text-zinc-950 hover:bg-brass-400 transition disabled:opacity-40"
                >
                  {sp?.is_connected ? 'Reconectar' : 'Conectar'}
                </button>
                {sp?.is_connected && (
                  <button
                    onClick={handleTestSpotify}
                    className="rounded-xl border border-sky-500/25 bg-sky-500/10 px-3 py-2 text-xs font-medium text-sky-300 hover:bg-sky-500/20 transition"
                  >
                    Testar
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* Google Calendar + Samsung TV */}
          <div className="space-y-4 md:space-y-5">
            <div className="alfredo-card p-4 md:p-5 space-y-4">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-[#4285F4] to-[#34a853] text-white">
                    <Calendar className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-[16px] font-semibold text-[color:var(--text-primary)]">Google Calendar</h2>
                    <p className="text-xs text-[color:var(--text-tertiary)]">Eventos, lembretes e resumo matinal</p>
                  </div>
                </div>
                {gc?.is_connected ? (
                  <StatusPulse label="Conectado" tone="success" />
                ) : (
                  <StatusPulse label={gc?.is_configured ? 'Reconectar' : 'Inativo'} tone="danger" />
                )}
              </div>

              <div className="flex flex-wrap gap-2">
                {gc?.is_connected && (
                  <button
                    onClick={async () => {
                      setSyncing(true);
                      try {
                        await api.syncGoogleCalendar();
                        toast('success', 'Agenda sincronizada!');
                      } catch {
                        toast('error', 'Falha na sincronização', 'Tente reconectar sua conta Google.');
                      } finally {
                        setSyncing(false);
                      }
                    }}
                    disabled={syncing}
                    className="flex-1 rounded-xl border border-sky-500/25 bg-sky-500/10 px-3 py-2 text-xs font-medium text-sky-300 hover:bg-sky-500/20 transition disabled:opacity-50"
                  >
                    {syncing ? 'Sincronizando...' : 'Sincronizar agora'}
                  </button>
                )}
                <button
                  onClick={api.connectGoogleCalendar}
                  className="flex-1 rounded-xl bg-brass-500 px-3 py-2 text-xs font-semibold text-zinc-950 hover:bg-brass-400 transition"
                >
                  {gc?.is_connected ? 'Reconectar Google' : 'Conectar Google Calendar'}
                </button>
              </div>
            </div>

            <TVIntegrationCard />
          </div>
        </div>
      </div>

      <Modal open={showHelp} onClose={() => setShowHelp(false)} title="Como configurar o Spotify" maxWidth="max-w-lg">
        <div className="space-y-3 text-xs leading-relaxed text-[color:var(--text-secondary)]">
          <p>
            1. Acesse{' '}
            <a href="https://developer.spotify.com/dashboard" target="_blank" rel="noopener noreferrer" className="text-emerald-400 hover:underline inline-flex items-center gap-1">
              developer.spotify.com/dashboard <ExternalLink className="h-3 w-3" />
            </a>{' '}
            e crie um App.
          </p>
          <p>2. Copie o <strong>Client ID</strong> e o <strong>Client Secret</strong> e salve acima.</p>
          <p>
            3. Em Redirect URIs adicione:{' '}
            <code className="rounded bg-black/40 px-1.5 py-0.5 text-emerald-400">http://127.0.0.1:10001/api/spotify/callback</code>
          </p>
          <button onClick={() => setShowHelp(false)} className="mt-2 w-full rounded-xl bg-brass-500 py-2.5 text-xs font-semibold text-zinc-950 hover:bg-brass-400">
            Entendi
          </button>
        </div>
      </Modal>
    </>
  );
}
