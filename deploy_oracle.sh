#!/usr/bin/env bash
# ============================================================
#  Vesper — déploiement sur Oracle Cloud (VM Always Free)
#  Exécuter sur la VM après avoir cloné le repo et rempli .env.
#  Usage :  sudo bash deploy_oracle.sh
# ============================================================
set -euo pipefail
cd "$(dirname "$0")"

if [ "$(id -u)" -ne 0 ]; then
  echo "▶ Relance avec sudo (requis pour installer Docker)."
  exec sudo bash "$0"
fi

echo "▶ [1/5] Installation / vérification de Docker..."
if ! command -v docker >/dev/null 2>&1; then
  echo "  Installation de Docker..."
  apt-get update -y
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
systemctl enable --now docker >/dev/null 2>&1 || true
# Utilisateur courant dans le groupe docker (évite le sudo sur la suite).
usermod -aG docker "$(logname 2>/dev/null || echo root)" 2>/dev/null || true
echo "  OK → $(docker --version)"

echo "▶ [2/5] Vérification de docker compose..."
docker compose version >/dev/null 2>&1 && echo "  OK" || { echo "  docker-compose-plugin manquant"; exit 1; }

echo "▶ [3/5] Préparation des dossiers persistants..."
mkdir -p videos travail sources

echo "▶ [4/5] Configuration (.env)..."
if [ ! -f ".env" ]; then
  echo "  ✗ .env absent. Copie .env.example en .env et remplis les clés API."
  exit 1
fi
# Vérif montée des clés essentielles.
for clé in GEMINI_API_KEYS PEXELS_API_KEY TIKWM_API_KEY; do
  v="$(grep -E "^${clé}=" .env | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")"
  [ -n "$v" ] && echo "  OK  $clé configurée" || echo "  XX  $clé vide — remplir .env"
done

echo "▶ [5/5] Build + démarrage du service (disque persistant)..."
docker compose up -d --build
sleep 3
echo ""
echo "✔ Déploiement terminé."
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "  Service : http://${IP:-<IP-VM>}:8000"
echo "  Santé    : curl http://localhost:8000/api/sante"
echo "  Logs     : docker compose logs -f"
echo "  Pour arrêter : docker compose down"
