"""
Gerenciador de integração com Home Assistant.
Segue o mesmo padrão de SamsungTVManager em core/services/samsung_tv.py:
chamadas REST síncronas encapsuladas em métodos nomeados, com timeout curto (5s).
As credenciais (URL + token) vêm de variáveis de ambiente (HOME_ASSISTANT_URL,
HOME_ASSISTANT_TOKEN), carregadas via config/.env.

Uso típico:
    ha = HomeAssistantManager()
    ha.turn_on("light.luz_sala_1")
    ha.set_brightness("light.luz_sala_1", 80)
    ha.turn_off("fan.ventilador_quarto")
"""
import os
import logging
import requests

logger = logging.getLogger("alfredo.home_assistant")

# Carregados uma vez no módulo — podem ser sobrescritos via setter ou .env
_HOME_ASSISTANT_URL = os.getenv("HOME_ASSISTANT_URL", "").rstrip("/")
_HOME_ASSISTANT_TOKEN = os.getenv("HOME_ASSISTANT_TOKEN", "")


class HomeAssistantManager:
    """Gerencia chamadas REST à API do Home Assistant.

    As credenciais (url + token) são lidas de variáveis de ambiente na primeira
    importação do módulo, mas podem ser injetadas via construtor para testes ou
    override programático.
    """

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
    ):
        env_url = os.getenv("HOME_ASSISTANT_URL", "").rstrip("/")
        env_token = os.getenv("HOME_ASSISTANT_TOKEN", "")
        self.base_url = (base_url or _HOME_ASSISTANT_URL or env_url).rstrip("/")
        self.token = token or _HOME_ASSISTANT_TOKEN or env_token
        self._headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if not self.base_url:
            logger.warning(
                "HOME_ASSISTANT_URL não configurada. As chamadas REST falharão."
            )
        if not self.token:
            logger.warning(
                "HOME_ASSISTANT_TOKEN não configurado. As chamadas REST falharão."
            )

    # ── helpers internos ──────────────────────────────────────────────

    def _request(
        self,
        method: str,
        path: str,
        json_body: dict | None = None,
        timeout: float | None = None,
    ):
        """Executa uma requisição REST síncrona.
        POST em /api/services/ usa timeout de 10s (cenas Tuya Cloud/IR podem levar 5-7s no ACK);
        consultas GET mantêm timeout curto de 5s."""
        url = f"{self.base_url}{path}"
        eff_timeout = timeout
        if eff_timeout is None:
            eff_timeout = 10 if (method.upper() == "POST" and "/api/services/" in path) else 5
        try:
            resp = requests.request(
                method=method,
                url=url,
                headers=self._headers,
                json=json_body,
                timeout=eff_timeout,
            )
            resp.raise_for_status()
            return resp.json() if resp.text else {}
        except requests.Timeout:
            logger.error(f"Timeout ({eff_timeout}s) ao acessar Home Assistant: {method} {path}")
            raise
        except requests.RequestException as e:
            logger.error(f"Erro na requisição Home Assistant ({method} {path}): {e}")
            raise

    def _call_service(self, domain: str, service: str, entity_id: str, **extra):
        """Invoca um serviço do Home Assistant via
        POST /api/services/<domain>/<service>."""
        body = {"entity_id": entity_id, **extra}
        return self._request("POST", f"/api/services/{domain}/{service}", json_body=body)

    def _get_state(self, entity_id: str) -> dict | None:
        """Obtém o estado atual de uma entidade via
        GET /api/states/<entity_id>."""
        try:
            return self._request("GET", f"/api/states/{entity_id}")
        except requests.RequestException:
            return None

    # ── ações públicas ────────────────────────────────────────────────

    def turn_on(self, entity_id: str, brightness: int | None = None):
        """Liga um dispositivo. Opcionalmente define brightness (0-255) para luzes."""
        domain = entity_id.split(".")[0]
        kwargs = {}
        if brightness is not None and domain == "light":
            kwargs["brightness"] = max(0, min(255, brightness))
        logger.info(f"Ligando {entity_id} (brightness={kwargs.get('brightness')})")
        return self._call_service(domain, "turn_on", entity_id, **kwargs)

    def turn_off(self, entity_id: str):
        """Desliga um dispositivo."""
        domain = entity_id.split(".")[0]
        logger.info(f"Desligando {entity_id}")
        return self._call_service(domain, "turn_off", entity_id)

    def toggle(self, entity_id: str):
        """Alterna o estado de um dispositivo (liga se desligado, vice-versa)."""
        domain = entity_id.split(".")[0]
        logger.info(f"Alternando {entity_id}")
        return self._call_service(domain, "toggle", entity_id)

    def set_brightness(self, entity_id: str, brightness: int):
        """Define o brilho de uma luz (0-255). Se 0, desliga a luz."""
        domain = entity_id.split(".")[0]
        b = max(0, min(255, int(brightness)))
        logger.info(f"Definindo brilho de {entity_id} para {b}")
        if domain == "light":
            if b == 0:
                return self._call_service(domain, "turn_off", entity_id)
            return self._call_service(domain, "turn_on", entity_id, brightness=b)
        raise ValueError(f"set_brightness não suportado para domínio '{domain}'")

    def set_speed(self, entity_id: str, speed: str):
        """Define a velocidade de um ventilador. Valores comuns:
        'off', 'low', 'medium', 'high'."""
        domain = entity_id.split(".")[0]
        logger.info(f"Definindo velocidade de {entity_id} para '{speed}'")
        if domain == "fan":
            return self._call_service(domain, "set_speed", entity_id, speed=speed)
        raise ValueError(f"set_speed não suportado para domínio '{domain}'")

    def set_color(self, entity_id: str, rgb_color: list[int], brightness: int | None = None):
        """Define a cor (RGB) de uma lâmpada inteligente, opcionalmente com brilho (1-255)."""
        domain = entity_id.split(".")[0]
        if domain != "light":
            raise ValueError(f"set_color suportado apenas para 'light', recebido '{domain}'")
        kwargs: dict = {"rgb_color": rgb_color}
        if brightness is not None:
            b = max(0, min(255, int(brightness)))
            if b == 0:
                return self._call_service(domain, "turn_off", entity_id)
            kwargs["brightness"] = b
        logger.info(f"Definindo cor de {entity_id} para RGB {rgb_color} (brightness={kwargs.get('brightness')})")
        return self._call_service(domain, "turn_on", entity_id, **kwargs)

    def set_color_temp(self, entity_id: str, kelvin: int, brightness: int | None = None):
        """Define a temperatura de cor de uma lâmpada inteligente (Kelvin), opcionalmente com brilho (1-255)."""
        domain = entity_id.split(".")[0]
        if domain != "light":
            raise ValueError(f"set_color_temp suportado apenas para 'light', recebido '{domain}'")
        kwargs: dict = {"color_temp_kelvin": int(kelvin)}
        if brightness is not None:
            b = max(0, min(255, int(brightness)))
            if b == 0:
                return self._call_service(domain, "turn_off", entity_id)
            kwargs["brightness"] = b
        logger.info(f"Definindo temperatura de {entity_id} para {kelvin}K (brightness={kwargs.get('brightness')})")
        return self._call_service(domain, "turn_on", entity_id, **kwargs)

    def activate_scene(self, entity_id: str):
        """Ativa uma cena do Home Assistant (scene.*).

        Usada para os comandos RF/IR da casa (ex: "scene.luz_sala") — ações
        instantâneas que o HA executa localmente no hub CozyLife/Tuya, sem
        depender de internet. Diferente de turn_on (que exige entidade light
        existente), a cena apenas dispara a automação gravada no hub.
        """
        domain = entity_id.split(".")[0]
        if domain != "scene":
            raise ValueError(f"activate_scene espera entity_id scene.* (recebeu '{entity_id}')")
        logger.info(f"Ativando cena {entity_id}")
        return self._call_service("scene", "turn_on", entity_id)

    def media_player_mute(self, entity_id: str, is_muted: bool):
        """Define o estado de mudo absoluto de um media_player no Home Assistant."""
        logger.info(f"Definindo mute={is_muted} em {entity_id} via Home Assistant")
        return self._call_service(
            "media_player",
            "volume_mute",
            entity_id,
            is_volume_muted=bool(is_muted),
        )

    def media_player_set_volume(self, entity_id: str, volume_pct: int):
        """Define o volume absoluto (0-100) de um media_player no Home Assistant."""
        pct = max(0, min(100, int(volume_pct)))
        level = round(pct / 100.0, 2)
        logger.info(f"Definindo volume={pct}% ({level}) em {entity_id} via Home Assistant")
        return self._call_service(
            "media_player",
            "volume_set",
            entity_id,
            volume_level=level,
        )

    def media_player_select_source(self, entity_id: str, source: str):
        """Seleciona uma fonte/app em um media_player no Home Assistant."""
        logger.info(f"Selecionando source='{source}' em {entity_id} via Home Assistant")
        return self._call_service(
            "media_player",
            "select_source",
            entity_id,
            source=source,
        )

    def send_remote_command(self, entity_id: str, command: str) -> bool:
        """Envia um comando de controle remoto (ex: KEY_HOME, KEY_CH_LIST) via remote.send_command."""
        logger.info(f"Enviando comando remoto '{command}' para {entity_id} via Home Assistant")
        return self._call_service(
            "remote",
            "send_command",
            entity_id,
            command=command,
        )

    def media_player_play_channel(self, entity_id: str, channel: str) -> bool:
        """Sintoniza um canal de TV via media_player.play_media (media_content_type='channel')."""
        logger.info(f"Sintonizando canal '{channel}' em {entity_id} via Home Assistant")
        return self._call_service(
            "media_player",
            "play_media",
            entity_id,
            media_content_id=str(channel),
            media_content_type="channel",
        )

    def is_configured(self) -> bool:
        """Retorna True se URL e token do Home Assistant estão configurados."""
        return bool(self.base_url and self.token)

    def list_states(self) -> list[dict]:
        """Retorna todos os estados do Home Assistant (GET /api/states)."""
        return self._request("GET", "/api/states")

    def get_state(self, entity_id: str) -> dict | None:
        """Obtém o estado atual de uma entidade (público).

        Retorna None se a entidade não existir ou a consulta falhar.
        """
        return self._get_state(entity_id)

    def is_connected(self) -> bool:
        """Verifica se o Home Assistant está acessível (GET /api/)."""
        if not self.base_url:
            return False
        try:
            resp = requests.get(
                f"{self.base_url}/api/",
                headers=self._headers,
                timeout=5,
            )
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def get_mobile_notify_services(self) -> list[str]:
        """Lista todos os serviços notify.mobile_app_* registrados no Home Assistant."""
        if not self.is_configured():
            return []
        try:
            services = self._request("GET", "/api/services")
            for dom in services:
                if dom.get("domain") == "notify":
                    return sorted(
                        s for s in dom.get("services", {}).keys()
                        if s.startswith("mobile_app_")
                    )
        except Exception as e:
            logger.warning(f"Falha ao listar mobile_app_* no HA: {e}")
        return []

    def send_mobile_alarm(
        self,
        title: str,
        message: str,
        tts_text: str | None = None,
        services: list[str] | None = None,
    ) -> int:
        """Dispara alerta sonoro alto nos celulares conectados ao Home Assistant.
        - Android (Samsung): notificação de alta prioridade + TTS no canal alarm_stream_max (fura silencioso).
        - iPhone (iOS): Critical Alert (fura silencioso/Foco).
        """
        if not self.is_configured():
            return 0
        targets = services if services is not None else self.get_mobile_notify_services()
        if not targets:
            return 0

        spoken = tts_text or message
        sent = 0
        for svc in targets:
            is_ios = any(tok in svc.lower() for tok in ("iphone", "ipad", "ios"))
            try:
                if is_ios:
                    self._request(
                        "POST",
                        f"/api/services/notify/{svc}",
                        json_body={
                            "title": title,
                            "message": message,
                            "data": {
                                "push": {
                                    "interruption-level": "time-sensitive",
                                    "sound": {
                                        "name": "default",
                                        "critical": 1,
                                        "volume": 1.0,
                                    },
                                }
                            },
                        },
                    )
                else:
                    # 1. Banner visível na barra de notificações
                    self._request(
                        "POST",
                        f"/api/services/notify/{svc}",
                        json_body={
                            "title": title,
                            "message": message,
                            "data": {"ttl": 0, "priority": "high"},
                        },
                    )
                    # 2. Fala em voz alta no canal de alarme (fura silencioso/vibração)
                    self._request(
                        "POST",
                        f"/api/services/notify/{svc}",
                        json_body={
                            "message": "TTS",
                            "data": {
                                "tts_text": spoken,
                                "media_stream": "alarm_stream_max",
                                "ttl": 0,
                                "priority": "high",
                            },
                        },
                    )
                sent += 1
                logger.info(f"📱 Alarme mobile enviado via HA para notify.{svc}")
            except Exception as e:
                logger.error(f"Erro ao enviar alarme mobile para notify.{svc}: {e}")
        return sent

    def ring_phone_burst(
        self,
        service_name: str,
        person_name: str,
        bursts: int = 3,
        interval_seconds: float = 3.0,
    ) -> int:
        """Dispara uma sequência de alertas altos para localizar um celular perdido."""
        import time

        title = f"📱 Achando celular — {person_name}"
        message = f"Ei {person_name}, o seu celular está tocando aqui!"
        spoken = f"Ei {person_name}, estou aqui! Procurando o seu celular!"
        sent = 0
        for idx in range(max(1, bursts)):
            sent += self.send_mobile_alarm(
                title=title,
                message=message,
                tts_text=spoken,
                services=[service_name],
            )
            if idx + 1 < bursts:
                time.sleep(interval_seconds)
        return sent
