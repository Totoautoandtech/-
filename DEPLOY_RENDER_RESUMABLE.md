# Déploiement sur **Render** avec reprise via **Supabase** (disque persistant externe)

Render Free a un **disque éphèmere** : à chaque redémarrage, le checkpoint des
jobs et le mp4 disparaissent → le job meurt en cours. La solution : **stocker le
checkpoint + le mp4 sur Supabase** (gratuit, sans carte), qui survit aux
redémarrages de Render. Avec le code résumable, le job **reprend au dernier
point accompli** même si Render est éjecté.

## 1. Créer un compte Supabase (gratuit, sans carte)
- Aller sur **https://supabase.com** → `Start your project` (aucune carte).
- Créer un projet → attendre qu'il soit ready.
- Dans `Project Settings → API` :
  - **`Project URL`** (ex. `https://votreprojet.supabase.co`) → `SUPABASE_URL`
  - **`anon public key`** → `SUPABASE_KEY`
  - **`service_role key`** (caché, cliquer « Reveal ») → `SUPABASE_SERVICE_KEY`
    (il contourne les règles RLS pour les écritures — utiliser pour le checkpoint).

## 2. Créer un bucket de stockage
- Dans `Storage → Create a bucket` → nom : **`vesper`** → rendez-le **public**
  (ou gardez les écritures via la `service_role key`, déjà géré par l'app).

## 3. Configurer Render (données d'environnement)
Dans Render → votre web service → `Environment` → `Add variables` :

```
# Clés API (obligatoires)
GEMINI_API_KEYS=votre_cle_gemini
PEXELS_API_KEY=votre_cle_pexels
TIKWM_API_KEY=votre_cle_tikwm

# Supabase : checkpoint + mp4 persistents (règle le disque éphèmere Render)
SUPABASE_URL=https://votreprojet.supabase.co
SUPABASE_KEY=cle_anon_publique
SUPABASE_SERVICE_KEY=cle_service_role
SUPABASE_BUCKET=vesper

# Limite de temps du job
JOB_TIMEOUT_SECONDES=3600

# Optionnel : export 1080×1920
AUTORISER_EXPORT_1080=true
```

## 4. Déployer
- Render connecte GitHub, construit le **Dockerfile** et lance
  `uvicorn app:app --host 0.0.0.0 --port $PORT`.
- Prêt quand le statut est **Live**.

## 5. Vérifier
- `GET /api/sante` → `job_timeout_seconds: 3600`.
- Lancer le job : `GET /api/jobs/rst/test?nocache=<unique>` → `job_id` + `session_id`.
- Poll : `GET /api/jobs/<job_id>?session=<session_id>&nocache=<unique>`.

## Comment la reprise règle le problème
- **À chaque étape accomplie**, le checkpoint est synchronisé vers Supabase
  (`jobs/jobs.json`) — il survit au redémarrage de Render.
- **Le mp4** est téléversé sur Supabase dès la fin du montage.
- **Au redémarrage**, l'app charge le checkpoint depuis Supabase, relance le job,
  et `_produire_rst` reprend à la dernière étape inachevée :
  - tué pendant la **recherche** → repart de la **sélection** ;
  - tué pendant le **montage** → le mp4 est récupéré depuis Supabase, pas re-fait ;
  - tué pendant la **livraison** → repart de la livraison.

## Si le job est tué par mémoire (OOM)
Render Free donne 512 MB. Si le job est tué, le checkpoint résiste : il reprend.
Conseil : 3 noms max, 2-3 sources, 720×1280.
