from typing import Dict, Any, Optional
from core.services.samsung_tv import SamsungTVManager
import asyncio
import concurrent.futures
import time


def _run_async(coro):
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(asyncio.run, coro).result()
    else:
        return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Mapeamento de Canais da Claro TV
# --------------------------------------------------------------------------- #
CLARO_CHANNEL_MAP = {
    "globo": "501",
    "band hd": "505",
    "band": "505",
    "rede tv": "508",
    "redetv": "508",
    "sbt": "509",
    "cultura": "516",
    "record": "519",
    "polishop": "528",
    "like": "530",
    "tv brasil": "531",
    "claro recomenda": "532",
    "futura": "534",
    "off": "535",
    "sportv 3": "537",
    "sportv 2": "538",
    "sportv": "539",
    "globo news": "540",
    "globonews": "540",
    "gnt": "541",
    "multishow": "542",
    "viva": "543",
    "mais na tela": "544",
    "e": "550",
    "fashion tv": "551",
    "tlc": "552",
    "arte 1": "553",
    "food network": "554",
    "discovery home health": "555",
    "home health": "555",
    "curta": "556",
    "travel box brasil": "557",
    "fish tv": "558",
    "dogtv": "559",
    "hgtv": "560",
    "woohoo": "565",
    "espn extra": "569",
    "espn": "570",
    "espn 2": "571",
    "espn 3": "572",
    "espn 4": "573",
    "fox sports 2": "574",
    "band sports": "575",
    "jp news": "576",
    "cnn brasil": "577",
    "cnn": "577",
    "record news": "578",
    "band news": "579",
    "national geographic": "580",
    "natgeo": "580",
    "discovery": "581",
    "animal planet": "582",
    "history": "583",
    "the history channel": "583",
    "discovery turbo": "584",
    "discovery science": "585",
    "smithsonian": "590",
    "natgeo wild": "591",
    "discovery theater": "592",
    "discovery world": "593",
    "h2": "594",
    "gloobinho": "599",
    "discovery kids": "600",
    "gloob": "601",
    "disney channel": "602",
    "disney": "602",
    "nickelodeon": "603",
    "nick": "603",
    "cartoon network": "604",
    "cartoon": "604",
    "disney xd": "605",
    "disney jr": "606",
    "nick jr": "607",
    "cartoonito": "608",
    "tv ra tim bum": "609",
    "tooncast": "610",
    "baby tv": "611",
    "natgeo kids": "612",
    "zoo moo": "613",
    "bis": "620",
    "mtv": "621",
    "tv wa": "622",
    "playtv": "622",
    "music box brasil": "623",
    "trace brazuca": "624",
    "mtv 00": "625",
    "mezzo live": "626",
    "mtv live": "628",
    "universal": "630",
    "star channel": "631",
    "warner": "632",
    "sony": "633",
    "fx": "634",
    "axn": "635",
    "tbs": "636",
    "comedy central": "637",
    "ae": "638",
    "id": "639",
    "syfy": "640",
    "lifetime": "641",
    "tnt series": "643",
    "star life": "644",
    "amc": "645",
    "eurochannel": "647",
    "film arts": "648",
    "canal brasil": "650",
    "tnt": "651",
    "megapix": "652",
    "space": "654",
    "cinemax": "655",
    "prime box brazil": "656",
    "studio universal": "657",
    "paramount network": "658",
    "tcm": "659",
    "telecine premium": "661",
    "telecine action": "662",
    "telecine touch": "663",
    "telecine fun": "664",
    "telecine pipoca": "665",
    "telecine cult": "666",
    "hbo": "671",
    "hbo 2": "672",
    "hbo plus": "673",
    "hbo family": "675",
    "hbo signature": "676",
    "hbo pop": "677",
    "hbo mundi": "678",
    "hbo xtreme": "679",
    "netflix": "680",
    "star hits": "681",
    "star hits 2": "682",
    "agromais": "689",
    "cnn internacional": "700",
    "bloomberg": "701",
    "bbc world news": "702",
    "rai international": "703",
    "tv5 monde": "704",
    "tve internacional": "705",
    "dw tv": "706",
    "france 24": "710",
    "conmebol tv 1": "711",
    "conmebol tv 2": "712",
    "conmebol tv 3": "713",
    "conmebol tv 4": "714",
    "copa do nordeste 1": "715",
    "copa do nordeste 2": "716",
    "campeonato carioca 1": "717",
    "campeonato carioca 2": "718",
    "portal do futebol": "720",
    "premiere clubes": "721",
    "premiere 2": "722",
    "premiere 3": "723",
    "premiere 4": "724",
    "premiere 5": "725",
    "premiere 6": "726",
    "premiere 7": "727",
    "premiere 8": "728",
    "combate": "740",
    "playboy": "781",
    "sextreme": "782",
    "venus": "784",
    "sexy hot": "785",
    "globoplay": "831",
    "prime video": "832",
    "discovery plus": "834",
    "facebook watch": "837",
    "nordestefc": "838",
    "pluto tv": "845"
}

