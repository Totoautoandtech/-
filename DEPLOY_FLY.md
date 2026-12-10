# Déploiement Vesper sur Fly.io (connecté à GitHub, disque persistant)

Fly.io se **connecte à GitHub** : au **push sur GitHub**, l'app se redéploie
automatiquement. Et avec des **volumes persistants**, les dossiers
`videos/` + `sources/` survivent aux redémarrages (pas de perte, pas de kill en
plein job — le problème de Render n'existe pas ici).

---

## 1. Préparer le repo

Le repo contient déjà tout :
- **`Dockerfile`** — Python 3.11 + FFmpeg + uvicorn.
- **`Fly.toml`** — config Fly, avec les volumes persistants pour `videos/`, `sources/`, `travail/`.
- **`.env.example`** — les variables à copier.

## 2. Variables d'environnement

Dans le tableau **Settings → Configuration** de l'app Fly, ajouter (mêmes clés que local) :

| Variable | Valeur |
|---|---|
| `GEMINI_API_KEYS` | clé AI Studio (gratuit) |
| `PEXELS_API_KEY` | clé Pexels (gratuit) |
| `TIKWM_API_KEY` | clé TikWM (gratuit) |
| `AUTORISER_EXPORT_1080` | `true` (HD) |

(Optionnel : `GROQ_API_KEY`, `MISTRAL_API_KEY`, `GMAIL_*`, `TIKTOK_*`, `GOOGLE_*`.)

## 3. Déployer (deux façons)

### A. Via la CLI (la plus simple)
```bash
# Sur ton poste :
npm i -g flyctl            # ou brew install flyctl
fly auth login
fly launch                 # détecte Fly.toml + Dockerfile, crée l'app
fly deploy                 # build + déploie
```
Fly ouvre une URL de type `https://vesper-video-generator.fly.dev`.

### B. Via GitHub (déploiement auto au push)
1. Dans l'interface Fly : **New App → Connect GitHub** → choisis le repo `Totoautoandtech/-`.
2. Fly builde et déploie automatiquement à chaque **push sur `main`**.
3. Ou, avec la CLI : `fly launch --now` puis push sur GitHub pour redéployer.

> Astuce : mets le déploiement sur la branche **`main`**. Pour déployer le code
> actuel (sur `arena/29533507-repo`), il faut le **fusionner dans `main`** (je peux
> créer la PR vers `main` si tu veux).

## 4. Vérifier

```
GET https://vesper-video-generator.fly.dev/api/sante
```
→ `"ok": true` et `"job_timeout_seconds": 3600`.

## 5. Lancer la tâche exemple (identique)

**Lancer :**
```
GET https://vesper-video-generator.fly.dev/api/jobs/rst/test
```
**Poller :**
```
GET https://vesper-video-generator.fly.dev/api/jobs/<job_id>?session=<session_id>
```
→ `analysing` → `validating` → `editing` → `done`. **Le job n'est pas tué** : il finit.

## 6. Les dossiers persistants

Grâce aux volumes Fly, après chaque vidéo tu retrouves :
```
videos/vidéo N/     finale.mp4 + script.txt + voix-off.mp3 + infos.json
sources/vidéo N/    les vidéos sources téléchargées (+ référence style)
```
Ces dossiers sont **sur le volume persistant** : ils restent même après redémarrage.

---

## Alternatives si tu préfères

| Hébergeur | GitHub auto-deploy | Disque persistant |
|---|---|---|
| **Fly.io** ⭐ | ✅ | ✅ |
| **Koyeb** | ✅ | ✅ |
| **Northflank** | ✅ | ✅ |
| **Oracle Cloud** | ❌ (clone manuel) | ✅ |

**Fly.io** reste le meilleur compromis « connecté GitHub + persistant + gratuit au début ».
