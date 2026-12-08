"""Test concentré de la reprise des jobs (solution B) — sans réseau ni ffmpeg.

On simule un job interrompu avec un checkpoint « recherche » déjà accompli, puis
on vérifie que _produire_rst saute l'analyse + la recherche et repart de la
sélection. On vérifie aussi la persistance du checkpoint, le chargement
(_charger_jobs → « resuming ») et le relançage (_relancer_jobs_interrompus).
"""
import os
import sys
import tempfile
import json
import asyncio
from pathlib import Path

# Le checkpoint et les artefacts doivent tomber sur le disque persistant
# simulé (DIR_BASE) AVANT l'import de app.
_TMP = tempfile.mkdtemp(prefix="test_resumable_")
os.environ["DIR_BASE"] = _TMP

sys.path.insert(0, "/home/user/-")
import app  # noqa: E402


def _faux_chemin_mp4(dossier: Path) -> Path:
    chemin = dossier / "finale.mp4"
    chemin.write_bytes(b"\x00fake-mp4")
    return chemin


def test_checkpoint_persiste_et_charge():
    """checkpoint_sauvegarder écrit jobs.json ; _charger_jobs le restaure en « resuming »."""
    job = {
        "job_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "type": "rst", "owner": "sess",
        "status": "running", "progress": 30, "detail": "recherche",
        "checkpoint": {"etapes": {}, "reprise_etape": ""},
    }
    app.JOBS["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"] = job  # comme _demarrer_job en production
    ctx = app.ContexteJob("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", job)
    ctx.checkpoint_sauvegarder("recherche", {"script": {"hook": "H"}, "noms": ["bmw"]})

    fichier = app._fichier_jobs()
    assert fichier.exists(), "jobs.json n'a pas été écrit"
    donnees = json.loads(fichier.read_text(encoding="utf-8"))
    assert "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" in donnees["jobs"]
    assert donnees["jobs"]["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["checkpoint"]["reprise_etape"] == "recherche"

    # Simule un redémarrage : on vide JOBS puis on recharge.
    app.JOBS.clear()
    app._charger_jobs()
    assert "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" in app.JOBS
    assert app.JOBS["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["status"] == "resuming"
    assert app.JOBS["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["checkpoint"]["reprise_etape"] == "recherche"
    print("OK checkpoint persiste + charge en 'resuming'")


def test_relancer_jobs_interrompus():
    """_relancer_jobs_interrompus relance un job 'resuming' via la fabrique reconstruite."""
    job = {
        "job_id": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "type": "rst", "owner": "sess",
        "status": "resuming", "progress": 0, "detail": "reprise",
        "payload": {"lien": "https://www.tiktok.com/@x/video/1", "fournisseur": "gemini"},
        "checkpoint": {"etapes": {}, "reprise_etape": ""},
    }
    app.JOBS["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] = job

    async def _lancer():
        # _relancer_jobs_interrompus utilise asyncio.create_task : il faut une loop.
        app._relancer_jobs_interrompus()
        assert "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" in app.JOB_TASKS, "le job n'a pas été relancé"
        assert app.JOBS["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["status"] == "queued"
        t = app.JOB_TASKS.pop("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")
        t.cancel()

    asyncio.run(_lancer())
    print("OK _relancer_jobs_interrompus relance le job")


def test_produire_rst_saute_recherche_quand_checkpoint_existe():
    """Avec un checkpoint 'recherche', _produire_rst ne doit PAS refaire l'analyse/recherche."""
    appels = {"analyse": 0, "recherche": 0, "selection": 0, "montage": 0, "livraison": 0}

    async def faux_donnees_tikwm(*a, **kw):
        appels["analyse"] += 1
        return {}

    async def faux_generer_script(*a, **kw):
        appels["analyse"] += 1
        return {"hook": "H", "corps": "C", "mot_cle_broll": "car"}, {}

    async def faux_analyse_visuel(*a, **kw):
        appels["analyse"] += 1
        return {"sujet": ""}, "erreur"

    async def faux_extraire_noms(*a, **kw):
        appels["recherche"] += 1
        return ["bmw"], {}

    async def faux_extraire_sujet(*a, **kw):
        appels["recherche"] += 1
        return {"sujet": "bmw"}, {}

    async def faux_decouvrir_publique(*a, **kw):
        appels["recherche"] += 1
        return []

    def faux_selectionner(trouves, *a, **kw):
        appels["selection"] += 1
        selectionnees = [{"url": "https://tiktok.com/v1", "nom": "bmw", "duree": 15, "video_id": "v1"}]
        return selectionnees, selectionnees

    async def faux_montage(**kw):
        appels["montage"] += 1
        chemin = _faux_chemin_mp4(app.DOSSIER_TRAVAIL)
        return {"path": chemin}

    async def faux_envoyer_script(*a, **kw):
        return None

    async def faux_livrer(*a, **kw):
        appels["livraison"] += 1
        return {"script_url": "/s.txt", "voix_url": "/v.mp3"}

    def faux_organiser(*a, **kw):
        return {"ok": True}

    orig = {
        "_donnees_tikwm": app._donnees_tikwm, "generer_script": app.generer_script,
        "_analyser_sujet_visuel_captures": app._analyser_sujet_visuel_captures,
        "extraire_noms_rst": app.extraire_noms_rst, "extraire_sujet_rst": app.extraire_sujet_rst,
        "_decouvrir_publique": app._decouvrir_publique,
        "_selectionner_sources_rst": app._selectionner_sources_rst,
        "construire_montage_professionnel": app.construire_montage_professionnel,
        "envoyer_script_et_video": app.envoyer_script_et_video,
        "livrer_script_et_voix": app.livrer_script_et_voix,
        "_organiser_livraison_locale": app._organiser_livraison_locale,
    }
    app._donnees_tikwm = faux_donnees_tikwm
    app.generer_script = faux_generer_script
    app._analyser_sujet_visuel_captures = faux_analyse_visuel
    app.extraire_noms_rst = faux_extraire_noms
    app.extraire_sujet_rst = faux_extraire_sujet
    app._decouvrir_publique = faux_decouvrir_publique
    app._selectionner_sources_rst = faux_selectionner
    app.construire_montage_professionnel = faux_montage
    app.envoyer_script_et_video = faux_envoyer_script
    app.livrer_script_et_voix = faux_livrer
    app._organiser_livraison_locale = faux_organiser
    try:
        job = {
            "job_id": "cccccccccccccccccccccccccccccccc", "type": "rst", "owner": "sess",
            "status": "running", "progress": 42, "detail": "recherche terminée",
            "checkpoint": {
                "etapes": {
                    "recherche": {
                        "script": {"hook": "H", "corps": "C", "mot_cle_broll": "car"},
                        "seed_infos": {"url": "https://tiktok.com/x", "duration": 30},
                        "noms": ["bmw"], "nombre_noms": 3,
                        "sujet": {"sujet": "bmw", "marque": "bmw"},
                        "legende": "légende", "auteur": "auteur", "identifiant_depart": "123",
                        "trouves": [{"video_id": "v1", "url": "https://tiktok.com/v1",
                                     "nom": "bmw", "duree": 15, "title": "t"}],
                        "requetes_reelles": ["bmw"], "echecs_recherche": [],
                    }
                },
                "reprise_etape": "recherche",
            },
        }
        ctx = app.ContexteJob("cccccccccccccccccccccccccccccccc", job)
        requete = app.RequeteRst(lien="https://www.tiktok.com/@x/video/1", fournisseur="gemini")
        resultat = asyncio.run(app._produire_rst(requete, ctx, "sess"))

        assert appels["analyse"] == 0, f"analyse rejouée : {appels}"
        assert appels["recherche"] == 0, f"recherche rejouée : {appels}"
        assert appels["selection"] == 1, f"sélection non exécutée : {appels}"
        assert appels["montage"] == 1, f"montage non exécuté : {appels}"
        assert appels["livraison"] == 1, f"livraison non exécutée : {appels}"
        assert resultat.get("path") is not None
        # Le checkpoint doit avoir été avancé jusqu'à 'livraison'.
        assert ctx.job["checkpoint"]["reprise_etape"] == "livraison"
        print("OK _produire_rst saute analyse+recherche, repart de la sélection → livraison")
    finally:
        app._donnees_tikwm = orig["_donnees_tikwm"]
        app.generer_script = orig["generer_script"]
        app._analyser_sujet_visuel_captures = orig["_analyser_sujet_visuel_captures"]
        app.extraire_noms_rst = orig["extraire_noms_rst"]
        app.extraire_sujet_rst = orig["extraire_sujet_rst"]
        app._decouvrir_publique = orig["_decouvrir_publique"]
        app._selectionner_sources_rst = orig["_selectionner_sources_rst"]
        app.construire_montage_professionnel = orig["construire_montage_professionnel"]
        app.envoyer_script_et_video = orig["envoyer_script_et_video"]
        app.livrer_script_et_voix = orig["livrer_script_et_voix"]
        app._organiser_livraison_locale = orig["_organiser_livraison_locale"]


def test_supabase_checkpoint_roundtrip():
    """Le snapshot des jobs est synchronisé vers Supabase et restauré après « restart »."""
    saved = {}

    async def faux_televerser(nom, donnees):
        saved["nom"] = nom
        saved["donnees"] = donnees
        return True

    async def faux_telecharger(nom):
        if nom == saved.get("nom"):
            return saved.get("donnees")
        return None

    app.SUPABASE_URL = "https://fake.supabase.co"
    app.SUPABASE_KEY = "cle"
    app.SUPABASE_BUCKET = "vesper"
    orig_put, orig_get = app._supabase_televerser, app._supabase_telecharger
    app._supabase_televerser = faux_televerser
    app._supabase_telecharger = faux_telecharger
    try:
        job = {
            "job_id": "dddddddddddddddddddddddddddddddd", "type": "rst", "owner": "sess",
            "status": "running", "progress": 42, "detail": "recherche",
            "checkpoint": {"etapes": {}, "reprise_etape": ""},
        }
        app.JOBS["dddddddddddddddddddddddddddddddd"] = job
        ctx = app.ContexteJob("dddddddddddddddddddddddddddddddd", job)
        ctx.checkpoint_sauvegarder("recherche", {"script": {"hook": "H"}, "noms": ["bmw"]})

        async def _sync_et_recharge():
            await app._sauvegarder_jobs_externe()
            assert saved["nom"] == "jobs/jobs.json", "snapshot non envoyé à Supabase"
            # Simule un redémarrage Render : disque local vide, checkpoint sur Supabase.
            app.JOBS.clear()
            app.JOB_INDEX.clear()
            await app._charger_jobs_externe()
            assert "dddddddddddddddddddddddddddddddd" in app.JOBS, "job non restauré depuis Supabase"
            assert app.JOBS["dddddddddddddddddddddddddddddddd"]["status"] == "resuming"
            assert app.JOBS["dddddddddddddddddddddddddddddddd"]["checkpoint"]["reprise_etape"] == "recherche"

        asyncio.run(_sync_et_recharge())
        print("OK checkpoint Supabase : sync vers l'extérieur + restauration après restart")
    finally:
        app._supabase_televerser = orig_put
        app._supabase_telecharger = orig_get
        app.SUPABASE_URL = ""
        app.SUPABASE_KEY = ""
        app.SUPABASE_BUCKET = "vesper"


if __name__ == "__main__":
    test_checkpoint_persiste_et_charge()
    test_relancer_jobs_interrompus()
    test_produire_rst_saute_recherche_quand_checkpoint_existe()
    test_supabase_checkpoint_roundtrip()
    print("\n✅ Tous les tests de reprise passent.")
