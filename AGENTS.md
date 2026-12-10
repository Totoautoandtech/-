# AGENTS.md — Vesper · règles pour Antigravity (et autres agents)

Ce fichier guide les agents de code (Antigravity) travaillant sur le repo **Vesper**.
Il est complémentaire de `DESIGN.md` (design) et de `GEMINI.md` (le cas échéant).

## Stack

- **Backend :** Python 3.11 + FastAPI + uvicorn (`app.py`, `studio_montage.py`)
- **Frontend :** HTML/CSS/JS **vanilla** (pas de framework) — `static/index.html`, `static/main.js`, `static/job-utils.js`, `static/styles.css`
- **Médias :** ffmpeg (montage, sous-titres, voix-off)
- **Déploiement :** Render (compute) + Supabase (stockage externe : checkpoint + mp4)

## Règles de code

1. **Frontend = vanilla.** Pas de React/Vue/Tailwind dans `static/`. Le design s'applique
   via les **CSS variables** définies dans `DESIGN.md` / `styles.css`.
2. **Respecter `DESIGN.md`** : utiliser les tokens `var(--bg)`, `var(--fg)`, `var(--ac)`,
   `var(--ok)`, `var(--er)`, etc. Ne pas inventer de couleurs en dur.
3. **Backend** : les jobs sont **résumables**. Ne pas casser le checkpoint
   (`ContexteJob.checkpoint_sauvegarder`, `JOBS`, `JOB_INDEX`). Ne pas supprimer la
   synchronisation Supabase (`_supabase_*`).
4. **Fichiers de travail** : écrire dans `BASE_ECRIVABL` (`DIR_BASE`), jamais en dur
   dans `RACINE`. Voir les constantes en haut de `app.py`.
5. **Tests** : `python3 test_resumable.py` doit rester vert (4 tests). Ne pas régresser
   la reprise de job.
6. **Env** : les clés passent par `_env()` (`app.py`). Ne pas hardcoder de clés.
7. **Commits** : message en français, clair. Pousser sur la branche active.

## Connexion Stitch → Antigravity (pour le design)

- Le pont design↔code passe par **`DESIGN.md`** (source de vérité) et le **MCP Stitch**
  (config dans `.mcp.json`).
- Workflow : Stitch génère un écran → Antigravity le lit via le MCP / `DESIGN.md` →
  traduit en code vanilla dans `static/`.
- Si le design change : rafraîchir `DESIGN.md`, puis demander à Antigravity de « refresh
  the code ».

## Points de vigilance

- `GET /api/jobs/{id}` exige `?session=...`. `/api/jobs/rst/test` : toujours `?nocache=<unique>`.
- TikWM : utiliser `api.tikwmapi.com` + `TIKWM_API_BASE` (l'ancien `tikwm.com` est mort).
- Voir `Errors & Dead Ends` dans la mémoire de session pour les pièges résolus.
