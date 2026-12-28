import ast
import base64
import dataclasses
import hashlib
import json
import logging
import math
import os
import asyncio
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
import studio_montage


@pytest.fixture(autouse=True)
def nettoyer_etat():
    for task in list(app.JOB_TASKS.values()):
        task.cancel()
    app.JOBS.clear(); app.JOB_TASKS.clear(); app.JOB_INDEX.clear()
    app.SESSIONS_INTEGRATIONS.clear()
    app.QUOTAS_FOURNISSEURS.clear()
    _purger_profils_tests()
    yield
    for task in list(app.JOB_TASKS.values()):
        task.cancel()
    app.JOBS.clear(); app.JOB_TASKS.clear(); app.JOB_INDEX.clear()
    app.SESSIONS_INTEGRATIONS.clear()
    app.QUOTAS_FOURNISSEURS.clear()
    _purger_profils_tests()


def _purger_profils_tests():
    """Retire les fichiers de profils d'entraînement créés par les tests."""
    for fichier in app.DOSSIER_PROFILS_ENTRAINEMENT.glob("*.json"):
        fichier.unlink(missing_ok=True)
    for fichier in app.DOSSIER_PROFILS_ENTRAINEMENT.glob("*.tmp"):
        fichier.unlink(missing_ok=True)


@pytest.fixture
def client():
    with TestClient(app.app) as test_client:
        yield test_client



async def decouverte_publique_vide(_session, **_kwargs):
    """Doublure : aucune source publique (moteurs, archive, miroirs) n'est contactée
    dans les tests unitaires — la chaîne réelle a ses propres tests dédiés."""
    return []


def test_configuration_docker_et_render_contient_les_garde_fous():
    dockerfile = (Path(__file__).parents[1] / "Dockerfile").read_text()
    render = (Path(__file__).parents[1] / "render.yaml").read_text()
    assert "ffmpeg" in dockerfile and "fonts-dejavu-core" in dockerfile and "fonts-liberation" in dockerfile
    assert "--host 0.0.0.0" in dockerfile
    assert "healthCheckPath: /api/sante" in render
    assert 'JOB_TIMEOUT_SECONDES' in render and 'value: "3600"' in render


def test_smoke_accueil_sante_et_statiques(client):
    accueil = client.get("/")
    assert accueil.status_code == 200
    assert "Montage multi-source" in accueil.text
    assert "RsT" in accueil.text
    assert "Lien → vidéo" in accueil.text
    assert "Trouver les vidéos et créer" in accueil.text
    assert "Vidéos trouvées par RsT" in accueil.text
    assert "Mes créations" in accueil.text and "Connexions" in accueil.text and "Paramètres" in accueil.text
    sante = client.get("/api/sante")
    assert sante.status_code == 200
    assert sante.json()["ok"] is True
    assert "ffprobe_installe" in sante.json()
    assert client.get("/static/main.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/job-utils.js").status_code == 200
    config = client.get("/api/config").json()
    assert config["max_links"] == 20
    assert config["analysis_fps"] == 6
    assert config["rst"]["candidats_max"] >= 10
    assert config["rst"]["sources_max"] >= 5



# ======================================================================================
# TIKWM : les recherches publiques exigent une identification de navigateur sur Render
# ======================================================================================


def test_entetes_tikwm_identifient_honnetement_un_navigateur():
    assert app.ENTETES_TIKWM["User-Agent"].startswith("Mozilla/5.0")
    assert app.ENTETES_TIKWM["Accept"] == "application/json, text/plain, */*"
    assert app.ENTETES_TIKWM["Accept-Language"].startswith("fr-FR")
    assert app.ENTETES_TIKWM["Referer"] == "https://www.tikwm.com/"


class _ReponseTikwm:
    status = 200

    def __init__(self, donnees):
        self.donnees = donnees

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self, **_kwargs):
        return self.donnees


class _SessionTikwm:
    def __init__(self, reponses):
        self.reponses = list(reponses)
        self.appels = []

    def get(self, url, **kwargs):
        self.appels.append({"url": url, **kwargs})
        return _ReponseTikwm(self.reponses.pop(0))


def test_appels_tikwm_transmettent_les_entetes_navigateur():
    session = _SessionTikwm([
        {"code": 0, "data": {"play": "https://cdn.example/video.mp4"}},
        {"code": 0, "data": {"title": "Une vraie légende"}},
        {"code": 0, "data": {"videos": []}},
    ])

    assert asyncio.run(app._resoudre_video_tiktok(
        session, "https://www.tiktok.com/@demo/video/123"
    )) == "https://cdn.example/video.mp4"
    assert asyncio.run(app._extraire_texte_tiktok(
        session, "https://www.tiktok.com/@demo/video/123"
    )) == "Une vraie légende"
    assert asyncio.run(app._donnees_tikwm(session, "/feed/search", {"keywords": "demo"})) == {
        "videos": []
    }
    assert len(session.appels) == 3
    assert all(appel["headers"] == app.ENTETES_TIKWM for appel in session.appels)


def test_aucun_appel_tikwm_ne_peut_oublier_les_entetes_navigateur():
    """Garde-fou source : les trois accès TikWM doivent rester protégés à l'avenir."""
    arbre = ast.parse(Path(app.__file__).read_text(encoding="utf-8"))
    fonctions = {
        noeud.name: noeud for noeud in arbre.body
        if isinstance(noeud, ast.AsyncFunctionDef)
        and noeud.name in {"_resoudre_video_tiktok", "_extraire_texte_tiktok", "_donnees_tikwm"}
    }
    assert set(fonctions) == {"_resoudre_video_tiktok", "_extraire_texte_tiktok", "_donnees_tikwm"}
    for nom, fonction in fonctions.items():
        appels_get = [
            noeud for noeud in ast.walk(fonction)
            if isinstance(noeud, ast.Call)
            and isinstance(noeud.func, ast.Attribute)
            and isinstance(noeud.func.value, ast.Name)
            and noeud.func.value.id == "session"
            and noeud.func.attr == "get"
        ]
        assert len(appels_get) == 1, nom
        entete = next((mot for mot in appels_get[0].keywords if mot.arg == "headers"), None)
        assert isinstance(entete.value, ast.Name) and entete.value.id == "ENTETES_TIKWM", nom


@pytest.mark.parametrize("nombre", [1, 4, 20])
def test_api_diagnostic_un_plusieurs_vingt(client, monkeypatch, nombre):
    async def resolveur(_session, url):
        return url

    async def probe(_source, timeout=25):
        return {"duration": 20.0, "width": 720, "height": 1280, "fps": 30.0, "codec": "h264", "size": 10}

    monkeypatch.setattr(app, "_resoudre_video_tiktok", resolveur)
    monkeypatch.setattr(studio_montage, "sonder_video", probe)
    liens = [f"https://www.tiktok.com/@test/video/{10000 + i}?q=x" for i in range(nombre)]
    response = client.post("/api/montage/diagnostic", json={"liens_videos": liens})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["valid_count"] == nombre
    assert data["invalid_count"] == 0
    assert all("?" not in url for url in data["links"])
    assert data["estimated_seconds"] > 0


def test_une_source_indisponible_ne_condamne_pas_les_autres(client, monkeypatch):
    async def resolveur(_session, url):
        if url.endswith("/222"):
            raise app.ErreurApp("TikWM inaccessible (503)")
        return url

    async def probe(_source, timeout=25):
        return {"duration": 15.0, "width": 720, "height": 1280, "fps": 24.0, "codec": "h264", "size": 10}

    monkeypatch.setattr(app, "_resoudre_video_tiktok", resolveur)
    monkeypatch.setattr(studio_montage, "sonder_video", probe)
    response = client.post("/api/montage/diagnostic", json={"liens_videos": [
        "https://www.tiktok.com/@test/video/111",
        "https://www.tiktok.com/@test/video/222",
        "https://www.tiktok.com/@test/video/333",
    ]})
    assert response.status_code == 200
    data = response.json()
    assert data["valid_count"] == 2
    assert data["invalid_count"] == 1
    assert "TikWM inaccessible" in data["errors"][0]["error"]


def test_api_rejette_lien_invalide_avant_job(client):
    response = client.post("/api/jobs/montage", json={
        "hook": "Accroche", "corps": "Corps.", "liens_videos": ["https://example.com/video/1"]
    })
    assert response.status_code == 400
    assert "Aucune vidéo source valide" in response.json()["detail"]


