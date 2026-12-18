import os
import json
import logging
import asyncio
from typing import Optional, Dict, Any
from wakeonlan import send_magic_packet
import requests
from samsungtvws import SamsungTVWS
from samsungtvws.exceptions import ConnectionFailure

logger = logging.getLogger("alfredo.samsung_tv")

# Cache do diagnóstico do SmartThings em nível de módulo.
# Como SamsungTVManager é recriado a cada request, o cache de instância
# (_smartthings_checked) era inútil — sempre começava em False e disparava
# um novo HTTP request ao SmartThings a cada chamada.
# Aqui guardamos o resultado por (PAT, device_id) com TTL de 5 minutos.
import time as _time
_ST_CACHE: dict = {}  # chave: (pat, device_id) → {"ok": bool, "reason": str, "ts": float}
_ST_CACHE_TTL = 300   # 5 minutos

# Cache da entidade media_player.* da TV no Home Assistant (evita listar /api/states a cada request)
_HA_TV_CACHE: dict = {"entity_id": None, "ts": 0.0}
_HA_TV_CACHE_TTL = 300


def clear_smartthings_cache() -> None:
    """Limpa caches de diagnóstico do SmartThings e da entidade HA."""
    _ST_CACHE.clear()
    _HA_TV_CACHE["entity_id"] = None
    _HA_TV_CACHE["ts"] = 0.0


def _broadcast_for_ip(ip: str | None) -> str:
    """Deriva o endereço de broadcast /24 a partir do IP da TV (fallback 255.255.255.255)."""
    if ip:
        parts = ip.strip().split(".")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            return f"{parts[0]}.{parts[1]}.{parts[2]}.255"
    return "255.255.255.255"

# Mapeamento de apps para teclas de atalho do controle Samsung.
# Estas são as teclas dedicadas presentes nos controles remotos
# originais — muito mais confiáveis que launchApp via API para
# TVs Tizen 6.0+ (Crystal UHD, Series 7+).
_APP_SHORTCUTS = {
    "netflix": "KEY_NETFLIX",
    "net flix": "KEY_NETFLIX",
    "youtube": "KEY_YOUTUBE",
    "you tube": "KEY_YOUTUBE",
    "prime video": "KEY_PRIME_VIRTUAL",
    "prime": "KEY_PRIME_VIRTUAL",
    "amazon prime": "KEY_PRIME_VIRTUAL",
    "amazon": "KEY_PRIME_VIRTUAL",
    "spotify": "KEY_SPOTIFY",
    "disney": "KEY_DISNEY_PLUS",
    "disney plus": "KEY_DISNEY_PLUS",
    "disney+": "KEY_DISNEY_PLUS",
}