# --------------------------------------------------------------------------- #
# Mapeamentos que o semantic_router.py passou a exigir (select_source,
# channel_name, app_channel_change). Ajuste os valores abaixo conforme a
# sua TV/operadora real — os comentários indicam onde eu apenas chutei um
# valor plausível e onde eu deliberadamente deixei em branco.
# --------------------------------------------------------------------------- #

# Teclas Samsung/Tizen para fontes específicas. Esse conjunto de códigos é
# razoavelmente padrão em Smart TVs Samsung, mas VARIA por modelo/ano —
# teste e ajuste se algum não funcionar na sua TV.
SOURCE_KEY_MAP = {
    "hdmi1": "KEY_HDMI1",
    "hdmi2": "KEY_HDMI2",
    "hdmi3": "KEY_HDMI3",
    "av": "KEY_AV1",
    "antena": "KEY_TV",
    "tvaberta": "KEY_TV",
}

# Canais abertos (sintonizador nativo/antena) usados pela ação "channel_name".
# Números de exemplo para o Rio de Janeiro — CONFIRA no seu bairro/operadora,
# a numeração digital pode variar de cidade pra cidade.
ANTENNA_CHANNEL_MAP = {
    "globo": "4",
    "sbt": "5",
    "record": "7",
    "band": "13",
    "redetv": "9",
    "cultura": "2",
}

# Canais dentro do app Claro tv+ (ação "app_channel_change"). A numeração do
# Claro tv+ é própria da operadora/plano e varia por região — NÃO chutei
# valores aqui de propósito, pra não trocar pro canal errado silenciosamente.
# Preencha com os números reais do seu guia de canais Claro tv+.


# IDs de app validados diretamente na TV Samsung Tizen (UN50U8600FGXZD)
KNOWN_APP_IDS = {
    "netflix": "3201907018807,11101200001",
    "youtube": "111299001912,9Ur5IzDKqV.TizenYouTube",
    "spotify": "3201606009684,rJeHak5zRg.Spotify",
    "amazon prime": "3201910019365",
    "prime video": "3201910019365",
    "prime": "3201910019365",
    "globoplay": "LnLzvqrcEY.globo,3201603008210",
    "globo play": "LnLzvqrcEY.globo,3201603008210",
    "claro tv+": "WolxqkAYle.ClarotvmaisBrasil",
    "claro tv": "WolxqkAYle.ClarotvmaisBrasil",
    "claro": "WolxqkAYle.ClarotvmaisBrasil",
    "disney": "3201901017640,MCmYXNxgcu.DisneyPlus",
    "disney plus": "3201901017640,MCmYXNxgcu.DisneyPlus",
    "disney+": "3201901017640,MCmYXNxgcu.DisneyPlus",
    "hbo max": "3202301029760,5b8c3eb16b.BeamCTVDev",
    "hbo": "3202301029760,5b8c3eb16b.BeamCTVDev",
    "max": "3202301029760,5b8c3eb16b.BeamCTVDev",
    "apple tv": "3201807016597",
    "paramount": "rJyOSqC6Up.PPlusIntl,3201710014981",
    "paramount+": "rJyOSqC6Up.PPlusIntl,3201710014981",
    "stremio": "IkWsFHtOY9.Stremio",
    "moonlight": "MoonLightS.MoonlightWasm",
    "xbox": "GHI3a0zMSx.XboxGamePass",
    "samsung tv plus": "HEPsqFNie0.tvplusstandalone",
    "samsung tv": "HEPsqFNie0.tvplusstandalone",
}


def _resolve_app_id(tv: SamsungTVManager, app_name: str) -> Optional[str]:
    """Resolve o app_id a partir do nome: primeiro no dicionário fixo,
    depois via busca dinâmica na lista de apps instalados na TV."""
    app_name_lower = app_name.lower()
    app_id = KNOWN_APP_IDS.get(app_name_lower)
    if app_id:
        return app_id

    installed_apps = _run_async(tv.get_app_list())
    if installed_apps and isinstance(installed_apps, dict) and "data" in installed_apps:
        for app in installed_apps["data"]:
            app_real_name = app.get("name", "").lower()
            if app_name_lower == app_real_name or app_name_lower in app_real_name:
                return app.get("appId")
    return None