def test_idempotence_double_clic_et_reprise_apres_actualisation(client, monkeypatch):
    gate = asyncio.Event()

    async def production(_requete, contexte, _session_id=""):
        contexte.update(statut="analysing", progress=50, detail="Analyse 1/1")
        await gate.wait()
        return {"url": "/videos/factice.mp4", "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "_produire_montage", production)
    payload = {
        "hook": "Une accroche forte",
        "corps": "Voici le corps du script.",
        "liens_videos": ["https://www.tiktok.com/@test/video/123"],
        "idempotency_key": "clic-unique"
    }
    first = client.post("/api/jobs/montage", json=payload)
    second = client.post("/api/jobs/montage", json=payload)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert second.json()["reused"] is True

    job_id = first.json()["job_id"]
    # Une nouvelle requête GET avec le cookie représente le suivi repris après refresh.
    status = client.get(f"/api/jobs/{job_id}")
    assert status.status_code == 200
    assert status.json()["job_id"] == job_id
    assert status.json()["status"] in {"queued", "validating", "analysing"}

    # Libère proprement la coroutine sur la boucle du TestClient via l'annulation API.
    cancelled = client.post(f"/api/jobs/{job_id}/cancel", json={})
    assert cancelled.status_code == 200


def test_lot_de_six_projets_independants_et_historique(client, monkeypatch):
    gate = asyncio.Event()

    async def production(requete, contexte, _session_id=""):
        contexte.update(statut="analysing", progress=35, detail=f"Analyse de {requete.titre}")
        await gate.wait()
        return {"url": f"/videos/{requete.idempotency_key}.mp4"}

    monkeypatch.setattr(app, "_produire_montage", production)
    projets = [{
        "titre": f"Projet {index + 1}",
        "hook": f"Accroche {index + 1}",
        "corps": f"Corps différent {index + 1}.",
        "liens_videos": [f"https://www.tiktok.com/@test/video/{1000 + index}"],
        "idempotency_key": f"projet-{index + 1}",
    } for index in range(6)]
    response = client.post("/api/jobs/montage/batch", json={
        "projets": projets, "idempotency_key": "lot-six"
    })
    assert response.status_code == 202, response.text
    assert response.json()["count"] == 6
    assert len({job["job_id"] for job in response.json()["jobs"]}) == 6

    history = client.get("/api/jobs")
    assert history.status_code == 200
    jobs = history.json()["jobs"]
    assert len(jobs) == 6
    assert {job["title"] for job in jobs} == {f"Projet {index + 1}" for index in range(6)}
    assert all(job["batch_total"] == 6 for job in jobs)
    assert history.json()["retention_seconds"] >= 6 * 60 * 60

    # L'historique reste accessible après l'équivalent d'une heure.
    for job in app.JOBS.values():
        job["created_at"] -= 3600
        job["updated_at"] -= 3600
    assert len(client.get("/api/jobs").json()["jobs"]) == 6

    for job_id in list(app.JOBS):
        client.post(f"/api/jobs/{job_id}/cancel", json={})


def test_lot_refuse_plus_de_six_projets(client):
    projet = {
        "titre": "Projet", "hook": "Accroche", "corps": "Corps.",
        "liens_videos": ["https://www.tiktok.com/@test/video/123"],
    }
    response = client.post("/api/jobs/montage/batch", json={"projets": [projet] * 7})
    assert response.status_code == 422


def test_limite_estimee_demande_confirmation(client):
    response = client.post("/api/jobs/montage", json={
        "hook": "Accroche", "corps": "Corps.",
        "liens_videos": ["https://www.tiktok.com/@test/video/123"],
        "estimated_seconds": 1300, "accepter_risque": False,
    })
    assert response.status_code == 409
    assert "Confirme" in response.json()["detail"]


def test_drive_automatique_reussite_et_echec(tmp_path, monkeypatch):
    session_id = "a" * 48
    app.SESSIONS_INTEGRATIONS[session_id] = {"google_drive": {"access_token": "secret"}}
    fichier = tmp_path / "video.mp4"; fichier.write_bytes(b"video")

    async def succes(_session, _chemin):
        return {"id": "drive-id", "name": "video.mp4", "url": "https://drive.google.com/open?id=drive-id"}

    monkeypatch.setattr(app, "_sauvegarder_sur_drive", succes)
    contexte = app.ContexteJob("job-drive-ok", {"status": "uploading", "progress": 0})
    resultat = asyncio.run(app._sauvegarde_auto_drive(contexte, session_id, fichier))
    assert resultat["status"] == "completed"
    assert resultat["url"].startswith("https://drive.google.com/")

    async def echec(_session, _chemin):
        raise app.ErreurApp("quota Drive temporairement indisponible")

    monkeypatch.setattr(app, "_sauvegarder_sur_drive", echec)
    contexte = app.ContexteJob("job-drive-ko", {"status": "uploading", "progress": 0})
    resultat = asyncio.run(app._sauvegarde_auto_drive(contexte, session_id, fichier))
    assert resultat["status"] == "failed"
    assert "quota Drive" in resultat["error"]


def test_mode_qualite_affine_l_encodage():
    rapide = app._configuration_montage("rapide")
    qualite = app._configuration_montage("qualite")
    assert qualite.crf < rapide.crf
    assert qualite.crf >= 14


def _attendre_job(client, job_id, delai=30.0):
    """Interroge un job jusqu'à un état final (les recherches RsT sont cadencées)."""
    limite = time.time() + delai
    while time.time() < limite:
        etat = client.get(f"/api/jobs/{job_id}")
        assert etat.status_code == 200, etat.text
        if etat.json()["status"] in {"completed", "failed", "cancelled"}:
            return etat.json()
        time.sleep(0.25)
    raise AssertionError("Le job n'a pas atteint d'état final dans le délai imparti.")


def test_rst_trouve_de_vraies_videos_puis_monte(client, monkeypatch):
    appels = []
    appels_search = []

    async def donnees_tikwm(_session, chemin, params):
        appels.append((chemin, dict(params)))
        premier_search = not appels_search
        if chemin == "/feed/search":
            appels_search.append(dict(params))
        if chemin == "/":
            return {
                "id": "111", "title": "Recette de pancakes faciles #cuisine #food",
                "duration": 21, "author": {"unique_id": "chef", "nickname": "Chef"},
            }
        if chemin == "/user/posts":
            # Flux RsT nouveau : on ne cherche plus les publications du compte,
            # mais directement par sujet. Ce mock reste pour la sécurité.
            return {"videos": []}
        if chemin == "/feed/search":
            # Chaque nom du TOP N ramène ses propres vidéos, jamais les mêmes.
            mot = params["keywords"]
            videos = [
                {"video_id": f"2{abs(hash(mot)) % 900:03d}{i}", "title": f"{mot} {i}",
                 "duration": 14 + i % 3, "author": {"unique_id": f"auteur_{i}"}}
                for i in range(8)
            ]
            # Vidéos hors durée : ajoutées une fois pour le premier mot-clé cherché.
            if premier_search:
                videos.extend([
                    {"video_id": "900", "title": "trop long", "duration": 400,
                     "author": {"unique_id": "auteur_x"}},
                    {"video_id": "901", "title": "trop court", "duration": 2,
                     "author": {"unique_id": "auteur_x"}},
                    {"video_id": "902", "title": "durée inconnue", "duration": None,
                     "author": {"unique_id": "auteur_x"}},
                ])
            return {"videos": videos}
        raise AssertionError(f"endpoint TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Le sujet visuel est extrait par IA ; dans ce test on ne le simule pas pour
    # garder le flux TOP N classique (la recherche par sujet est testée séparément).
    async def extraire_sujet_vide(*_args, **_kw):
        return ({"sujet": "", "requetes": []}, app.ResultatTexte(texte="{}", fournisseur="groq"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_vide)

    async def script(_texte, *_args):
        return (
            {"hook": "Hook RsT", "corps": "Corps du script RsT.", "mot_cle_broll": "cuisine maison"},
            # Le script a été écrit par Groq après une bascule journalisée depuis Gemini :
            # le travail doit le signaler tel quel dans son suivi.
            app.ResultatTexte(
                texte="{}", fournisseur="groq",
                bascules=["Gemini → Groq (quota 429)"],
            ),
        )

    monkeypatch.setattr(app, "generer_script", script)

    montages = []

    async def montage_fake(**kwargs):
        montages.append(kwargs)
        return {
            "url": "/videos/rst.mp4", "path": app.DOSSIER_VIDEOS / "rst.mp4",
            "sources": [], "source_errors": [],
        }

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    response = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@chef/video/111?is_copy_url=1",
        "mode": "rapide", "intensite_transitions": 1,
    })
    assert response.status_code == 202, response.text
    job = _attendre_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert job["url"] == "/videos/rst.mp4"
    # Ligne « IA utilisée » du suivi : le fournisseur réellement utilisé et la bascule.
    assert job["fournisseur_texte"] == "Groq"
    assert job["bascules_fournisseur"] == ["Gemini → Groq (quota 429)"]
    assert job["script"]["hook"] == "Hook RsT"

    # Vidéos réellement trouvées : seed exclue, plafonnées au maximum configuré.
    trouves = job["found_videos"]
    assert 20 <= len(trouves) <= app.CONFIG.rst_candidats_max
    # Pipeline TOP N : trois noms par défaut, une recherche TikTok par nom.
    assert job["nombre_noms"] == 3
    assert 1 <= len(job["noms"]) <= 3
    recherches = [params["keywords"] for chemin, params in appels if chemin == "/feed/search"]
    assert recherches == job["noms"]
    assert all(v["video_id"] != "111" for v in trouves)
    assert all(v["url"].startswith("https://www.tiktok.com/@") for v in trouves)
    retenues = [v for v in trouves if v["selected"]]
    # Fenêtre de 30 min : le plafond prudent n'est plus 9 min 30 mais 19 min.
    assert job["plafond_reel"] <= app.PLAFOND_ESTIMATION_MONTAGE
    assert 4 <= len(retenues) <= app.CONFIG.rst_sources_max
    ecartees_temps = [
        v for v in trouves
        if not v["selected"] and "limite de temps Render" in v.get("rejet", "")
    ]
    assert ecartees_temps

    # Les durées hors limites sont signalées honnêtement, jamais retenues.
    hors_limites = [v for v in trouves if v["video_id"] in {"900", "901", "902"}]
    assert hors_limites
    assert all(not v["selected"] and v["rejet"] for v in hors_limites)

    # Le montage reçoit exactement les sources retenues et les réglages demandés.
    assert len(montages) == 1
    assert montages[0]["liens"] == [v["url"] for v in retenues]
    assert montages[0]["intensite_transitions"] == 1
    assert montages[0]["resolution"] == "720"
    assert montages[0]["hook"] == "Hook RsT"

    # La vidéo de départ devient RÉFÉRENCE DE STYLE (pas de contenu) et le mode
    # « pertinence visuelle stricte » est actif : lien normalisé, plans ≤ 5 s.
    assert montages[0]["lien_reference"] == "https://www.tiktok.com/@chef/video/111"
    assert montages[0]["reference_optionnelle"] is True
    assert montages[0]["config"].exiger_pertinence_visuelle is True
    assert montages[0]["config"].duree_max_plan == app.RST_DUREE_MAX_PLAN == 5.0
    # Aucune voix importée : la vidéo finale reste muette (export sans piste audio).
    assert montages[0]["voix_off"] is None

    # Les recherches réellement effectuées sont exposées, l'historique aussi.
    assert any("cuisine" in requete for requete in job["search_queries"])
    historique = client.get("/api/jobs").json()["jobs"]
    assert any(
        entree["type"] == "rst" and entree.get("found_count") == len(trouves)
        for entree in historique
    )


def test_rst_rejette_lien_non_tiktok(client):
    response = client.post("/api/jobs/rst", json={"lien": "https://example.com/article"})
    assert response.status_code == 400
    assert "invalide" in response.json()["detail"]


def test_rst_ecarte_les_videos_generiques_pour_un_sujet_telephone(client, monkeypatch):
    """Échec réel du 3 octobre : un plan de skyline de Dubaï (Burj Khalifa) monté sur
    un script « TOP 3 téléphone ». Pour un sujet téléphone, une source voyage/skyline
    sans aucun mot tech ne doit jamais être retenue, même si elle est « jolie »."""
    telephone = [
        {"video_id": "p1", "title": "TOP 3 telephone a acheter #telephone #samsung",
         "duration": 14, "author": {"unique_id": "actu"}},
        {"video_id": "p2", "title": "test smartphone en main", "duration": 15,
         "author": {"unique_id": "actu"}},
        {"video_id": "p3", "title": "comparatif ecran iphone vs galaxy", "duration": 13,
         "author": {"unique_id": "actu"}},
        {"video_id": "p4", "title": "batterie du telephone test", "duration": 16,
         "author": {"unique_id": "actu"}},
    ]
    generiques = [
        {"video_id": "g1", "title": "DUBAI 4K skyline travel vlog", "duration": 14,
         "author": {"unique_id": "actu"}},
        {"video_id": "g2", "title": "voyage dubai burj khalifa sunset", "duration": 15,
         "author": {"unique_id": "actu"}},
    ]

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {
                "id": "77", "title": "TOP 3 telephones a eviter #telephone #iphone",
                "duration": 21, "author": {"unique_id": "actu"},
            }
        if chemin == "/user/posts":
            # Flux RsT nouveau : on ne cherche plus les publications du compte.
            return {"videos": []}
        if chemin == "/feed/search":
            # Recherche par sujet : retourne les vidéos téléphone et génériques
            # pour que le filtre de pertinence puisse les trier.
            return {"videos": [*telephone, *generiques]}
        raise AssertionError(f"endpoint TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Le sujet visuel est « téléphone » : la recherche TikTok se fait par sujet,
    # pas par publications du compte.
    async def extraire_sujet_telephone(*_args, **_kw):
        return ({"sujet": "téléphone", "action": "tenir en main", "marque": "",
                 "requetes": ["téléphone"]}, app.ResultatTexte(texte="{}", fournisseur="gemini"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_telephone)

    async def script(_texte, *_args):
        return ({"hook": "Hook téléphone", "corps": "Corps du script téléphone.",
                "mot_cle_broll": "téléphone en main"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    montages = []

    async def montage_fake(**kwargs):
        montages.append(kwargs)
        return {"url": "/videos/rst_tel.mp4", "path": app.DOSSIER_VIDEOS / "rst_tel.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    response = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@actu/video/77",
    })
    assert response.status_code == 202, response.text
    job = _attendre_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    # La carte « Vidéos trouvées par RsT » garde l'origine réelle et explique les rejets.
    trouves = job["found_videos"]
    par_id = {v["video_id"]: v for v in trouves}
    assert set(par_id) == {"p1", "p2", "p3", "p4", "g1", "g2"}
    for vid in ("g1", "g2"):
        assert par_id[vid]["selected"] is False
        assert "hors sujet" in par_id[vid]["rejet"]
        assert par_id[vid]["origin"]  # origine réelle conservée
    # Les sources téléphone sont retenues et envoyées au montage, jamais les autres.
    retenues = [v for v in trouves if v["selected"]]
    assert {v["video_id"] for v in retenues} == {"p1", "p2", "p3", "p4"}
    assert montages[0]["liens"] == [v["url"] for v in retenues]
    assert all("tiktok.com/@" in lien for lien in montages[0]["liens"])
    # Référence de style = vidéo de départ normalisée, mode strict actif.
    assert montages[0]["lien_reference"] == "https://www.tiktok.com/@actu/video/77"
    assert montages[0]["config"].exiger_pertinence_visuelle is True


def test_rst_aucune_video_trouvee_echoue_honnetement(client, monkeypatch):
    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {"id": "111", "title": "Sujet très pointu #rare", "duration": 12,
                    "author": {"unique_id": "auteur"}}
        return {"videos": []}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Le sujet visuel n'est pas identifiable : pas de recherche par sujet.
    async def extraire_sujet_vide(*_args, **_kw):
        return ({"sujet": "", "requetes": []}, app.ResultatTexte(texte="{}", fournisseur="gemini"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_vide)

    async def script(_texte, *_args):
        return ({"hook": "Hook", "corps": "Corps.", "mot_cle_broll": "rare"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    response = client.post("/api/jobs/rst", json={"lien": "https://www.tiktok.com/@auteur/video/111"})
    assert response.status_code == 202
    job = _attendre_job(client, response.json()["job_id"])
    assert job["status"] == "failed"
    assert "aucune autre vidéo TikTok" in job["error"]


# ======================================================================================
# RÉSILIENCE GEMINI : 503 « high demand », chaîne de modèles et backoff
# ======================================================================================


class _HorlogeGemini:
    """Horloge virtuelle pour tester des timeouts longs sans attendre en temps réel."""

    def __init__(self) -> None:
        self.secondes = 0.0

    def monotonic(self) -> float:
        return self.secondes

    def time(self) -> float:
        return 1_800_000_000.0 + self.secondes

    def avancer(self, secondes: float) -> None:
        self.secondes += secondes


class _ScenarioReponseGemini:
    def __init__(
        self,
        statut: int = 200,
        texte: str = "{}",
        *,
        headers: dict[str, str] | None = None,
        delai: float = 0.0,
        ne_repond_jamais: bool = False,
        exception: Exception | None = None,
    ) -> None:
        self.statut = statut
        self.texte = texte
        self.headers = headers or {}
        self.delai = delai
        self.ne_repond_jamais = ne_repond_jamais
        self.exception = exception


_TIMEOUT_GEMINI_IMMEDIAT = object()
_GEMINI_NE_REPOND_JAMAIS = object()


class _FausseReponseGemini:
    def __init__(self, programme: _ScenarioReponseGemini, timeout, horloge=None) -> None:
        self.status = programme.statut
        self.headers = dict(programme.headers)
        self._texte = programme.texte
        self._timeout = timeout
        self._horloge = horloge
        self._delai = programme.delai
        self._ne_repond_jamais = programme.ne_repond_jamais
        self._exception = programme.exception

    async def _attendre(self, secondes: float) -> None:
        if secondes <= 0:
            return
        if self._horloge is not None:
            self._horloge.avancer(secondes)
        else:
            await asyncio.sleep(secondes)

    async def text(self) -> str:
        return self._texte

    async def __aenter__(self):
        if self._exception is not None:
            raise self._exception

        timeout_total = getattr(self._timeout, "total", None)
        if self._ne_repond_jamais:
            if timeout_total is None:
                await asyncio.Future()
            await self._attendre(timeout_total)
            raise asyncio.TimeoutError()

        if timeout_total is not None and self._delai > timeout_total:
            await self._attendre(timeout_total)
            raise asyncio.TimeoutError()
        await self._attendre(self._delai)
        return self

    async def __aexit__(self, *_exc):
        return False


class _FausseSessionGemini:
    """Session aiohttp simulée, respectant le timeout de requête ou celui de session."""

    appels: list[str] = []
    details_appels: list[dict] = []
    instants_appels: list[float | None] = []
    timeouts_requete: list[float | None] = []
    timeouts_effectifs: list[float | None] = []
    timeouts_session: list = []
    reponses_par_modele: dict[str, tuple[int, str] | _ScenarioReponseGemini] = {}
    reponses_par_cle_modele: dict[tuple[str, str], tuple[int, str] | _ScenarioReponseGemini] = {}
    reponses_en_file: dict[tuple[str, str], list] = {}
    horloge = None

    def __init__(self, *_args, timeout=None, **_kwargs) -> None:
        self._timeout_session = timeout
        type(self).timeouts_session.append(timeout)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
        modele = url.rsplit("/", 1)[-1].split(":", 1)[0]
        cle = (headers or {}).get("x-goog-api-key", "")
        type(self).appels.append(modele)
        type(self).details_appels.append({"modele": modele, "cle": cle})
        horloge = type(self).horloge
        type(self).instants_appels.append(horloge.monotonic() if horloge is not None else None)
        type(self).timeouts_requete.append(getattr(timeout, "total", None))
        timeout_effectif = timeout if timeout is not None else self._timeout_session
        type(self).timeouts_effectifs.append(getattr(timeout_effectif, "total", None))

        cle_modele = (cle, modele)
        file = type(self).reponses_en_file.get(cle_modele, [])
        if file:
            action = file.pop(0)
        else:
            action = type(self).reponses_par_cle_modele.get(
                cle_modele,
                type(self).reponses_par_modele.get(
                    modele, (503, '{"error":{"code":503,"message":"high demand"}}')
                ),
            )

        if action is _TIMEOUT_GEMINI_IMMEDIAT:
            programme = _ScenarioReponseGemini(exception=asyncio.TimeoutError())
        elif action is _GEMINI_NE_REPOND_JAMAIS:
            programme = _ScenarioReponseGemini(ne_repond_jamais=True)
        elif isinstance(action, _ScenarioReponseGemini):
            programme = action
        else:
            statut, corps = action[:2]
            headers_reponse = action[2] if len(action) > 2 else {}
            programme = _ScenarioReponseGemini(statut, corps, headers=headers_reponse)
        return _FausseReponseGemini(programme, timeout_effectif, type(self).horloge)


REPONSE_GEMINI_OK = '{"candidates":[{"content":{"parts":[{"text":"réponse modèle de secours"}]}}]}'
REPONSE_GEMINI_503 = (
    '{"error":{"code":503,"status":"UNAVAILABLE",'
    '"message":"This model is currently experiencing high demand."}}'
)


@pytest.fixture
def gemini_simule(monkeypatch):
    """Isole les appels Gemini : pas de réseau, pas d'attente réelle."""
    _FausseSessionGemini.appels = []
    _FausseSessionGemini.details_appels = []
    _FausseSessionGemini.instants_appels = []
    _FausseSessionGemini.timeouts_requete = []
    _FausseSessionGemini.timeouts_effectifs = []
    _FausseSessionGemini.timeouts_session = []
    _FausseSessionGemini.reponses_par_modele = {}
    _FausseSessionGemini.reponses_par_cle_modele = {}
    _FausseSessionGemini.reponses_en_file = {}
    _FausseSessionGemini.horloge = None
    monkeypatch.setattr(app.aiohttp, "ClientSession", _FausseSessionGemini)
    monkeypatch.setattr(app, "GEMINI_BACKOFF", (0, 0, 0, 0))
    monkeypatch.setattr(app.CONFIG, "gemini_api_keys", ["cle-de-test"])
    monkeypatch.setattr(app.CONFIG, "gemini_modeles", ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"])
    monkeypatch.setattr(app.CONFIG, "delai_gemini", 120)
    return _FausseSessionGemini


def test_gemini_repli_est_atteignable_apres_timeouts_et_respecte_le_budget(gemini_simule, monkeypatch):
    """Cinq erreurs de délai se replient ; un vrai appel bloqué ne mange pas la réserve."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    gemini_simule.horloge = horloge

    # Round-robin : un timeout simulé sur le premier modèle et la tentative suivante
    # vise déjà le modèle de secours — on ne martèle plus le couple en échec.
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash")] = [
        _TIMEOUT_GEMINI_IMMEDIAT,
    ]
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash-lite": (200, REPONSE_GEMINI_OK),
    }
    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert texte == "réponse modèle de secours"
    assert gemini_simule.appels == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]

    # Rejoue la régression avec une fausse session qui utilise le timeout de session si
    # timeout=... n'est pas fourni (ancien code), et celui de requête sinon (nouveau code).
    gemini_simule.appels = []
    gemini_simule.details_appels = []
    gemini_simule.timeouts_requete = []
    gemini_simule.timeouts_effectifs = []
    gemini_simule.timeouts_session = []
    gemini_simule.reponses_en_file = {}
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": _GEMINI_NE_REPOND_JAMAIS,
        "gemini-2.5-flash-lite": _ScenarioReponseGemini(
            200, REPONSE_GEMINI_OK, delai=0.1
        ),
    }
    app.CONFIG.gemini_api_keys = ["cle-1", "cle-2"]
    app.CONFIG.gemini_modeles = [
        "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"
    ]
    app.CONFIG.delai_gemini = 40

    async def ancienne_implementation():
        debut = app.time.monotonic()
        derniere = None
        async with app.aiohttp.ClientSession(
            timeout=app.aiohttp.ClientTimeout(total=app.CONFIG.delai_gemini, connect=15)
        ) as session:
            for cle in app.random.sample(app.CONFIG.gemini_api_keys, len(app.CONFIG.gemini_api_keys)):
                for modele in app.CONFIG.gemini_modeles:
                    if app.CONFIG.delai_gemini - (app.time.monotonic() - debut) <= 1.0:
                        break
                    url = (
                        "https://generativelanguage.googleapis.com/v1beta/models/"
                        f"{modele}:generateContent"
                    )
                    try:
                        async with session.post(
                            url,
                            headers={"x-goog-api-key": cle},
                            json={},
                        ) as reponse:
                            if reponse.status == 200:
                                return await reponse.text()
                    except asyncio.TimeoutError as exc:
                        derniere = exc
        raise app.ErreurApp(f"Toutes les clés Gemini ont échoué : {derniere}")

    # Avant : une unique requête consomme les 40 s du timeout de session et le repli est sauté.
    with pytest.raises(app.ErreurApp) as erreur_avant:
        asyncio.run(ancienne_implementation())
    assert str(erreur_avant.value).startswith("Toutes les clés Gemini ont échoué")
    assert horloge.monotonic() == pytest.approx(40.0)
    assert gemini_simule.appels == ["gemini-2.5-flash"]
    assert gemini_simule.timeouts_requete == [None]
    assert gemini_simule.timeouts_effectifs == [40.0]

    # Après : le couple principal garde 65 % (26 s), le modèle lite répond à 26,1 s.
    horloge.secondes = 0.0
    gemini_simule.appels = []
    gemini_simule.details_appels = []
    gemini_simule.timeouts_requete = []
    gemini_simule.timeouts_effectifs = []
    gemini_simule.timeouts_session = []
    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert texte == "réponse modèle de secours"
    assert gemini_simule.appels == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    assert horloge.monotonic() == pytest.approx(26.1)
    assert horloge.monotonic() <= app.CONFIG.delai_gemini
    assert gemini_simule.timeouts_requete == pytest.approx([26.0, 14.0])
    assert gemini_simule.timeouts_session[-1].total is None


def test_chaine_de_modeles_par_defaut_et_variable_denvironnement(monkeypatch):
    monkeypatch.delenv("GEMINI_MODELES", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_TIMEOUT_SECONDES", raising=False)
    defaut = app.Config.charger()
    assert defaut.gemini_modeles == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert defaut.delai_gemini == 200
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDES", "10")
    assert app.Config.charger().delai_gemini == 15
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDES", "500")
    assert app.Config.charger().delai_gemini == 300

    monkeypatch.setenv("GEMINI_MODELES", "modele-a, modele-b ,")
    personnalise = app.Config.charger()
    assert personnalise.gemini_modeles[:2] == ["modele-a", "modele-b"]

    render = (Path(__file__).parents[1] / "render.yaml").read_text(encoding="utf-8")
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    assert "GEMINI_MODELES" in render and "GEMINI_MODELES" in readme
    assert '- key: GEMINI_TIMEOUT_SECONDES\n        value: "200"' in render
    assert "| `GEMINI_TIMEOUT_SECONDES` | `200` |" in readme


def test_gemini_503_rotation_une_seule_tentative_par_modele(gemini_simule):
    """Round-robin : le premier modèle est saturé (503 permanent), la tentative
    suivante vise immédiatement le modèle suivant — UNE SEULE tentative sur chaque
    modèle avant le succès (on n'attend plus cinq échecs du couple saturé)."""
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (503, REPONSE_GEMINI_503),
        "gemini-2.5-flash-lite": (200, REPONSE_GEMINI_OK),
    }

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    assert gemini_simule.appels == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    assert gemini_simule.appels.count("gemini-2.5-flash") == 1
    assert gemini_simule.appels.count("gemini-2.5-flash-lite") == 1


def test_gemini_429_bascule_aussi_sur_le_modele_suivant(gemini_simule):
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (429, '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}'),
        "gemini-2.5-flash-lite": (503, REPONSE_GEMINI_503),
        "gemini-2.0-flash": (200, REPONSE_GEMINI_OK),
    }
    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert texte == "réponse modèle de secours"
    # Rotation : une tentative par modèle, dans l'ordre de la chaîne.
    assert gemini_simule.appels == [
        "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"
    ]


def test_gemini_503_total_donne_un_message_clair_en_francais(gemini_simule):
    """Tous les modèles et toutes les clés saturés : message explicite qui porte les
    tentatives réellement effectuées par modèle, sans trace brute ni clé."""
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (503, REPONSE_GEMINI_503),
        "gemini-2.5-flash-lite": (503, REPONSE_GEMINI_503),
        "gemini-2.0-flash": (503, REPONSE_GEMINI_503),
    }

    with pytest.raises(app.ErreurGeminiIndisponible) as erreur:
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    tentatives = 3 * app.GEMINI_TENTATIVES_PAR_MODELE
    detail = (
        "gemini-2.5-flash ×5, gemini-2.5-flash-lite ×5, gemini-2.0-flash ×5"
    )
    assert str(erreur.value) == app.GEMINI_MESSAGE_SATURE.format(
        tentatives=tentatives, detail=detail, cause="saturation 503 persistante"
    )
    assert str(erreur.value).startswith(f"Gemini indisponible après {tentatives} tentatives")
    assert "Réessaie dans quelques minutes" in str(erreur.value)
    assert "cle-de-test" not in str(erreur.value)
    # 3 modèles × 5 tentatives : chaque couple a reçu ses cinq tentatives en rotation.
    assert len(gemini_simule.appels) == tentatives
    # Rotation vérifiée : le premier tour visite les trois modèles, un par un.
    assert gemini_simule.appels[:3] == [
        "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"
    ]


def test_gemini_erreur_definitive_ne_declenche_pas_cinq_tentatives(gemini_simule):
    """Une erreur 400 n'est pas réessayable : on passe tout de suite au modèle suivant."""
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (400, '{"error":{"code":400,"message":"clé invalide"}}'),
        "gemini-2.5-flash-lite": (400, '{"error":{"code":400,"message":"clé invalide"}}'),
        "gemini-2.0-flash": (400, '{"error":{"code":400,"message":"clé invalide"}}'),
    }
    with pytest.raises(app.ErreurApp) as erreur:
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert "Toutes les clés Gemini ont échoué" in str(erreur.value)
    assert len(gemini_simule.appels) == 3


def test_gemini_bascule_sur_une_autre_cle_apres_les_modeles_de_la_premiere(gemini_simule, monkeypatch):
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    app.CONFIG.gemini_api_keys = ["cle-premiere", "cle-seconde"]
    modeles = list(app.CONFIG.gemini_modeles)
    for modele in modeles:
        gemini_simule.reponses_par_cle_modele[("cle-premiere", modele)] = (
            400, '{"error":{"code":400,"message":"requête refusée"}}'
        )
    gemini_simule.reponses_par_cle_modele[("cle-seconde", modeles[0])] = (
        200, REPONSE_GEMINI_OK
    )

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    assert [appel["cle"] for appel in gemini_simule.details_appels[:3]] == [
        "cle-premiere"
    ] * 3
    assert gemini_simule.appels[:3] == modeles
    assert gemini_simule.details_appels[3] == {
        "modele": modeles[0], "cle": "cle-seconde"
    }


def test_gemini_alloue_un_timeout_positif_a_chaque_couple(gemini_simule, monkeypatch):
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    gemini_simule.horloge = horloge
    app.CONFIG.gemini_api_keys = ["cle-1", "cle-2"]
    app.CONFIG.delai_gemini = 200
    for modele in app.CONFIG.gemini_modeles:
        gemini_simule.reponses_par_modele[modele] = (
            400, '{"error":{"code":400,"message":"erreur de test"}}'
        )

    with pytest.raises(app.ErreurApp):
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    # Chaque requête garde au plus 65 % du budget (plafonné à BUDGET_APPEL_GEMINI_MAX,
    # donc 120 × 0,65 = 78 s, et non 200 × 0,65 = 130 s) : la rotation, qui visite
    # tout de suite le couple suivant, conserve toujours 35 % pour la suite.
    budget_plafonnee = max(
        app.BUDGET_COUPLE_MIN,
        min(app.CONFIG.delai_gemini, app.BUDGET_APPEL_GEMINI_MAX) * (1 - app.PART_BUDGET_REPLI),
    )
    assert gemini_simule.timeouts_requete == pytest.approx([budget_plafonnee] * 6)
    assert all(timeout is not None and timeout > 0 for timeout in gemini_simule.timeouts_requete)
    assert len(gemini_simule.details_appels) == 6
    assert gemini_simule.timeouts_session[-1].total is None


def test_gemini_refus_safety_est_definitif_sans_repli(gemini_simule):
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (
            200, '{"promptFeedback":{"blockReason":"SAFETY"}}'
        ),
    }

    with pytest.raises(app.ErreurApp) as erreur:
        asyncio.run(app._appel_gemini_brut([{"text": "contenu"}], temperature=0.5))

    assert len(gemini_simule.appels) == 1
    assert "Gemini a refusé le contenu envoyé" in str(erreur.value)
    assert "SAFETY" in str(erreur.value)
    assert "Toutes les clés Gemini ont échoué" not in str(erreur.value)


def test_gemini_retry_after_est_honore_jusqua_sa_date_pendant_la_rotation(
    gemini_simule, monkeypatch
):
    """Un Retry-After Google est honoré jusqu'à sa date RÉELLE, sans jitter ; pendant
    le refroidissement du couple, la rotation visite les autres modèles au lieu de
    rester bloquée sur le couple en quota."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    gemini_simule.horloge = horloge
    monkeypatch.setattr(app, "GEMINI_BACKOFF", (2, 4, 8, 16))
    pauses = []

    async def sommeil_simule(secondes):
        pauses.append(secondes)
        horloge.avancer(secondes)

    monkeypatch.setattr(app.asyncio, "sleep", sommeil_simule)
    # Le 1er couple épuise son quota (429 + Retry-After: 9) puis réussit ; les deux
    # autres modèles restent saturés en 503 « high demand » (défaut de la fixture).
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash")] = [
        _ScenarioReponseGemini(
            429,
            '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}',
            headers={"Retry-After": "9"},
        ),
        _ScenarioReponseGemini(200, REPONSE_GEMINI_OK),
    ]

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    # Rotation : les deux autres modèles ont été visités pendant le refroidissement.
    modeles_vus = [appel["modele"] for appel in gemini_simule.details_appels]
    assert modeles_vus[:3] == [
        "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"
    ]
    assert gemini_simule.appels[-1] == "gemini-2.5-flash"
    # Le Retry-After est honoré à la date exacte : la seconde tentative du couple
    # retombe exactement 9,0 s après la première — aucune déformation par le jitter.
    instants_flash = [
        instant
        for appel, instant in zip(gemini_simule.details_appels, gemini_simule.instants_appels)
        if appel["modele"] == "gemini-2.5-flash"
    ]
    assert instants_flash == pytest.approx([0.0, 9.0])
    # ... sans pause unique bloquante de 9 s : la rotation a consulté les autres couples.
    assert pauses and all(0.0 < pause < 9.0 for pause in pauses)
    assert sum(pauses) == pytest.approx(9.0)


def test_gemini_retry_after_40_est_respecte_exactement_puis_succes(gemini_simule, monkeypatch):
    """429 avec Retry-After: 40 sur un couple unique : la pause vaut ≈ 40 s exactement
    (aucun jitter sur Retry-After), puis l'appel suivant aboutit."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    gemini_simule.horloge = horloge
    app.CONFIG.gemini_modeles = ["gemini-2.5-flash"]
    pauses = []

    async def sommeil_simule(secondes):
        pauses.append(secondes)
        horloge.avancer(secondes)

    monkeypatch.setattr(app.asyncio, "sleep", sommeil_simule)
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash")] = [
        _ScenarioReponseGemini(
            429,
            '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}',
            headers={"Retry-After": "40"},
        ),
        _ScenarioReponseGemini(200, REPONSE_GEMINI_OK),
    ]

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    assert pauses == [40.0]
    assert gemini_simule.instants_appels == pytest.approx([0.0, 40.0])


def test_gemini_backoff_exponentiel_garde_son_jitter(gemini_simule, monkeypatch):
    """Sans Retry-After, la pause d'un couple suit le backoff (base × 1±jitter) :
    exponentielle (2 puis 4 s) et réellement déformée par le jitter."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    gemini_simule.horloge = horloge
    app.CONFIG.gemini_modeles = ["gemini-2.5-flash"]
    monkeypatch.setattr(app, "GEMINI_BACKOFF", (2, 4, 8, 16))
    # Jitter injecté de façon déterministe : toujours +50 %.
    monkeypatch.setattr(app.random, "uniform", lambda _borne_min, borne_max: borne_max)
    pauses = []

    async def sommeil_simule(secondes):
        pauses.append(secondes)
        horloge.avancer(secondes)

    monkeypatch.setattr(app.asyncio, "sleep", sommeil_simule)
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash")] = [
        _ScenarioReponseGemini(503, REPONSE_GEMINI_503),
        _ScenarioReponseGemini(503, REPONSE_GEMINI_503),
        _ScenarioReponseGemini(200, REPONSE_GEMINI_OK),
    ]

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    # 2 s × 1,5 puis 4 s × 1,5 : progression exponentielle + jitter ±50 % appliqué.
    assert pauses == [3.0, 6.0]
    assert gemini_simule.appels == ["gemini-2.5-flash"] * 3


def test_empreinte_cle_gemini_est_stable_et_ne_revele_pas_la_cle():
    cle = "cle-gemini-ultra-secrete"
    empreinte = app._empreinte_cle(cle)
    assert empreinte == hashlib.sha256(cle.encode("utf-8")).hexdigest()[:6]
    assert app._empreinte_cle(cle) == empreinte
    assert cle not in empreinte


def test_gemini_messages_distinguent_saturation_epuisement_et_delai(gemini_simule, monkeypatch):
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    gemini_simule.horloge = horloge

    # Saturation : le message public reste explicite sur le nombre de tentatives.
    gemini_simule.reponses_par_modele = {
        modele: (503, REPONSE_GEMINI_503) for modele in app.CONFIG.gemini_modeles
    }
    with pytest.raises(app.ErreurGeminiIndisponible) as erreur_sature:
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert str(erreur_sature.value) == app.GEMINI_MESSAGE_SATURE.format(
        tentatives=len(app.CONFIG.gemini_modeles) * app.GEMINI_TENTATIVES_PAR_MODELE,
        detail="gemini-2.5-flash ×5, gemini-2.5-flash-lite ×5, gemini-2.0-flash ×5",
        cause="saturation 503 persistante",
    )

    # Erreurs définitives HTTP ordinaires : c'est un épuisement, pas une saturation ni un délai.
    gemini_simule.appels = []
    gemini_simule.details_appels = []
    gemini_simule.timeouts_requete = []
    gemini_simule.timeouts_effectifs = []
    gemini_simule.timeouts_session = []
    gemini_simule.reponses_par_modele = {
        modele: (400, '{"error":{"code":400,"message":"erreur de test"}}')
        for modele in app.CONFIG.gemini_modeles
    }
    with pytest.raises(app.ErreurApp) as erreur_epuisee:
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert str(erreur_epuisee.value).startswith("Toutes les clés Gemini ont échoué.")
    assert "Délai Gemini dépassé" not in str(erreur_epuisee.value)

    # Un timeout sans couple de secours reçoit son propre message de délai.
    app.CONFIG.gemini_modeles = ["gemini-2.5-flash"]
    app.CONFIG.delai_gemini = 15
    gemini_simule.appels = []
    gemini_simule.details_appels = []
    gemini_simule.timeouts_requete = []
    gemini_simule.timeouts_effectifs = []
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": _GEMINI_NE_REPOND_JAMAIS,
    }
    horloge.secondes = 0.0
    with pytest.raises(app.ErreurApp) as erreur_delai:
        asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))
    assert str(erreur_delai.value).startswith("Délai Gemini dépassé (15s)")
    assert "le repli n'a pas eu lieu" in str(erreur_delai.value)
    assert "Toutes les clés Gemini ont échoué" not in str(erreur_delai.value)
    assert gemini_simule.appels == ["gemini-2.5-flash"]
    assert horloge.monotonic() == pytest.approx(15.0)


# ======================================================================================
# RÉSILIENCE GEMINI : scénarios de travaux complets (503 puis 200, 503 permanent)
# ======================================================================================


def _reponse_gemini_texte(texte: str) -> str:
    """Réponse Gemini 200 transportant `texte` dans son candidat."""
    return json.dumps(
        {"candidates": [{"content": {"parts": [{"text": texte}]}}]}, ensure_ascii=False
    )


def _script_gemini_json(hook: str = "Hook test 503") -> str:
    return json.dumps({
        "hook": hook,
        "corps": "Corps du script test 503.",
        "mot_cle_broll": "gâteau chocolat",
    }, ensure_ascii=False)


def test_gemini_503_puis_200_le_travail_rst_finit_complete(client, monkeypatch, gemini_simule):
    """Scénario métier : Gemini renvoie 503 « high demand » sur le premier modèle, la
    rotation obtient 200 sur le modèle suivant — le travail RsT doit finir
    « completed », jamais échouer sur le 503 du premier modèle."""

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {
                "id": "301", "title": "Gâteau au chocolat facile #recette #cuisine",
                "duration": 20, "author": {"unique_id": "chef", "nickname": "Chef"},
            }
        if chemin == "/user/posts":
            return {"videos": []}
        if chemin == "/feed/search":
            return {"videos": [
                {"video_id": f"3{i:02d}", "title": f"Gâteau numéro {i}",
                 "duration": 12 + i, "author": {"unique_id": "chef"}}
                for i in range(1, 5)
            ]}
        raise AssertionError(f"endpoint TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Le sujet visuel n'est pas identifiable : pas de recherche par sujet.
    async def extraire_sujet_vide(*_args, **_kw):
        return ({"sujet": "", "requetes": []}, app.ResultatTexte(texte="{}", fournisseur="gemini"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_vide)
    # Gemini seul écrit le script : le scénario503→200 doit passer par ses retries.
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "")
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "")

    async def montage_fake(**_kwargs):
        return {
            "url": "/videos/rst_503.mp4", "path": app.DOSSIER_VIDEOS / "rst_503.mp4",
            "sources": [], "source_errors": [],
        }

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    async def livraison_fake(_script, _seed, _noms, budget=None):
        return {
            "script_url": "/videos/script.txt", "script_nom": "script.txt",
            "script_erreur": "", "voix_url": "", "voix_nom": "",
            "voix_erreur": "voix non demandée", "voix_moteur": "edge-tts",
            "livraison_erreur": "",
        }

    monkeypatch.setattr(app, "livrer_script_et_voix", livraison_fake)

    # gemini-2.5-flash est saturé en permanence (503 « high demand ») ; grâce à la
    # rotation, le modèle suivant sert d'abord le script, puis l'extraction des noms.
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": (503, REPONSE_GEMINI_503),
        "gemini-2.5-flash-lite": (
            200, _reponse_gemini_texte(json.dumps(
                {"noms": ["gâteau", "chocolat", "recette"]}, ensure_ascii=False
            )),
        ),
    }
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash-lite")] = [
        (200, _reponse_gemini_texte(_script_gemini_json())),
    ]

    response = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@chef/video/301",
    })
    assert response.status_code == 202, response.text
    job = _attendre_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    # Round-robin : UNE SEULE tentative sur le modèle saturé, puis succès immédiat sur
    # le modèle suivant — le travail ne reste plus bloqué cinq tentatives sur 2.5-flash.
    assert gemini_simule.appels[:2] == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    assert job["script"]["hook"] == "Hook test 503"
    assert job["fournisseur_texte"] == "Gemini"


def test_rst_gemini_503_systematique_echoue_apres_retries_avec_message_explicite(
    client, monkeypatch, gemini_simule
):
    """Scénario métier : Gemini renvoie 503 sans interruption. Chaque couple
    clé/modèle reçoit ses 5 tentatives en rotation (backoff + jitter), puis le travail
    échoue avec « Gemini indisponible après N tentatives » — jamais un échec silencieux."""

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {
                "id": "302", "title": "Tarte aux pommes #recette",
                "duration": 18, "author": {"unique_id": "chef", "nickname": "Chef"},
            }
        return {"videos": []}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Aucun fournisseur de repli : Gemini seul écrit le script, l'échec doit remonter.
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "")
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "")

    async def montage_interdit(**_kwargs):
        raise AssertionError("aucun montage ne doit commencer sans script Gemini")

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_interdit)

    async def livraison_interdite(_script, _seed, _noms, budget=None):
        raise AssertionError("aucune livraison ne doit commencer sans script Gemini")

    monkeypatch.setattr(app, "livrer_script_et_voix", livraison_interdite)

    # Le scénario par défaut du faux serveur est un503 permanent.
    response = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@chef/video/302",
    })
    assert response.status_code == 202, response.text
    job = _attendre_job(client, response.json()["job_id"])

    tentatives = len(app.CONFIG.gemini_modeles) * app.GEMINI_TENTATIVES_PAR_MODELE
    assert job["status"] == "failed"
    assert f"Gemini indisponible après {tentatives} tentatives" in job["error"]
    assert "saturation 503" in job["error"]
    # Le message honnête nomme chaque modèle réellement essayé (×5 en rotation).
    assert "gemini-2.5-flash ×5" in job["error"]
    assert "gemini-2.5-flash-lite ×5" in job["error"]
    assert "gemini-2.0-flash ×5" in job["error"]
    assert "Réessaie dans quelques minutes" in job["error"]
    # Les retries ont réellement eu lieu : 5 tentatives par modèle de la chaîne.
    assert gemini_simule.appels.count("gemini-2.5-flash") == app.GEMINI_TENTATIVES_PAR_MODELE
    assert len(gemini_simule.appels) == tentatives


def test_gemini_429_retry_after_est_respecte_et_le_backoff_prend_un_jitter(
    gemini_simule, monkeypatch
):
    """Un Retry-After Google est honoré tel quel (sans jitter) ; l'échec suivant du
    même couple retombe sur le backoff exponentiel, lui réellement déformé par le
    jitter — la rotation visite les autres modèles pendant les deux refroidissements."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    gemini_simule.horloge = horloge
    monkeypatch.setattr(app, "GEMINI_BACKOFF", (2, 4, 8, 16))
    pauses = []

    async def sommeil_simule(secondes):
        pauses.append(secondes)
        horloge.avancer(secondes)

    monkeypatch.setattr(app.asyncio, "sleep", sommeil_simule)
    gemini_simule.reponses_en_file[("cle-de-test", "gemini-2.5-flash")] = [
        _ScenarioReponseGemini(
            429,
            '{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}',
            headers={"Retry-After": "9"},
        ),
        _ScenarioReponseGemini(503, REPONSE_GEMINI_503),
        _ScenarioReponseGemini(200, REPONSE_GEMINI_OK),
    ]

    texte = asyncio.run(app._appel_gemini_brut([{"text": "bonjour"}], temperature=0.5))

    assert texte == "réponse modèle de secours"
    instants_flash = [
        instant
        for appel, instant in zip(gemini_simule.details_appels, gemini_simule.instants_appels)
        if appel["modele"] == "gemini-2.5-flash"
    ]
    assert len(instants_flash) == 3
    # Le délai demandé par Google prime et n'est jamais déformé : 9,0 s exactement.
    assert instants_flash[:2] == pytest.approx([0.0, 9.0])
    # Le 503 suivant retombe sur le backoff de 2e tentative (4 s × 1±0,5 de jitter).
    base = app.GEMINI_BACKOFF[1]
    attente_backoff = instants_flash[2] - instants_flash[1]
    assert base * (1 - app.GEMINI_JITTER_MAX) <= attente_backoff <= base * (1 + app.GEMINI_JITTER_MAX)
    # Rotation : les autres modèles ont été consultés pendant les refroidissements.
    modeles_vus = {appel["modele"] for appel in gemini_simule.details_appels}
    assert modeles_vus == {"gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"}
    assert gemini_simule.appels[0] == "gemini-2.5-flash"
    assert gemini_simule.appels[-1] == "gemini-2.5-flash"


def test_gemini_budget_parametre_est_la_seule_echeance_des_retries(gemini_simule, monkeypatch):
    """Le budget passé à l'appel borne retries et replis ; aucun temps de retry ne
    s'écoule au-delà — c'est ce budget qui s'impute à la limite globale du travail."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    gemini_simule.horloge = horloge
    app.CONFIG.gemini_modeles = ["gemini-2.5-flash"]
    gemini_simule.reponses_par_modele = {"gemini-2.5-flash": _GEMINI_NE_REPOND_JAMAIS}

    with pytest.raises(app.ErreurGeminiIndisponible) as erreur:
        asyncio.run(app._appel_gemini_brut(
            [{"text": "bonjour"}], temperature=0.5, budget=30.0
        ))

    assert str(erreur.value).startswith("Délai Gemini dépassé (30s)")
    assert horloge.monotonic() <= 30.0
    assert gemini_simule.appels == ["gemini-2.5-flash"]


def test_gemini_rotation_coupee_par_le_budget_donne_un_message_honnete(
    gemini_simule, monkeypatch
):
    """Quand le budget coupe la rotation, le message cite les modèles réellement
    essayés avec leurs comptes, les modèles NON essayés, la cause observée et le
    budget de l'appel — jamais « tous les modèles et toutes les clés » à tort."""
    horloge = _HorlogeGemini()
    monkeypatch.setattr(app, "time", horloge)
    monkeypatch.setattr(app.random, "sample", lambda valeurs, _nombre: list(valeurs))
    gemini_simule.horloge = horloge
    # Deux modèles saturés très lents (12 s par réponse 503) : le budget de 24 s se
    # termine exactement après le 2e échec, avant la première visite du 3e modèle.
    gemini_simule.reponses_par_modele = {
        "gemini-2.5-flash": _ScenarioReponseGemini(503, REPONSE_GEMINI_503, delai=12.0),
        "gemini-2.5-flash-lite": _ScenarioReponseGemini(503, REPONSE_GEMINI_503, delai=12.0),
    }

    with pytest.raises(app.ErreurGeminiIndisponible) as erreur:
        asyncio.run(app._appel_gemini_brut(
            [{"text": "bonjour"}], temperature=0.5, budget=24.0
        ))

    assert gemini_simule.appels == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    assert horloge.monotonic() == pytest.approx(24.0)
    assert str(erreur.value) == (
        "Gemini indisponible après 2 tentatives (gemini-2.5-flash ×1, "
        "gemini-2.5-flash-lite ×1 ; gemini-2.0-flash non essayé avant la fin du "
        "budget de 24 s) — saturation 503 persistante. Réessaie dans quelques minutes."
    )
    assert "cle-de-test" not in str(erreur.value)


def test_controle_qualite_gemini_indisponible_echoue_le_travail_pas_un_rejet(
    tmp_path, monkeypatch
):
    """Fail-closed ≠ indisponibilité : si Gemini ne répond pas (délai ou 5xx après
    retries), le plan reste NON VALIDÉ et le travail échoue avec une erreur explicite —
    jamais un verdict « non conforme » qui dégraderait silencieusement en 0 plan."""
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    clip = {"id": 0, "source": "source_0", "debut": 1.0, "duree": 2.0, "hook": False}
    config = studio_montage.ConfigurationMontage(
        dossier_travail=tmp_path / "travail", dossier_videos=tmp_path / "videos"
    )

    async def faux_extrait(_source, destination, _debut, _duree, _config, _rapporteur):
        destination.write_bytes(b"extrait")
        return destination

    monkeypatch.setattr(studio_montage, "creer_extrait_verification", faux_extrait)

    async def gemini_timeout(_parts, **_kwargs):
        raise asyncio.TimeoutError

    with pytest.raises(studio_montage.ErreurGeminiIndisponible) as erreur_delai:
        asyncio.run(studio_montage.verifier_conformite_extrait(
            clip, source, "https://www.tiktok.com/@demo/video/1", config,
            studio_montage.Rapporteur(lambda **_kw: None, lambda: False, lambda: 300.0),
            gemini_timeout,
        ))
    assert isinstance(erreur_delai.value, studio_montage.ErreurMontage)
    assert getattr(erreur_delai.value, "indisponible", False) is True
    assert "Gemini indisponible" in str(erreur_delai.value)
    assert "plan non validé" in str(erreur_delai.value)
    assert "https://www.tiktok.com/@demo/video/1" in str(erreur_delai.value)

    # Une indisponibilité explicite remontée par l'appel (5xx après retries) garde
    # son message « Gemini indisponible après N tentatives » jusqu'au statut du travail.
    async def gemini_indisponible(_parts, **_kwargs):
        raise app.ErreurGeminiIndisponible(
            "Gemini indisponible après 15 tentatives (saturation 503/429 persistante "
            "sur tous les modèles et toutes les clés). Réessaie dans quelques minutes."
        )

    with pytest.raises(studio_montage.ErreurGeminiIndisponible) as erreur_appel:
        asyncio.run(studio_montage.verifier_conformite_extrait(
            clip, source, "https://www.tiktok.com/@demo/video/1", config,
            studio_montage.Rapporteur(lambda **_kw: None, lambda: False, lambda: 300.0),
            gemini_indisponible,
        ))
    assert "Gemini indisponible après 15 tentatives" in str(erreur_appel.value)


def test_controle_qualite_rejet_valide_exclut_le_plan_sans_echec_de_travail(
    tmp_path, monkeypatch
):
    """Comportement existant conservé : un verdict VALIDE « rejet » exclut seulement
    le plan — ce n'est pas une erreur d'indisponibilité."""
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    clip = {"id": 0, "source": "source_0", "debut": 1.0, "duree": 2.0, "hook": False}
    config = studio_montage.ConfigurationMontage(
        dossier_travail=tmp_path / "travail", dossier_videos=tmp_path / "videos"
    )

    async def faux_extrait(_source, destination, _debut, _duree, _config, _rapporteur):
        destination.write_bytes(b"extrait")
        return destination

    monkeypatch.setattr(studio_montage, "creer_extrait_verification", faux_extrait)

    async def gemini_rejette(_parts, **_kwargs):
        return json.dumps({
            "conforme": False, "personnes_visibles": True, "watermark": False,
            "logo_ajoute": False, "autre_element_superpose": False,
            "texte_non_sous_titre": False, "flou_ou_illisible": False,
            "hors_sujet": False, "action_absente": False, "raisons": ["une main est visible dans le cadre"],
        })

    verdict = asyncio.run(studio_montage.verifier_conformite_extrait(
        clip, source, "https://www.tiktok.com/@demo/video/1", config,
        studio_montage.Rapporteur(lambda **_kw: None, lambda: False, lambda: 300.0),
        gemini_rejette,
    ))
    assert verdict["conforme"] is False
    assert "une main est visible dans le cadre" in verdict["raisons"]
    assert verdict["url"] == "https://www.tiktok.com/@demo/video/1"


def test_controle_qualite_action_absente_seul_ne_bloque_pas_si_sujet_present(
    tmp_path, monkeypatch
):
    """action_absente est un signal souple : un sujet bien présent (hors_sujet
    false) ne peut pas rejeter un plan, même si l'action exacte attendue n'est
    pas visible sur la fenêtre courte. Seuls les drapeaux bloquants excluent."""
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    clip = {"id": 0, "source": "source_0", "debut": 1.0, "duree": 2.0, "hook": False}
    config = studio_montage.ConfigurationMontage(
        dossier_travail=tmp_path / "travail", dossier_videos=tmp_path / "videos"
    )

    async def faux_extrait(_source, destination, _debut, _duree, _config, _rapporteur):
        destination.write_bytes(b"extrait")
        return destination

    monkeypatch.setattr(studio_montage, "creer_extrait_verification", faux_extrait)

    async def gemini_action_absente_seule(_parts, **_kwargs):
        # Sujet present (hors_sujet false), seule l'action attendue n'est pas visible.
        return json.dumps({
            "conforme": False, "personnes_visibles": False, "watermark": False,
            "logo_ajoute": False, "autre_element_superpose": False,
            "texte_non_sous_titre": False, "flou_ou_illisible": False,
            "hors_sujet": False, "action_absente": True,
            "raisons": ["la voiture est garee, elle ne roule pas"],
        })

    verdict = asyncio.run(studio_montage.verifier_conformite_extrait(
        clip, source, "https://www.tiktok.com/@demo/video/1", config,
        studio_montage.Rapporteur(lambda **_kw: None, lambda: False, lambda: 300.0),
        gemini_action_absente_seule,
    ))
    # Le plan est accepte : action_absente ne bloque pas quand le sujet est present.
    assert verdict["conforme"] is True
    assert any("non bloquant" in r for r in verdict["raisons"])


def test_validation_source_gemini_indisponible_n_est_pas_un_rejet_ia(tmp_path, monkeypatch):
    """Une source dont la validation IA est impossible faute de Gemini remonte une
    ErreurGeminiIndisponible — elle ne sera jamais classée « rejected_by_ai »."""
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    config = studio_montage.ConfigurationMontage(
        dossier_travail=tmp_path / "travail", dossier_videos=tmp_path / "videos",
        exiger_validation_ia=True,
    )

    async def faux_apercu(_source, destination, _duree, _config, _rapporteur):
        destination.write_bytes(b"apercu")
        return destination

    async def gemini_indisponible(_parts, **_kwargs):
        raise app.ErreurGeminiIndisponible("Gemini indisponible après 15 tentatives.")

    monkeypatch.setattr(studio_montage, "creer_apercu", faux_apercu)
    with pytest.raises(studio_montage.ErreurGeminiIndisponible) as erreur:
        asyncio.run(studio_montage.analyser_video(
            source, 12.0, [{"id": 0, "texte": "bonjour"}], config,
            studio_montage.Rapporteur(lambda **_kw: None, lambda: False, lambda: 300.0),
            gemini_indisponible,
        ))
    assert getattr(erreur.value, "indisponible", False) is True
    assert "Validation IA indisponible pour source.mp4" in str(erreur.value)
    assert "Gemini indisponible après 15 tentatives" in str(erreur.value)


# ======================================================================================
# VOIX OFF IMPORTÉE
# ======================================================================================


def test_config_publique_expose_rst_et_voix_off(client):
    config = client.get("/api/config").json()
    assert config["rst"]["liens_par_lancement"] == 6
    assert config["voix_off_max_mo"] == 25
    assert ".mp3" in config["voix_off_extensions"]


def test_voix_off_refuse_une_extension_non_audio(client):
    reponse = client.post("/api/voixoff?nom=script.txt", content=b"abc")
    assert reponse.status_code == 400
    assert "Format audio" in reponse.json()["detail"]


def test_voix_off_refuse_un_fichier_vide_ou_trop_lourd(client):
    assert client.post("/api/voixoff?nom=voix.mp3", content=b"").status_code == 400
    trop = client.post(
        "/api/voixoff?nom=voix.mp3",
        content=b"0",
        headers={"Content-Length": str(app.VOIX_OFF_MAX_OCTETS + 1)},
    )
    assert trop.status_code == 413
    assert "25 Mo" in trop.json()["detail"]


def test_voix_off_acceptee_puis_utilisable_et_liee_a_la_session(client, monkeypatch):
    async def sonder(_chemin):
        return 12.5

    monkeypatch.setattr(app, "_sonder_audio", sonder)
    reponse = client.post("/api/voixoff?nom=ma voix.mp3", content=b"faux-audio")
    assert reponse.status_code == 200
    donnees = reponse.json()
    assert donnees["duree"] == 12.5 and donnees["extension"] == ".mp3"
    identifiant = donnees["voix_off"]

    session_id = client.cookies.get("creator_session")
    chemin = app._chemin_voix_off(session_id, identifiant)
    assert chemin is not None and chemin.read_bytes() == b"faux-audio"
    # Une autre session ne peut pas réutiliser l'identifiant d'autrui.
    assert app._chemin_voix_off("une-autre-session", identifiant) is None
    assert app._resoudre_voix_off(session_id, identifiant) == chemin
    chemin.unlink(missing_ok=True)


def test_voix_off_expiree_renvoie_un_message_explicite():
    with pytest.raises(app.ErreurApp) as erreur:
        app._resoudre_voix_off("session-inconnue", "a" * 32)
    assert "n'est plus disponible" in str(erreur.value)
    assert app._resoudre_voix_off("session-inconnue", "") is None


def test_voix_off_refusee_si_ffprobe_ne_trouve_aucune_piste(client, monkeypatch):
    async def sonder(_chemin):
        raise app.ErreurApp("Ce fichier ne contient aucune piste audio exploitable.")

    monkeypatch.setattr(app, "_sonder_audio", sonder)
    reponse = client.post("/api/voixoff?nom=image.wav", content=b"pas-de-son")
    assert reponse.status_code == 400
    assert "aucune piste audio" in reponse.json()["detail"]
    # Le fichier refusé n'est pas conservé sur le disque.
    dossier = app._dossier_voix_off(client.cookies.get("creator_session") or "")
    assert not dossier.is_dir() or not list(dossier.iterdir())


def test_requetes_acceptent_le_champ_voix_off():
    assert app.RequeteRst(lien="https://www.tiktok.com/@a/video/1", voix_off="x" * 32).voix_off
    assert app.RequeteVideo(hook="h", corps="c", mot_cle_broll="m", voix_off="y" * 32).voix_off
    assert app.RequeteMontage(
        hook="h", corps="c", liens_videos=["https://www.tiktok.com/@a/video/1"], voix_off="z" * 32
    ).voix_off


def test_purge_voix_off_supprime_les_fichiers_de_plus_de_six_heures():
    dossier = app._dossier_voix_off("session-purge")
    dossier.mkdir(parents=True, exist_ok=True)
    ancien = dossier / f"{'a' * 32}.mp3"
    ancien.write_bytes(b"vieux")
    vieux = time.time() - app.DUREE_VIE_VOIX_OFF - 60
    os.utime(ancien, (vieux, vieux))
    app._purger_voix_off()
    assert not ancien.exists()


# ======================================================================================
# INTERFACE : RsT multiple (jusqu'à 6 liens) et champs voix off
# ======================================================================================


def test_interface_contient_rst_multiple_et_voix_off():
    racine = Path(__file__).parents[1]
    html = (racine / "static" / "index.html").read_text(encoding="utf-8")
    js = (racine / "static" / "main.js").read_text(encoding="utf-8")
    utils = (racine / "static" / "job-utils.js").read_text(encoding="utf-8")
    css = (racine / "static" / "styles.css").read_text(encoding="utf-8")

    assert 'id="rst-liens"' in html and "0/6 liens" in html
    assert 'id="job-list"' in html
    assert html.count("Voix off") >= 3 and "facultatif" in html
    assert 'id="voix-lien"' in html and 'id="voix-rst"' in html and 'id="voix-montage"' in html
    assert "vesper.rstJobs.v1" in utils and "loadRstJobs" in js
    assert "/api/voixoff" in js and "voix_off" in js
    assert "job-card" in js and "found-bloc" in js
    assert "rst-liens" in js and "parseRstLinks" in js

    # Design approuvé : police Outfit via Google Fonts (preconnect), thème clair/sombre
    # avec [data-theme=dark] fond noir, glassmorphism, logo static/logo.jpg.
    assert "fonts.googleapis.com" in html
    assert "Outfit" in html or "Outfit" in css
    assert "-apple-system" in css
    assert "preconnect" in html
    assert "logo.jpg" in html
    assert '[data-theme="dark"]' in css or "[data-theme=dark]" in css
    assert "--bg:#000000" in css or "--bg: #000000" in css


# ======================================================================================
# PIPELINE RsT « TOP N » : 3 ou 5 noms, une recherche par nom, plans de 5 s maximum
# ======================================================================================


@pytest.mark.parametrize("demande,attendu", [(3, 3), (5, 5), (4, 3), (0, 3), (None, 3), ("x", 3)])
def test_borner_nombre_noms_n_accepte_que_trois_ou_cinq(demande, attendu):
    assert app.borner_nombre_noms_rst(demande) == attendu


def test_noms_rst_nettoyes_dedupliques_et_ordonnes():
    noms = app._deduplique_noms(
        ["  #Paris ", "@Paris", "PARIS", "", "  ", "x", "a" * 60, "Tour Eiffel", "Louvre"], 3
    )
    # Casse et préfixes ignorés pour la déduplication, ordre d'importance préservé.
    assert noms == ["Paris", "Tour Eiffel", "Louvre"]


def test_rst_refuse_un_nombre_de_noms_hors_trois_et_cinq(client):
    response = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@chef/video/111", "nombre_noms": 4,
    })
    assert response.status_code == 422


def test_extraire_noms_rst_prefere_l_ia_puis_retombe_sur_la_legende(monkeypatch):
    # Le routeur de texte n'appelle Gemini que s'il est réellement configuré.
    monkeypatch.setattr(app.CONFIG, "gemini_api_keys", ["cle-de-test"])

    async def ia_ok(_parts, **_kwargs):
        return '{"noms": ["Kylian Mbappé", "Real Madrid", "Bernabéu"]}'

    monkeypatch.setattr(app, "_appel_gemini_brut", ia_ok)
    noms, _ = asyncio.run(app.extraire_noms_rst("Mbappé au Real #football", 3))
    assert noms == ["Kylian Mbappé", "Real Madrid", "Bernabéu"]

    # Gemini indisponible : on retombe sur les mots réellement présents, sans rien inventer.
    async def ia_ko(_parts, **_kwargs):
        raise app.ErreurApp("Gemini saturé")

    monkeypatch.setattr(app, "_appel_gemini_brut", ia_ko)
    replis, _ = asyncio.run(app.extraire_noms_rst("Recette de pancakes #cuisine #food", 3))
    assert replis
    assert all(isinstance(nom, str) and nom.strip() for nom in replis)
    assert "cuisine" in [nom.lower() for nom in replis]


def test_repartir_par_nom_alterne_les_noms_et_relegue_le_fil_auteur():
    candidats = [
        {"video_id": "a1", "nom": "Paris"}, {"video_id": "a2", "nom": "Paris"},
        {"video_id": "b1", "nom": "Lyon"},
        {"video_id": "z1", "nom": ""},
        {"video_id": "c1", "nom": "Nice"}, {"video_id": "c2", "nom": "Nice"},
    ]
    ordonnes = app._repartir_par_nom(candidats, ["Paris", "Lyon", "Nice"])
    # Un tour complet par rang : chaque nom est servi avant que le premier ne se resserve.
    assert [c["video_id"] for c in ordonnes] == ["a1", "b1", "c1", "a2", "c2", "z1"]


def test_rst_score_texte_priorise_le_sujet_et_penalise_le_generique():
    """Score texte simple : le nom recherché et les mots tech montent, une skyline de
    Dubaï sans mot tech coule — uniquement pour un sujet téléphone/produit."""
    assert app._sujet_telephone_rst("TOP 3 téléphones à éviter #samsung", "") is True
    assert app._sujet_telephone_rst("Recette de pancakes faciles #cuisine", "cuisine maison") is False

    def candidate(titre, origine, nom=""):
        return {"title": titre, "origin": origine, "nom": nom}

    sujet = True
    assert app._score_texte_candidat_rst(
        candidate("Test iPhone 15 en main", "recherche « iPhone 15 »", "iPhone 15"), sujet
    ) == 0.95  # nom dans le titre + mot tech
    assert app._score_texte_candidat_rst(
        candidate("top 3 telephone a eviter", "publications de @actu"), sujet
    ) == 0.55   # mot tech, sans nom
    assert app._score_texte_candidat_rst(
        candidate("un lundi comme les autres", "recherche « iPhone 15 »"), sujet
    ) == 0.30   # neutre : aucune promesse inventée
    # Hors sujet : générique (titre OU origine) sans mot tech ni nom dans le titre.
    assert app._score_texte_candidat_rst(
        candidate("DUBAI 4K skyline travel", "recherche « iPhone 15 »", "iPhone 15"), sujet
    ) == 0.0
    assert app._score_texte_candidat_rst(
        candidate("coucher de soleil", "publications de @travel_life"), sujet
    ) == 0.0
    # Un sujet NON téléphone ne subit pas la pénalité voyage : hors périmètre.
    assert app._score_texte_candidat_rst(
        candidate("DUBAI 4K skyline travel", "recherche « pancakes »", "pancakes"), False
    ) == 0.30

    # Le classement met le téléphone devant la skyline, la sélection l'écarte.
    classes = app._classer_candidats_rst([
        {"video_id": "g", "title": "voyage dubai", "origin": "recherche « iPhone 15 »",
         "nom": "iPhone 15", "duration": 12},
        {"video_id": "p", "title": "test iphone 15", "origin": "recherche « iPhone 15 »",
         "nom": "iPhone 15", "duration": 12},
    ], True)
    assert [c["video_id"] for c in classes] == ["p", "g"]
    retenues, tous = app._selectionner_sources_rst([dict(c) for c in classes], 5, 180.0)
    assert [c["video_id"] for c in retenues] == ["p"]
    assert tous[1]["rejet"].startswith("titre hors sujet")


def test_rst_cinq_noms_lance_cinq_recherches_et_couvre_chaque_nom(client, monkeypatch):
    noms_ia = ["Mbappé", "Real Madrid", "Bernabéu", "Vinicius", "Ancelotti"]

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {"id": "42", "title": "Mbappé au Real Madrid", "duration": 18,
                    "author": {"unique_id": "foot"}}
        if chemin == "/user/posts":
            return {"videos": []}
        if chemin == "/feed/search":
            mot = params["keywords"]
            rang = noms_ia.index(mot)
            return {"videos": [
                {"video_id": f"{rang}{i}", "title": f"{mot} {i}", "duration": 12,
                 "author": {"unique_id": f"src{rang}{i}"}}
                for i in range(3)
            ]}
        raise AssertionError(chemin)

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    # Pas de sujet visuel identifiable : la recherche se fait par TOP N.
    async def extraire_sujet_vide(*_args, **_kw):
        return ({"sujet": "", "requetes": []}, app.ResultatTexte(texte="{}", fournisseur="gemini"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_vide)

    async def script(_texte, *_args):
        return ({"hook": "Hook", "corps": "Corps.", "mot_cle_broll": "football"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def noms(_legende, _nombre, _broll="", *_args):
        return (list(noms_ia), None)

    monkeypatch.setattr(app, "extraire_noms_rst", noms)

    recus = []

    async def montage_fake(**kwargs):
        recus.append(kwargs)
        return {"url": "/videos/top5.mp4", "path": app.DOSSIER_VIDEOS / "top5.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    reponse = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@foot/video/42", "nombre_noms": 5,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    assert job["nombre_noms"] == 5
    assert job["noms"] == noms_ia
    # Recherche TikTok directe par nom (pas les publications du compte).
    assert job["search_queries"] == list(noms_ia)
    assert sorted(job["noms_couverts"]) == sorted(noms_ia)  # aucun nom laissé de côté
    # Le montage RsT impose des plans de 5 s maximum, la vidéo de départ sert de
    # référence de style, et le mode pertinence visuelle stricte est actif.
    assert recus[0]["config"].duree_max_plan == app.RST_DUREE_MAX_PLAN == 5.0
    assert recus[0]["lien_reference"] == "https://www.tiktok.com/@foot/video/42"
    assert recus[0]["config"].exiger_pertinence_visuelle is True
    assert recus[0]["voix_off"] is None  # vidéo finale muette sans voix importée


def test_config_publique_expose_le_top_n(client):
    rst = client.get("/api/config").json()["rst"]
    assert rst["noms_choix"] == [3, 5]
    assert rst["noms_defaut"] == 3
    assert rst["duree_max_plan"] == 5.0


def test_interface_propose_le_choix_du_top_n():
    racine = Path(__file__).parents[1]
    html = (racine / "static" / "index.html").read_text(encoding="utf-8")
    js = (racine / "static" / "main.js").read_text(encoding="utf-8")
    assert 'id="rst-noms-choices"' in html
    assert 'data-noms="3"' in html and 'data-noms="5"' in html
    assert "nombre_noms" in js and "rstNombreNoms" in js


# ======================================================================================
# LIVRAISON SÉPARÉE : vidéo muette + script .txt + voix off .mp3 générée par edge-tts
# ======================================================================================


def test_script_txt_ne_contient_que_des_donnees_reelles():
    texte = app.composer_script_txt(
        {"hook": "Le hook", "corps": "Le corps du script.", "mot_cle_broll": "cuisine"},
        {"url": "https://www.tiktok.com/@chef/video/1", "title": "Pancakes", "author": "chef"},
        ["Pancakes", "Chef"],
    )
    assert "Le hook" in texte and "Le corps du script." in texte
    assert "Pancakes, Chef" in texte
    assert "@chef" in texte and "https://www.tiktok.com/@chef/video/1" in texte
    assert "cuisine" in texte
    # La livraison séparée est rappelée dans le fichier lui-même.
    assert "muette" in texte


def test_texte_a_dire_enchaine_hook_et_corps_et_reste_borne():
    assert app.texte_a_dire({"hook": "A", "corps": "B."}) == "A B."
    long = app.texte_a_dire({"hook": "x" * 10_000, "corps": "y" * 10_000})
    assert len(long) == app.VOIX_OFF_TEXTE_MAX


def test_synthese_vocale_refuse_un_script_vide():
    with pytest.raises(app.ErreurApp, match="rien à lire"):
        asyncio.run(app.synthetiser_voix_off("   ", app.DOSSIER_VIDEOS / "vide.mp3"))


def test_synthese_vocale_injoignable_ne_laisse_aucun_fichier(tmp_path, monkeypatch):
    """edge-tts est bloqué sur certains réseaux : l'échec doit être propre et explicite."""
    class CommunicateKo:
        def __init__(self, *_args, **_kwargs):
            pass

        async def save(self, chemin):
            Path(chemin).write_bytes(b"")          # fichier partiel laissé par le module
            raise OSError("speech.platform.bing.com injoignable")

    monkeypatch.setitem(
        __import__("sys").modules, "edge_tts", type("M", (), {"Communicate": CommunicateKo})
    )
    cible = tmp_path / "voix.mp3"
    with pytest.raises(app.ErreurApp, match="Synthèse vocale indisponible"):
        asyncio.run(app.synthetiser_voix_off("Bonjour", cible))
    assert not cible.exists()


def test_livraison_ecrit_le_script_meme_si_la_voix_echoue(monkeypatch):
    async def synthese_ko(_texte, chemin, budget=app.EDGE_TTS_DELAI):
        raise app.ErreurApp("speech.platform.bing.com injoignable")

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_ko)
    livraison = asyncio.run(app.livrer_script_et_voix({"hook": "H", "corps": "C."}))

    assert livraison["script_url"].startswith("/videos/") and livraison["script_url"].endswith(".txt")
    fichier = app.DOSSIER_VIDEOS / Path(livraison["script_url"]).name
    assert fichier.is_file() and "H" in fichier.read_text(encoding="utf-8")
    # Aucun MP3 factice : l'échec est annoncé tel quel.
    assert livraison["voix_url"] == ""
    assert "injoignable" in livraison["voix_erreur"]
    fichier.unlink(missing_ok=True)


def test_livraison_complete_expose_script_et_mp3(monkeypatch):
    async def synthese_ok(_texte, chemin, budget=app.EDGE_TTS_DELAI):
        Path(chemin).write_bytes(b"ID3fauxmp3")
        return 10

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_ok)
    livraison = asyncio.run(app.livrer_script_et_voix({"hook": "H", "corps": "C."}))

    assert livraison["voix_url"].endswith(".mp3")
    assert livraison["voix_nom"] == "voix-off.mp3"
    assert livraison["voix_erreur"] == ""
    assert "edge-tts" in livraison["voix_moteur"]
    # Script et audio sont deux fichiers distincts, livrés côte à côte.
    assert Path(livraison["script_url"]).stem == Path(livraison["voix_url"]).stem
    for url in (livraison["script_url"], livraison["voix_url"]):
        (app.DOSSIER_VIDEOS / Path(url).name).unlink(missing_ok=True)



def test_synthese_vocale_borne_son_delai_au_budget(tmp_path, monkeypatch):
    delais = []

    class DelaiObserve:
        def __init__(self, delai):
            delais.append(delai)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class CommunicateOk:
        def __init__(self, *_args, **_kwargs):
            pass

        async def save(self, chemin):
            Path(chemin).write_bytes(b"ID3fauxmp3")

    monkeypatch.setitem(
        __import__("sys").modules, "edge_tts", type("M", (), {"Communicate": CommunicateOk})
    )
    monkeypatch.setattr(app.asyncio, "timeout", DelaiObserve)
    cible = tmp_path / "voix.mp3"
    assert asyncio.run(app.synthetiser_voix_off("Bonjour", cible, budget=7.5)) == 10
    assert delais == [7.5]


def test_livraison_signale_erreur_ecriture_script_sans_lever(tmp_path, monkeypatch):
    def ecriture_impossible(*_args, **_kwargs):
        raise OSError("disque plein")

    async def synthese_ok(_texte, chemin, budget=app.EDGE_TTS_DELAI):
        Path(chemin).write_bytes(b"ID3fauxmp3")
        return 10

    monkeypatch.setattr(Path, "write_text", ecriture_impossible)
    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_ok)
    livraison = asyncio.run(app.livrer_script_et_voix({"hook": "H", "corps": "C."}))

    assert livraison["script_url"] == ""
    assert "disque plein" in livraison["script_erreur"]
    assert livraison["voix_url"].endswith(".mp3")
    (app.DOSSIER_VIDEOS / Path(livraison["voix_url"]).name).unlink(missing_ok=True)


def test_livraison_saute_la_voix_si_le_budget_est_trop_court(monkeypatch):
    appels = []

    async def synthese_ne_doit_pas_etre_appelee(*_args, **_kwargs):
        appels.append(True)
        raise AssertionError("edge-tts ne doit pas être appelé")

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_ne_doit_pas_etre_appelee)
    livraison = asyncio.run(app.livrer_script_et_voix(
        {"hook": "H", "corps": "C."}, budget=app.EDGE_TTS_MINIMUM - 0.1
    ))

    assert appels == []
    assert livraison["script_url"].endswith(".txt")
    assert livraison["voix_url"] == ""
    assert "ignorée" in livraison["voix_erreur"]
    (app.DOSSIER_VIDEOS / Path(livraison["script_url"]).name).unlink(missing_ok=True)


def test_rst_conserve_le_rendu_si_la_livraison_leve(client, monkeypatch):
    """Un souci tardif de livraison ne doit jamais faire échouer une vidéo déjà rendue."""
    async def donnees_tikwm(_session, chemin, _params):
        if chemin == "/":
            return {
                "id": "7", "title": "Paris prépare les Jeux", "duration": 15,
                "author": {"unique_id": "sport"},
            }
        if chemin == "/user/posts":
            return {"videos": []}
        return {"videos": [
            {"video_id": "source-1", "title": "source", "duration": 11,
             "author": {"unique_id": "auteur"}},
        ]}

    async def script(_texte, *_args):
        return ({"hook": "Paris se prépare", "corps": "Le compte à rebours commence.", "mot_cle_broll": "Paris"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    async def noms(_legende, _nombre, _broll="", *_args):
        return (["Paris"], None)

    async def montage_fake(**_kwargs):
        return {
            "url": "/videos/muet-deja-rendu.mp4",
            "path": app.DOSSIER_VIDEOS / "muet-deja-rendu.mp4",
            "sources": [], "source_errors": [],
        }

    async def livraison_ko(*_args, **_kwargs):
        raise OSError("stockage complémentaire indisponible")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)
    monkeypatch.setattr(app, "generer_script", script)
    monkeypatch.setattr(app, "extraire_noms_rst", noms)
    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)
    monkeypatch.setattr(app, "livrer_script_et_voix", livraison_ko)

    reponse = client.post("/api/jobs/rst", json={"lien": "https://www.tiktok.com/@sport/video/7"})
    job = _attendre_job(client, reponse.json()["job_id"])

    assert job["status"] == "completed", job.get("error")
    assert job["url"] == "/videos/muet-deja-rendu.mp4"
    assert "stockage complémentaire indisponible" in job["livraison_erreur"]


def test_rst_livre_video_muette_script_et_voix_off(client, monkeypatch):
    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {"id": "7", "title": "Match du PSG", "duration": 15,
                    "author": {"unique_id": "sport"}}
        if chemin == "/user/posts":
            return {"videos": []}
        return {"videos": [
            {"video_id": f"s{i}", "title": "source", "duration": 11,
             "author": {"unique_id": f"a{i}"}} for i in range(4)
        ]}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)

    async def script(_texte, *_args):
        return ({"hook": "Le PSG gagne", "corps": "Un but décisif.", "mot_cle_broll": "football"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def noms(_legende, _nombre, _broll="", *_args):
        return (["PSG"], None)

    monkeypatch.setattr(app, "extraire_noms_rst", noms)

    async def montage_fake(**kwargs):
        # La vidéo produite reste muette : aucune voix off n'est passée au montage.
        assert kwargs["voix_off"] is None
        return {"url": "/videos/muet.mp4", "path": app.DOSSIER_VIDEOS / "muet.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    async def synthese_ok(texte, chemin, budget=app.EDGE_TTS_DELAI):
        assert "Le PSG gagne" in texte
        Path(chemin).write_bytes(b"ID3fauxmp3")
        return 10

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_ok)

    reponse = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@sport/video/7",
    })
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    # Trois fichiers distincts, réellement servis par l'application.
    assert job["url"] == "/videos/muet.mp4"
    assert client.get(job["script_url"]).status_code == 200
    assert "Le PSG gagne" in client.get(job["script_url"]).text
    assert client.get(job["voix_url"]).status_code == 200
    for url in (job["script_url"], job["voix_url"]):
        (app.DOSSIER_VIDEOS / Path(url).name).unlink(missing_ok=True)


