#!/usr/bin/env bash
# ============================================================
#  Vesper — lancement local Linux / macOS (de A à Z)
#  Usage :  ./run.sh
#  ============================================================
set -euo pipefail
cd "$(dirname "$0")"

echo "▶ [1/6] Vérification de Python..."
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "✗ Python introuvable. Installe Python 3.11+ (https://www.python.org/downloads/)."
  exit 1
fi
echo "  OK → $($PY --version)"

echo "▶ [2/6] Vérification de FFmpeg..."
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "✗ FFmpeg introuvable."
  echo "  Ubuntu/Debian : sudo apt install ffmpeg"
  echo "  macOS         : brew install ffmpeg"
  exit 1
fi
echo "  OK → $(ffmpeg -version 2>/dev/null | head -1)"

echo "▶ [3/6] Création / activation du venv (.venv)..."
if [ ! -d ".venv" ]; then
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --quiet --upgrade pip
if [ ! -d ".venv/lib" ] || ! python -c "import fastapi, uvicorn" >/dev/null 2>&1; then
  pip install --quiet -r requirements.txt
fi
echo "  OK → dépendances installées"

echo "▶ [4/6] Chargement de la config (.env)..."
if [ ! -f ".env" ]; then
  echo "  ✗ .env absent. Copie .env.example en .env et remplis les clés."
  exit 1
fi
set -a
while IFS= read -r ligne || [ -n "$ligne" ]; do
  case "$ligne" in
    ""|"#"*) continue ;;
  esac
  if [[ "$ligne" == export\ * ]]; then ligne="${ligne#export }"; fi
  export "$ligne"
done < ".env"
set +a
echo "  OK → variables chargées (GEMINI: ${GEMINI_API_KEYS:+configurée}, PEXELS: ${PEXELS_API_KEY:+configurée}, TIKWM: ${TIKWM_API_KEY:+configurée})"

echo "▶ [5/6] Création des dossiers de travail..."
mkdir -p videos travail
echo "  OK"

echo "▶ [6/6] Lancement du serveur..."
echo "  → Ouvre http://localhost:${PORT:-8000} dans ton navigateur."
echo "  → Arrête avec Ctrl+C."
exec uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"
