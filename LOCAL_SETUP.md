# Vesper — Lancement local (A → Z)

Tu veux une vidéo **sans que le serveur soit tué en pleine route** ? Lance Vesper
**sur ton PC** : pas d'éjection, le job va jusqu'au bout (`done` + export).

---

## 1. Prérequis (tout est gratuit)

| Élément | Pourquoi | Où le trouver |
|---|---|---|
| **Python 3.11+** | Lancer l'app | [python.org/downloads](https://www.python.org/downloads/) ( coche **Add Python to PATH** sur Windows ) |
| **FFmpeg** | Encodage vidéo | Ubuntu/Debian : `sudo apt install ffmpeg` · macOS : `brew install ffmpeg` · Windows : [gyan.dev/ffmpeg](https://www.gyan.dev/ffmpeg/builds/) |
| **Clé Gemini** | Script, sélection, QC visuel | Gratuit → [aistudio.google.com](https://aistudio.google.com) |
| **Clé Pexels** | Images de fond | Gratuit → [pexels.com/api](https://www.pexels.com/api/) |
| **Clé TikWM** | Recherche/résolution TikTok | Gratuit → [tikwmapi.com/dashboard/keys](https://tikwmapi.com/dashboard/keys) |

> La **voix off est gratuite** (Microsoft Edge TTS, sans clé). Pas de Gmail/TikTok/Drive requis pour juste produire la vidéo.

## 2. Configure

```bash
cp .env.example .env      # Windows : copier .env.example en .env
```

Ouvre `.env` et remplace les 3 clés :
```
GEMINI_API_KEYS=ta-cle-aistudio
PEXELS_API_KEY=ta-cle-pexels
TIKWM_API_KEY=ta-cle-tikwm
```

**Qualité** : dans `.env`, laisse `AUTORISER_EXPORT_1080=true` pour une sortie **1080×1920 HD** (sur ton PC, la puissance n'est pas limitée comme sur Render).

## 3. Vérifie

```bash
python check_env.py
```
- Tout en **OK** → on peut lancer.
- ffmpeg/ffprobe en **XX** → installe ffmpeg.
- Clés en **XX** → remplis `.env`.

## 4. Lance

**Linux / macOS :**
```bash
./run.sh
```
**Windows :** double-clic sur **`run.bat`** (ou `run.bat` dans un terminal).

Le script fait tout seul : vérification Python + FFmpeg → création venv → installation des dépendances → lecture de `.env` → lancement du serveur.

## 5. Utilise

Ouvre **http://localhost:8000** dans ton navigateur.
- Coller le lien de la vidéo TikTok → générer.
- **Job RsT de test** (le lien `@miku_.auto/video/7631524974112673046`) : lancer l'endpoint `GET /api/jobs/rst/test`.
- La vidéo finale est écrite dans le dossier **`videos/`**.
- Si tu as configuré Gmail, elle est aussi envoyée par mail.

**Pour voir le statut d'un job :** `GET /api/jobs/{job_id}?session=<48hex>`.

## 6. Si un problème survient

Donne-moi **l'erreur exacte** (le message qui apparaît, ou le texte de retour de `/api/jobs/...`).
Je peux **modifier le code directement** : j'ai accès au dépôt. Une fois le correctif fait,
je le valide et tu relanches `./run.sh` — la modification est prise en compte immédiatement.

> Pas besoin de n8n. Vesper fait tout seul la récupération, l'analyse, le montage, les sous-titres,
> la voix off et l'export. n8n ne servirait qu'à relier Vesper à d'autres outils (publication, etc.) — inutile ici.

---

## Ce que tu obtiens dans la vidéo

- **Qualité** : 1080×1920 vertical (TikTok) — belle et nette (si `AUTORISER_EXPORT_1080=true`).
- **Sous-titres** : incrustés, avec style (couleur, contour, position, mots mis en avant).
- **Animations/transitions** : coupes, fondu, glissette, zoom léger + apparition animée des plans.
- **Voix off** : synthèse vocale française gratuite.
- **Montage cohérent** au sujet (Corvette C7), vérifié par le contrôle qualité.