def test_purge_supprime_aussi_le_script_et_la_voix_off():
    base = "b" * 32
    fichiers = {}
    for extension in ("mp4", "txt", "mp3"):
        chemin = app.DOSSIER_VIDEOS / f"{base}.{extension}"
        chemin.write_bytes(b"x")
        fichiers[extension] = chemin

    app.JOBS["vieux"] = {
        "status": "completed", "updated_at": time.monotonic() - app.DUREE_VIE_JOB - 10,
        "url": f"/videos/{base}.mp4",
        "script_url": f"/videos/{base}.txt",
        "voix_url": f"/videos/{base}.mp3",
    }
    app._purger_jobs()
    assert "vieux" not in app.JOBS
    assert not any(chemin.exists() for chemin in fichiers.values())


def test_config_et_sante_annoncent_la_voix_off_generee(client):
    config = client.get("/api/config").json()
    assert config["voix_off_generee"]["moteur"] == "edge-tts"
    assert config["voix_off_generee"]["gratuit"] is True
    assert config["voix_off_generee"]["livraison"] == "separee"
    assert "voix_off_generee_disponible" in client.get("/api/sante").json()


def test_interface_annonce_la_livraison_separee():
    racine = Path(__file__).parents[1]
    html = (racine / "static" / "index.html").read_text(encoding="utf-8")
    js = (racine / "static" / "main.js").read_text(encoding="utf-8")
    requirements = (racine / "requirements.txt").read_text(encoding="utf-8")
    assert "edge-tts" in html and "edge-tts" in requirements
    assert "script_url" in js and "voix_url" in js
    assert "livraison_erreur" in js and "script_erreur" in js
    assert "Script .txt" in js and "Voix off .mp3" in js
    assert "Vidéo (muette)" in js