class SamsungTVManager:
    def __init__(
        self,
        ip: str,
        mac: str = None,
        smartthings_pat: str = None,
        smartthings_device_id: str = None,
        ha_entity_id: str = None,
    ):
        self.ip = (ip or "").strip()
        self.mac = (mac or "").strip() or None
        self.smartthings_pat = (smartthings_pat or "").strip() or None
        self.smartthings_device_id = (smartthings_device_id or "").strip() or None
        self.ha_entity_id = (ha_entity_id or "").strip() or None
        
        # Token storage for samsungtvws (saved locally to avoid prompting TV on every connection)
        self.token_file = os.path.join(os.getcwd(), "tmp", f"samsung_tv_token_{self.ip.replace('.', '_')}.txt")
        # Ensure tmp dir exists
        os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
        # Timeout de 15s para dar tempo de o usuário apertar "Permitir" na TV no primeiro acesso
        self.tv = SamsungTVWS(host=self.ip, port=8002, token_file=self.token_file, timeout=15)

    def _get_ha_manager(self):
        """Retorna HomeAssistantManager se configurado no ambiente, senão None."""
        try:
            from core.services.home_assistant import HomeAssistantManager
            ha = HomeAssistantManager()
            if ha.is_configured():
                return ha
        except Exception:
            pass
        return None

    async def _resolve_ha_media_player(self) -> Optional[str]:
        """Resolve a entidade media_player.* da TV Samsung no Home Assistant.

        IMPORTANTE: usa APENAS entidade explicitamente configurada (self.ha_entity_id
        ou variável de ambiente HOME_ASSISTANT_TV_ENTITY). Nunca faz auto-descoberta
        genérica de media_player.*, pois TVs Samsung expõem uma entidade Google Cast
        (pychromecast:8009) cujo turn_on abre o app 'Home Assistant Cast' na tela
        e cujo turn_off não desliga a TV.
        """
        if self.ha_entity_id:
            return self.ha_entity_id

        env_entity = os.getenv("HOME_ASSISTANT_TV_ENTITY", "").strip()
        if env_entity:
            return env_entity

        return None

    async def _resolve_ha_remote(self) -> Optional[str]:
        """Resolve a entidade remote.* correspondente à TV Samsung no Home Assistant."""
        env_remote = os.getenv("HOME_ASSISTANT_TV_REMOTE_ENTITY", "").strip()
        if env_remote:
            return env_remote
        media_entity = await self._resolve_ha_media_player()
        if media_entity and media_entity.startswith("media_player."):
            return "remote." + media_entity[len("media_player."):]
        return None

    async def send_ha_key(self, key: str) -> bool:
        """Envia uma tecla via remote.send_command do Home Assistant (conexão WS persistente),
        com fallback para WebSocket local samsungtvws."""
        ha = self._get_ha_manager()
        remote_entity = await self._resolve_ha_remote()
        if ha and remote_entity:
            try:
                await asyncio.to_thread(ha.send_remote_command, remote_entity, key)
                return True
            except Exception as e:
                logger.warning(f"Falha ao enviar {key} via HA ({remote_entity}): {e}")
        res = await self.send_key(key)
        return res is not self._LOCAL_FAIL

    async def play_channel(self, channel: str) -> bool:
        """Sintoniza um canal de TV via media_player.play_media (channel) no Home Assistant,
        com fallback para teclas numéricas locais."""
        ch = str(channel).strip()
        if await self._ha_call("media_player_play_channel", ch):
            logger.info(f"Canal '{ch}' sintonizado via Home Assistant.")
            return True
        for digit in ch:
            if digit.isdigit():
                await self.send_key(f"KEY_{digit}")
        await asyncio.sleep(0.4)
        res = await self.send_key("KEY_ENTER")
        return res is not self._LOCAL_FAIL

    async def switch_to_live_tv_channel(self, channel: str = "4") -> bool:
        """Sai de qualquer app (Netflix/YouTube/etc.), entra no sintonizador TV ao vivo
        e sintoniza o canal informado (ex: '4' para Globo 04.1).

        Sequência validada na Samsung UN50U8600FGXZD (Tizen One UI 2025):
          KEY_HOME (1.5s) -> KEY_CH_LIST (2.5s) -> KEY_RETURN (0.8s) -> play_media(channel)
        """
        logger.info("Mudando TV %s para TV ao vivo (canal %s)", self.ip, channel)
        await self.send_ha_key("KEY_HOME")
        await asyncio.sleep(1.5)
        await self.send_ha_key("KEY_CH_LIST")
        await asyncio.sleep(2.5)
        await self.send_ha_key("KEY_RETURN")
        await asyncio.sleep(0.8)
        return await self.play_channel(str(channel))

    async def _ha_call(self, method_name: str, *args, **kwargs) -> bool:
        """Executa uma operação na entidade media_player.* da TV via Home Assistant."""
        ha = self._get_ha_manager()
        if not ha:
            return False
        entity_id = await self._resolve_ha_media_player()
        if not entity_id:
            return False
        try:
            method = getattr(ha, method_name)
            await asyncio.to_thread(method, entity_id, *args, **kwargs)
            return True
        except Exception as e:
            logger.warning(f"Falha no controle da TV via Home Assistant ({method_name} em {entity_id}): {e}")
            return False

    async def select_source(self, source: str) -> bool:
        """Seleciona a fonte/entrada da TV (ex: 'TV', 'HDMI') via Home Assistant."""
        if await self._ha_call("media_player_select_source", source):
            logger.info(f"Fonte '{source}' selecionada via Home Assistant.")
            return True
        return False

    def _send_wol(self) -> bool:
        """Envia Wake-on-LAN (Magic Packet) para o MAC da TV em broadcast e unicast (portas 9 e 7)."""
        if not self.mac:
            return False
        broadcast = _broadcast_for_ip(self.ip)
        targets = [broadcast, "255.255.255.255"]
        if self.ip:
            targets.append(self.ip)
        for dest in targets:
            for port in (9, 7):
                try:
                    send_magic_packet(self.mac, ip_address=dest, port=port)
                except Exception:
                    pass
        logger.info(f"Magic packet (WOL) enviado para {self.mac} (broadcast {broadcast}).")
        return True

    async def power_on(self):
        """Liga a TV priorizando controle 100% local e permanente (sem depender de PAT 24h):

        1. Home Assistant (media_player.turn_on) — se HOME_ASSISTANT_TV_ENTITY explícito.
           Se a TV permanecer em 'standby'/'off' após turn_on, reforça com Wake-on-LAN (WOL),
           KEY_POWER e cena IR opcional (HOME_ASSISTANT_TV_POWER_SCENE).
        2. SmartThings (switch.on) — se PAT válido.
        3. Rede local (porta 8001/8002 + WOL).
        """
        ir_power_scene = os.getenv("HOME_ASSISTANT_TV_POWER_SCENE", "").strip()
        if ir_power_scene:
            # Verifica primeiro se a TV já está ligada (evita toggle IR desligar uma TV ligada)
            local_info = await self._run_local_command(self.tv.rest_device_info)
            if isinstance(local_info, dict) and local_info is not self._LOCAL_FAIL:
                pstate = str(local_info.get("device", {}).get("PowerState", "")).lower()
                if pstate == "on":
                    logger.info(f"TV {self.ip} já está ligada (PowerState=on); ignorando cena IR {ir_power_scene}.")
                    return True
            ha = self._get_ha_manager()
            if ha:
                logger.info(f"Ligando TV {self.ip} instantaneamente via cena IR {ir_power_scene}.")
                try:
                    await asyncio.to_thread(ha.turn_on, ir_power_scene)
                    return True
                except Exception as e:
                    logger.warning(f"Falha ao acionar cena IR {ir_power_scene}: {e}")

        if await self._ha_call("turn_on"):
            logger.info("Sinal Power On enviado via Home Assistant (media_player.turn_on).")
            local_info = await self._run_local_command(self.tv.rest_device_info)
            if isinstance(local_info, dict) and local_info is not self._LOCAL_FAIL:
                pstate = str(local_info.get("device", {}).get("PowerState", "")).lower()
            else:
                pstate = "offline"

            if pstate in ("standby", "off", "offline"):
                await asyncio.sleep(1.0)
                recheck = await self._run_local_command(self.tv.rest_device_info)
                if isinstance(recheck, dict) and recheck is not self._LOCAL_FAIL:
                    pstate2 = str(recheck.get("device", {}).get("PowerState", "")).lower()
                else:
                    pstate2 = "offline"

                if pstate2 in ("standby", "off", "offline"):
                    # HA media_player.turn_on nem sempre envia WOL na LAN do host; reforça com WOL direto
                    if self._send_wol():
                        await asyncio.sleep(2.5)
                        recheck_wol = await self._run_local_command(self.tv.rest_device_info)
                        if isinstance(recheck_wol, dict) and recheck_wol is not self._LOCAL_FAIL:
                            pstate2 = str(recheck_wol.get("device", {}).get("PowerState", "")).lower()
                        else:
                            pstate2 = "offline"

                if pstate2 in ("standby", "off", "offline"):
                    logger.warning(
                        f"TV {self.ip} permaneceu em '{pstate2}' após HA turn_on e WOL. "
                        "Verifique 'Ligar com celular / Controle remoto IP' na TV ou configure HOME_ASSISTANT_TV_POWER_SCENE."
                    )
                    return False
            return True

        if await self._ensure_smartthings():
            try:
                url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}/commands"
                headers = {"Authorization": f"Bearer {self.smartthings_pat}"}
                payload = {"commands": [{"component": "main", "capability": "switch", "command": "on"}]}
                response = await asyncio.to_thread(requests.post, url, headers=headers, json=payload, timeout=5)
                if response.status_code == 200:
                    logger.info("Sinal Power On enviado via SmartThings.")
                    return True
                logger.warning(f"SmartThings Power On respondeu HTTP {response.status_code}: {response.text[:200]}")
            except Exception as e:
                logger.error(f"Erro no Power On via SmartThings: {e}")

        # Estratégia local direta (porta 8001 + WebSocket 8002 + WOL)
        local_info = await self._run_local_command(self.tv.rest_device_info)
        if isinstance(local_info, dict) and local_info is not self._LOCAL_FAIL:
            pstate = str(local_info.get("device", {}).get("PowerState", "")).lower()
            if pstate == "on":
                logger.info(f"TV {self.ip} já está ligada (PowerState=on); ignorando KEY_POWER.")
                return True
            if pstate in ("standby", "off", ""):
                logger.info(f"TV {self.ip} em PowerState='{pstate or 'unknown'}' — enviando KEY_POWER via WebSocket 8002.")
                res = await self._run_local_command(self.tv.send_key, "KEY_POWER")
                if res is not self._LOCAL_FAIL:
                    return True

        if self._send_wol():
            await asyncio.sleep(2.0)
            after_wol = await self._run_local_command(self.tv.rest_device_info)
            if isinstance(after_wol, dict) and after_wol is not self._LOCAL_FAIL:
                pstate_after = str(after_wol.get("device", {}).get("PowerState", "")).lower()
                if pstate_after in ("standby", "off"):
                    logger.info(f"TV {self.ip} acordou em '{pstate_after}' após WOL — enviando KEY_POWER.")
                    await self._run_local_command(self.tv.send_key, "KEY_POWER")
            return True

        return False

    async def diagnose_smartthings(self) -> Dict[str, Any]:
        """Valida se o PAT e o device_id funcionam antes de tentar comandos.

        Retorna um diagnóstico estruturado para diferenciar:
        - PAT inválido/expirado
        - device_id inexistente/inacessível
        - device acessível, mas sem as capabilities esperadas
        """
        if not self.smartthings_pat or not self.smartthings_device_id:
            return {
                "configured": False,
                "ok": False,
                "reason": "missing_credentials",
                "message": "SmartThings PAT ou device_id não configurado."
            }

        url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}"
        headers = {"Authorization": f"Bearer {self.smartthings_pat}"}

        try:
            response = await asyncio.to_thread(requests.get, url, headers=headers, timeout=5)
        except Exception as e:
            return {
                "configured": True,
                "ok": False,
                "reason": "request_error",
                "message": f"Falha ao consultar SmartThings: {e}"
            }

        if response.status_code == 401:
            return {
                "configured": True,
                "ok": False,
                "reason": "unauthorized",
                "message": "PAT do SmartThings inválido, expirado ou sem permissão para esta conta."
            }

        if response.status_code == 404:
            return {
                "configured": True,
                "ok": False,
                "reason": "device_not_found",
                "message": "Device ID não encontrado ou sem acesso a esse dispositivo no SmartThings."
            }

        if response.status_code != 200:
            return {
                "configured": True,
                "ok": False,
                "reason": "unexpected_status",
                "status_code": response.status_code,
                "message": f"SmartThings respondeu HTTP {response.status_code} ao consultar o device."
            }

        data = {}
        try:
            data = response.json() or {}
        except Exception:
            data = {}

        capabilities = []
        try:
            for component in data.get("components", []):
                for cap in component.get("capabilities", []):
                    cap_id = cap.get("id")
                    if cap_id:
                        capabilities.append(cap_id)
        except Exception:
            capabilities = []

        supports_switch = "switch" in capabilities
        supports_mute = "audioMute" in capabilities
        supports_volume = "audioVolume" in capabilities
        has_launchapp = any(
            "launchapp" in c.lower() or "launch" in c.lower()
            for c in capabilities
        )

        # Loga todas as capabilities disponíveis para diagnóstico de abertura de apps
        logger.info(
            "SmartThings capabilities disponíveis na TV: %s", capabilities
        )

        return {
            "configured": True,
            "ok": supports_switch and (supports_mute or supports_volume),
            "reason": "ok" if (supports_switch and (supports_mute or supports_volume)) else "missing_capabilities",
            "device": {
                "id": data.get("deviceId") or self.smartthings_device_id,
                "label": data.get("label"),
                "name": data.get("name"),
                "manufacturer": data.get("manufacturerName"),
            },
            "capabilities": {
                "switch": supports_switch,
                "audioMute": supports_mute,
                "audioVolume": supports_volume,
                "launchapp": has_launchapp,
                "all": capabilities,
            },
            "message": (
                "SmartThings OK."
                if supports_switch and (supports_mute or supports_volume)
                else "Device acessível, mas não expõe capabilities esperadas para controle confiável da TV."
            )
        }

    async def _ensure_smartthings(self) -> bool:
        """Verifica SmartThings com cache de módulo (TTL=5min) para evitar
        um HTTP request a cada chamada de mute/volume/power."""
        cache_key = (self.smartthings_pat, self.smartthings_device_id)
        cached = _ST_CACHE.get(cache_key)
        if cached and (_time.monotonic() - cached["ts"]) < _ST_CACHE_TTL:
            return cached["ok"]

        diag = await self.diagnose_smartthings()
        ok = bool(diag.get("ok"))
        reason = diag.get("reason")
        _ST_CACHE[cache_key] = {"ok": ok, "reason": reason, "ts": _time.monotonic()}

        if not ok:
            logger.warning(
                "SmartThings indisponível para a TV %s (%s): %s",
                self.ip,
                reason,
                diag.get("message"),
            )

        return ok

    async def power_off(self):
        """Desliga a TV via Home Assistant (Nível 1 local), SmartThings (Nível 2) ou controle remoto (Nível 3)."""
        if await self._ha_call("turn_off"):
            logger.info("Sinal Power Off enviado via Home Assistant (media_player.turn_off).")
            return True

        if await self._ensure_smartthings():
            try:
                url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}/commands"
                headers = {"Authorization": f"Bearer {self.smartthings_pat}"}
                payload = {"commands": [{"component": "main", "capability": "switch", "command": "off"}]}
                response = await asyncio.to_thread(requests.post, url, headers=headers, json=payload, timeout=5)
                if response.status_code == 200:
                    logger.info("Sinal Power Off enviado via SmartThings.")
                    return True
                logger.warning(f"SmartThings Power Off respondeu HTTP {response.status_code}: {response.text[:200]}")
            except Exception as e:
                logger.error(f"Erro no Power Off via SmartThings: {e}")

        local_info = await self._run_local_command(self.tv.rest_device_info)
        if isinstance(local_info, dict) and local_info is not self._LOCAL_FAIL:
            pstate = str(local_info.get("device", {}).get("PowerState", "")).lower()
            if pstate in ("standby", "off"):
                logger.info(f"TV {self.ip} já está em PowerState='{pstate}'; ignorando KEY_POWER para não religar.")
                return True

        logger.info("Enviando KEY_POWER para desligar a TV via rede local.")
        res = await self._run_local_command(self.tv.send_key, "KEY_POWER")
        return res is not self._LOCAL_FAIL

    # Sentinel: retornado por _run_local_command quando a conexão falha
    _LOCAL_FAIL = object()

    async def _run_local_command(self, func, *args, **kwargs):
        """Executa um comando local tratando exceções de conexão.
        Retorna o resultado de func() ou _LOCAL_FAIL em caso de falha."""
        try:
            return await asyncio.to_thread(func, *args, **kwargs)
        except ConnectionFailure:
            logger.warning(f"Falha de conexão com a TV no IP {self.ip}. TV pode estar desligada ou rede inacessível.")
            return self._LOCAL_FAIL
        except Exception as e:
            logger.error(f"Erro inesperado ao conectar com a TV: {e}")
            return self._LOCAL_FAIL

    async def set_mute(self, mute: bool, allow_toggle_fallback: bool = True):
        """Define o estado de mudo da TV de forma ABSOLUTA (não alterna).

        BUG CORRIGIDO: a versão anterior sempre enviava KEY_MUTE, que é um
        botão de ALTERNÂNCIA no controle remoto Samsung — o parâmetro `mute`
        era, na prática, ignorado. Como o satélite dispara auto-mute/unmute
        em toda wake word (ver satellite_server/main.py), cada comando de voz
        gerava 2-3 toggles fora de sincronia, deixando o estado do som
        praticamente aleatório.

        Agora priorizamos o SmartThings (capability 'audioMute'), que aceita
        comandos absolutos 'mute' / 'unmute'. Só caímos no botão local
        (KEY_MUTE, toggle) se o SmartThings não estiver configurado ou falhar
        — nesse caso não há garantia de que o resultado final seja o pedido.
        """
        if not allow_toggle_fallback:
            # Em modo auto-mute (ducking), se o HA já indica que a TV está desligada,
            # aborta imediatamente (~5ms) em vez de esperar timeout de 5s no volume_mute.
            ha = self._get_ha_manager()
            entity_id = await self._resolve_ha_media_player()
            if ha and entity_id:
                try:
                    st = await asyncio.to_thread(ha.get_state, entity_id)
                    if isinstance(st, dict) and str(st.get("state", "")).lower() in ("off", "unavailable", "unknown"):
                        logger.info(f"TV {entity_id} está '{st.get('state')}' no HA — ignorando auto-mute={mute}.")
                        return False
                except Exception:
                    pass

        if await self._ha_call("media_player_mute", mute):
            logger.info(f"Mute={mute} definido via Home Assistant (comando absoluto, sem toggle).")
            return True

        if await self._ensure_smartthings():
            try:
                url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}/commands"
                headers = {"Authorization": f"Bearer {self.smartthings_pat}"}
                command = "mute" if mute else "unmute"
                payload = {"commands": [{"component": "main", "capability": "audioMute", "command": command}]}
                response = await asyncio.to_thread(requests.post, url, headers=headers, json=payload, timeout=5)
                if response.status_code == 200:
                    logger.info(f"Mute={mute} definido via SmartThings (comando absoluto, sem toggle).")
                    return True
                logger.warning(f"SmartThings respondeu {response.status_code} ao tentar mute={mute}.")
            except Exception as e:
                logger.error(f"Erro ao definir mute via SmartThings: {e}")

        if not allow_toggle_fallback:
            logger.info(
                f"Ignorando auto-mute={mute} (SmartThings e Home Assistant indisponíveis; KEY_MUTE toggle bloqueado para evitar loop na TV)."
            )
            return False

        logger.error(
            f"\n"
            f"{'='*60}\n"
            f"⚠️  FALLBACK CRÍTICO: SmartThings indisponível para comando mute={mute}\n"
            f"{'='*60}\n"
            f"Motivo: SmartThings PAT inválido/expirado ou device_id incorreto.\n"
            f"Usando KEY_MUTE local (TOGGLE) — o resultado pode ser o OPOSTO do pedido,\n"
            f"já que KEY_MUTE alterna o estado atual em vez de defini-lo absolutamente.\n"
            f"Para corrigir: verifique as credenciais do SmartThings no Dashboard.\n"
            f"{'='*60}"
        )
        return await self._run_local_command(self.tv.send_key, "KEY_MUTE")

    async def set_volume(self, volume: int):
        """Ajusta o volume da TV.

        Estratégia:
          Apenas SmartThings (comando absoluto 'setVolume').
          **Não há fallback local** — o satélite já trata "volume no X"
          offline via _handle_volume, que usa KEY_VOLDOWN/VOLUP sem
          bottom-out (evita conflito com o ducking do OWW).

        Se o SmartThings falhar, o servidor retorna False (a LLM pode
        informar que não foi possível ajustar o volume).
        """
        if await self._ha_call("media_player_set_volume", volume):
            logger.info(f"Volume setado para {volume} via Home Assistant.")
            return True

        if await self._ensure_smartthings():
            try:
                url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}/commands"
                headers = {"Authorization": f"Bearer {self.smartthings_pat}"}
                payload = {"commands": [{"component": "main", "capability": "audioVolume", "command": "setVolume", "arguments": [volume]}]}
                await asyncio.to_thread(requests.post, url, headers=headers, json=payload, timeout=5)
                logger.info(f"Volume setado para {volume} via SmartThings.")
                return True
            except Exception as e:
                logger.error(f"Erro ao setar volume via SmartThings: {e}")

        logger.warning(f"Volume {volume}: Home Assistant e SmartThings falharam. "
                       "O satélite deve tratar este comando offline.")
        return False

    async def send_key(self, key: str, times: int = 1, key_press_delay: float | None = None):
        """Envia um botão do controle remoto, opcionalmente múltiplas vezes.

        Args:
            key: Código da tecla (ex: KEY_VOLDOWN, KEY_MUTE).
            times: Número de repetições da tecla.
            key_press_delay: Atraso entre cada pressão (None = usa o default
                             da biblioteca samsungtvws, que é 1s).
        """
        logger.info(f"Enviando tecla {key} para a TV {self.ip} (vezes={times})")
        return await self._run_local_command(self.tv.send_key, key, times=times, key_press_delay=key_press_delay)
        
    async def _st_command(self, capability: str, command: str, arguments: list) -> bool:
        """Envia um comando SmartThings e retorna True se HTTP 200."""
        if not await self._ensure_smartthings():
            return False
        url = f"https://api.smartthings.com/v1/devices/{self.smartthings_device_id}/commands"
        headers = {"Authorization": f"Bearer {self.smartthings_pat}"}
        payload = {
            "commands": [{
                "component": "main",
                "capability": capability,
                "command": command,
                "arguments": arguments,
            }]
        }
        try:
            r = await asyncio.to_thread(
                requests.post, url, headers=headers, json=payload, timeout=5
            )
            return r.status_code == 200
        except Exception:
            return False

    async def launch_native_app(self, app_id: str) -> bool:
        """Inicia um app nativo do Tizen (ex: 'org.tizen.tv-viewer' para TV ao vivo/antena)
        via WebSocket 8002 usando NATIVE_LAUNCH (e fallback DEEP_LINK)."""
        logger.info("Iniciando app nativo Tizen %s na TV %s", app_id, self.ip)
        r1 = await self._run_local_command(self.tv.run_app, app_id, "NATIVE_LAUNCH")
        if r1 is not self._LOCAL_FAIL:
            return True
        r2 = await self._run_local_command(self.tv.run_app, app_id, "DEEP_LINK")
        return r2 is not self._LOCAL_FAIL

    async def open_app(self, app_id: str, app_name: str = ""):
        """Abre um aplicativo na TV — tenta múltiplas estratégias em ordem.

        Cada estratégia retorna imediatamente se bem-sucedida, exceto custom.launchapp
        que pode dar falso positivo.

        Estratégias (em ordem de prioridade):
          1. Tecla de atalho Samsung (KEY_NETFLIX, KEY_YOUTUBE etc.)
          2. run_app DEEP_LINK via WebSocket local
          3. run_app NATIVE_LAUNCH via WebSocket local
          4. SmartThings custom.launchapp — fallback genérico (ID do app)
        """
        name = app_name.lower() if app_name else ""
        app_ids = [aid.strip() for aid in app_id.split(",") if aid.strip()]
        logger.info("Abrindo app ids=%s name=%s na TV %s", app_ids, name or "?", self.ip)

        # 1. REST API (Porta 8001) - Mais confiável para apps com ID
        # Se a REST API retornar True, o app com certeza abriu (ou não retornaria True).
        # Retornamos cedo para evitar bombardear a TV com requisições redundantes.
        for aid in app_ids:
            result = await self._run_local_command(self.tv.rest_app_run, aid)
            # Se for True, ou um dicionário indicando sucesso
            if result is True or (isinstance(result, dict) and str(result.get("status", "")).startswith("2")):
                logger.info("App %s: REST API rest_app_run executado com sucesso.", aid)
                return True

        logger.warning("REST API falhou/indisponível. Iniciando Fallback (Shotgun)...")
        any_success = False

        # 2. SmartThings custom.launchapp
        for aid in app_ids:
            for args in ([aid], [{"appId": aid, "metaData": {}}]):
                ok = await self._st_command("custom.launchapp", "launchApp", args)
                if ok:
                    logger.info("App %s: SmartThings custom.launchapp aceitou (args=%s).", aid, args)
                    any_success = True

        # 3. WebSocket run_app (Porta 8002) - DEEP_LINK e NATIVE_LAUNCH
        for aid in app_ids:
            r1 = await self._run_local_command(self.tv.run_app, aid, "DEEP_LINK")
            r2 = await self._run_local_command(self.tv.run_app, aid, "NATIVE_LAUNCH")
            if r1 is not self._LOCAL_FAIL or r2 is not self._LOCAL_FAIL:
                logger.info("App %s: WebSocket run_app enviado.", aid)
                any_success = True

        # 4. Tecla de Atalho (KEY_NETFLIX, etc.)
        shortcut_key = _APP_SHORTCUTS.get(name) if name else None
        if shortcut_key:
            result = await self._run_local_command(self.tv.send_key, shortcut_key)
            if result is not self._LOCAL_FAIL:
                logger.info("App %s: tecla de atalho %s enviada.", app_ids, shortcut_key)
                any_success = True

        # 5. SmartThings samsungvd.mediaInputSource (nome do app, ex: 'claro')
        # Algumas TVs mais recentes aceitam abrir o app passando o nome como input source
        if not any_success and name:
            for title in [name, name.title(), name.upper()]:
                ok = await self._st_command("samsungvd.mediaInputSource", "setInputSource", [title])
                if ok:
                    logger.info("App %s: samsungvd.mediaInputSource='%s' aceito.", app_id, title)
                    any_success = True
                    break

        if any_success:
            return True

        logger.error("Todas as estratégias falharam fatalmente para abrir app %s (id=%s).", name, app_ids)
        return False

    async def get_status(self):
        """Verifica o status atual da TV e informações de rede.

        Cruza o retorno local (porta 8001) com o estado do Home Assistant
        (media_player.*), pois modelos Samsung Crystal UHD em standby podem
        continuar reportando PowerState='on' na porta 8001 mesmo com a tela
        desligada.
        """
        info = await self._run_local_command(self.tv.rest_device_info)
        result = info if isinstance(info, dict) and info is not self._LOCAL_FAIL else {"status": "offline"}

        ha = self._get_ha_manager()
        if ha:
            entity_id = await self._resolve_ha_media_player()
            if entity_id:
                ha_st = await asyncio.to_thread(ha.get_state, entity_id)
                if isinstance(ha_st, dict) and ha_st.get("state"):
                    ha_state = str(ha_st.get("state")).lower()
                    result["ha_entity_id"] = entity_id
                    result["ha_state"] = ha_state
                    if ha_state == "off":
                        device_block = dict(result.get("device") or {})
                        device_block["PowerState"] = "off"
                        result["device"] = device_block
        return result

    async def get_app_list(self):
        """Obtém a lista de aplicativos instalados na TV (com seus IDs)."""
        return await self._run_local_command(self.tv.app_list)
