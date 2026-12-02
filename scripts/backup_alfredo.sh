#!/bin/bash
set -euo pipefail

BACKUP_DIR="/home/pvserver/backups/alfredo"
DATE=$(date +"%Y-%m-%d_%H%M")
mkdir -p "$BACKUP_DIR"

echo "[$DATE] Iniciando backup do Alfredo e Home Assistant..."

# 1. Backup seguro (online) do SQLite alfredo_memory.db
TMP_DB="$BACKUP_DIR/alfredo_memory_${DATE}.db"
python3 - "$TMP_DB" <<'PY'
import sqlite3, sys
src = sqlite3.connect("/home/pvserver/alfredo-core/alfredo_memory.db", timeout=15)
dst = sqlite3.connect(sys.argv[1])
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
gzip -f "$TMP_DB"

# 2. Backup de configurações críticas do Alfredo (.env + house_context.yaml)
tar -czf "$BACKUP_DIR/alfredo_config_${DATE}.tar.gz" \
    -C /home/pvserver/alfredo-core \
    .env house/house_context.yaml

# 3. Backup do Home Assistant (configurações, .storage, custom_components, automações)
sudo tar -czf "$BACKUP_DIR/ha_config_${DATE}.tar.gz" \
    --exclude='.cache' \
    --exclude='deps' \
    --exclude='tts' \
    --exclude='home-assistant.log*' \
    --exclude='home-assistant_v2.db-wal' \
    --exclude='home-assistant_v2.db-shm' \
    -C /home/pvserver ha_config
sudo chown pvserver:pvserver "$BACKUP_DIR/ha_config_${DATE}.tar.gz"

# 4. Limpeza de arquivos temporários de áudio com mais de 3 dias
find /home/pvserver/alfredo-core/tmp -type f -mtime +3 -delete 2>/dev/null || true

# 5. Retenção: manter apenas últimos 7 dias de backup
find "$BACKUP_DIR" -type f \( -name '*.gz' -o -name '*.db' \) -mtime +7 -delete

echo "[$DATE] Backup concluído com sucesso."