# ======================================================================================
# RECHERCHE VIDE : diagnostic honnête et repli sur les mots-clés réels de la légende
# ======================================================================================


def test_rst_recherche_vide_detaille_les_tentatives(client, monkeypatch):
    """Un échec doit dire ce qui a été cherché et ce que ça a donné, sans rien inventer."""
    async def donnees_tikwm(_session, chemin, _params):
        if chemin == "/":
            return {"id": "111", "title": "Sujet pointu sur Bordeaux", "duration": 12,
                    "author": {"unique_id": "auteur"}}
        return {"videos": []}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)

    async def script(_texte, *_args):
        return ({"hook": "Hook", "corps": "Corps.", "mot_cle_broll": "bordeaux"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def noms(_legende, _nombre, _broll="", *_args):
        return (["Bordeaux", "Gironde"], None)

    monkeypatch.setattr(app, "extraire_noms_rst", noms)

    reponse = client.post("/api/jobs/rst", json={"lien": "https://www.tiktok.com/@auteur/video/111"})
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "failed"
    erreur = job["error"]
    assert "aucune autre vidéo TikTok" in erreur
    assert "recherche(s) tentée(s)" in erreur
    # Les noms réellement cherchés apparaissent dans le diagnostic.
    assert "Bordeaux" in erreur and "aucun résultat" in erreur


def test_rst_sans_aucun_nom_elargit_la_recherche_aux_mots_cles(client, monkeypatch):
    """Légende sans nom propre : le repli mots-clés évite de condamner le travail."""
    recherches = []

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            return {"id": "5", "title": "Astuce rangement #maison #diy", "duration": 14,
                    "author": {"unique_id": "brico"}}
        if chemin == "/user/posts":
            return {"videos": []}
        recherches.append(params["keywords"])
        return {"videos": [
            {"video_id": f"r{i}", "title": "trouvée", "duration": 10,
             "author": {"unique_id": f"u{i}"}} for i in range(3)
        ]}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)

    async def script(_texte, *_args):
        return ({"hook": "H", "corps": "C.", "mot_cle_broll": "rangement"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def aucun_nom(_legende, _nombre, _broll="", *_args):
        return ([], None)  # l'IA n'a trouvé aucun nom exploitable

    monkeypatch.setattr(app, "extraire_noms_rst", aucun_nom)

    async def montage_fake(**_kwargs):
        return {"url": "/videos/repli.mp4", "path": app.DOSSIER_VIDEOS / "repli.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    async def synthese(_texte, chemin, budget=app.EDGE_TTS_DELAI):
        Path(chemin).write_bytes(b"ID3")
        return 3

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese)

    reponse = client.post("/api/jobs/rst", json={"lien": "https://www.tiktok.com/@brico/video/5"})
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert job["noms"] == []
    # La recherche élargie s'appuie sur les vrais hashtags / mots de la légende.
    assert recherches
    assert any(mot in {"maison", "diy", "rangement", "astuce"} for mot in recherches)
    assert job["found_videos"]
    for url in (job.get("script_url"), job.get("voix_url")):
        if url:
            (app.DOSSIER_VIDEOS / Path(url).name).unlink(missing_ok=True)


def test_rst_sans_requete_possible_le_dit_clairement(client, monkeypatch):
    """Ni auteur ni nom ni mot-clé : le message doit expliquer pourquoi, pas planter."""
    async def donnees_tikwm(_session, chemin, _params):
        if chemin == "/":
            return {"id": "9", "title": "...", "duration": 10, "author": {"unique_id": ""}}
        return {"videos": []}

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Aucune source publique n'est contactée dans les tests unitaires.
    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_publique_vide)

    async def script(_texte, *_args):
        return ({"hook": "H", "corps": "C.", "mot_cle_broll": ""}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def aucun_nom(_legende, _nombre, _broll="", *_args):
        return ([], None)

    monkeypatch.setattr(app, "extraire_noms_rst", aucun_nom)

    reponse = client.post("/api/jobs/rst", json={"lien": "https://www.tiktok.com/@x/video/9"})
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "failed"
    assert "aucune recherche" in job["error"]
    assert "ni nom ni mot-clé" in job["error"]


def test_urlebird_extrait_vrais_liens_tiktok_sans_inventer_de_donnees():
    """Urlebird : le parseur HTML découvre de vrais liens TikTok par auteur et par mot-clé."""
    html_auteur = """
    <div class="video-listing">
        <div class="thumb">
            <a href="/video/recette-crepes-faciles-7341000000000000001/">
                <img src="thumb1.jpg" />
            </a>
            <div class="info">
                <a href="/user/chef/">@chef</a>
            </div>
        </div>
        <div class="thumb">
            <a href="https://urlebird.com/video/crepes-sucrees-7341000000000000002/"></a>
        </div>
        <div class="thumb">
            <a href="https://www.tiktok.com/@autre_chef/video/7341000000000000003"></a>
        </div>
    </div>
    """
    liens = app._extraire_liens_urlebird(html_auteur, auteur_defaut="chef")
    assert "https://www.tiktok.com/@chef/video/7341000000000000001" in liens
    assert "https://www.tiktok.com/@chef/video/7341000000000000002" in liens
    assert "https://www.tiktok.com/@autre_chef/video/7341000000000000003" in liens
    assert len(liens) == 3


def test_tikwm_403_ne_declenche_pas_de_retry_inutile():
    """Si TikWM répond 403, l'appel échoue immédiatement sans réessais inutiles."""
    appels = []

    class _Session403:
        def get(self, url, **kwargs):
            appels.append(url)
            reponse = _ReponseTikwm({})
            reponse.status = 403
            return reponse

    session = _Session403()
    debut = time.monotonic()
    with pytest.raises(app.ErreurTikwm403):
        asyncio.run(app._donnees_tikwm(session, "/feed/search", {"keywords": "android"}))
    duree = time.monotonic() - debut

    # 403 = IP bloquée : un seul appel, pas de sleep/retry
    assert len(appels) == 1
    assert duree < 0.5


def test_rst_bascule_sur_les_sources_publiques_si_tikwm_recherche_repond_403(client, monkeypatch):
    """En cas de 403 TikWM (blocage IP Render), RsT bascule sur la chaîne publique
    et revalide chaque lien découvert via TikWM /api/ — origines réelles conservées."""
    appels_tikwm = []
    appels_moteurs = []

    async def donnees_tikwm(_session, chemin, params):
        appels_tikwm.append((chemin, dict(params)))
        if chemin == "/":
            url = params.get("url", "")
            if "111" in url:
                # Vidéo de départ
                return {
                    "id": "111", "title": "Comparatif galaxya56 et honormagic7pro #tech",
                    "duration": 20, "author": {"unique_id": "techreview", "nickname": "Tech Review"},
                }
            catalogue = {
                "7341000000000000001": ("techreview", "Unboxing Samsung Galaxy A56", 18),
                "7341000000000000002": ("reviewer2", "Galaxy A56 test complet", 16),
                "7341000000000000003": ("reviewer3", "Honor Magic 7 Pro camera test", 22),
            }
            for vid, (pseudo, titre, duree) in catalogue.items():
                if vid in url:
                    return {"id": vid, "title": titre, "duration": duree,
                            "author": {"unique_id": pseudo, "nickname": pseudo}}
            raise app.ErreurApp(f"Vidéo inconnue : {url}")

        if chemin in {"/user/posts", "/feed/search"}:
            # Simule le 403 réel observé sur Render
            raise app.ErreurTikwm403("TikWM inaccessible (403)")
        raise AssertionError(f"Chemin TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    # Pas de sujet visuel identifiable : pas de recherche par sujet.
    async def extraire_sujet_vide(*_args, **_kw):
        return ({"sujet": "", "requetes": []}, app.ResultatTexte(texte="{}", fournisseur="gemini"))
    monkeypatch.setattr(app, "extraire_sujet_rst", extraire_sujet_vide)

    async def decouvrir_moteur(_session, moteur, *, auteur="", requete="", limite=20, deadline=0.0):
        appels_moteurs.append({"moteur": moteur, "auteur": auteur, "requete": requete})
        if moteur != "duckduckgo":
            return [], "", "aucun résultat"
        if auteur == "techreview":
            return (["https://www.tiktok.com/@techreview/video/7341000000000000001"],
                    "relais jina", "relais de lecture : 1 lien")
        if requete == "Galaxy A56":
            return (["https://www.tiktok.com/@reviewer2/video/7341000000000000002"],
                    "direct", "direct : 1 lien")
        if requete == "Honor Magic 7 Pro":
            return (["https://www.tiktok.com/@reviewer3/video/7341000000000000003"],
                    "relais traduction", "relais de traduction : 1 lien")
        return [], "", "aucun résultat"

    monkeypatch.setattr(app, "_decouvrir_moteur", decouvrir_moteur)

    async def wayback_bloque(_session, *, auteur="", limite=20):
        raise app.ErreurApp("archive web indisponible")

    monkeypatch.setattr(app, "_decouvrir_wayback", wayback_bloque)

    async def urlebird_bloque(_session, *, auteur="", requete="", limite=20):
        raise app.ErreurApp("Urlebird inaccessible (403)")

    monkeypatch.setattr(app, "_source_urlebird", urlebird_bloque)

    async def script(_texte, *_args):
        return ({"hook": "Le duel des smartphones 2026", "corps": "Galaxy A56 face au Magic 7 Pro.", "mot_cle_broll": "smartphone"}, app.ResultatTexte(texte="{}", fournisseur="gemini"))

    monkeypatch.setattr(app, "generer_script", script)

    async def noms(_legende, _nombre, _broll="", *_args):
        return (["Galaxy A56", "Honor Magic 7 Pro"], None)

    monkeypatch.setattr(app, "extraire_noms_rst", noms)

    async def montage_fake(**kwargs):
        return {
            "url": "/videos/rst-publique.mp4",
            "path": app.DOSSIER_VIDEOS / "rst-publique.mp4",
            "sources": [], "source_errors": [],
        }

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    async def synthese(texte, chemin, budget=app.EDGE_TTS_DELAI):
        Path(chemin).write_bytes(b"ID3mp3")
        return 5

    monkeypatch.setattr(app, "synthetiser_voix_off", synthese)

    reponse = client.post("/api/jobs/rst", json={
        "lien": "https://www.tiktok.com/@techreview/video/111",
        "nombre_noms": 3,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert job["url"] == "/videos/rst-publique.mp4"

    # La chaîne publique a bien été utilisée : DuckDuckGo a répondu pour l'auteur
    # et pour chaque nom du TOP N.
    assert any(a.get("requete") or a.get("auteur") for a in appels_moteurs)
    assert any(a.get("requete") == "Galaxy A56" for a in appels_moteurs)
    assert any(a.get("requete") == "Honor Magic 7 Pro" for a in appels_moteurs)

    # Chaque candidate porte son origine réelle (source + mode + recherche).
    trouvees = job["found_videos"]
    assert len(trouvees) == 2
    assert {v["origin"] for v in trouvees} == {
        "DuckDuckGo : recherche « Galaxy A56 »",
        "DuckDuckGo via relais de traduction : recherche « Honor Magic 7 Pro »",
    }
    # Les métadonnées viennent de TikWM /api/, jamais de la source de découverte.
    assert {v["duration"] for v in trouvees} == {16.0, 22.0}

    # Chaque lien découvert a été revalidé par TikWM /api/ (la vidéo de départ incluse).
    validations = [params for chemin, params in appels_tikwm if chemin == "/"]
    assert len(validations) == 3

    # Après le premier 403, les endpoints de recherche TikWM ne sont plus réessayés.
    appels_search = [c for c, _ in appels_tikwm if c in {"/user/posts", "/feed/search"}]
    assert len(appels_search) == 1

    for url in (job.get("script_url"), job.get("voix_url")):
        if url:
            (app.DOSSIER_VIDEOS / Path(url).name).unlink(missing_ok=True)


# ======================================================================================
# DÉCOUVERTE PUBLIQUE MULTI-SOURCES : parseurs, relais, archive et chaîne complète
# ======================================================================================


class _PageWeb:
    def __init__(self, statut=200, texte=""):
        self.status = statut
        self._texte = texte

    async def text(self, **_kwargs):
        return self._texte

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _SessionWeb:
    """Session aiohttp factuelle : sert une page selon un motif d'URL, sans réseau."""

    def __init__(self, pages):
        self.pages = list(pages)  # liste de (motif d'URL, _PageWeb)
        self.appels = []

    def get(self, url, **_kwargs):
        self.appels.append(url)
        for motif, page in self.pages:
            if motif in url:
                return page
        return _PageWeb(404, "")


def test_page_bloquee_reconnait_les_defis_anti_bot():
    assert app._page_bloquee("<html><title>Just a moment...</title></html>")
    assert app._page_bloquee("Please complete the CAPTCHA to continue")
    assert not app._page_bloquee("<html>10 résultats de recherche honnêtes</html>")


def test_extraire_liens_tiktok_texte_decode_moteurs_sans_inventer():
    # 1) Lien direct dans une page de résultats.
    texte = '<a href="https://www.tiktok.com/@chef/video/7341000000000000001">vidéo</a>'
    assert app._extraire_liens_tiktok_texte(texte) == [
        "https://www.tiktok.com/@chef/video/7341000000000000001"
    ]

    # 2) DuckDuckGo emballe la destination en percent-encoding (uddg=…).
    ddg = (
        "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.tiktok.com%2F%40chef%2Fvideo%2F"
        "7341000000000000002&rut=abc123"
    )
    assert app._extraire_liens_tiktok_texte(ddg) == [
        "https://www.tiktok.com/@chef/video/7341000000000000002"
    ]

    # 3) Bing emballe la destination en base64 (u=a1…).
    cible = "https://www.tiktok.com/@review/video/7341000000000000003"
    jeton = "a1" + base64.urlsafe_b64encode(cible.encode()).decode().rstrip("=")
    bing = f"https://www.bing.com/ck/a?!&&p=x&u={jeton}&ntb=1"
    assert app._extraire_liens_tiktok_texte(bing) == [
        "https://www.tiktok.com/@review/video/7341000000000000003"
    ]

    # 4) Filtre par auteur attendu : seules les vidéos de cet auteur sont retenues.
    melange = (
        "https://www.tiktok.com/@autre/video/7341000000000000004 "
        "https://www.tiktok.com/@chef/video/7341000000000000005"
    )
    assert app._extraire_liens_tiktok_texte(melange, auteur_attendu="chef") == [
        "https://www.tiktok.com/@chef/video/7341000000000000005"
    ]

    # 5) Aucun identifiant plausible : aucun lien, rien n'est fabriqué.
    assert app._extraire_liens_tiktok_texte("tiktok.com/@x/video/123456 tiktok.com/@x/video/2.0.0.21") == []
    assert app._extraire_liens_tiktok_texte("") == []


def test_decouvrir_moteur_bascule_sur_le_relais_quand_l_ip_est_bloquee():
    """IP datacenter bloquée (403) : la même recherche passe par le relais public."""
    relais = _PageWeb(200, (
        "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.tiktok.com%2F%40parisjet%2Fvideo%2F"
        "7680000000000000001&rut=xyz"
    ))
    session = _SessionWeb([
        ("r.jina.ai/", relais),
        ("lite.duckduckgo.com", _PageWeb(403, "")),
    ])
    liens, mode, detail = asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="paris", limite=5))
    assert mode == "relais jina"
    assert liens == ["https://www.tiktok.com/@parisjet/video/7680000000000000001"]
    assert "relais de lecture" in detail
    assert len(session.appels) == 2  # direct bloqué puis relais


def test_decouvrir_moteur_relais_apres_page_anti_bot():
    """Une page 200 qui n'est qu'un défi anti-bot ne vaut pas un résultat : relais."""
    antibot = _PageWeb(200, "<title>Just a moment...</title>challenge")
    relais = _PageWeb(200, "tiktok.com/@chef/video/7341000000000000006")
    session = _SessionWeb([
        ("r.jina.ai/", relais),
        ("lite.duckduckgo.com", antibot),
    ])
    liens, mode, _detail = asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="chef", limite=5))
    assert (liens, mode) == (["https://www.tiktok.com/@chef/video/7341000000000000006"], "relais jina")


def test_decouvrir_moteur_sans_resultat_n_appelle_pas_le_relais():
    """Le moteur a répondu « aucun résultat » : inutile de consommer le relais."""
    session = _SessionWeb([("lite.duckduckgo.com", _PageWeb(200, "<html>No results found.</html>"))])
    liens, mode, detail = asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="xyzrarissime", limite=5))
    assert (liens, mode) == ([], "")
    assert "aucun résultat" in detail
    assert len(session.appels) == 1