def _open_app_by_name(tv: SamsungTVManager, app_name: str) -> bool:
    app_id = _resolve_app_id(tv, app_name)
    # Mesmo sem ID, tenta abrir (para bater nos fallbacks de nome no samsung_tv.py)
    _run_async(tv.open_app(app_id or "", app_name=app_name))
    return True


def _send_channel_digits(tv: SamsungTVManager, channel: Any) -> None:
    for digit in str(channel):
        _run_async(tv.send_key(f"KEY_{digit}"))
    time.sleep(0.5)
    _run_async(tv.send_key("KEY_ENTER"))


def _switch_to_antenna(tv: SamsungTVManager) -> None:
    """Abre o app nativo 'TV ao vivo (Ar)' ('org.tizen.tv-viewer') na Samsung Tizen,
    que na casa do usuário cai direto na Globo. Caso falhe, tenta select_source('TV')
    e fallback de teclas."""
    if _run_async(tv.launch_native_app("org.tizen.tv-viewer")):
        return
    _run_async(tv.send_key("KEY_EXIT"))
    time.sleep(0.8)
    if _run_async(tv.select_source("TV")):
        time.sleep(0.8)
        _run_async(tv.send_key("KEY_CHUP"))
        return
    for key in ("KEY_DTV", "KEY_TV", "KEY_CHUP"):
        _run_async(tv.send_key(key))
        time.sleep(0.8)


def _resolve_canonical_room_id(target_room: Optional[str], fallback_room_id: Optional[str]) -> Optional[str]:
    """Mapeia o cômodo falado (ou do contexto) para um room_id canônico ROOM_*."""
    if target_room:
        t = target_room.strip()
        tl = t.lower()
        if tl.startswith("room_"):
            return t
        if "laura" in tl:
            return "ROOM_BEDROOM_LAURA"
        if "quarto" in tl or "casal" in tl:
            return "ROOM_BEDROOM_MASTER"
        if "sala de jantar" in tl or "sala jantar" in tl:
            return "ROOM_DINING"
        if "sala" in tl:
            return "ROOM_LIVING"
        if "escritorio" in tl or "escritório" in tl:
            return "ROOM_OFFICE"
    return fallback_room_id


def _find_tv_config_ordered(db, room_candidates: list[str]):
    """Busca TVConfig respeitando a ordem de prioridade dos room_ids candidatos."""
    from core.brain.memory import models
    for candidate in room_candidates:
        cfg = db.query(models.TVConfig).filter(
            models.TVConfig.room_id == candidate,
            models.TVConfig.ip_address != None,
        ).first()
        if cfg:
            return cfg
    return None


