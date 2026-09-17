#!/usr/bin/env bash
set -euo pipefail

# incremental deployment pipeline for markov bot brain_v2.json
# runs merger, deploys to production, restarts service

BOT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORK_DIR="${BOT_DIR}"
NEW_EXPORTS="${BOT_DIR}/new_exports"
BRAIN="brain_v2.json"
PROD_BRAIN="/var/lib/markov-bot/${BRAIN}"
BACKUP_DIR="/var/lib/markov-bot/backups"

log() { echo "[deploy] $(date '+%H:%M:%S') $*"; }

# check for new exports
if [ ! -d "${NEW_EXPORTS}" ] || [ -z "$(ls -A "${NEW_EXPORTS}"/*.json 2>/dev/null)" ]; then
    log "no new exports in ${NEW_EXPORTS}/, nothing to do"
    exit 0
fi

log "found new exports in ${NEW_EXPORTS}/"

# ensure backup dir exists
mkdir -p "${BACKUP_DIR}"

# backup current production brain
if [ -f "${PROD_BRAIN}" ]; then
    BACKUP="${BACKUP_DIR}/${BRAIN}.bak.tar.gz"
    log "backing up ${PROD_BRAIN} -> ${BACKUP}"
    tar -czf "${BACKUP}" -C "$(dirname "${PROD_BRAIN}")" "$(basename "${PROD_BRAIN}")"
else
    log "warning: no production brain found at ${PROD_BRAIN}"
fi

# copy production brain to work dir for merging
if [ -f "${PROD_BRAIN}" ]; then
    cp "${PROD_BRAIN}" "${WORK_DIR}/${BRAIN}"
    log "copied production brain to work dir"
fi

# run the merger
log "running update_brain.py..."
cd "${WORK_DIR}"
python3 update_brain.py
MERGER_EXIT=$?

if [ ${MERGER_EXIT} -ne 0 ]; then
    log "error: merger failed with exit code ${MERGER_EXIT}"
    exit 1
fi

# copy updated brain back to production
if [ -f "${WORK_DIR}/${BRAIN}" ]; then
    cp "${WORK_DIR}/${BRAIN}" "${PROD_BRAIN}"
    log "deployed updated brain to ${PROD_BRAIN}"
else
    log "error: merged brain not found at ${WORK_DIR}/${BRAIN}"
    exit 1
fi

# restart the service
log "restarting markov-bot service..."
sudo systemctl restart markov-bot.service
sleep 2

# check service status
if systemctl is-active --quiet markov-bot.service; then
    log "service is running"
else
    log "error: service failed to start"
    sudo journalctl -u markov-bot.service -n 5 --no-pager
    exit 1
fi

# print stats
BRAIN_SIZE=$(du -h "${PROD_BRAIN}" | cut -f1)
BRAIN_KEYS=$(python3 -c "import json; print(len(json.load(open('${PROD_BRAIN}'))))" 2>/dev/null || echo "?")
MEMUsage=$(systemctl show markov-bot.service -p MemoryCurrent --value 2>/dev/null || echo "?")
MEMPeak=$(systemctl show markov-bot.service -p MemoryPeak --value 2>/dev/null || echo "?")

# convert bytes to human readable
human_bytes() {
    local bytes=$1
    if [ "${bytes}" = "?" ] || [ -z "${bytes}" ]; then
        echo "?"
        return
    fi
    if [ "${bytes}" -ge 1073741824 ]; then
        echo "$(( bytes / 1073741824 ))gb"
    elif [ "${bytes}" -ge 1048576 ]; then
        echo "$(( bytes / 1048576 ))mb"
    elif [ "${bytes}" -ge 1024 ]; then
        echo "$(( bytes / 1024 ))kb"
    else
        echo "${bytes}b"
    fi
}

log "summary:"
log "  brain size: ${BRAIN_SIZE}"
log "  brain keys: ${BRAIN_KEYS}"
log "  memory current: $(human_bytes "${MEMUsage}")"
log "  memory peak: $(human_bytes "${MEMPeak}")"
log "done"