def test_requete_moteur_adapte_le_format_au_moteur():
    """DuckDuckGo et SearXNG ciblent TikTok par mots-clés : « site: » rend la page
    vide sur DDG servi via le relais de traduction, et leurs moteurs agrégés le
    perdent. Ecosia et Bing gardent « site: »."""
    assert app._requete_moteur("chef", "", "duckduckgo") == "tiktok.com @chef video"
    assert app._requete_moteur("chef", "", "searxng") == "tiktok.com @chef video"
    assert app._requete_moteur("chef", "", "ecosia") == "site:tiktok.com/@chef video"
    assert app._requete_moteur("chef", "", "bing") == "site:tiktok.com/@chef video"
    assert app._requete_moteur("", "Galaxy A56", "bing") == "site:tiktok.com Galaxy A56 video"
    assert app._requete_moteur("", "Galaxy A56", "searxng") == "tiktok.com Galaxy A56 video"
    assert app._requete_moteur("", "Galaxy A56", "duckduckgo") == "tiktok.com Galaxy A56 video"
    assert app._requete_moteur("", "  #paris  ", "ecosia") == "site:tiktok.com paris video"
    assert app._requete_moteur("", "", "searxng") == ""


def test_apercu_resultats_nomme_les_destinations_de_la_page():
    page = (
        '<a href="https://wikipedia.org/x">1</a> <a href="https://paris.fr/y">2</a> '
        '<a href="https://wikipedia.org/z">3</a> <a href="https://exemple.org/w">4</a>'
    )
    assert app._apercu_resultats(page) == "wikipedia.org, paris.fr, exemple.org"
    assert app._apercu_resultats("") == ""


def test_url_translate_construit_le_relais_google():
    url = app._url_translate("https://lite.duckduckgo.com/lite/?q=site%3Atiktok.com+paris+video")
    assert url == (
        "https://lite-duckduckgo-com.translate.goog/lite/"
        "?q=site%3Atiktok.com+paris+video&_x_tr_sl=auto&_x_tr_tl=en&_x_tr_hl=en"
    )
    sans_requete = app._url_translate("https://www.exemple.fr/page/")
    assert sans_requete == "https://www-exemple-fr.translate.goog/page/?_x_tr_sl=auto&_x_tr_tl=en&_x_tr_hl=en"


def test_decouvrir_moteur_bascule_sur_le_relais_de_traduction():
    """Blocage doux : direct renvoie une page vide sans explication, le relais de
    lecture reste vide aussi — le relais de traduction Google finit par passer."""
    vide_suspect = _PageWeb(200, "<html><body>DuckDuckGo</body></html>")  # ni lien ni « no results »
    jina_vide = _PageWeb(200, "Title: x\n\nMarkdown Content:\nrien ici")
    traduction = _PageWeb(
        200,
        "<html>résultats traduits " * 8 + " tiktok.com/@chef/video/7341000000000000007",
    )
    session = _SessionWeb([
        ("translate.goog", traduction),
        ("r.jina.ai/", jina_vide),
        ("lite.duckduckgo.com", vide_suspect),
    ])
    liens, mode, detail = asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="chef", limite=5))
    assert mode == "relais traduction"
    assert liens == ["https://www.tiktok.com/@chef/video/7341000000000000007"]
    assert "direct vide" in detail and "relais de lecture vide" in detail
    assert len(session.appels) == 3  # direct, relais de lecture, relais de traduction


def test_decouvrir_moteur_searxng_tente_chaque_instance_puis_normalise_le_miroir():
    """SearXNG public : la première instance est bloquée, la deuxième répond ; le
    miroir sticktock.com (mêmes auteurs et identifiants que TikTok) est normalisé
    en vrai lien tiktok.com — revalidé ensuite par TikWM /api/."""
    page_opnxng = _PageWeb(403, "")
    page_inetol = _PageWeb(200, (
        '<a href="https://sticktock.com/@chef/video/7505962928663809310">vidéo</a> '
        '<a href="https://sticktock.com/@chef/video/7673952670075358495">vidéo</a>'
    ))
    session = _SessionWeb([
        ("search.inetol.net", page_inetol),
        ("opnxng.com", page_opnxng),
    ])
    liens, mode, detail = asyncio.run(app._decouvrir_moteur(session, "searxng", requete="chef", limite=5))
    assert mode == "direct"
    assert liens == [
        "https://www.tiktok.com/@chef/video/7505962928663809310",
        "https://www.tiktok.com/@chef/video/7673952670075358495",
    ]
    assert "direct" in detail
    # Deux appels directs seulement : les relais ne sont pas consommés.
    assert len(session.appels) == 2
    assert "opnxng.com" in session.appels[0] and "inetol.net" in session.appels[1]


def test_decouvrir_moteur_injoignable_partout_est_declare_bloque():
    """Direct 403, relais de lecture 403, relais de traduction 403 : aucune page
    obtenue — le moteur est injoignable, pas vide. L'ErreurApp déclenche le
    disjoncteur de la chaîne (la source ne sera plus tentée pendant le travail)."""
    session = _SessionWeb([_ for _ in []] or [
        ("lite.duckduckgo.com", _PageWeb(403, "")),
        ("r.jina.ai/", _PageWeb(403, "")),
        ("translate.goog", _PageWeb(403, "")),
    ])
    with pytest.raises(app.ErreurApp, match="injoignable par tous les chemins"):
        asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="chef", limite=5))


class _SessionSequentielle:
    """Session factuelle qui sert des pages différentes à chaque appel successif."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.appels = []

    def get(self, url, **_kwargs):
        page = self.pages[min(len(self.appels), len(self.pages) - 1)]
        self.appels.append(url)
        return page


def test_relais_de_traduction_reessaie_apres_un_202():
    """Google répond « 202 Accepted » pendant qu'il prépare la page : on réessaie
    une fois, et la deuxième réponse est servie telle quelle."""
    premiere = _PageWeb(202, "<html>" + "translation in progress " * 6 + "</html>")
    deuxieme = _PageWeb(200, "<html>" + "vraie page de résultats de recherche " * 6 + "</html>")
    session = _SessionSequentielle([premiere, deuxieme])
    texte = asyncio.run(app._lire_page_translate(session, "https://lite.duckduckgo.com/lite/?q=test"))
    assert texte == deuxieme._texte
    assert len(session.appels) == 2


def test_relais_de_traduction_accepte_un_202_deja_servi():
    """Un 202 dont le corps contient déjà la page complète est accepté tel quel."""
    page = _PageWeb(202, "x" * 2000 + " https://www.tiktok.com/@chef/video/7505962928663809310")
    session = _SessionSequentielle([page])
    texte = asyncio.run(app._lire_page_translate(session, "https://lite.duckduckgo.com/lite/?q=test"))
    assert "tiktok.com/@chef" in texte
    assert len(session.appels) == 1


def test_relais_de_traduction_abandonne_apres_deux_202_vides():
    session = _SessionSequentielle([_PageWeb(202, "<html>wait</html>")])
    with pytest.raises(app.ErreurApp, match="relais de traduction inaccessible"):
        asyncio.run(app._lire_page_translate(session, "https://lite.duckduckgo.com/lite/?q=test"))
    assert len(session.appels) == 2


def test_extraire_liens_reconnait_le_miroir_sticktock():
    """Le miroir sticktock.com partage les identifiants vidéo de TikTok : les liens
    y sont lus puis normalisés — jamais pris pour un lien sticktock à livrer."""
    texte = "https://sticktock.com/@parishilton/video/7505962928663809310 fin"
    assert app._extraire_liens_tiktok_texte(texte) == [
        "https://www.tiktok.com/@parishilton/video/7505962928663809310"
    ]


def test_decouvrir_moteur_serp_vide_via_relais_arrete_la():
    """Le relais de lecture obtient une vraie page « aucun résultat » : le moteur a
    répondu, inutile de consommer le second relais pour la même recherche."""
    vide_suspect = _PageWeb(200, "<html>en-tête seul</html>")
    jina_vide_honnete = _PageWeb(200, "No results found for your search")
    session = _SessionWeb([
        ("r.jina.ai/", jina_vide_honnete),
        ("lite.duckduckgo.com", vide_suspect),
    ])
    liens, mode, _detail = asyncio.run(app._decouvrir_moteur(session, "duckduckgo", requete="zzz", limite=5))
    assert (liens, mode) == ([], "")
    assert len(session.appels) == 2  # direct puis relais de lecture, pas de traduction


def test_decouvrir_wayback_ne_garde_que_les_vraies_videos_les_plus_recentes():
    lignes = [
        ["original", "timestamp"],
        ["https://www.tiktok.com/@chef/video/2.0.0.21", "20250219135252"],           # bruit
        ["https://www.tiktok.com/@chef/video/7341000000000000001", "20240101000000"],
        ["https://www.tiktok.com/@chef/video/7341000000000000002?is_copy_url=1", "20260601120000"],
        ["https://www.tiktok.com/@chef/video/7341000000000000001", "20250303000000"],  # doublon
        ["https://www.tiktok.com/@chef/video/7341000000000000003", "20260202000000"],
    ]
    session = _SessionWeb([("web.archive.org", _PageWeb(200, json.dumps(lignes)))])
    liens, mode, _detail = asyncio.run(app._decouvrir_wayback(session, auteur="chef", limite=2))
    assert mode == "archive"
    # Snapshots les plus récents d'abord, doublons fusionnés, bruit écarté.
    assert liens == [
        "https://www.tiktok.com/@chef/video/7341000000000000002",
        "https://www.tiktok.com/@chef/video/7341000000000000003",
    ]


def test_chaine_publique_bloque_les_sources_en_echec_et_reessaie_la_gagnante(monkeypatch):
    """Une source bloquée n'est plus tentée ; la source gagnante passe en premier."""
    ordre = []

    async def moteur(_session, nom, *, auteur="", requete="", limite=20, deadline=0.0):
        ordre.append(nom)
        if nom == "duckduckgo":
            raise app.ErreurApp("403")
        if nom == "ecosia":
            return (["https://www.tiktok.com/@ecoloi/video/7341000000000000001"],
                    "direct", "direct : 1 lien")
        return [], "", "aucun résultat"

    async def wayback(_session, *, auteur="", limite=20):
        ordre.append("wayback")
        raise app.ErreurApp("archive indisponible")

    async def urlebird(_session, *, auteur="", requete="", limite=20):
        ordre.append("urlebird")
        raise app.ErreurApp("Urlebird inaccessible (403)")

    monkeypatch.setattr(app, "_decouvrir_moteur", moteur)
    monkeypatch.setattr(app, "_decouvrir_wayback", wayback)
    monkeypatch.setattr(app, "_source_urlebird", urlebird)

    etat = app.EtatSourcesDecouverte()
    liens = asyncio.run(app._decouvrir_publique(None, requete="paris", limite=5, etat=etat))
    assert ordre == ["duckduckgo", "searxng", "ecosia", "bing", "urlebird"]
    assert etat.bloquees == {"duckduckgo", "urlebird"}
    assert etat.gagnante == "ecosia"
    assert [l["origin"] for l in liens] == ["Ecosia : recherche « paris »"]

    ordre.clear()
    liens2 = asyncio.run(app._decouvrir_publique(None, requete="lyon", limite=5, etat=etat))
    # La gagnante passe en tête, les bloquées (duckduckgo, urlebird) ne le sont plus.
    assert ordre == ["ecosia", "searxng", "bing"]
    assert [l["origin"] for l in liens2] == ["Ecosia : recherche « lyon »"]


