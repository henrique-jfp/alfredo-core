import React, { useEffect, useState, useCallback } from 'react';
import { ConfirmModal } from '../ui/Modal';
import {
  Users,
  QrCode,
  RefreshCw,
  ShieldCheck,
  MessageSquare,
  Send,
  Trash2,
  Plus,
  LogOut,
  CheckCircle2,
  AlertCircle,
  Home,
} from 'lucide-react';

interface Resident {
  id: number;
  name: string;
  phone: string;
  default_room_id: string;
  is_admin: boolean;
  notify_calendar: boolean;
  notify_lists: boolean;
  notify_baby: boolean;
  can_command: boolean;
  is_active: boolean;
}

interface InstanceStatus {
  instance: string;
  exists: boolean;
  status: string;
  owner_jid?: string | null;
  profile_name?: string | null;
  error?: string;
}

const ROOM_OPTIONS = [
  { id: 'ROOM_BEDROOM_MASTER', label: 'Quarto do Casal' },
  { id: 'ROOM_BEDROOM_LAURA', label: 'Quarto da Laura' },
  { id: 'ROOM_LIVING', label: 'Sala' },
  { id: 'ROOM_OFFICE', label: 'Quarto do Bebê / Escritório' },
];

export function ResidentsTab() {
  const [residents, setResidents] = useState<Resident[]>([]);
  const [instStatus, setInstStatus] = useState<InstanceStatus | null>(null);
  const [qrCode, setQrCode] = useState<string | null>(null);
  const [loadingQr, setLoadingQr] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);

  // Novo morador
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [defaultRoom, setDefaultRoom] = useState('ROOM_BEDROOM_MASTER');
  const [isAdmin, setIsAdmin] = useState(false);
  const [canCommand, setCanCommand] = useState(true);
  const [saving, setSaving] = useState(false);
  const [confirmLogoutOpen, setConfirmLogoutOpen] = useState(false);
  const [residentToDelete, setResidentToDelete] = useState<Resident | null>(null);

  const showMsg = (type: 'ok' | 'err', msg: string) => {
    setFeedback({ type, msg });
    setTimeout(() => setFeedback(null), 5000);
  };

  const fetchResidents = useCallback(async () => {
    try {
      const r = await fetch('/api/whatsapp/residents');
      if (r.ok) setResidents(await r.json());
    } catch {}
  }, []);

  const fetchStatus = useCallback(async () => {
    try {
      const r = await fetch('/api/whatsapp/instance/status');
      if (r.ok) {
        const data: InstanceStatus = await r.json();
        setInstStatus(data);
        if (data.status === 'open') setQrCode(null);
      }
    } catch {}
  }, []);

  useEffect(() => {
    fetchResidents();
    fetchStatus();
  }, [fetchResidents, fetchStatus]);

  // Poll status while QR code is visible
  useEffect(() => {
    if (!qrCode) return;
    const id = setInterval(fetchStatus, 4000);
    return () => clearInterval(id);
  }, [qrCode, fetchStatus]);

  const handleGenerateQr = async () => {
    setLoadingQr(true);
    try {
      const r = await fetch('/api/whatsapp/instance/qrcode', { method: 'POST' });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || 'Erro ao gerar QR Code');
      if (data.status === 'open') {
        setQrCode(null);
        showMsg('ok', 'Instância já está conectada!');
      } else if (data.qrcode) {
        setQrCode(data.qrcode);
        showMsg('ok', 'Escaneie o QR Code com o WhatsApp exclusivo do Alfredo.');
      } else {
        showMsg('err', 'QR Code não retornado ainda. Tente novamente em 3 segundos.');
      }
      fetchStatus();
    } catch (e: any) {
      showMsg('err', e.message || 'Falha ao conectar na Evolution API');
    } finally {
      setLoadingQr(false);
    }
  };

  const handleLogout = async () => {
    try {
      await fetch('/api/whatsapp/instance/logout', { method: 'POST' });
      setQrCode(null);
      showMsg('ok', 'Número desconectado. Gere um novo QR Code para parear outro chip.');
      setTimeout(fetchStatus, 1500);
    } catch {
      showMsg('err', 'Erro ao desconectar instância.');
    }
  };

  const handleAddResident = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !phone.trim()) return;
    setSaving(true);
    try {
      const r = await fetch('/api/whatsapp/residents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: name.trim(),
          phone: phone.trim(),
          default_room_id: defaultRoom,
          is_admin: isAdmin,
          can_command: canCommand,
          notify_calendar: true,
          notify_lists: true,
          notify_baby: true,
        }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || 'Erro ao cadastrar morador');
      setName('');
      setPhone('');
      setIsAdmin(false);
      showMsg('ok', `Morador ${data.name} cadastrado!`);
      fetchResidents();
    } catch (err: any) {
      showMsg('err', err.message);
    } finally {
      setSaving(false);
    }
  };

  const handlePatch = async (id: number, patch: Partial<Resident>) => {
    try {
      const r = await fetch(`/api/whatsapp/residents/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (r.ok) fetchResidents();
    } catch {}
  };

  const handleDelete = async (res: Resident) => {
    try {
      await fetch(`/api/whatsapp/residents/${res.id}`, { method: 'DELETE' });
      fetchResidents();
      showMsg('ok', `${res.name} removido.`);
    } catch {}
  };

  const handleTest = async (res: Resident) => {
    try {
      const r = await fetch(`/api/whatsapp/residents/${res.id}/test`, { method: 'POST' });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || 'Erro ao enviar teste');
      showMsg('ok', `Mensagem de teste enviada para ${res.name}!`);
    } catch (err: any) {
      showMsg('err', err.message);
    }
  };

  const isConnected = instStatus?.status === 'open';

  return (
    <div className="space-y-6 pb-28 md:pb-10">
      {feedback && (
        <div
          className={`flex items-center gap-2 rounded-2xl border px-4 py-3 text-sm ${
            feedback.type === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
          }`}
        >
          {feedback.type === 'ok' ? <CheckCircle2 className="h-4 w-4 shrink-0" /> : <AlertCircle className="h-4 w-4 shrink-0" />}
          <span>{feedback.msg}</span>
        </div>
      )}

      {/* Card 1: Instância Exclusiva WhatsApp */}
      <div className="alfredo-card p-4 md:p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/10 bg-emerald-500/15 text-emerald-300">
              <MessageSquare className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-lg font-semibold text-white">
                WhatsApp Exclusivo ({instStatus?.instance || 'alfredo_core'})
              </h3>
              <p className="text-xs text-zinc-400">
                Instância isolada na Evolution API — não interfere no Porttag ou em outros projetos.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`rounded-full px-3 py-1 text-xs font-medium border ${
                isConnected
                  ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                  : 'border-amber-500/40 bg-amber-500/15 text-brass-300'
              }`}
            >
              {isConnected ? '● Conectado' : `○ ${instStatus?.status || 'Verificando...'}`}
            </span>

            <button
              onClick={fetchStatus}
              className="rounded-xl border border-white/10 bg-white/5 p-2 text-zinc-300 hover:bg-white/10"
              title="Atualizar status"
            >
              <RefreshCw className="h-4 w-4" />
            </button>

            {!isConnected ? (
              <button
                onClick={handleGenerateQr}
                disabled={loadingQr}
                className="flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                <QrCode className="h-4 w-4" />
                {loadingQr ? 'Gerando...' : 'Conectar via QR Code'}
              </button>
            ) : (
              <button
                onClick={() => setConfirmLogoutOpen(true)}
                className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
              >
                <LogOut className="h-4 w-4" />
                Trocar Número
              </button>
            )}
          </div>
        </div>

        {isConnected && instStatus?.owner_jid && (
          <div className="mt-4 rounded-2xl border border-white/5 bg-black/20 px-4 py-2.5 text-xs text-zinc-300">
            Número conectado: <span className="font-mono text-emerald-300">{instStatus.owner_jid.split('@')[0]}</span>
            {instStatus.profile_name ? ` (${instStatus.profile_name})` : ''}
          </div>
        )}

        {qrCode && !isConnected && (
          <div className="mt-5 flex flex-col items-center justify-center rounded-2xl border border-white/10 bg-black/30 p-6">
            <img
              src={qrCode.startsWith('data:') ? qrCode : `data:image/png;base64,${qrCode}`}
              alt="QR Code WhatsApp Alfredo"
              className="h-60 w-60 rounded-xl bg-white p-2"
            />
            <p className="mt-3 text-xs text-zinc-400">
              Abra o WhatsApp Business / celular do Alfredo → Aparelhos conectados → Conectar aparelho.
            </p>
          </div>
        )}
      </div>

      {/* Card 2: Novo Morador */}
      <div className="alfredo-card p-4 md:p-5">
        <div className="mb-4 flex items-center gap-2">
          <Plus className="h-5 w-5 text-brass-300" />
          <h3 className="text-base font-semibold text-white">Adicionar Morador</h3>
        </div>

        <form onSubmit={handleAddResident} className="grid grid-cols-1 gap-3 md:grid-cols-4">
          <input
            type="text"
            placeholder="Nome (ex: Natasha, Laura)"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="rounded-xl border border-white/10 bg-black/30 px-3 py-2.5 text-sm text-white placeholder-zinc-500 focus:border-brass-400/50 focus:outline-none"
            required
          />
          <input
            type="text"
            placeholder="WhatsApp (ex: 21999999999)"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            className="rounded-xl border border-white/10 bg-black/30 px-3 py-2.5 text-sm text-white placeholder-zinc-500 focus:border-brass-400/50 focus:outline-none"
            required
          />
          <select
            value={defaultRoom}
            onChange={(e) => setDefaultRoom(e.target.value)}
            className="rounded-xl border border-white/10 bg-zinc-900 px-3 py-2.5 text-sm text-white focus:border-brass-400/50 focus:outline-none"
          >
            {ROOM_OPTIONS.map((r) => (
              <option key={r.id} value={r.id}>{r.label}</option>
            ))}
          </select>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-brass-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-brass-400 disabled:opacity-50"
          >
            {saving ? 'Salvando...' : 'Cadastrar Morador'}
          </button>

          <div className="flex flex-wrap items-center gap-5 pt-1 text-xs text-zinc-300 md:col-span-4">
            <label className="flex cursor-pointer items-center gap-2">
              <input type="checkbox" checked={isAdmin} onChange={(e) => setIsAdmin(e.target.checked)} className="accent-brass-400" />
              <span>Admin (recebe alertas de Healthcheck)</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2">
              <input type="checkbox" checked={canCommand} onChange={(e) => setCanCommand(e.target.checked)} className="accent-brass-400" />
              <span>Pode controlar a casa pelo WhatsApp</span>
            </label>
          </div>
        </form>
      </div>

      {/* Card 3: Lista de Moradores */}
      <div className="alfredo-card p-4 md:p-5">
        <div className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Users className="h-5 w-5 text-brass-300" />
            <h3 className="text-base font-semibold text-white">Moradores Cadastrados ({residents.length})</h3>
          </div>
          <span className="text-xs text-zinc-400">
            Pedidos sem cômodo (ex: &quot;apague a luz&quot;) usam o quarto padrão do morador.
          </span>
        </div>

        <div className="space-y-3">
          {residents.map((res) => (
            <div
              key={res.id}
              className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-black/25 p-4 md:flex-row md:items-center md:justify-between"
            >
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-base font-semibold text-white">{res.name}</span>
                  {res.is_admin && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-brass-400/35 bg-brass-500/15 px-2.5 py-0.5 text-[11px] font-medium text-brass-300">
                      <ShieldCheck className="h-3 w-3" /> Admin
                    </span>
                  )}
                  <span className="font-mono text-xs text-zinc-400">+{res.phone}</span>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <span className="inline-flex items-center gap-1 text-xs text-zinc-400">
                    <Home className="h-3.5 w-3.5" /> Quarto padrão:
                  </span>
                  <select
                    value={res.default_room_id}
                    onChange={(e) => handlePatch(res.id, { default_room_id: e.target.value })}
                    className="rounded-lg border border-white/10 bg-zinc-900 px-2 py-1 text-xs text-zinc-200"
                  >
                    {ROOM_OPTIONS.map((r) => (
                      <option key={r.id} value={r.id}>{r.label}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {(
                  [
                    ['is_admin', 'Admin'],
                    ['can_command', 'Comandos'],
                    ['notify_lists', 'Listas'],
                    ['notify_calendar', 'Agenda'],
                    ['notify_baby', 'Bebê'],
                  ] as const
                ).map(([field, label]) => (
                  <button
                    key={field}
                    onClick={() => handlePatch(res.id, { [field]: !res[field] })}
                    className={`rounded-lg border px-2.5 py-1 text-xs transition ${
                      res[field]
                        ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                        : 'border-white/10 bg-white/5 text-zinc-500'
                    }`}
                  >
                    {label}
                  </button>
                ))}

                <button
                  onClick={() => handleTest(res)}
                  className="ml-1 inline-flex items-center gap-1 rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-xs text-sky-300 hover:bg-sky-500/20"
                  title="Enviar mensagem de teste"
                >
                  <Send className="h-3.5 w-3.5" /> Testar
                </button>

                <button
                  onClick={() => setResidentToDelete(res)}
                  className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-1.5 text-rose-300 hover:bg-rose-500/20"
                  title="Remover morador"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}

          {residents.length === 0 && (
            <p className="py-6 text-center text-sm text-zinc-500">Nenhum morador cadastrado ainda.</p>
          )}
        </div>
      </div>

      <ConfirmModal
        open={confirmLogoutOpen}
        onClose={() => setConfirmLogoutOpen(false)}
        onConfirm={handleLogout}
        title="Desconectar WhatsApp?"
        description="Deseja desconectar o número atual da instância exclusiva do Alfredo?"
        confirmLabel="Desconectar"
      />

      <ConfirmModal
        open={!!residentToDelete}
        onClose={() => setResidentToDelete(null)}
        onConfirm={() => residentToDelete && handleDelete(residentToDelete)}
        title="Remover morador?"
        description={`Remover ${residentToDelete?.name || 'este morador'} da lista de moradores?`}
        confirmLabel="Remover"
      />
    </div>
  );
}
