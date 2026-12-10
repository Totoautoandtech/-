# Déploiement Vesper sur Railway (gratuit, disque persistant)

Railway est **plus fiable que Render Free** pour ce projet : le disque persiste,
le processus n'est pas tué en plein job → la vidéo arrive jusqu'à `done` + export.

---

## 1. Préparer le repo

Le repo contient déjà tout ce qu'Railway doit build :
- **`Dockerfile`** — installe Python 3.11 + FFmpeg, lance uvicorn sur `${PORT}`.
- **`railway.toml`** — dit à Railway de builder avec ce Dockerfile.
- **`requirements.txt`** — les dépendances.

(Apparemment `requirements-dev.txt` existe aussi, inutile en production.)

## 2. Pusher le repo vers Railway

**Option A — via l'interface (recommandé, le plus simple) :**
1. Connecte ton GitHub sur [railway.com](https://railway.com).
2. Clique **New Project → Import from GitHub**.
3. Choisis le repo `Totoautoandtech/-`.
4. Railway détecte automatiquement `railway.toml` + `Dockerfile` → il construit et déploie.
5. Attends « Build successful » + l'URL du service.

**Option B — via la CLI Railway :**
```bash
npm i -g @railway/cli        # ou brew install railway
railway login
railway init                  # sélectionne le repo
railway up                    # build + déploie
```

## 3. Configurer les variables (indispensables)

Dans le tableau **Variables** du projet Railway (ou `railway vars -s`), ajouter :

| Variable | Valeur |
|---|---|
| `GEMINI_API_KEYS` | ta clé AI Studio (gratuit : aistudio.google.com) |
| `PEXELS_API_KEY` | ta clé Pexels (gratuit) |
| `TIKWM_API_KEY` | ta clé TikWM (gratuit : tikwmapi.com) |
| `AUTORISER_EXPORT_1080` | `true` (qualité HD 1080×1920) |

**Optionnel** (texte/email/Drive) : `GROQ_API_KEY`, `MISTRAL_API_KEY`, `GMAIL_*`, `DESTINATAIRE_EMAIL`, `TIKTOK_*`, `GOOGLE_*`.

Railway fournit `PORT` automatiquement — le Dockerfile s'y adapte.

## 4. Vérifier que c'est en ligne

Dans l'onglet **Logs**, cherche l'URL `https://<projet>.up.railway.app`.
Teste la santé :
```
GET https://<projet>.up.railway.app/api/sante
```
Tu dois voir `"ok": true` et `"job_timeout_seconds": 3600`.

## 5. Lancer la tâche exemple (identique à Render)

**C'est la même tâche RsT de test** — l'exemple `@miku_.auto/video/7631524974112673046` :

**Lancer** :
```
GET https://<projet>.up.railway.app/api/jobs/rst/test
```
→ retourne `{ "job_id": "...", "session_id": "..." }`.

**Poller** (garder le `session_id`) :
```
GET https://<projet>.up.railway.app/api/jobs/<job_id>?session=<session_id>
```
Tu vois la progression : `analysing` → `validating` → `editing` → `delivering`/`done`.

**Sur Railway, le job ne sera pas éjecté** : il finit jusqu'à `done` et le téléversement Drive.

## 6. Si un problème survient

Donne-moi le message exact (ou l'erreur de build / de job). Je modifie le code dans le repo,
je pushe, et Railway re-déploye automatiquement.

---

## Render vs Railway (pour rappel)

| | Render (plan free) | Railway (plan free) |
|---|---|---|
| **Disque** | Ephemer (perdu au redémarrage) | **Persistant** |
| **Job en cours** | Tué par éjection d'instance | **Non tué** |
| **Déploiement** | Auto-deploy sur `main` | Auto-deploy sur push |
| **Consigne** | Le kill loop bloquait la vidéo | **Le pipeline peut finir** |

**Le problème rencontré sur Render n'existe pas sur Railway** : c'est la raison du changement.