def test_chaine_publique_respecte_son_budget_de_temps():
    """Budget épuisé : plus aucune source n'est contactée, la chaîne rend la main."""

    async def moteur(_session, _nom, *, deadline=0.0, **_kwargs):
        raise AssertionError("aucune source ne doit être contactée")

    app_moteur, app_wayback, app_urlebird = app._decouvrir_moteur, app._decouvrir_wayback, app._source_urlebird
    app._decouvrir_moteur = moteur
    try:
        etat = app.EtatSourcesDecouverte(budget=5.0)
        liens = asyncio.run(app._decouvrir_publique(None, requete="paris", etat=etat))
        assert liens == []
    finally:
        app._decouvrir_moteur, app._decouvrir_wayback, app._source_urlebird = app_moteur, app_wayback, app_urlebird


def test_diagnostic_sources_rst_rapporte_l_etat_reel_depuis_le_serveur(client, monkeypatch):
    """Le diagnostic /api/rst/sources dit, source par source, ce qui passe depuis
    l'IP du serveur — sans jamais inventer de résultat."""
    async def moteur(_session, nom, *, auteur="", requete="", limite=20, deadline=0.0):
        if nom == "duckduckgo":
            return (["https://www.tiktok.com/@tiktok/video/7341000000000000001"],
                    "relais traduction", "relais de traduction : 1 lien")
        return [], "", "direct : aucun résultat affiché par le moteur"

    async def wayback(_session, *, auteur="", limite=20):
        return [], "archive", "0 vidéo archivée"

    async def urlebird(_session, *, auteur="", requete="", limite=20):
        raise app.ErreurApp("Urlebird inaccessible (403)")

    async def donnees_tikwm(_session, chemin, _params):
        if chemin == "/":
            return {"id": "7106594312292453675", "title": "vraie vidéo", "duration": 24,
                    "author": {"unique_id": "tiktok"}}
        if chemin == "/user/posts":
            raise app.ErreurTikwm403("TikWM inaccessible (403)")
        return {"videos": []}

    monkeypatch.setattr(app, "_decouvrir_moteur", moteur)
    monkeypatch.setattr(app, "_decouvrir_wayback", wayback)
    monkeypatch.setattr(app, "_source_urlebird", urlebird)
    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)

    reponse = client.get("/api/rst/sources", params={"auteur": "tiktok"})
    assert reponse.status_code == 200
    rapport = reponse.json()
    assert rapport["relais"].startswith("https://")

    par_source = {s["source"]: s for s in rapport["sources"]}
    assert par_source["duckduckgo"] == {
        "source": "duckduckgo", "statut": "ok", "mode": "relais traduction", "liens": 1,
        "exemple": "https://www.tiktok.com/@tiktok/video/7341000000000000001",
        "detail": "relais de traduction : 1 lien", "duree_ms": par_source["duckduckgo"]["duree_ms"],
    }
    assert "aucun résultat" in par_source["ecosia"]["detail"]
    assert par_source["ecosia"]["statut"] == "vide"
    assert par_source["searxng"]["statut"] == "vide"
    assert par_source["bing"]["statut"] == "vide"
    assert par_source["wayback"]["statut"] == "vide"
    assert par_source["urlebird"]["statut"] == "bloque"
    assert "Urlebird" in par_source["urlebird"]["detail"]

    tikwm = {t["endpoint"]: t for t in rapport["tikwm"]}
    assert tikwm["/"]["statut"] == "ok" and tikwm["/"]["videos"] == 1
    assert tikwm["/user/posts"]["statut"] == "bloque (403)"
    assert tikwm["/feed/search"]["statut"] == "ok" and tikwm["/feed/search"]["videos"] == 0


# ======================================================================================
# SsT : TOP 3 / TOP 5 manuel — recherche indépendante par nom, secours public
# ======================================================================================


def test_sst_exige_exactement_3_ou_5_noms_differents():
    """TOP 3 = exactement 3 noms différents ; TOP 5 = exactement 5 — ni vide ni doublon."""
    valide = ["Alpha One", "Beta S", "Gamma X"]
    assert app._noms_sst_valides(valide, 3) == valide
    cinq = ["Alpha One", "Beta S", "Gamma X", "Delta R", "Epsilon T"]
    assert app._noms_sst_valides(cinq, 5) == cinq

    with pytest.raises(app.ErreurApp, match="uniquement TOP 3 ou TOP 5"):
        app._noms_sst_valides(valide, 4)
    with pytest.raises(app.ErreurApp, match="exactement 3 noms différents"):
        app._noms_sst_valides(["Alpha One", "Beta S"], 3)
    with pytest.raises(app.ErreurApp, match="exactement 5 noms différents"):
        app._noms_sst_valides(["Alpha One", "Beta S", "Gamma X", "Delta R"], 5)
    with pytest.raises(app.ErreurApp, match="exactement 3 noms différents"):
        app._noms_sst_valides(["Alpha One", "", "Gamma X"], 3)
    with pytest.raises(app.ErreurApp, match="tous différents"):
        app._noms_sst_valides(["Alpha One", "alpha one", "Gamma X"], 3)
    with pytest.raises(app.ErreurApp, match="tous différents"):
        app._noms_sst_valides(["Alpha One", "Beta S", "beta S"], 3)


def test_sst_endpoint_refuse_noms_vides_ou_dupliques(client):
    """La validation Pydantic rejette un nom vide ou dupliqué avant tout traitement."""
    cas = [
        {"nombre_noms": 3, "noms": ["Alpha One", "", "Gamma X"]},
        {"nombre_noms": 3, "noms": ["Alpha One", "alpha one", "Gamma X"]},
        {"nombre_noms": 3, "noms": ["Alpha One", "Beta S"]},
        {"nombre_noms": 5, "noms": ["Alpha One", "Beta S", "Gamma X", "Delta R"]},
        {"nombre_noms": 4, "noms": ["Alpha One", "Beta S", "Gamma X", "Delta R"]},
    ]
    for corps in cas:
        reponse = client.post("/api/jobs/sst", json={
            "lien": "https://www.tiktok.com/@chaine/video/9000000000000000001", **corps,
        })
        assert reponse.status_code == 422, (corps, reponse.text)
    assert not app.JOBS  # aucun travail créé : la validation a tout bloqué


