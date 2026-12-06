# Déploiement sur **Deplexo** (gratuit, sans carte, disque persistant)

**Pourquoi Deplexo :** gratuit, **pas de carte de crédit**, connecte **GitHub** (déploiement
automatique au push), et fournit un **volume persistant `/data`**. Avec le code
résumable (checkpoint + reprise), le job RsT **survit aux redémarrages** : le
checkpoint (`jobs/jobs.json`) et le mp4 tombent sur `/data` et survivent.

## 1. Créer le compte et connecter GitHub
- Aller sur **https://deplexo.com** → `Deploy for free` → connexion **GitHub** (OAuth, pas de PAT).
- Choisir le dépôt `Totoautoandtech/-`.
- **Pas de carte, pas de paiement.** Plan Free : 1 app, 0.25 CPU, 128 MB RAM, 250 MB disque.

## 2. Configurer les variables d'environnement (dans le dashboard Deplexo)
Dans `Settings → Environment variables` de l'app, ajouter :

```
# Clés API (obligatoires)
GEMINI_API_KEYS=votre_cle_gemini
PEXELS_API_KEY=votre_cle_pexels
TIKWM_API_KEY=votre_cle_tikwm

# Disque persistant : les dossiers écribles (videos/, sources/, travail/, jobs/)
# tombent sur /data, qui persiste aux redémarrages.
DIR_BASE=/data

# Limite de temps du job (3600 s = 60 min)
JOB_TIMEOUT_SECONDES=3600

# Optionnel : export 1080×1920 pour une vidéo « belle qualitative »
AUTORISER_EXPORT_1080=true
```

> `DIR_BASE=/data` est **indispensable** : sans ça, l'app écrit dans le dépôt
> (read-only sur Deplexo) et échoue. Avec `DIR_BASE=/data`, le checkpoint et le
> mp4 survivent aux redémarrages.

## 3. Déployer
- Deplexo construit l'image via le **Dockerfile** et lance
  `uvicorn app:app --host 0.0.0.0 --port $PORT`.
- L'app est prête quand le statut passe à **Healthy**. URL : `https://<app>.de.deplexo.com`.

## 4. Vérifier
- `GET /api/sante` → `job_timeout_seconds: 3600`, clés configurées.
- Lancer le job RsT de test :
  `GET /api/jobs/rst/test?nocache=<unique>` → renvoie `job_id` + `session_id`.
- Poll : `GET /api/jobs/<job_id>?session=<session_id>&nocache=<unique>`.

## 5. Pourquoi la reprise règle le « bémol »
Sur Render Free, le disque est **éphémère** : à l'arrêt, le checkpoint et le mp4
disparaissent → le job meurt. Sur Deplexo, `/data` est **persistant** :
- si le conteneur redémarre en cours de **montage**, le job reprend au **montage**
  (le mp4 est déjà là) → livraison + Drive ;
- s'il redémarre plus tôt, il reprend à la **dernière étape accomplie**
  (recherche / sélection / livraison).

## Attention — RAM (plan Free)
Le plan Free donne **128 MB RAM**, serré pour ffmpeg + le pipeline. Si le job
échoue par OOM, le **checkpoint résiste** : au redémarrage il reprend au dernier
point de reprise. Le conseil :
- garder `nombre_noms` modeste (3) et 2-3 sources max ;
- privilégier la résolution 720×1280 (défaut) ;
- si ça OOM systématiquement, le plan **Starter** ($5/30 jours, 512 MB, 2 GB disque)
  est le plan confortable — mais il est payant.
