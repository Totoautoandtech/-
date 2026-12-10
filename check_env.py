#!/usr/bin/env python3
"""Vérification rapide de l'installation Vesper (avant de lancer run.sh / run.bat).

Vérifie : Python, FFmpeg/FFprobe, dépendances, et la présence des 3 clés API
gratuites indispensables (GEMINI / PEXELS / TIKWM) dans le fichier .env.

Usage :  python check_env.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def lire_env() -> dict[str, str]:
    """Lit .env (KEY=VALUE) dans le dossier courant."""
    env: dict[str, str] = {}
    p = Path(".env")
    if not p.exists():
        return env
    for ligne in p.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#"):
            continue
        if "=" in ligne:
            k, v = ligne.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def ok(msg: str) -> None:
    print(f"  OK  {msg}")


def ko(msg: str) -> None:
    print(f"  XX  {msg}")


def main() -> int:
    print("=== Vérification Vesper ===\n")
    env = lire_env()

    # 1. Python
    print("[Python]")
    ok(f"{sys.version.split()[0]} ({sys.executable})")

    # 2. FFmpeg / FFprobe
    print("[FFmpeg]")
    if shutil.which("ffmpeg"):
        ok("ffmpeg installé")
    else:
        ko("ffmpeg INTROUVABLE — indispensable (apt install ffmpeg / brew install ffmpeg)")
    if shutil.which("ffprobe"):
        ok("ffprobe installé")
    else:
        ko("ffprobe INTROUVABLE — installe le paquet complet ffmpeg")

    # 3. Dépendances
    print("[Dépendances]")
    try:
        import fastapi, uvicorn  # noqa: F401
        ok("fastapi + uvicorn installés")
    except Exception as exc:  # noqa: BLE001
        ko(f"dépendances manquantes ({exc}) — lance run.sh/run.bat une fois, ou pip install -r requirements.txt")

    # 4. Clés API
    print("[Clés API gratuites]")
    if not env:
        ko(".env absent — copie .env.example en .env et remplis")
    else:
        for nom, label in (
            ("GEMINI_API_KEYS", "Gemini (aistudio.google.com)"),
            ("PEXELS_API_KEY", "Pexels (pexels.com/api)"),
            ("TIKWM_API_KEY", "TikWM (tikwmapi.com)"),
        ):
            if env.get(nom):
                ok(f"{label} : configurée")
            else:
                ko(f"{label} : VIDE — remplir .env")
        res = env.get("AUTORISER_EXPORT_1080", "false").lower()
        ok(f"Qualité sortie : {'1080×1920 (HD)' if res in {'1','true','oui'} else '720×1280'}")

    print("\n=== Résumé ===")
    print("Si tout est en OK, lance : ./run.sh   (ou run.bat sur Windows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