def _brancher_tikwm_sst(monkeypatch, *, source_id, catalogue, bloquer_recherche=False):
    """Doublure TikWM : la vidéo source passe par /api/, les vidéos du catalogue aussi,
    et /feed/search peut être bloqué (403) comme constaté depuis certaines IP serveur."""
    appels: list[tuple[str, dict]] = []

    async def donnees_tikwm(_session, chemin, params):
        appels.append((chemin, dict(params)))
        if chemin == "/":
            url = str(params.get("url", ""))
            if source_id in url:
                return {
                    "id": source_id, "title": "Classement de véhicules électriques 2026 #auto",
                    "duration": 21, "author": {"unique_id": "chaineauto", "nickname": "Chaîne Auto"},
                }
            for vid, (pseudo, titre, duree) in catalogue.items():
                if vid in url:
                    return {"id": vid, "title": titre, "duration": duree,
                            "author": {"unique_id": pseudo, "nickname": pseudo}}
            raise app.ErreurApp(f"Vidéo inconnue : {url}")
        if chemin == "/feed/search":
            if bloquer_recherche:
                raise app.ErreurTikwm403("TikWM inaccessible (403)")
            return {"videos": []}
        raise AssertionError(f"Chemin TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)
    return appels


def test_sst_bascule_sur_la_decouverte_publique_si_tikwm_recherche_repond_403(client, monkeypatch):
    """/feed/search répond 403 (blocage IP type Render) : SsT utilise la chaîne publique
    pour chaque nom séparément, revalide chaque lien via TikWM /api/, et ne retient une
    source qu'après la validation visuelle du montage."""
    catalogue = {
        "9000000000000000011": ("critique1", "Essai Alpha One : le bilan complet", 18),
        "9000000000000000012": ("critique2", "Beta S en test : nos mesures", 16),
        "9000000000000000013": ("critique3", "Gamma X premier contact", 22),
    }
    appels_tikwm = _brancher_tikwm_sst(
        monkeypatch, source_id="9000000000000000001",
        catalogue=catalogue, bloquer_recherche=True,
    )
    requetes_publiques: list[dict] = []

    async def decouvrir_publique(_session, *, auteur="", requete="", limite=20, etat=None):
        requetes_publiques.append({"auteur": auteur, "requete": requete, "limite": limite})
        par_nom = {
            "Alpha One": [{"url": "https://www.tiktok.com/@critique1/video/9000000000000000011",
                           "origin": "DuckDuckGo : recherche « Alpha One »"}],
            "Beta S": [{"url": "https://www.tiktok.com/@critique2/video/9000000000000000012",
                        "origin": "DuckDuckGo : recherche « Beta S »"}],
            "Gamma X": [{"url": "https://www.tiktok.com/@critique3/video/9000000000000000013",
                         "origin": "SearXNG via relais : recherche « Gamma X »"}],
        }
        return par_nom.get(requete, [])

    monkeypatch.setattr(app, "_decouvrir_publique", decouvrir_publique)

    montage_kwargs: dict = {}

    async def montage_fake(**kwargs):
        montage_kwargs.update(kwargs)
        return {"url": "/videos/sst-publique.mp4", "path": app.DOSSIER_VIDEOS / "sst-publique.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    noms = ["Alpha One", "Beta S", "Gamma X"]
    reponse = client.post("/api/jobs/sst", json={
        "lien": "https://www.tiktok.com/@chaineauto/video/9000000000000000001",
        "nombre_noms": 3, "noms": noms,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    # La chaîne publique a été interrogée séparément pour chaque nom saisi, sans
    # jamais remplacer un nom par un sujet général.
    assert [r["requete"] for r in requetes_publiques] == noms
    assert all(not r["auteur"] for r in requetes_publiques)

    # Chaque lien public a été revalidé par TikWM /api/ (source incluse).
    validations = [params for chemin, params in appels_tikwm if chemin == "/"]
    assert len(validations) == 1 + len(noms)
    assert {v["url"] for v in validations} == {
        "https://www.tiktok.com/@chaineauto/video/9000000000000000001",
        "https://www.tiktok.com/@critique1/video/9000000000000000011",
        "https://www.tiktok.com/@critique2/video/9000000000000000012",
        "https://www.tiktok.com/@critique3/video/9000000000000000013",
    }
    # Après le premier 403, /feed/search n'est plus réessayé pour les noms suivants.
    assert len([c for c, _ in appels_tikwm if c == "/feed/search"]) == 1

    # Les noms saisis sont utilisés tels quels, un par un.
    assert job["noms_saisis"] == noms
    assert job["search_queries"] == noms

    trouvees = job["found_videos"]
    assert len(trouvees) == 3
    assert {v["video_id"] for v in trouvees} == set(catalogue)
    assert {v["nom"] for v in trouvees} == set(noms)
    # Métadonnées réelles issues de TikWM /api/, origines publiques conservées.
    assert {v["origin"] for v in trouvees} == {
        "DuckDuckGo : recherche « Alpha One »",
        "DuckDuckGo : recherche « Beta S »",
        "SearXNG via relais : recherche « Gamma X »",
    }
    assert {v["duration"] for v in trouvees} == {18.0, 16.0, 22.0}
    # La vidéo source n'est jamais une candidate : elle n'est que référence.
    assert all(v["video_id"] != "9000000000000000001" for v in trouvees)
    # Une source n'est « retenue » (selected) qu'après la validation visuelle du montage.
    assert [v["selected"] for v in trouvees] == [True, True, True]
    assert all(v["validation_status"] == "validated" for v in trouvees)
    assert job["source_video_used_only_as_reference"] is True
    # La vidéo source n'est que référence de montage, jamais source de contenu.
    assert job["source_video_reference"] == "https://www.tiktok.com/@chaineauto/video/9000000000000000001"
    assert montage_kwargs["lien_reference"] == "https://www.tiktok.com/@chaineauto/video/9000000000000000001"
    assert montage_kwargs["reference_optionnelle"] is False


def test_sst_chaque_nom_est_recherche_independamment_et_les_doublons_sont_supprimes(client, monkeypatch):
    """Voie nominale : /feed/search répond. Chaque nom a sa propre recherche, et une
    vidéo renvoyée pour deux noms n'apparaît qu'une seule fois (doublon par identifiant)."""
    videos_alpha = [
        {"id": "9000000000000000021", "title": "Alpha One : essai complet", "duration": 19,
         "author": {"unique_id": "critiqueA", "nickname": "Critique A"}},
        # Même identifiant vidéo renvoyé pour « Beta S » : doublon TikTok à écarter.
        {"id": "9000000000000000022", "title": "Alpha One vs Beta S", "duration": 17,
         "author": {"unique_id": "critiqueB", "nickname": "Critique B"}},
    ]
    videos_beta = [
        {"id": "9000000000000000022", "title": "Alpha One vs Beta S", "duration": 17,
         "author": {"unique_id": "critiqueB", "nickname": "Critique B"}},
        {"id": "9000000000000000023", "title": "Beta S : nos mesures", "duration": 15,
         "author": {"unique_id": "critiqueC", "nickname": "Critique C"}},
    ]
    videos_gamma = [
        {"id": "9000000000000000024", "title": "Gamma X premier contact", "duration": 13,
         "author": {"unique_id": "critiqueD", "nickname": "Critique D"}},
    ]
    requetes: list[str] = []

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            if "9000000000000000001" in str(params.get("url", "")):
                return {"id": "9000000000000000001", "title": "Classement 2026 #auto",
                        "duration": 20, "author": {"unique_id": "chaineauto"}}
            raise app.ErreurApp(f"Vidéo inconnue : {params.get('url')}")
        if chemin == "/feed/search":
            requetes.append(str(params.get("keywords")))
            return {"videos": {
                "Alpha One": videos_alpha, "Beta S": videos_beta, "Gamma X": videos_gamma,
            }.get(str(params.get("keywords")), [])}
        raise AssertionError(f"Chemin TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)

    async def decouvrir_interdite(**_kwargs):
        raise AssertionError("La chaîne publique ne doit pas être utilisée quand /feed/search répond.")

    monkeypatch.setattr(app, "_decouvrir_publique", decouvrir_interdite)

    montage_kwargs: dict = {}

    async def montage_fake(**kwargs):
        montage_kwargs.update(kwargs)
        return {"url": "/videos/sst-direct.mp4", "path": app.DOSSIER_VIDEOS / "sst-direct.mp4",
                "sources": [], "source_errors": []}

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    noms = ["Alpha One", "Beta S", "Gamma X"]
    reponse = client.post("/api/jobs/sst", json={
        "lien": "https://www.tiktok.com/@chaineauto/video/9000000000000000001",
        "nombre_noms": 3, "noms": noms,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    # Une recherche TikWM par nom, dans l'ordre saisi — jamais de remplacement.
    assert requetes == noms
    assert job["search_queries"] == noms

    trouvees = job["found_videos"]
    # 4 vidéos uniques : le doublon 9000000000000000022 n'apparaît qu'une fois.
    assert len(trouvees) == 4
    identifiants = [v["video_id"] for v in trouvees]
    assert len(set(identifiants)) == len(identifiants)
    assert set(identifiants) == {
        "9000000000000000021", "9000000000000000022", "9000000000000000023", "9000000000000000024",
    }
    # Le doublon garde l'origine de sa première découverte (recherche « Alpha One »).
    doublon = next(v for v in trouvees if v["video_id"] == "9000000000000000022")
    assert doublon["origin"] == "recherche SsT « Alpha One »"
    assert doublon["nom"] == "Alpha One"

    # La sélection équilibrée couvre les trois noms, puis complète le quota.
    liens_montage = montage_kwargs["liens"]
    assert len(liens_montage) == 4
    # Le lien de référence de style reste la vidéo source, jamais une candidate.
    assert montage_kwargs["lien_reference"] == "https://www.tiktok.com/@chaineauto/video/9000000000000000001"


def test_sst_message_d_erreur_detaille_les_recherches_echouees(client, monkeypatch):
    """Quand rien n'est trouvé, l'échec liste les noms, les recherches tentées, les
    erreurs TikWM, les erreurs des sources publiques et les raisons de rejet."""
    _brancher_tikwm_sst(
        monkeypatch, source_id="9000000000000000001", catalogue={},
        bloquer_recherche=True,
    )

    async def decouvrir_publique(_session, *, auteur="", requete="", limite=20, etat=None):
        # Aucun moteur public ne donne de lien pour ces noms depuis cette IP.
        return []

    monkeypatch.setattr(app, "_decouvrir_publique", decouvrir_publique)

    noms = ["Alpha One", "Beta S", "Gamma X"]
    reponse = client.post("/api/jobs/sst", json={
        "lien": "https://www.tiktok.com/@chaineauto/video/9000000000000000001",
        "nombre_noms": 3, "noms": noms,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "failed"
    erreur = job["error"]

    assert "SsT n'a trouvé aucune source exploitable" in erreur
    for nom in noms:
        assert nom in erreur
    assert f"Recherches tentées : {', '.join(noms)}" in erreur
    assert "Erreurs TikWM" in erreur and "bloqué (403)" in erreur
    assert "Erreurs des sources publiques" in erreur
    assert "aucune source publique n'a donné de lien" in erreur
    assert "Raisons de rejet" in erreur
    assert "aucune candidate trouvée" in erreur


def test_sst_candidats_de_duree_inconnue_ou_invalide_ne_sont_pas_retenues():
    """Une candidate sans durée valide est rejetée avant l'IA, avec la raison exacte."""
    noms = ["Alpha One", "Beta S", "Gamma X"]
    candidats = [
        {"url": "https://www.tiktok.com/@a/video/1", "video_id": "1", "author": "a",
         "duration": 0.0, "nom": "Alpha One", "origin": "recherche SsT « Alpha One »"},
        {"url": "https://www.tiktok.com/@b/video/2", "video_id": "2", "author": "b",
         "duration": None, "nom": "Beta S", "origin": "recherche SsT « Beta S »"},
        {"url": "https://www.tiktok.com/@c/video/3", "video_id": "3", "author": "c",
         "duration": "invalide", "nom": "Gamma X", "origin": "recherche SsT « Gamma X »"},
        {"url": "https://www.tiktok.com/@d/video/4", "video_id": "4", "author": "d",
         "duration": 12.0, "nom": "Alpha One", "origin": "recherche SsT « Alpha One »"},
    ]
    retenues = app._selectionner_sources_sst(candidats, noms, limite=20, duree_max=600.0)
    assert [c["video_id"] for c in retenues] == ["4"]
    rejets = {c["video_id"]: c["rejet"] for c in candidats if c.get("rejet")}
    assert rejets["1"] == "durée inconnue ou invalide"
    assert rejets["2"] == "durée inconnue ou invalide"
    assert rejets["3"] == "durée inconnue ou invalide"
    assert all(not c["selected"] for c in candidats)


def test_sst_aucune_candidature_n_est_retenue_avant_la_validation_visuelle():
    """La sélection équilibrée marque « awaiting_visual_ai » et jamais selected=True."""
    noms = ["Alpha One", "Beta S", "Gamma X"]
    candidats = [
        {"url": f"https://www.tiktok.com/@a{i}/video/9{i}", "video_id": f"9{i}",
         "author": f"a{i}", "duration": 15.0, "nom": nom, "origin": f"recherche SsT « {nom} »"}
        for i, nom in enumerate(noms)
    ]
    retenues = app._selectionner_sources_sst(list(candidats), noms, limite=20, duree_max=600.0)
    assert len(retenues) == 3
    for candidat in candidats:
        assert candidat["selected"] is False
        assert candidat["validation_status"] == "awaiting_visual_ai"
        assert not candidat.get("rejet")


def test_sst_les_noms_ne_sont_jamais_remplaces_ni_completes_par_l_ia(monkeypatch):
    """L'IA n'ajoute, ne remplace et ne complète jamais les noms : le repli déterministe
    et le complément manquant n'utilisent que les noms fournis par l'utilisateur."""
    noms = ["Alpha One", "Beta S", "Gamma X"]

    # Le routeur de texte n'appelle Gemini que s'il est réellement configuré.
    monkeypatch.setattr(app.CONFIG, "gemini_api_keys", ["cle-de-test"])

    async def gemini_indisponible(_parts, **_kwargs):
        raise app.ErreurApp("GEMINI_API_KEYS n'est pas configuré sur le serveur.")

    monkeypatch.setattr(app, "_appel_gemini_brut", gemini_indisponible)
    script, _ = asyncio.run(app.adapter_script_sst("Un classement de véhicules électriques.", noms))
    for nom in noms:
        assert nom.casefold() in f"{script['hook']} {script['corps']}".casefold()

    # L'IA répond en oubliant un nom : le complément n'utilise QUE les noms fournis.
    reponse_ia = json.dumps({"hook": "TOP 3 spécial", "corps": "Découvrez Alpha One et Beta S.", "mot_cle_broll": "essai"})

    async def gemini_oublieuse(_parts, **_kwargs):
        return reponse_ia

    monkeypatch.setattr(app, "_appel_gemini_brut", gemini_oublieuse)
    script, _ = asyncio.run(app.adapter_script_sst("Un classement de véhicules électriques.", noms))
    assert "Gamma X" in script["corps"]  # complété avec le nom fourni, jamais un autre
    assert "Alpha One" in script["corps"] and "Beta S" in script["corps"]
    assert script["hook"] == "TOP 3 spécial"


# ======================================================================================
# ENTRAÎNEMENT IA : profils visuels — persistance serveur, isolation, enrichissement
# ======================================================================================


def test_profil_cree_persiste_dans_le_fichier_prive_de_la_session(client):
    """Un profil créé est écrit dans le JSON privé 0600 de la session serveur."""
    reponse = client.post("/api/profils-entrainement", json={
        "nom_sujet": "Alpha One",
        "aliases": ["alpha", "A1"],
        "good_examples": ["https://www.tiktok.com/@critique1/video/9000000000000000011"],
        "bad_examples": ["https://www.tiktok.com/@critique2/video/9000000000000000012"],
    })
    assert reponse.status_code == 200, reponse.text
    profil = reponse.json()["profile"]
    assert profil["nom_sujet"] == "Alpha One"
    assert profil["aliases"] == ["alpha", "A1"]
    assert profil["source_count"] == 0
    assert profil["sources_automatiquement_ajoutees"] == 0

    session_id = client.cookies.get("creator_session")
    chemin = app._fichier_profils_session(session_id)
    assert chemin.exists()
    assert (chemin.stat().st_mode & 0o777) == 0o600
    profils = json.loads(chemin.read_text(encoding="utf-8"))
    assert len(profils) == 1 and profils[0]["id"] == profil["id"]
    assert profils[0]["bons_exemples"] == ["https://www.tiktok.com/@critique1/video/9000000000000000011"]

    # Le listage renvoie le même profil pour cette session.
    liste = client.get("/api/profils-entrainement").json()
    assert [p["id"] for p in liste["profiles"]] == [profil["id"]]


def test_deux_sessions_ne_voient_pas_les_profils_l_une_de_l_autre():
    """Chaque cookie de session possède son fichier JSON privé : aucune fuite croisée."""
    with TestClient(app.app) as premiere, TestClient(app.app) as seconde:
        r1 = premiere.post("/api/profils-entrainement", json={"nom_sujet": "Sujet session 1"})
        r2 = seconde.post("/api/profils-entrainement", json={"nom_sujet": "Sujet session 2"})
        assert r1.status_code == r2.status_code == 200

        assert [p["nom_sujet"] for p in premiere.get("/api/profils-entrainement").json()["profiles"]] == ["Sujet session 1"]
        assert [p["nom_sujet"] for p in seconde.get("/api/profils-entrainement").json()["profiles"]] == ["Sujet session 2"]

        # Deux fichiers distincts, un par empreinte de session.
        chemin_1 = app._fichier_profils_session(premiere.cookies.get("creator_session"))
        chemin_2 = app._fichier_profils_session(seconde.cookies.get("creator_session"))
        assert chemin_1 != chemin_2 and chemin_1.exists() and chemin_2.exists()

        id_premier = r1.json()["profile"]["id"]
        # La session 2 ne peut ni modifier ni supprimer le profil de la session 1.
        assert seconde.put(f"/api/profils-entrainement/{id_premier}", json={"nom_sujet": "vol"}).status_code == 404
        assert seconde.delete(f"/api/profils-entrainement/{id_premier}").status_code == 404
        assert chemin_1.exists()
        assert any(p["id"] == id_premier for p in json.loads(chemin_1.read_text(encoding="utf-8")))


def test_synchronisation_et_suppression_du_profil_dans_les_deux_emplacements(client):
    """La synchro navigateur/serveur fusionne par date, la suppression vide le fichier."""
    profil_local = {
        "id": "profil-local-1", "nom_sujet": "Alpha One",
        "aliases": ["A1"], "bons_exemples": [], "mauvais_exemples": [],
        "updated_at": 1000.0,
    }
    synchro = client.post("/api/profils-entrainement/synchroniser", json={"profiles": [profil_local]})
    assert synchro.status_code == 200, synchro.text
    assert [p["id"] for p in synchro.json()["profiles"]] == ["profil-local-1"]

    session_id = client.cookies.get("creator_session")
    chemin = app._fichier_profils_session(session_id)
    assert "profil-local-1" in chemin.read_text(encoding="utf-8")

    # Le navigateur (plus récent) l'emporte ; le serveur garde le profil existant.
    mis_a_jour = {**profil_local, "nom_sujet": "Alpha One renommé", "updated_at": 2000.0}
    client.post("/api/profils-entrainement/synchroniser", json={"profiles": [mis_a_jour]})
    assert "Alpha One renommé" in chemin.read_text(encoding="utf-8")

    suppression = client.delete("/api/profils-entrainement/profil-local-1")
    assert suppression.status_code == 200
    assert json.loads(chemin.read_text(encoding="utf-8")) == []
    assert client.delete("/api/profils-entrainement/profil-local-1").status_code == 404


def test_analyser_profil_conserve_exemples_signatures_timestamps_et_refus(client, monkeypatch):
    """« Analyser avec l'IA et alimenter » conserve toutes les données : exemples analysés
    (timestamps compris), signatures positive et négative, raisons de rejet des candidates
    écartées, et seules les candidates réellement validées deviennent des sources."""
    creation = client.post("/api/profils-entrainement", json={
        "nom_sujet": "Alpha One",
        "aliases": ["A1"],
        "good_examples": ["https://www.tiktok.com/@critique1/video/9000000000000000011"],
        "bad_examples": ["https://www.tiktok.com/@critique2/video/9000000000000000012"],
    })
    assert creation.status_code == 200, creation.text
    profil_id = creation.json()["profile"]["id"]

    analyses_appelees: list[str] = []

    async def analyser_exemple(_session, url, profil, *, est_bon=True):
        analyses_appelees.append(url)
        if "000011" in url and est_bon:
            return {
                "url": url, "est_bon_exemple": True, "valide": True, "raison_refus": "",
                "sujet_visible": "Alpha One", "sujet_correspond": True, "confiance": 0.92,
                "personnes": [], "watermarks": [], "logos_ajoutes": [], "textes": [],
                "sous_titres_tiktok": ["sous-titre intégré"], "qualite": "bonne", "nettete": 0.8,
                "passages_propres": [{"debut": 1.5, "fin": 5.0, "raison": "plan produit net"}],
                "signature_positive": "Sujet exact Alpha One, plans produits nets",
                "signature_negative": "",
                "duration": 21.0,
            }
        if "000012" in url and not est_bon:
            return {
                "url": url, "est_bon_exemple": False, "valide": False,
                "raison_refus": "personne visible", "confiance": 0.3,
                "passages_propres": [], "signature_negative": "personne visible",
                "duration": 19.0,
            }
        # Candidate automatique : validée ou rejetée selon l'URL.
        valide = "000031" in url
        return {
            "url": url, "est_bon_exemple": True, "valide": valide,
            "raison_refus": "" if valide else "watermark détecté",
            "sujet_visible": "Alpha One" if valide else "autre sujet",
            "sujet_correspond": valide, "confiance": 0.9 if valide else 0.2,
            "personnes": [], "watermarks": [] if valide else ["logo"],
            "logos_ajoutes": [], "textes": [], "passages_propres":
                [{"debut": 0.0, "fin": 4.5, "raison": "net"}] if valide else [],
            "signature_positive": "Alpha One confirmé" if valide else "",
            "signature_negative": "" if valide else "watermark détecté",
            "duration": 17.0,
        }

    monkeypatch.setattr(app, "analyser_exemple_entrainement", analyser_exemple)

    async def candidates_profil(_session, profil, limite=10):
        return [
            {"url": "https://www.tiktok.com/@x/video/9000000000000000031",
             "video_id": "9000000000000000031", "author": "x", "title": "Alpha One essai",
             "duration": 17.0, "origin": "entraînement « Alpha One »", "nom": "Alpha One"},
            {"url": "https://www.tiktok.com/@y/video/9000000000000000032",
             "video_id": "9000000000000000032", "author": "y", "title": "hors sujet",
             "duration": 12.0, "origin": "entraînement « Alpha One »", "nom": "Alpha One"},
        ]

    monkeypatch.setattr(app, "_candidates_profil", candidates_profil)

    analyse = client.post(f"/api/profils-entrainement/{profil_id}/analyser", json={})
    assert analyse.status_code == 200, analyse.text
    profil = analyse.json()["profile"]

    # Les exemples bons et mauvais ont été analysés, plus les deux candidates.
    assert len(analyses_appelees) == 4
    donnees = profil["donnees"]
    assert donnees["sources_exemples_analysees"] == 2
    assert len(donnees["exemples_analyses"]) == 2
    exemple_bon = next(e for e in donnees["exemples_analyses"] if "000011" in e["url"])
    assert exemple_bon["passages_propres"] == [{"debut": 1.5, "fin": 5.0, "raison": "plan produit net"}]
    exemple_mauvais = next(e for e in donnees["exemples_analyses"] if "000012" in e["url"])
    assert exemple_mauvais["raison_refus"] == "personne visible"

    # Signatures positive et négative construites sur les analyses réelles.
    assert donnees["signature_positive"] == ["Sujet exact Alpha One, plans produits nets"]
    assert "personne visible" in donnees["signature_negative"]

    # Seule la candidate validée devient une source ; la rejetée garde sa raison.
    assert len(profil["sources_validees"]) == 1
    assert profil["sources_validees"][0]["video_id"] == "9000000000000000031"
    assert profil["sources_automatiquement_ajoutees"] == 1
    candidates_analysees = donnees["candidates_analysees"]
    rejetee = next(c for c in candidates_analysees if c["video_id"] == "9000000000000000032")
    assert rejetee["raison_refus"] == "watermark détecté"
    assert rejetee["validation_status"] == "rejected"

    # Tout est persisté dans le fichier privé de la session.
    session_id = client.cookies.get("creator_session")
    persiste = json.loads(app._fichier_profils_session(session_id).read_text(encoding="utf-8"))
    assert persiste[0]["donnees"]["signature_positive"] == ["Sujet exact Alpha One, plans produits nets"]
    assert len(persiste[0]["sources_validees"]) == 1


def test_profil_non_entraiine_est_seulement_enregistre(client):
    """Un profil à 0 source, 0 exemple analysé et 0 % de confiance est simplement
    enregistré : l'API expose ces compteurs sans rien inventer."""
    creation = client.post("/api/profils-entrainement", json={
        "nom_sujet": "Alpha One", "aliases": [], "bons_exemples": [], "mauvais_exemples": [],
    })
    assert creation.status_code == 200, creation.text
    profil = creation.json()["profile"]
    assert profil["source_count"] == 0
    assert profil["sources_automatiquement_ajoutees"] == 0
    assert profil["donnees"] == {}
    assert not profil["sources_validees"]


# ======================================================================================
# LIMITE GLOBALE À 30 MIN + CONTRÔLE QUALITÉ FINAL STRICT DE CHAQUE PLAN
# ======================================================================================


def test_limite_globale_a_trente_minutes_bornee_entre_soixante_et_trois_mille_six_cent(
    monkeypatch,
):
    """JOB_TIMEOUT_SECONDES : défaut 3600, bornes 60..3600, repli sur le défaut.

    La fenêtre est passée de 9 min 30 à 30 min parce que le contrôle qualité final relit
    chaque plan : la borne haute reste 3600 s pour ne jamais dépasser l'heure de Render.
    """
    monkeypatch.delenv("JOB_TIMEOUT_SECONDES", raising=False)
    assert app.Config.charger().delai_job == 3600

    monkeypatch.setenv("JOB_TIMEOUT_SECONDES", "3600")
    assert app.Config.charger().delai_job == 3600
    monkeypatch.setenv("JOB_TIMEOUT_SECONDES", "9999")  # borné, jamais au-dessus d'une heure
    assert app.Config.charger().delai_job == 3600
    monkeypatch.setenv("JOB_TIMEOUT_SECONDES", "5")
    assert app.Config.charger().delai_job == 60
    monkeypatch.setenv("JOB_TIMEOUT_SECONDES", "pas un nombre")
    assert app.Config.charger().delai_job == 3600

    # La limite globale et son message d'expiration sont publiés tels quels.
    monkeypatch.delenv("JOB_TIMEOUT_SECONDES", raising=False)
    # Une seconde : le délai reste un entier, comme le formate le message d'expiration.
    monkeypatch.setattr(app, "CONFIG", dataclasses.replace(app.CONFIG, delai_job=1))
    job = {"status": "running", "progress": 0}
    app.JOBS["job-expiration"] = job

    async def jamais_fini(_contexte):
        await asyncio.sleep(30)
        return {"url": "/videos/inatteignable.mp4"}

    asyncio.run(app._executer_job("job-expiration", jamais_fini, ""))
    assert job["status"] == "failed"
    # Le message nomme le réglage à augmenter : l'utilisateur n'a plus à le deviner.
    assert "JOB_TIMEOUT_SECONDES" in job["error"]
    assert "limite globale" in job["detail"]


def test_l_estimation_compte_le_controle_qualite_final_et_expose_le_budget(client):
    """L'estimation intègre la relecture de chaque plan et publie la fenêtre de temps.

    `likely_within_budget` et `budget_seconds` remplacent l'ancien indicateur ; la clé
    historique reste présente pour ne pas casser un navigateur déjà déployé.
    """
    assert studio_montage.PLAFOND_ESTIMATION_MONTAGE == 1140
    assert studio_montage.SEUIL_ESTIMATION_RISQUE == 1140
    assert studio_montage.TOURS_MAX_CONTROLE_QUALITE == 3

    config = studio_montage.ConfigurationMontage(
        dossier_travail=app.DOSSIER_TRAVAIL, dossier_videos=app.DOSSIER_VIDEOS,
    )
    plans = studio_montage.estimer_plans_qualite(config)
    assert plans == 14  # 61 s de montage garanti / 4,5 s de plan typique
    controle_qualite = plans * studio_montage.SECONDES_CONTROLE_QUALITE_PLAN
    assert controle_qualite == 14 * 18

    durees = [60.0] * 4
    reference = 30.0
    total = sum(min(d, config.duree_max_source) for d in durees)
    nb_analyses = len(durees) + 1  # la vidéo de référence est analysée comme une source de plus
    attendu = math.ceil((
        15 + (total + reference) * 0.38 + nb_analyses * 30 + nb_analyses * 8
        + total * 0.08 + 90 + controle_qualite
    ) / 5) * 5
    estimation = studio_montage.estimer_duree_traitement(durees, reference, config)
    # Sans le contrôle qualité final, l'estimation serait sous-évaluée d'environ 4 min.
    assert estimation["estimated_seconds"] == attendu
    assert estimation["estimated_seconds"] > controle_qualite
    assert estimation["likely_within_budget"] is True
    assert estimation["budget_seconds"] == min(
        studio_montage.PLAFOND_ESTIMATION_MONTAGE, int(config.delai_job) - 20
    )
    assert estimation["likely_under_10_minutes"] == estimation["likely_within_budget"]
    assert estimation["warning"] == ""

    # Une estimation au-delà du plafond est signalée avec la fenêtre réellement appliquée.
    lourd = studio_montage.estimer_duree_traitement([180.0] * 20, 180.0, config)
    assert lourd["estimated_seconds"] > lourd["budget_seconds"]
    assert lourd["likely_within_budget"] is False
    assert "19 minutes" in lourd["warning"]

    # /api/config publie les mêmes seuils que le serveur applique.
    public = client.get("/api/config").json()
    assert public["seuil_estimation_risque"] == app.SEUIL_ESTIMATION_RISQUE
    assert public["plafond_estimation"] == app.PLAFOND_ESTIMATION_MONTAGE
    assert public["controle_qualite_final"]["obligatoire"] is True
    assert public["controle_qualite_final"]["tours_max"] == 3


def test_les_prompts_exigent_le_doute_et_la_vraie_transcription(client):
    """Règle du doute et définition stricte du sous-titre TikTok, dans les deux prompts.

    Un drapeau d'interdiction au moindre doute passe à true, et `texte_sous_titres`
    ne vaut vrai que pour une transcription des paroles — un titre ou une légende ne
    sont jamais des sous-titres.
    """
    for prompt in (studio_montage.PROMPT_ANALYSE, app.PROMPT_PROFIL_VISUEL):
        minuscule = prompt.lower()
        assert "doute" in minuscule
        assert "exclut" in minuscule
        assert "paroles" in minuscule

    analyse = studio_montage.PROMPT_ANALYSE
    assert "texte_sous_titres = false" in analyse
    for drapeau in ("personne_visible", "logo_visible", "autre_element_superpose", "watermark"):
        assert drapeau in analyse
    # Les drapeaux d'analyse doivent tous être remplis : un drapeau absent vaut « présent ».
    assert "Remplis TOUJOURS les sept drapeaux" in analyse

    verification = studio_montage.PROMPT_VERIFICATION
    assert "début {debut:.2f} s" in verification
    for drapeau in (
        "personnes_visibles", "watermark", "logo_ajoute", "autre_element_superpose",
        "texte_non_sous_titre", "flou_ou_illisible", "hors_sujet", "action_absente",
    ):
        assert drapeau in verification
    # Un plan sans les huit drapeaux à false est refusé.
    assert "QUE SI les huit drapeaux valent false" in verification

    # Réponse incomplète : chaque drapeau d'interdiction vaut « élément présent ».
    vide = studio_montage.ReponseVerification.model_validate({})
    assert vide.conforme is False
    assert vide.personnes_visibles and vide.watermark and vide.logo_ajoute
    assert vide.autre_element_superpose and vide.texte_non_sous_titre
    assert vide.flou_ou_illisible and vide.hors_sujet and vide.action_absente


def test_sst_reduit_les_sources_sous_la_limite_de_temps_comme_rst(client, monkeypatch):
    """SsT applique la même réduction que RsT, durée de la vidéo de référence comprise.

    La répartition équitable par nom est conservée : on retire les dernières candidates,
    on ne rééquilibre jamais en défavorisant un nom saisi.
    """
    noms = ["Alpha One", "Beta S", "Gamma X"]
    catalogue = {
        # Quatre vidéos de 100 s par nom : l'estimation dépasse le plafond de 19 min.
        f"90000000000000001{index:02d}": (
            f"critique{index}", f"{noms[index % 3]} passage {index}", 100
        )
        for index in range(12)
    }
    source_id = "9000000000000000001"

    async def donnees_tikwm(_session, chemin, params):
        if chemin == "/":
            url = str(params.get("url", ""))
            if source_id in url:
                return {"id": source_id, "title": "Classement 2026 #auto", "duration": 21,
                        "author": {"unique_id": "chaineauto", "nickname": "Chaîne Auto"}}
            for identifiant, (pseudo, titre, duree) in catalogue.items():
                if identifiant in url:
                    return {"id": identifiant, "title": titre, "duration": duree,
                            "author": {"unique_id": pseudo, "nickname": pseudo}}
            raise app.ErreurApp(f"Vidéo inconnue : {url}")
        if chemin == "/feed/search":
            # Chaque nom saisi ne remonte que SES vidéos, comme le vrai TikWM.
            recherche = str(params.get("keywords"))
            return {"videos": [
                {"id": identifiant, "title": titre, "duration": duree,
                 "author": {"unique_id": pseudo, "nickname": pseudo}}
                for identifiant, (pseudo, titre, duree) in catalogue.items()
                if titre.startswith(recherche)
            ]}
        raise AssertionError(f"Chemin TikWM inattendu : {chemin}")

    monkeypatch.setattr(app, "_donnees_tikwm", donnees_tikwm)

    async def decouverte_vide(*_args, **_kwargs):
        return []

    monkeypatch.setattr(app, "_decouvrir_publique", decouverte_vide)
    montage_kwargs: dict = {}

    async def montage_fake(**kwargs):
        montage_kwargs.update(kwargs)
        return {
            "url": "/videos/sst-budget.mp4", "path": app.DOSSIER_VIDEOS / "sst-budget.mp4",
            "sources": [], "source_errors": [],
            "plan_verification": [{"url": "https://www.tiktok.com/@critique0/video/900000000000000000",
                                   "debut": 0.0, "fin": 5.0, "conforme": True, "raisons": []}],
        }

    monkeypatch.setattr(app, "construire_montage_professionnel", montage_fake)

    reponse = client.post("/api/jobs/sst", json={
        "lien": "https://www.tiktok.com/@chaineauto/video/9000000000000000001",
        "nombre_noms": 3, "noms": noms,
    })
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    # La fenêtre de 30 min donne un plafond de 19 min, pas de 9 min 30.
    assert job["plafond_reel"] <= app.PLAFOND_ESTIMATION_MONTAGE
    trouvees = job["found_videos"]
    assert len(trouvees) == 12
    ecartees = [v for v in trouvees if "limite de temps Render" in v.get("rejet", "")]
    assert ecartees
    # La réduction a bien amputé la liste envoyée au montage.
    assert len(montage_kwargs["liens"]) == 12 - len(ecartees)
    assert len(montage_kwargs["liens"]) < 12
    # La durée de la vidéo de référence est comptée : on réduit plus qu'avec elle exclue.
    config = app._configuration_montage("rapide", app.RST_DUREE_MAX_PLAN, True)
    candidates = [{"duration": 100.0, "url": f"https://www.tiktok.com/@x/video/{i}"} for i in range(12)]
    avec_reference = app._reduire_selon_estimation(
        [dict(candidat) for candidat in candidates], config, app.PLAFOND_ESTIMATION_MONTAGE,
        duree_reference=100.0,
    )
    sans_reference = app._reduire_selon_estimation(
        [dict(candidat) for candidat in candidates], config, app.PLAFOND_ESTIMATION_MONTAGE,
    )
    assert len(avec_reference) == len(avec_reference) < len(sans_reference) < 12
    # Le verdict par plan du contrôle qualité final remonte jusqu'au résultat du travail.
    assert job["plan_verification"][0]["conforme"] is True


# ======================================================================================
# FOURNISSEURS DE TEXTE : GEMINI / GROQ / MISTRAL (sélection auto ou manuelle)
# ======================================================================================


def _corps_openai(contenu: str) -> str:
    """Corps de réponse d'une API compatible OpenAI (Groq / Mistral)."""
    return json.dumps({"choices": [{"message": {"role": "assistant", "content": contenu}}]})


SCRIPT_FOURNISSEUR = json.dumps(
    {"hook": "Accroche du fournisseur", "corps": "Corps du corps.", "mot_cle_broll": "atelier"},
    ensure_ascii=False,
)


class _ReponseFournisseur:
    def __init__(self, statut: int, corps: str, headers: dict | None = None) -> None:
        self.status = statut
        self._corps = corps
        self.headers = dict(headers or {})

    async def text(self) -> str:
        return self._corps

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _FausseSessionFournisseurs:
    """Session simulée routée par hôte : Gemini, Groq, Mistral (et Pexels plus loin).

    `defaut[hote]` = réponse permanente ; `reponses[hote]` = pile consommée dans
    l'ordre (pour les scénarios « 429 puis 200 »).
    """

    appels: list[str] = []
    defaut: dict[str, tuple[int, str, dict]] = {}
    reponses: dict[str, list] = {}

    def __init__(self, *_args, timeout=None, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
        import urllib.parse

        hote = urllib.parse.urlparse(url).netloc
        type(self).appels.append(hote)
        pile = type(self).reponses.get(hote)
        if pile:
            statut, corps, entetes = pile.pop(0)
        else:
            statut, corps, entetes = type(self).defaut.get(
                hote, (500, '{"error":"host non programmé dans le test"}', {})
            )
        return _ReponseFournisseur(statut, corps, headers=entetes)


@pytest.fixture
def fournisseurs_simules(monkeypatch):
    """Isole les fournisseurs de texte : aucun réseau, aucune attente réelle."""
    _FausseSessionFournisseurs.appels = []
    _FausseSessionFournisseurs.defaut = {}
    _FausseSessionFournisseurs.reponses = {}
    monkeypatch.setattr(app.aiohttp, "ClientSession", _FausseSessionFournisseurs)
    # Zéro backoff (routeur de texte ET boucle interne Gemini) : aucune attente réelle.
    monkeypatch.setattr(app, "FOURNISSEURS_TEXTE_BACKOFF", (0.0, 0.0))
    monkeypatch.setattr(app, "GEMINI_BACKOFF", (0.0, 0.0, 0.0, 0.0))
    return _FausseSessionFournisseurs


@pytest.mark.parametrize(
    "brut,attendu",
    [
        ("gemini,groq,mistral", ["gemini", "groq", "mistral"]),
        ("GROQ , gemini", ["groq", "gemini"]),
        ("gemini,gemini,xyz", ["gemini"]),
        ("", []),
        ("xyz,abc", []),
    ],
)
def test_purification_ordre_fournisseurs_texte(brut, attendu):
    assert app._purer_ordre_fournisseurs_texte(brut) == attendu


def test_endpoint_fournisseurs_texte_annonce_la_configuration_sans_inventer_le_quota(
    fournisseurs_simules, client, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "cle-mistral-test")
    donnees = client.get("/api/fournisseurs-texte").json()
    assert donnees["ordre"] == ["gemini", "groq", "mistral"]  # ordre par défaut
    par_nom = {f["nom"]: f for f in donnees["fournisseurs"]}
    assert par_nom["gemini"]["configure"] is False
    assert par_nom["groq"]["configure"] is True
    assert par_nom["mistral"]["configure"] is True
    # L'API n'a rien communiqué : aucun quota, aucun reset — rien n'est inventé.
    for nom in ("gemini", "groq", "mistral"):
        assert par_nom[nom]["quota_communiquee"] is None
        assert par_nom[nom]["fenetre_reinitialisee"] is None


def test_quota_communiquee_par_l_api_est_relayee_telle_quelle(
    fournisseurs_simules, client, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200,
        _corps_openai(SCRIPT_FOURNISSEUR),
        {
            "x-ratelimit-remaining-requests": "12",
            "x-ratelimit-limit-requests": "3000",
            "x-ratelimit-reset-requests": "2026-12-31T23:59:59Z",
        },
    )
    asyncio.run(app.generer_script("Une idée.", "groq"))
    donnees = client.get("/api/fournisseurs-texte").json()
    groq = next(f for f in donnees["fournisseurs"] if f["nom"] == "groq")
    assert groq["quota_communiquee"] == {"restant": 12, "limite": 3000}
    assert groq["fenetre_reinitialisee"] == "2026-12-31T23:59:59Z"


def test_bascule_auto_gemini_vers_groq_est_journalisee(
    fournisseurs_simules, monkeypatch, caplog
):
    monkeypatch.setattr(app.CONFIG, "gemini_api_keys", ["cle-gemini-test"])
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    # Gemini répond 429 (quota), Groq répond normalement.
    _FausseSessionFournisseurs.defaut["generativelanguage.googleapis.com"] = (
        429, '{"error":{"message":"quota exceeded"}}', {"Retry-After": "0"}
    )
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200, _corps_openai(SCRIPT_FOURNISSEUR), {}
    )
    with caplog.at_level(logging.WARNING, logger="videoapp"):
        script, resultat = asyncio.run(app.generer_script("Une idée.", "auto"))
    assert resultat.fournisseur == "groq"
    assert script["hook"] == "Accroche du fournisseur"
    assert resultat.bascules and "Gemini → Groq" in resultat.bascules[0]
    assert any(
        "bascule Gemini → Groq" in record.message for record in caplog.records
    )
    # Toutes les tentatives d'abord vers Gemini (boucle interne : modèles ×
    # tentatives), puis la bascule journalisée vers Groq.
    appels = _FausseSessionFournisseurs.appels
    assert appels[-1] == "api.groq.com"
    assert all(h == "generativelanguage.googleapis.com" for h in appels[:-1])


def test_selection_manuelle_ne_bascule_jamais_silencieusement(
    fournisseurs_simules, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "cle-mistral-test")
    # Groq reste saturé : pas de repli silencieux vers Mistral.
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        429, '{"error":"rate limit"}', {"Retry-After": "0"}
    )
    with pytest.raises(app.ErreurApp) as exc:
        asyncio.run(app.generer_script("Une idée.", "groq"))
    assert "Groq" in str(exc.value)
    assert _FausseSessionFournisseurs.appels == ["api.groq.com"] * app.FOURNISSEURS_TEXTE_TENTATIVES

    # Un fournisseur nommé mais non configuré : erreur explicite, aucun appel.
    _FausseSessionFournisseurs.appels.clear()
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "")
    with pytest.raises(app.ErreurApp) as exc2:
        asyncio.run(app.generer_script("Une idée.", "mistral"))
    assert "n'est pas configuré" in str(exc2.value)
    assert _FausseSessionFournisseurs.appels == []


def test_aucun_fournisseur_configure_donne_un_message_explicite(
    fournisseurs_simules, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "gemini_api_keys", [])
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "")
    monkeypatch.setattr(app.CONFIG, "mistral_api_key", "")
    with pytest.raises(app.ErreurApp) as exc:
        asyncio.run(app.generer_script("Une idée.", "auto"))
    assert "Aucun fournisseur de texte configuré" in str(exc.value)
    assert _FausseSessionFournisseurs.appels == []


def test_remise_a_zero_distincte_d_un_simple_retry_after(
    fournisseurs_simules, monkeypatch
):
    """Retry-After: 1 s ne veut pas dire « quota remis à zéro dans 1 s ».

    La pause suit le Retry-After ; le reset communiqué (ici +40 s) est conservé
    à part, dans l'état du fournisseur, et n'est jamais confondu avec la pause.
    """
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    futur = (
        datetime.now(timezone.utc) + timedelta(seconds=40)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        429,
        '{"error":"rate limit"}',
        {
            "Retry-After": "1",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": futur,
        },
    )
    pauses: list[float] = []
    vrai_sleep = asyncio.sleep

    async def sleep_suite(secondes: float) -> None:
        pauses.append(secondes)
        await vrai_sleep(min(secondes, 0.05))

    monkeypatch.setattr(app.asyncio, "sleep", sleep_suite)
    with pytest.raises(app.ErreurApp):
        asyncio.run(app.generer_script("Une idée.", "groq"))
    # La pause est le Retry-After (1 s), pas le reset (+40 s) ni le backoff.
    assert pauses and all(pause == 1.0 for pause in pauses)
    etat = app.QUOTAS_FOURNISSEURS["groq"]
    assert etat.restant == 0
    assert etat.reset_iso == futur
    assert etat.reset_unix is not None
    assert abs(etat.reset_unix - (time.time() + 40)) < 5


def test_fournisseur_pinne_utilise_seulement_ce_provider(
    fournisseurs_simules, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200, _corps_openai(SCRIPT_FOURNISSEUR), {}
    )
    script, resultat = asyncio.run(app.generer_script("Une idée.", "groq"))
    assert script == {
        "hook": "Accroche du fournisseur",
        "corps": "Corps du corps.",
        "mot_cle_broll": "atelier",
    }
    assert resultat.fournisseur == "groq"
    assert resultat.bascules == []
    assert _FausseSessionFournisseurs.appels == ["api.groq.com"]


def test_requetes_refusent_un_fournisseur_inconnu_au_lancement(client):
    reponse = client.post(
        "/api/jobs/analyser",
        json={"lien": "https://example.com/article", "fournisseur": "openai"},
    )
    assert reponse.status_code == 400
    assert "Fournisseur de texte inconnu" in reponse.json()["detail"]

    reponse = client.post(
        "/api/jobs/rst",
        json={
            "lien": "https://www.tiktok.com/@chef/video/111",
            "fournisseur": "groq2",
        },
    )
    assert reponse.status_code == 400
    assert "Fournisseur de texte inconnu" in reponse.json()["detail"]

    reponse = client.post(
        "/api/jobs/sst",
        json={
            "lien": "https://www.tiktok.com/@chef/video/111",
            "nombre_noms": 3,
            "noms": ["Alpha", "Beta", "Gamma"],
            "fournisseur": "mistral2",
        },
    )
    assert reponse.status_code == 400
    assert "Fournisseur de texte inconnu" in reponse.json()["detail"]


def test_interface_presente_fournisseurs_texte_et_theme_noir():
    static = Path(__file__).parents[1] / "static"
    index = (static / "index.html").read_text()
    styles = (static / "styles.css").read_text()
    js = (static / "main.js").read_text()

    # Carte Paramètres : sélection auto/manuelle + état réel lu depuis le serveur.
    assert "Fournisseurs IA (texte)" in index
    assert 'data-fournisseur="auto"' in index and 'data-fournisseur="groq"' in index
    assert 'data-fournisseur="mistral"' in index and "fournisseur-list" in index
    # Affichage : aucun thème codé en dur — clair / noir / auto.
    assert 'data-theme-choix="noir"' in index
    assert 'data-theme-choix="clair"' in index
    assert 'data-theme-choix="auto"' in index
    # Le thème noir est une variante complète des variables, fond noir pur.
    assert '[data-theme="noir"]' in styles
    assert "--bg: #000000" in styles
    # Le JS pose l'attribut de thème et suit le système en « auto ».
    assert "appliquerTheme" in js and "prefers-color-scheme" in js
    assert "fournisseurs-texte" in js
    # La ligne « IA utilisée » figure dans le suivi.
    assert "iaUtiliseeLigne" in js


# ======================================================================================
# IA VIDÉO : idée → script (fournisseur de texte) → B-roll Pexels validé par Gemini
# ======================================================================================

SCRIPT_IDEE_FOURNISSEUR = json.dumps(
    {
        "titre": "Nuit à l'aéroport",
        "hook": "Hook de la vidéo IA.",
        "corps": "Première phrase du corps. Deuxième phrase du corps.",
        "requetes_broll": ["airport night", "runway lights", "", " "],
    },
    ensure_ascii=False,
)


def test_generer_script_ia_video_purge_les_themes_broll(
    fournisseurs_simules, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200, _corps_openai(SCRIPT_IDEE_FOURNISSEUR), {}
    )
    script, resultat = asyncio.run(app.generer_script_ia_video("Une idée.", "groq"))
    assert script["titre"] == "Nuit à l'aéroport"
    assert script["hook"].startswith("Hook de la vidéo IA")
    # Les thèmes vides sont purgés : la liste n'invente rien.
    assert script["requetes_broll"] == ["airport night", "runway lights"]
    assert resultat.fournisseur == "groq"
    assert _FausseSessionFournisseurs.appels == ["api.groq.com"]


def test_generer_script_ia_video_refuse_une_reponse_inexploitable(
    fournisseurs_simules, monkeypatch
):
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200, _corps_openai("pas du JSON"), {}
    )
    with pytest.raises(app.ErreurApp) as exc:
        asyncio.run(app.generer_script_ia_video("Une idée.", "groq"))
    assert "non exploitable" in str(exc.value)


def test_ia_video_genere_la_video_complete_avec_voix_off(client, monkeypatch):
    appels_broll = []
    appels_construction = []
    appels_synthese = []

    async def broll_fake(mot_cle, duree_visee):
        appels_broll.append((mot_cle, duree_visee))
        return [f"https://pexels.test/{mot_cle.replace(' ', '-')}.mp4"]

    async def construire_fake(*args, **kwargs):
        appels_construction.append({"args": args, "kwargs": kwargs})
        return app.DOSSIER_VIDEOS / "ia_video_test.mp4"

    async def synthese_fake(texte, destination, budget=45.0):
        appels_synthese.append(texte)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"ID3faux")
        return destination.stat().st_size

    async def envoi_fake(*_args):
        return None

    monkeypatch.setattr(app, "chercher_broll", broll_fake)
    monkeypatch.setattr(app, "construire_video", construire_fake)
    monkeypatch.setattr(app, "synthetiser_voix_off", synthese_fake)
    monkeypatch.setattr(app, "envoyer_script_et_video", envoi_fake)
    # Le script vient du fournisseur de texte choisi (Groq, épinglé) ; le fake
    # respecte le contrat réel : thèmes vides purgés par generer_script_ia_video.
    async def script_fake(_idee, fournisseur="auto"):
        script = json.loads(SCRIPT_IDEE_FOURNISSEUR)
        script["requetes_broll"] = ["airport night", "runway lights"]
        return script, app.ResultatTexte(texte="{}", fournisseur="groq")

    monkeypatch.setattr(app, "generer_script_ia_video", script_fake)

    reponse = client.post(
        "/api/jobs/ia-video",
        json={
            "idee": "les métiers de nuit dans un aéroport",
            "voix_off": True,
            "fournisseur": "groq",
        },
    )
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert job["url"] == "/videos/ia_video_test.mp4"
    # Le script complet est conservé avec le travail.
    assert job["script_ia"]["titre"] == "Nuit à l'aéroport"
    assert job["script_ia"]["requetes_broll"] == ["airport night", "runway lights"]
    # Ligne « IA utilisée » : le fournisseur épinglé, sans bascule.
    assert job["fournisseur_texte"] == "Groq"
    assert job.get("bascules_fournisseur") in (None, [])
    # Une recherche B-roll par thème, voix off synthétisée et montée.
    assert [mot for mot, _ in appels_broll] == ["airport night", "runway lights"]
    assert appels_synthese and "Hook de la vidéo IA" in appels_synthese[0]
    assert appels_construction and appels_construction[0]["kwargs"]["voix_off"] is not None
    assert job["voix_url"].endswith(".mp3")


def test_ia_video_muette_sans_voix_off_demandee(client, monkeypatch):
    async def broll_fake(_mot_cle, _duree_visee):
        return ["https://pexels.test/plan.mp4"]

    async def construire_fake(*_args, **kwargs):
        return app.DOSSIER_VIDEOS / "ia_video_muette.mp4"

    async def envoi_fake(*_args):
        return None

    async def script_fake(_idee, fournisseur="auto"):
        return json.loads(SCRIPT_IDEE_FOURNISSEUR), app.ResultatTexte(texte="{}", fournisseur="groq")

    monkeypatch.setattr(app, "chercher_broll", broll_fake)
    monkeypatch.setattr(app, "construire_video", construire_fake)
    monkeypatch.setattr(app, "envoyer_script_et_video", envoi_fake)
    monkeypatch.setattr(app, "generer_script_ia_video", script_fake)

    reponse = client.post(
        "/api/jobs/ia-video", json={"idee": "les métiers de nuit dans un aéroport"}
    )
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "completed", job.get("error")
    assert "voix_url" not in job


def test_ia_video_aucun_theme_broll_le_dit_clairement(
    client, fournisseurs_simules, monkeypatch
):
    """Le chemin réel : le fournisseur renvoie des thèmes vides → rejeté avant montage."""
    monkeypatch.setattr(app.CONFIG, "groq_api_key", "cle-groq-test")
    _FausseSessionFournisseurs.defaut["api.groq.com"] = (
        200,
        _corps_openai(json.dumps(
            {"hook": "h", "corps": "c", "requetes_broll": ["", "  "]},
            ensure_ascii=False,
        )),
        {},
    )
    montage_lance = []

    async def construire_fake(*_args, **_kwargs):
        montage_lance.append(True)
        return app.DOSSIER_VIDEOS / "ia_video_ne_pas_etre.mp4"

    monkeypatch.setattr(app, "construire_video", construire_fake)

    reponse = client.post(
        "/api/jobs/ia-video",
        json={
            "idee": "les métiers de nuit dans un aéroport",
            "fournisseur": "groq",
        },
    )
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    # Le script n'a aucun thème exploitable : échec honnête avant tout montage.
    assert job["status"] == "failed"
    assert "aucun thème visuel" in (job.get("error") or "")
    assert montage_lance == []


def test_ia_video_sans_aucun_broll_echoue_sans_montage(client, monkeypatch):
    async def script_fake(_idee, fournisseur="auto"):
        return json.loads(SCRIPT_IDEE_FOURNISSEUR), app.ResultatTexte(texte="{}", fournisseur="groq")

    async def broll_fails(_mot_cle, _duree_visee):
        raise app.ErreurApp(f"Aucune vidéo Pexels verticale trouvée pour « {_mot_cle} ».")

    montage_lance = []

    async def construire_fake(*_args, **_kwargs):
        montage_lance.append(True)
        return app.DOSSIER_VIDEOS / "ia_video_ne_pas_etre.mp4"

    monkeypatch.setattr(app, "generer_script_ia_video", script_fake)
    monkeypatch.setattr(app, "chercher_broll", broll_fails)
    monkeypatch.setattr(app, "construire_video", construire_fake)

    reponse = client.post(
        "/api/jobs/ia-video", json={"idee": "les métiers de nuit dans un aéroport"}
    )
    assert reponse.status_code == 202, reponse.text
    job = _attendre_job(client, reponse.json()["job_id"])
    assert job["status"] == "failed"
    assert "Aucune vidéo Pexels verticale" in (job.get("error") or "")
    assert montage_lance == []  # rien n'est monté sans image validée


def test_ia_video_refuse_un_fournisseur_inconnu_au_lancement(client):
    reponse = client.post(
        "/api/jobs/ia-video",
        json={"idee": "les métiers de nuit dans un aéroport", "fournisseur": "openai"},
    )
    assert reponse.status_code == 400
    assert "Fournisseur de texte inconnu" in reponse.json()["detail"]


def test_interface_presente_onglet_ia_video():
    static = Path(__file__).parents[1] / "static"
    index = (static / "index.html").read_text()
    js = (static / "main.js").read_text()

    assert 'data-tab="ia"' in index
    assert 'data-tool="ia"' in index
    assert "IA vidéo" in index
    assert "ia-idee" in index and "btn-ia" in index and "ia-voixoff" in index
    assert "launchJob('ia-video'" in js
    assert "'ia-video': 'IA vidéo'" in js


def test_budget_analyse_complete_arrete_les_ffmpeg_en_cours(tmp_path, monkeypatch):
    """Une durée maximale pour TOUTE l'étape d'analyse : à l'expiration, les ffmpeg sont arrêtés."""
    appels = []

    async def _exec_bloquee(*_args, **_kwargs):
        await asyncio.sleep(2.5)  # dépasse le budget global réduit
        return b"", b""

    def _arreter_spy():
        appels.append(1)
        return 0

    monkeypatch.setattr(app, "executer_commande", _exec_bloquee)
    monkeypatch.setattr(app, "arreter_ffmpeg_en_cours", _arreter_spy)
    monkeypatch.setattr(app, "BUDGET_ANALYSE_COMPLETE_MAX", 0.1)
    (tmp_path / "source_rst.mp4").write_bytes(b"x")

    async def _lancer():
        return await app._analyser_video_rst_complete(None, "https://exemple.test", tmp_path, 3)

    sujet, erreur = asyncio.run(_lancer())
    assert appels, "le budget global doit arrêter les ffmpeg à l'expiration"
    assert erreur, "l'analyse ne peut pas réussir sans aperçu"


def test_arreter_ffmpeg_en_cours_tue_les_processus_enregistres():
    """arreter_ffmpeg_en_cours() tue réellement les processus ffmpeg encore en cours."""
    async def _lancer():
        proc = await asyncio.create_subprocess_exec("sleep", "30")
        studio_montage._inscrire_processus(proc)
        arretes = studio_montage.arreter_ffmpeg_en_cours()
        assert arretes == 1
        await proc.wait()
        return proc.returncode

    code = asyncio.run(_lancer())
    assert code is not None and code != 0, "le processus doit être tué"


def test_reprise_job_conserve_identifiant_proprietaire_et_checkpoints(
    nettoyer_etat, monkeypatch
):
    """Un job repris après redémarrage garde son identifiant, son propriétaire et ses checkpoints."""
    identifiant = "job-reprise-test"
    owner = "session-abc-123"
    checkpoint = {
        "etapes": {"analyse": {"vehicules": ["Peugeot"]}, "recherche": {"etat": "fait"}},
        "reprise_etape": "recherche",
    }
    app.JOBS[identifiant] = {
        "job_id": identifiant, "type": "rst", "owner": owner,
        "status": "running", "progress": 40, "detail": "en cours",
        "created_at": 1.0, "updated_at": 1.0,
        "created_at_unix": 1.0, "updated_at_unix": 1.0,
        "payload": {"lien": "https://www.tiktok.com/@x/video/1"},
        "checkpoint": checkpoint, "drive": {"status": "pending"},
    }
    app.JOB_INDEX["empreinte-test"] = identifiant
    app._sauvegarder_jobs()

    # Simulation d'un redémarrage du conteneur : toute la mémoire vive est perdue.
    app.JOBS.clear()
    app.JOB_INDEX.clear()
    app.JOB_TASKS.clear()
    app._charger_jobs()

    job = app.JOBS[identifiant]
    assert job["job_id"] == identifiant, "l'identifiant doit être conservé"
    assert job["owner"] == owner, "le propriétaire doit être conservé"
    assert job["checkpoint"] == checkpoint, "les checkpoints doivent être conservés"

    relancé = {}
    async def _exec_spy(job_id, fabrique, session_id):
        relancé["job_id"] = job_id
        relancé["session_id"] = session_id
        return None

    monkeypatch.setattr(app, "_executer_job", _exec_spy)

    async def _relancer():
        app._relancer_jobs_interrompus()
        await asyncio.sleep(0)

    asyncio.run(_relancer())

    assert relancé.get("job_id") == identifiant, "la reprise doit garder le même identifiant"
    assert relancé.get("session_id") == owner, "la reprise doit garder le même propriétaire"
    assert app.JOBS[identifiant]["checkpoint"] == checkpoint, "les checkpoints survivent à la reprise"
    assert app.JOBS[identifiant]["job_id"] == identifiant
    assert app.JOBS[identifiant]["owner"] == owner

    app._fichier_jobs().unlink(missing_ok=True)


def test_mode_leger_rst_produit_une_video_simulee(nettoyer_etat, monkeypatch):
    """Le mode léger RsT produit un mp4 simulé et sauvegarde le checkpoint (appels simulés)."""
    import app as appmod

    async def _analyse(session, url, dossier, nombre):
        return {"vehicules": ["voiture"], "sujet": "voiture"}, None

    async def _tikwm(session, chemin, params):
        return {"videos": [{"video_id": "1", "play": "https://v1.test/a.mp4"},
                           {"video_id": "2", "play": "https://v2.test/b.mp4"}]}

    async def _telecharger(session, url, destination):
        destination.write_bytes(b"brut")

    async def _exec(commande, *, etape, timeout, sortie_attendue=None):
        if sortie_attendue:
            sortie_attendue.write_bytes(b"plan")
        return b"", b""

    async def _assembler(normalises, dossier):
        p = dossier / "final.mp4"
        p.write_bytes(b"final")
        return p

    async def _drive(*_args, **_kwargs):
        return {}

    async def _supabase(*_args, **_kwargs):
        return False

    monkeypatch.setattr(appmod, "_analyser_video_rst_complete", _analyse)
    monkeypatch.setattr(appmod, "_donnees_tikwm", _tikwm)

    async def _resoudre(session, url):
        return "https://v1.test/source.mp4"

    monkeypatch.setattr(appmod, "_resoudre_video_tiktok", _resoudre)
    monkeypatch.setattr(appmod, "_telecharger_fichier", _telecharger)
    monkeypatch.setattr(appmod, "executer_commande", _exec)
    monkeypatch.setattr(appmod, "_assembler_clips", _assembler)
    monkeypatch.setattr(appmod, "_sauvegarde_auto_drive", _drive)
    monkeypatch.setattr(appmod, "_supabase_televerser", _supabase)

    class _Req:
        lien = "https://www.tiktok.com/@test/video/123"

    job = {"job_id": "x" * 32, "status": "queued", "progress": 0, "detail": ""}
    contexte = appmod.ContexteJob("x" * 32, job)

    async def _lancer():
        return await appmod._produire_rst_leger(_Req(), contexte, "session-test")

    resultat = asyncio.run(_lancer())
    assert "path" in resultat
    assert resultat["url"].startswith("/videos/")
    assert Path(resultat["path"]).exists(), "le mp4 final doit exister"
    cp = contexte.checkpoint_charger()
    assert cp.get("reprise_etape") == "livraison", "le checkpoint de livraison doit être enregistré"