class TVSkill:
    def _delegate_ir_tv(self, actions: list[dict], target_room_id: str, context: Dict[str, Any]) -> str:
        """Delega comandos de TV controlada via Hub IR/RF (Home Assistant) para SmartHomeSkill."""
        from core.brain.skills.smart_home_skill import SmartHomeSkill

        sh_actions = []
        unsupported = []
        for op in actions:
            act = op.get("action")
            if act == "power_on":
                sh_actions.append({
                    "action": "turn_on",
                    "device_type": "tv",
                    "target_room": target_room_id,
                })
            elif act == "power_off":
                sh_actions.append({
                    "action": "turn_off",
                    "device_type": "tv",
                    "target_room": target_room_id,
                })
            else:
                unsupported.append(act or "desconhecida")

        if not sh_actions:
            return "A TV desse cômodo é controlada por infravermelho e só suporta ligar ou desligar."

        payload = sh_actions[0] if len(sh_actions) == 1 else {"actions": sh_actions}
        res = SmartHomeSkill().execute_tool(payload, context)
        if isinstance(res, dict):
            msg = res.get("direct_response", "Ok.")
        else:
            msg = str(res)
        if unsupported:
            return f"{msg} (ações não suportadas via IR: {', '.join(unsupported)})."
        return msg

    def execute_tool(self, arguments: Dict[str, Any], context: Dict[str, Any]) -> str:
        # Suporta tanto o novo schema (actions) quanto o antigo (action único)
        actions = arguments.get("actions", [])
        if not actions and "action" in arguments:
            actions = [arguments]

        if not actions:
            return "Nenhuma ação fornecida para a TV."

        # Pega target_room do root ou do primeiro item
        target_room = arguments.get("target_room") or actions[0].get("target_room")

        db = context.get("db")
        room_id = context.get("room_id")

        if not db:
            return "Erro: banco de dados não disponível."

        from core.brain.memory import models

        canonical_room_id = _resolve_canonical_room_id(target_room, room_id)
        config = None

        # Se o usuário especificou um cômodo, procura em ordem determinística (ROOM_LIVING primeiro!)
        if target_room:
            t_room = target_room.lower().strip()
            if "sala" in t_room and "jantar" not in t_room:
                config = _find_tv_config_ordered(db, ["ROOM_LIVING", "ROOM_SALA", "sala"])
            elif "laura" in t_room:
                config = _find_tv_config_ordered(db, ["ROOM_BEDROOM_LAURA", "quarto_laura"])
            elif "quarto" in t_room or "casal" in t_room:
                config = _find_tv_config_ordered(db, ["ROOM_BEDROOM_MASTER", "ROOM_BEDROOM", "quarto"])
            elif "escritorio" in t_room or "escritório" in t_room:
                config = _find_tv_config_ordered(db, ["ROOM_OFFICE", "escritorio"])
            else:
                config = db.query(models.TVConfig).filter(
                    models.TVConfig.room_id.ilike(f"%{t_room}%"),
                    models.TVConfig.ip_address != None,
                ).first()

        # Se não especificou cômodo, tenta primeiro o cômodo atual do contexto
        if not config and not target_room and room_id:
            config = _find_tv_config_ordered(db, [room_id])

        # Se o cômodo alvo não tem TV Samsung configurada, mas tem uma TV IR/RF em smart_devices,
        # delega automaticamente para o SmartHomeSkill (ex: TV do quarto do casal) — EXCETO quando
        # o usuário não especificou o quarto e pediu uma ação exclusiva de Smart TV (ex: "abre a netflix"
        # pelo WhatsApp, que deve abrir na Samsung TV da sala em vez de falhar na TV IR do quarto).
        has_smart_tv_only_action = any(
            op.get("action") not in ("power_on", "power_off") for op in actions
        )
        if not config and canonical_room_id and (target_room or not has_smart_tv_only_action):
            ir_tv = db.query(models.SmartDevice).filter(
                models.SmartDevice.room_id == canonical_room_id,
                models.SmartDevice.device_type == "tv",
                models.SmartDevice.is_active == True,
            ).first()
            if ir_tv:
                return self._delegate_ir_tv(actions, canonical_room_id, context)

        # Fallback: Se não achou de nenhum jeito, pega a primeira TV Samsung configurada
        # Mas APENAS se o usuário não pediu um cômodo específico
        if not config and not target_room:
            config = db.query(models.TVConfig).filter(models.TVConfig.ip_address != None).first()

        if not config or not config.ip_address:
            room_str = f" do(a) {target_room}" if target_room else ""
            return f"Não encontrei nenhuma TV configurada{room_str} na rede."

        tv = SamsungTVManager(
            ip=config.ip_address,
            mac=config.mac_address,
            smartthings_pat=config.smartthings_pat,
            smartthings_device_id=config.smartthings_device_id
        )

        # 1. Faz a checagem de status UMA ÚNICA VEZ antes do lote de ações
        tv_info = _run_async(tv.get_status())
        power_state = str(tv_info.get("device", {}).get("PowerState", "unknown")).lower()
        ha_state = str(tv_info.get("ha_state", "")).lower()

        is_on = (ha_state not in ("", "off", "unavailable", "unknown")) if ha_state else (power_state == "on")
        is_offline = tv_info.get("status") == "offline"

        # avisos não-fatais (ex: canal não mapeado, falha de power_on) — reportados no final,
        # sem interromper as outras ações do lote
        warnings = []

        # 2. Processa as ações em lote
        for idx, op in enumerate(actions):
            action = op.get("action")
            app_name = op.get("app_name")
            volume = op.get("volume")

            if action == "power_on":
                was_on = is_on
                # Sempre tenta power_on (SmartThings -> HA explícito -> KEY_POWER em standby -> WOL)
                powered_on = _run_async(tv.power_on())
                if not powered_on:
                    if not is_offline and not is_on:
                        res_key = _run_async(tv.send_key("KEY_POWER"))
                        powered_on = res_key is not tv._LOCAL_FAIL

                if not powered_on:
                    warnings.append("Não consegui ligar a TV (SmartThings, Home Assistant e WOL falharam).")
                else:
                    is_on = True

                    # Se há mais comandos na fila (ex: abrir Netflix) e a TV estava desligada ou em standby,
                    # aguarda o Tizen sair de standby/offline e ficar com PowerState='on' antes do open_app.
                    if idx < len(actions) - 1 and (is_offline or not was_on):
                        for _ in range(20):
                            time.sleep(1)
                            check = _run_async(tv.get_status())
                            chk_power = str(check.get("device", {}).get("PowerState", "")).lower()
                            if check.get("status") != "offline" and chk_power == "on":
                                time.sleep(3)  # Dá mais 3s pra estabilizar APIs/Tizen
                                break

            elif action == "power_off":
                if ha_state == "off" or power_state in ("standby", "off"):
                    is_on = False
                else:
                    powered_off = _run_async(tv.power_off())
                    if powered_off:
                        is_on = False
                    else:
                        warnings.append("Não consegui desligar a TV.")

            elif action == "mute":
                _run_async(tv.set_mute(True))

            elif action == "unmute":
                _run_async(tv.set_mute(False))

            elif action == "send_key":
                key_code = op.get("key_code")
                if key_code:
                    _run_async(tv.send_key(key_code))

            elif action == "volume_up":
                for _ in range(3):
                    _run_async(tv.send_key("KEY_VOLUP"))

            elif action == "volume_down":
                for _ in range(3):
                    _run_async(tv.send_key("KEY_VOLDOWN"))

            elif action == "set_volume" or action == "volume_set":
                vol = volume or op.get("level")
                if vol:
                    _run_async(tv.set_volume(int(vol)))

            elif action == "media_play":
                _run_async(tv.send_key("KEY_PLAY"))

            elif action == "media_pause":
                _run_async(tv.send_key("KEY_PAUSE"))

            elif action == "media_stop":
                _run_async(tv.send_key("KEY_STOP"))

            elif action == "media_next":
                _run_async(tv.send_key("KEY_FF"))

            elif action == "media_previous":
                _run_async(tv.send_key("KEY_REWIND"))

            elif action == "channel_number":
                channel = op.get("channel")
                if channel:
                    _send_channel_digits(tv, channel)

            elif action == "channel_name":
                # canal do sintonizador nativo (antena), pedido por nome
                # ("abre a globo", "coloca na globo", "coloca no canal da globo").
                channel_name = (op.get("channel_name") or "").strip().lower()
                if channel_name == "globo":
                    # Na casa do usuário, mudar para antena já cai direto na Globo.
                    _switch_to_antenna(tv)
                else:
                    channel = ANTENNA_CHANNEL_MAP.get(channel_name) if channel_name else None
                    if channel:
                        _switch_to_antenna(tv)
                        time.sleep(0.8)
                        _send_channel_digits(tv, channel)
                    else:
                        warnings.append(
                            f"Canal '{channel_name}' não está em ANTENNA_CHANNEL_MAP."
                        )

            elif action == "app_channel_change":
                # troca de canal DENTRO de um app (ex: Claro tv+), diferente
                # do sintonizador nativo. Garante que o app esteja aberto
                # antes de mandar os números do canal.
                target_app = app_name or "claro tv+"
                opened = _open_app_by_name(tv, target_app)
                if not opened:
                    warnings.append(f"Não encontrei o app '{target_app}' na TV.")
                else:
                    time.sleep(10)  # tempo pro app carregar antes de aceitar teclas

                channel = op.get("channel")
                if not channel:
                    channel_name = op.get("channel_name")
                    channel = CLARO_CHANNEL_MAP.get(channel_name) if channel_name else None
                    if channel_name and not channel:
                        warnings.append(
                            f"Canal '{channel_name}' não está em CLARO_CHANNEL_MAP "
                            f"(preencha com o número real do seu guia Claro tv+)."
                        )

                if channel:
                    _send_channel_digits(tv, channel)

            elif action == "select_source":
                source = (op.get("source") or "").replace(" ", "").lower()
                if source in ("antena", "tvaberta"):
                    _switch_to_antenna(tv)
                else:
                    key = SOURCE_KEY_MAP.get(source)
                    if key:
                        _run_async(tv.send_key(key))
                    else:
                        # sem tecla direta mapeada pra essa fonte: abre o menu
                        # de fontes e deixa a seleção final por conta do usuário
                        warnings.append(
                            f"Fonte '{source}' sem tecla direta mapeada; abri o menu de fontes."
                        )
                        _run_async(tv.send_key("KEY_SOURCE"))

            elif action == "open_app":
                if app_name and not _open_app_by_name(tv, app_name):
                    warnings.append(f"App '{app_name}' não encontrado na TV.")

        if warnings:
            return "Ok, mas com avisos: " + " ".join(warnings)
        return "Ok!"