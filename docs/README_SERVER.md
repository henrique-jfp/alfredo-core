# 🧠 Alfredo Core — Guia Oficial do Servidor (`pvserver`)

Este é o manual operacional do servidor Linux que hospeda o **Alfredo Home OS**.
Aqui estão os comandos atualizados para deploy, controle de serviços, logs, manutenção de áudio (PS3 Eye), healthcheck/alertas no WhatsApp e rede externa.

---

## 🏗️ 1. Arquitetura Atual (`systemd`)

O Alfredo roda nativamente via `systemd` (reinicia sozinho em caso de falha e inicia com o sistema):

1. **`alfredo-api.service`**: Cérebro (FastAPI na porta `10001`, Roteador Groq/Gemini, Dashboard React, Home Assistant, TV Samsung, Spotify, Webhook WhatsApp `alfredo_core`).
2. **`alfredo-satellite.service`**: Satélite da Sala (Microfone USB PS3 Eye, Vosk offline, OpenWakeWord com troca ao vivo **Alfredo PT-BR / Alexa / Ambos** nas Configurações).
3. **`alfredo-deploy.timer`** *(user timer, opcional)*: executa `scripts/auto_deploy.sh` a cada 1 minuto para puxar `origin/main` e reiniciar via `restart.sh`.
4. **Healthcheck (`scripts/healthcheck_alfredo.py`)**: monitora API, Satélite, PS3 Eye, Home Assistant, Central Tuya, Edge-TTS e Disco, enviando alertas apenas após **2 falhas consecutivas** para o grupo do WhatsApp **`Logs do pvserver`** (via instância exclusiva `alfredo_core`).

---

## 🚀 2. Comandos do Dia a Dia

Acesse o servidor primeiro:
```bash
ssh pvserver
```

### 📦 2.1 Deploy / Atualização Manual (recomendado)
Após dar `commit/push` no GitHub:
```bash
cd ~/alfredo-core
git pull origin main
bash restart.sh
```
*(Se houver bibliotecas novas em `requirements.txt`, rode também `source .venv/bin/activate && pip install -r requirements.txt` ou `bash deploy/update.sh`.)*

### ⏱️ 2.2 Auto-Deploy (`alfredo-deploy.timer`)
```bash
# Ver status do timer
systemctl --user status alfredo-deploy.timer

# Pausar auto-deploy (ex.: durante manutenção/segurança)
systemctl --user disable --now alfredo-deploy.timer

# Reativar auto-deploy
systemctl --user enable --now alfredo-deploy.timer
```

---

### 🔄 2.3 Ligar, Desligar e Reiniciar Serviços

```bash
# Reiniciar API + Satélite (ou use: bash ~/alfredo-core/restart.sh)
sudo systemctl restart alfredo-api.service alfredo-satellite.service

# Parar tudo
sudo systemctl stop alfredo-api.service alfredo-satellite.service

# Ligar tudo
sudo systemctl start alfredo-api.service alfredo-satellite.service

# Ver status
sudo systemctl status alfredo-api.service alfredo-satellite.service --no-pager
```

Para reiniciar apenas um componente:
```bash
sudo systemctl restart alfredo-api.service        # só o Cérebro/API
sudo systemctl restart alfredo-satellite.service  # só o Satélite da Sala
```

---

## 🕵️ 3. Logs e Diagnóstico

### 📝 Logs da API (`alfredo-api.service`)
```bash
sudo journalctl -u alfredo-api.service -n 50 --no-pager
sudo journalctl -u alfredo-api.service -f   # acompanhar ao vivo (CTRL+C para sair)
```

### 🎙️ Logs do Satélite (`satellite.log`)
```bash
tail -f ~/alfredo-core/satellite.log
```
Para erros estruturais do `systemd`:
```bash
sudo journalctl -u alfredo-satellite.service -n 50 --no-pager
```

### 🩺 Healthcheck e Alertas no WhatsApp (`Logs do pvserver`)
```bash
# Ver último estado salvo pelo healthcheck
cat ~/alfredo-core/data/healthcheck_state.json

# Testar checagens localmente sem enviar WhatsApp
~/alfredo-core/.venv/bin/python3 ~/alfredo-core/scripts/healthcheck_alfredo.py --dry-run

# Enviar relatório de teste para o grupo 'Logs do pvserver'
~/alfredo-core/.venv/bin/python3 ~/alfredo-core/scripts/healthcheck_alfredo.py --test
```
> Variáveis opcionais no `.env`: `ALFREDO_WA_LOGS_GROUP_NAME` (padrão: `Logs do pvserver`) ou `ALFREDO_WA_LOGS_GROUP_JID` (`...@g.us`).

---

## 🛠️ 4. Manutenção e Solução de Problemas

### 4.1 Ambiente Virtual Python
```bash
cd ~/alfredo-core
source .venv/bin/activate
```

### 4.2 Microfone PS3 Eye travado (`WATCHDOG: Nenhum áudio recebido há >5s`)
Se o driver USB/ALSA da PS3 Eye travar (o satélite fica reiniciando em loop a cada ~15s), resete a porta USB sem precisar mexer no cabo:
```bash
echo 0 | sudo tee /sys/bus/usb/devices/1-2/authorized
sleep 2
echo 1 | sudo tee /sys/bus/usb/devices/1-2/authorized
sudo systemctl restart alfredo-satellite.service
```
*(Se não resolver, desplogue e plugue fisicamente o USB.)*

Para conferir se o microfone foi reconhecido:
```bash
arecord -l
~/alfredo-core/.venv/bin/python3 -c 'import sounddevice; print(sounddevice.query_devices())'
```

### 4.3 Processos Duplicados (sem derrubar outros serviços do servidor)
Se houver algum processo solto do Alfredo duplicando respostas, pare os serviços oficiais e encerre **apenas** os processos do `alfredo-core` (evite `killall python3` para não afetar outros projetos):
```bash
sudo systemctl stop alfredo-api.service alfredo-satellite.service
pkill -f 'alfredo-core.*(uvicorn|main\.py)' || true
sudo systemctl start alfredo-api.service alfredo-satellite.service
```

### 4.4 Horário de Brasília e Energia do Notebook
```bash
# Garantir fuso horário de Brasília no SO
sudo timedatectl set-timezone America/Sao_Paulo

# Evitar loop de suspensão por tampa fechada/inatividade (systemd-logind)
sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/' /etc/systemd/logind.conf
sudo sed -i 's/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
sudo sed -i 's/^#\?IdleAction=.*/IdleAction=ignore/' /etc/systemd/logind.conf
sudo systemctl restart systemd-logind
```

---

## 🌐 5. Rede Externa e Segurança

* **Túnel Cloudflare (`alfredoos.henriquedejesus.dev`):**
  ```bash
  sudo systemctl status cloudflared --no-pager
  sudo systemctl restart cloudflared
  ```
* **Boas práticas de segurança:**
  * Proteja `alfredoos.henriquedejesus.dev` com **Cloudflare Access** (login por e-mail/OTP antes de chegar na API).
  * Mantenha tokens do GitHub com menor privilégio possível (somente leitura no `pvserver`) e revise periodicamente `~/.ssh/authorized_keys`.

---

**Última Atualização:** Dezembro de 2026
