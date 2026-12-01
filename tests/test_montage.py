import asyncio
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

import studio_montage as montage


@pytest.mark.parametrize("nombre", [1, 3, 20])
def test_accepte_un_plusieurs_et_vingt_liens(nombre):
    liens = [f"https://www.tiktok.com/@compte/video/{1000 + i}" for i in range(nombre)]
    propres, erreurs, doublons = montage.normaliser_liens_tiktok(liens)
    assert len(propres) == nombre
    assert erreurs == []
    assert doublons == []


def test_nettoie_parametres_et_doublons():
    liens = [
        "https://www.tiktok.com/@demo/video/123?q=abc&t=9",
        "https://www.tiktok.com/@demo/video/123?is_from_webapp=1",
    ]
    propres, erreurs, doublons = montage.normaliser_liens_tiktok(liens)
    assert propres == ["https://www.tiktok.com/@demo/video/123"]
    assert erreurs == []
    assert doublons == propres


def test_rejette_lien_invalide():
    propres, erreurs, _ = montage.normaliser_liens_tiktok(["javascript:alert(1)", "https://example.com/video/1"])
    assert propres == []
    assert len(erreurs) == 2
    assert all(item["status"] == "invalid" for item in erreurs)


def _config(tmp_path: Path) -> montage.ConfigurationMontage:
    work = tmp_path / "travail"
    videos = tmp_path / "videos"
    work.mkdir(exist_ok=True); videos.mkdir(exist_ok=True)
    return montage.ConfigurationMontage(dossier_travail=work, dossier_videos=videos)


def _reporter():
    return montage.Rapporteur(lambda **_: None, lambda: False, lambda: 300.0)


def test_extrait_controle_arrondit_dimensions_pour_yuv420p(tmp_path, monkeypatch):
    """Un portrait 405×720 devient pair avant l'encodage libx264/yuv420p."""
    source = tmp_path / "portrait_405x720.mp4"
    source.write_bytes(b"source simulee")
    appels = []

    async def executer_simule(commande, **options):
        appels.append((commande, options))
        Path(commande[-1]).write_bytes(b"extrait simule")
        return b"", b""

    monkeypatch.setattr(montage, "executer_commande", executer_simule)
    destination = tmp_path / "extrait_verification.mp4"
    asyncio.run(montage.creer_extrait_verification(
        source, destination, 0.0, 2.0, _config(tmp_path), _reporter()
    ))

    assert destination.read_bytes() == b"extrait simule"
    assert len(appels) == 1
    commande, options = appels[0]
    filtre = commande[commande.index("-vf") + 1]
    assert ":force_original_aspect_ratio=decrease," in filtre
    assert "scale='trunc(iw/2)*2':'trunc(ih/2)*2',fps=8" in filtre
    assert filtre.index("force_original_aspect_ratio=decrease") < filtre.index("trunc(iw/2)*2") < filtre.index("fps=8")
    assert commande[commande.index("-pix_fmt") + 1] == "yuv420p"
    # Pour le cas de production 405×720, le second scale donne 404×720.
    largeur, hauteur = 405 // 2 * 2, 720 // 2 * 2
    assert (largeur, hauteur) == (404, 720)
    assert largeur % 2 == hauteur % 2 == 0
    assert options["etape"] == "extraction de la fenêtre exacte du plan pour contrôle qualité"


def test_reponse_gemini_invalide_utilise_repli_et_nettoie_apercu(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original")

    async def fake_preview(_source, destination, _duration, _config, _reporter):
        destination.write_bytes(b"preview")
        return destination

    async def fake_gemini(*_args, **_kwargs):
        return "pas du json"

    monkeypatch.setattr(montage, "creer_apercu", fake_preview)
    scenes, warning = asyncio.run(montage.analyser_video(
        source, 12.0, [{"id": 0, "texte": "bonjour"}], _config(tmp_path), _reporter(), fake_gemini
    ))
    assert scenes[0]["score_pertinence"] == 0.25
    assert "invalide" in warning
    assert not (tmp_path / "source_analyse.mp4").exists()


def test_timeout_gemini_utilise_repli(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original")

    async def fake_preview(_source, destination, _duration, _config, _reporter):
        destination.write_bytes(b"preview")
        return destination

    async def timeout_gemini(*_args, **_kwargs):
        raise asyncio.TimeoutError

    monkeypatch.setattr(montage, "creer_apercu", fake_preview)
    scenes, warning = asyncio.run(montage.analyser_video(
        source, 8.0, [{"id": 0, "texte": "test"}], _config(tmp_path), _reporter(), timeout_gemini
    ))
    assert scenes
    assert "Délai Gemini" in warning


def test_ffmpeg_en_erreur_retourne_etape_precise():
    async def lancer():
        await montage.executer_commande(
            [sys.executable, "-c", "import sys; print('codec cassé', file=sys.stderr); sys.exit(2)"],
            etape="export test", timeout=5,
        )

    with pytest.raises(montage.ErreurMontage, match="export test"):
        asyncio.run(lancer())


def test_nettoyage_dossier_temporaire_meme_en_echec(tmp_path):
    racine = tmp_path / "travail"
    chemin = None
    with pytest.raises(RuntimeError):
        with montage.dossier_temporaire(racine) as dossier:
            chemin = dossier
            (dossier / "partiel.mp4").write_bytes(b"x")
            raise RuntimeError("échec simulé")
    assert chemin is not None
    assert not chemin.exists()


def test_plan_accroche_rapide_puis_plans_cinq_secondes():
    segments = montage.creer_segments_script(
        "Voici le secret incroyable",
        "La première scène explique le contexte. La seconde montre le résultat final."
    )
    hook = [s for s in segments if s["hook"]]
    corps = [s for s in segments if not s["hook"]]
    assert len(hook) >= 2
    assert all(0.6 <= s["duree_cible"] <= 1.5 for s in hook)
    assert all(s["duree_cible"] == 5.0 for s in corps)

    analyses = {}
    metadata = {}
    for index in range(3):
        nom = f"source_{index}"
        metadata[nom] = {"duration": 30.0}
        analyses[nom] = [{
            "debut": 1.0, "fin": 8.0, "sujet": "test", "action_mouvement": "dynamique",
            "qualite": "bonne", "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
            "texte_sous_titres": False, "personne_visible": False, "watermark": False,
            "logo_visible": False, "autre_element_superpose": False,
            "pertinence_script": [{"id": s["id"], "score": 0.9} for s in segments],
            "rythme": "dynamique", "transition_recommandee": "cut", "score_pertinence": 0.9,
        }]
    plan = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)
    assert all(0.55 <= p["duree"] <= 1.5 for p in plan if p["hook"])
    assert all(4.5 <= p["duree"] <= 5.5 for p in plan if not p["hook"])
    assert all(plan[i]["source"] != plan[i - 1]["source"] for i in range(1, min(3, len(plan))))
    assert all(p["transition_duree"] <= 0.4 for p in plan)
    assert len({p["transition"] for p in plan[1:]}) > 1


def test_intensite_transitions_0_ne_garde_que_les_coupes():
    segments = montage.creer_segments_script(
        "Voici le secret incroyable",
        "La première scène explique le contexte. La seconde montre le résultat final."
    )
    analyses, metadata = {}, {}
    for index in range(3):
        nom = f"source_{index}"
        metadata[nom] = {"duration": 30.0}
        analyses[nom] = [{
            "debut": 1.0, "fin": 8.0, "sujet": "test", "action_mouvement": "dynamique",
            "qualite": "bonne", "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
            "texte_sous_titres": False, "personne_visible": False, "watermark": False,
            "logo_visible": False, "autre_element_superpose": False,
            "pertinence_script": [{"id": s["id"], "score": 0.9} for s in segments],
            "rythme": "dynamique", "transition_recommandee": "fade", "score_pertinence": 0.9,
        }]

    assert montage.borner_intensite_transitions(-3) == 0
    assert montage.borner_intensite_transitions("2") == 2
    assert montage.borner_intensite_transitions(9) == 3
    assert montage.borner_intensite_transitions(None) == 2

    plan = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT, 0)
    assert plan[0]["transition"] == "none"
    assert all(p["transition"] == "cut" for p in plan[1:])
    assert all(p["transition_duree"] <= 0.06 for p in plan[1:])


def test_intensite_transitions_forte_allonge_les_transitions():
    segments = montage.creer_segments_script("Une accroche marquante", "Une phrase complète. Une autre phrase.")
    scene = [{
        "debut": 0.0, "fin": 30.0, "sujet": "test", "action_mouvement": "dynamique",
        "qualite": "bonne", "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
        "texte_sous_titres": False, "personne_visible": False, "watermark": False,
        "logo_visible": False, "autre_element_superpose": False,
        "pertinence_script": [{"id": s["id"], "score": 0.9} for s in segments],
        "rythme": "dynamique", "transition_recommandee": "fade", "score_pertinence": 0.9,
    }]
    analyses = {"source_0": scene}
    metadata = {"source_0": {"duration": 30.0}}

    legere = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT, 1)
    forte = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT, 3)
    fondu_legers = [p["transition_duree"] for p in legere[1:] if p["transition"] != "cut"]
    fondu_forts = [p["transition_duree"] for p in forte[1:] if p["transition"] != "cut"]
    assert fondu_legers and fondu_forts
    assert max(fondu_forts) > max(fondu_legers)
    assert all(p["transition_duree"] <= 0.55 for p in forte)


def test_arguments_audio_sans_voix_off_reste_muet():
    entrees, filtres, sortie = montage._arguments_audio(None, 3)
    assert entrees == [] and filtres == []
    assert sortie == ["-an"]


def test_arguments_audio_avec_voix_off_mappe_une_piste_aac():
    from pathlib import Path as _Path

    entrees, filtres, sortie = montage._arguments_audio(_Path("/tmp/voix.mp3"), 4)
    assert entrees == ["-i", "/tmp/voix.mp3"]
    assert filtres == ["[4:a]apad[a]"]
    assert sortie == ["-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-shortest"]


def _analyses_longues(segments, nombre=3, duree=30.0):
    """Sources longues et parfaitement pertinentes : rien ne bride la durée des plans.

    Les cinq drapeaux d'interdiction sont explicites : le contrôle est fail-closed,
    une clé absente vaut « élément présent » et la scène serait écartée.
    """
    analyses, metadata = {}, {}
    for index in range(nombre):
        nom = f"source_{index}"
        metadata[nom] = {"duration": duree}
        analyses[nom] = [{
            "debut": 0.0, "fin": duree, "sujet": "test", "action_mouvement": "dynamique",
            "qualite": "bonne", "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
            "texte_sous_titres": False, "personne_visible": False, "watermark": False,
            "logo_visible": False, "autre_element_superpose": False,
            "pertinence_script": [{"id": s["id"], "score": 0.9} for s in segments],
            "rythme": "dynamique", "transition_recommandee": "cut", "score_pertinence": 0.9,
        }]
    return analyses, metadata


def test_aucun_plan_ne_depasse_cinq_secondes_meme_avec_un_style_lent():
    """Un style de référence très lent ne doit jamais produire de plan de plus de 5 s."""
    segments = montage.creer_segments_script(
        "Voici le secret incroyable",
        "La première scène explique le contexte. La seconde montre le résultat final.",
    )
    assert all(s["duree_cible"] <= montage.DUREE_MAX_PLAN_DEFAUT for s in segments)

    style_lent = montage.STYLE_DEFAUT.model_copy(deep=True, update={"duree_moyenne_plans": 9.5})
    analyses, metadata = _analyses_longues(segments)
    plan = montage.selectionner_plan(segments, analyses, metadata, style_lent)
    assert plan
    assert all(p["duree"] <= montage.DUREE_MAX_PLAN_DEFAUT for p in plan)
    # Les plans du corps restent « pleins » : on plafonne sans raboter le rythme.
    assert all(p["duree"] == montage.DUREE_MAX_PLAN_DEFAUT for p in plan if not p["hook"])


def test_duree_max_plan_personnalisee_borne_segments_et_plan():
    """Le plafond est configurable de bout en bout : segments, plan et garde-fou final."""
    segments = montage.creer_segments_script(
        "Une accroche marquante", "Une phrase complète. Une autre phrase.", 3.0
    )
    assert all(s["duree_cible"] <= 3.0 for s in segments)

    analyses, metadata = _analyses_longues(segments)
    plan = montage.selectionner_plan(
        segments, analyses, metadata, montage.STYLE_DEFAUT, 2, 3.0
    )
    assert all(p["duree"] <= 3.0 for p in plan)


@pytest.mark.parametrize("valeur", [0, -4, None, "abc", float("nan")])
def test_duree_max_plan_invalide_retombe_sur_cinq_secondes(valeur):
    assert montage._borner_duree_plan(valeur) == montage.DUREE_MAX_PLAN_DEFAUT


def test_duree_minimale_61_secondes_transitions_comprises():
    segments = montage.creer_segments_script("Accroche", "Une phrase courte.")
    etendus = montage.garantir_duree_minimale_segments(segments, 61.0, 5.0)
    duree_prudente = sum(s["duree_cible"] for s in etendus) - (len(etendus) - 1) * 0.55
    assert duree_prudente >= 61.0
    assert all(s["duree_cible"] <= 5.0 for s in etendus)
    assert all(s["texte"] == "" for s in etendus[len(segments):])


def test_selection_accepte_sous_titres_mais_refuse_personne_et_overlays():
    segments = montage.creer_segments_script("Golf 8", "La Golf 8 roule sur la route.")
    analyses, metadata = _analyses_longues(segments, nombre=1)
    scene = analyses["source_0"][0]
    scene.update(texte_visible=True, texte_sous_titres=True)
    plan = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)
    assert plan

    scene["personne_visible"] = True
    with pytest.raises(montage.ErreurMontage, match="sans personne"):
        montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)


def test_une_longue_source_revient_a_des_moments_differents():
    segments = montage.creer_segments_script(
        "Golf 8 impressionnante",
        "La Golf 8 arrive. La Golf 8 tourne. La Golf 8 repart."
    )
    analyses, metadata = _analyses_longues(segments, nombre=1, duree=30.0)
    plan = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)
    debuts = [p["debut"] for p in plan]
    assert len(set(debuts[:min(5, len(debuts))])) == min(5, len(debuts))
    assert all(p["duree"] <= 5.0 for p in plan)


def test_selection_refuse_texte_watermark_et_image_mediocre():
    segments = montage.creer_segments_script("Accroche forte", "Une phrase complète.")
    analyses, metadata = _analyses_longues(segments, nombre=3)
    analyses["source_0"][0]["texte_visible"] = True
    analyses["source_1"][0]["watermark"] = True
    analyses["source_2"][0]["nettete"] = 0.3
    with pytest.raises(montage.ErreurMontage, match="sans texte ni watermark"):
        montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)


def test_configuration_montage_porte_la_duree_max_plan(tmp_path):
    config = montage.ConfigurationMontage(dossier_travail=tmp_path, dossier_videos=tmp_path)
    assert config.duree_max_plan == montage.DUREE_MAX_PLAN_DEFAUT
    # Le mode « pertinence visuelle stricte » est désactivé par défaut : seuls les
    # montages RsT l'activent, les autres modes ne changent pas de comportement.
    assert config.exiger_pertinence_visuelle is False
    strict = montage.ConfigurationMontage(
        dossier_travail=tmp_path, dossier_videos=tmp_path, exiger_pertinence_visuelle=True
    )
    assert strict.exiger_pertinence_visuelle is True


# -------------------------------------------------------------------------------------
# Mode RsT « pertinence visuelle stricte » : un plan beau mais hors sujet est refusé
# -------------------------------------------------------------------------------------


def _scene(segments, sujet, action, score):
    """Scène d'analyse : superbe (nettete 0.95) mais avec la pertinence donnée."""
    return {
        "debut": 0.0, "fin": 20.0, "sujet": sujet, "action_mouvement": action,
        "qualite": "bonne", "nettete": 0.95, "cadrage": "vertical", "texte_visible": False,
        "texte_sous_titres": False, "personne_visible": False, "watermark": False,
        "logo_visible": False, "autre_element_superpose": False,
        "pertinence_script": [{"id": s["id"], "score": score} for s in segments],
        "rythme": "dynamique", "transition_recommandee": "cut", "score_pertinence": score,
    }


def test_mode_strict_refuse_les_plans_trop_peu_pertinents():
    """Échec réel du 3 octobre : une skyline de Dubaï montée sur un script téléphone.

    En mode strict, un plan esthétique mais sans rapport avec le script (pertinence
    0.22, sous les seuils hook 0.36 / corps 0.45) doit faire échouer le rendu plutôt
    que de glisser dans le montage.
    """
    segments = montage.creer_segments_script(
        "Top 3 des téléphones", "Ce téléphone a un écran incroyable."
    )
    analyses = {"source_0": [_scene(segments, "gratte-ciel à Dubai", "panoramique aérien de la skyline", 0.22)]}
    metadata = {"source_0": {"duration": 20.0}}
    with pytest.raises(montage.ErreurMontage) as excinfo:
        montage.selectionner_plan(
            segments, analyses, metadata, montage.STYLE_DEFAUT,
            exiger_pertinence_visuelle=True,
        )
    message = str(excinfo.value)
    assert "Aucune scène assez pertinente" in message
    assert "segment" in message
    assert "hors sujet" in message
    assert "meilleures sources" in message


def test_mode_strict_garde_les_plans_vraiment_pertinents():
    """Une scène vraiment pertinente (smartphone en main, 0.86) passe le filtre strict.

    Une scène hors sujet reste disponible sur une autre source : elle ne doit jamais
    être choisie tant qu'un plan pertinent existe.
    """
    segments = montage.creer_segments_script(
        "Top 3 des téléphones", "Ce téléphone a un écran incroyable."
    )
    analyses = {
        "source_0": [_scene(segments, "smartphone tenu en main", "démonstration de l'écran", 0.86)],
        "source_1": [_scene(segments, "skyline de Dubai", "vue aérienne", 0.22)],
    }
    metadata = {"source_0": {"duration": 20.0}, "source_1": {"duration": 20.0}}
    plan = montage.selectionner_plan(
        segments, analyses, metadata, montage.STYLE_DEFAUT,
        exiger_pertinence_visuelle=True,
    )
    assert plan
    # Seule la scène réellement pertinente est montée — jamais la skyline.
    assert all(p["source"] == "source_0" for p in plan)
    assert all(p["duree"] <= montage.DUREE_MAX_PLAN_DEFAUT for p in plan)
    # Hors mode strict, le comportement historique est inchangé (la skyline reste
    # candidate, simplement moins bien classée).
    plan_souplet = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)
    assert plan_souplet and all(p["duree"] <= montage.DUREE_MAX_PLAN_DEFAUT for p in plan_souplet)

# ======================================================================================
# CONTRÔLE QUALITÉ FINAL — relecture de chaque plan retenu sur sa fenêtre exacte
# ======================================================================================


def _sources_controle(racine, segments, nombre=3, scenes=3, duree_scene=10.0):
    """Sources à scènes multiples : il reste toujours une alternative à un plan écarté,
    ce qui permet de vérifier que la sélection est réellement relancée."""
    analyses: dict = {}
    metadata: dict = {}
    sources: dict = {}
    for index in range(nombre):
        nom = f"source_{index}"
        chemin = racine / f"{nom}.mp4"
        chemin.write_bytes(b"video")
        sources[nom] = chemin
        metadata[nom] = {
            "duration": scenes * duree_scene,
            "url": f"https://www.tiktok.com/@demo/video/{7000 + index}",
        }
        analyses[nom] = [
            {
                "debut": float(position * duree_scene),
                "fin": float((position + 1) * duree_scene),
                "sujet": "test", "action_mouvement": "dynamique", "qualite": "bonne",
                "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
                "texte_sous_titres": False, "personne_visible": False, "watermark": False,
                "logo_visible": False, "autre_element_superpose": False,
                "pertinence_script": [{"id": s["id"], "score": 0.9} for s in segments],
                "rythme": "dynamique", "transition_recommandee": "cut",
                "score_pertinence": 0.9,
            }
            for position in range(scenes)
        ]
    return analyses, metadata, sources


def _verdict_valide() -> str:
    return json.dumps({
        "conforme": True, "personnes_visibles": False, "watermark": False,
        "logo_ajoute": False, "autre_element_superpose": False,
        "texte_non_sous_titre": False, "flou_ou_illisible": False,
        "hors_sujet": False, "action_absente": False, "raisons": [],
    })


def test_export_final_utilise_les_sources_selectionnees_pas_la_reference(tmp_path, monkeypatch):
    """Pipeline isolé : la référence n'est analysée que pour le style et ne rentre
    jamais dans les entrées FFmpeg de l'export final. Chaque plan garde URL/timestamps.
    """
    config = replace(
        _config(tmp_path), exiger_validation_ia=True, exiger_pertinence_visuelle=True
    )
    url_reference = "https://www.tiktok.com/@mere/video/9000"
    urls_sources = [
        "https://www.tiktok.com/@source_a/video/1001",
        "https://www.tiktok.com/@source_b/video/1002",
    ]
    contenus = {
        url_reference: b"VIDEO_MERE_REFERENCE",
        urls_sources[0]: b"VIDEO_SOURCE_A",
        urls_sources[1]: b"VIDEO_SOURCE_B",
    }
    appels_resolveur = []
    chemins_telecharges = {}
    analyses_sources = []
    octets_controles = []
    entrees_export = []
    reference_analysee = []

    async def resolveur(_session, url):
        appels_resolveur.append(url)
        return f"flux-simule:{url}"

    async def telechargeur(_session, direct, destination):
        url = direct.removeprefix("flux-simule:")
        destination.write_bytes(contenus[url])
        chemins_telecharges[destination.name] = (destination, url)

    async def sonder_simule(source, timeout=25.0):
        chemin = Path(source) if not str(source).startswith("flux-simule:") else None
        duree = 64.0 if chemin and chemin.parent.resolve() == config.dossier_videos.resolve() else 120.0
        return {
            "duration": duree, "width": 405, "height": 720, "fps": 30.0,
            "codec": "h264", "size": chemin.stat().st_size if chemin and chemin.is_file() else 100,
        }

    async def analyser_source(source, duree, segments, *_args):
        chemin = Path(source)
        contenu = chemin.read_bytes()
        analyses_sources.append((chemin.name, contenu))
        assert contenu in {contenus[url] for url in urls_sources}
        return [{
            "debut": 0.0, "fin": duree, "sujet": "média source simulé",
            "action_mouvement": "plan net", "qualite": "bonne", "nettete": 0.95,
            "cadrage": "vertical", "texte_visible": False, "texte_sous_titres": False,
            "personne_visible": False, "watermark": False, "logo_visible": False,
            "autre_element_superpose": False,
            "pertinence_script": [{"id": segment["id"], "score": 0.95} for segment in segments],
            "rythme": "dynamique", "transition_recommandee": "cut",
            "score_pertinence": 0.95,
        }], None

    async def analyser_reference(source, *_args):
        chemin = Path(source)
        reference_analysee.append((chemin.name, chemin.read_bytes()))
        return montage.STYLE_DEFAUT.model_copy(deep=True), None

    async def executer_simule(commande, *, etape, timeout, sortie_attendue=None):
        if etape == "extraction de la fenêtre exacte du plan pour contrôle qualité":
            chemin_source = Path(commande[commande.index("-i") + 1])
            octets_controles.append((chemin_source.name, chemin_source.read_bytes()))
            Path(commande[-1]).write_bytes(b"EXTRAIT:" + chemin_source.read_bytes())
        elif etape == "export FFmpeg final":
            entrees_export.extend(
                (Path(commande[index + 1]), Path(commande[index + 1]).read_bytes())
                for index, argument in enumerate(commande[:-1]) if argument == "-i"
            )
            Path(commande[-1]).write_bytes(b"EXPORT FINAL SIMULE")
        else:
            raise AssertionError(f"Commande FFmpeg inattendue : {etape}")
        return b"", b""

    async def gemini_controle(parts, **_kwargs):
        # Un verdict par plan : le prompt contient autant de vidéos que de plans.
        nombre = len(parts) - 1
        return json.dumps([json.loads(_verdict_valide()) for _ in range(max(1, nombre))])

    monkeypatch.setattr(montage, "sonder_video", sonder_simule)
    monkeypatch.setattr(montage, "analyser_video", analyser_source)
    monkeypatch.setattr(montage, "analyser_style_reference", analyser_reference)
    monkeypatch.setattr(montage, "executer_commande", executer_simule)

    resultat = asyncio.run(montage.construire_montage_professionnel(
        liens=urls_sources,
        lien_reference=url_reference,
        reference_optionnelle=True,
        hook="Accroche de démonstration",
        corps="Une phrase de démonstration pour le montage.",
        resolution="720",
        style_sous_titres="classique",
        config=config,
        rapporteur=_reporter(),
        resolveur=resolveur,
        telechargeur=telechargeur,
        appel_gemini=gemini_controle,
    ))

    assert set(appels_resolveur) == {url_reference, *urls_sources}
    assert chemins_telecharges["reference_style.mp4"][1] == url_reference
    assert chemins_telecharges["source_0.mp4"][1] == urls_sources[0]
    assert chemins_telecharges["source_1.mp4"][1] == urls_sources[1]
    assert reference_analysee == [("reference_style.mp4", contenus[url_reference])]
    assert {contenu for _, contenu in analyses_sources} == {contenus[url] for url in urls_sources}
    assert analyses_sources and all(
        "MERE" not in contenu.decode("ascii") for _, contenu in analyses_sources
    )
    assert octets_controles and all(
        contenu in {contenus[url] for url in urls_sources} for _, contenu in octets_controles
    )
    assert {chemin.name for chemin, _ in entrees_export} == {"source_0.mp4", "source_1.mp4"}
    assert all(chemin.name != "reference_style.mp4" for chemin, _ in entrees_export)
    assert all(contenu in {contenus[url] for url in urls_sources} for _, contenu in entrees_export)

    provenance = resultat["plan_verification"]
    assert provenance and all(verdict["conforme"] for verdict in provenance)
    assert {verdict["url"] for verdict in provenance} == set(urls_sources)
    assert all(verdict["url"] != url_reference for verdict in provenance)
    assert all(verdict["fin"] == pytest.approx(verdict["debut"] + verdict["duree"]) for verdict in provenance)


def test_rejet_ia_strict_echoue_avec_url_et_raison_sans_export(tmp_path, monkeypatch):
    """Aucune source visuellement validée : message détaillé, jamais de repli vidéo."""
    config = replace(_config(tmp_path), exiger_validation_ia=True, exiger_pertinence_visuelle=True)
    url = "https://www.tiktok.com/@source_refusee/video/2222"

    async def resolveur(_session, lien):
        return f"flux-simule:{lien}"

    async def telechargeur(_session, _direct, destination):
        destination.write_bytes(b"source refusee")

    async def sonder_simule(_source, timeout=25.0):
        return {"duration": 120.0, "width": 720, "height": 1280, "fps": 30.0,
                "codec": "h264", "size": 100}

    async def analyse_refusee(*_args):
        raise montage.ErreurMontage("Validation IA invalide : réponse JSON illisible")

    async def export_interdit(*_args, **_kwargs):
        raise AssertionError("aucun export ne doit commencer après le rejet strict")

    monkeypatch.setattr(montage, "sonder_video", sonder_simule)
    monkeypatch.setattr(montage, "analyser_video", analyse_refusee)
    monkeypatch.setattr(montage, "executer_commande", export_interdit)

    with pytest.raises(montage.ErreurMontage) as erreur:
        asyncio.run(montage.construire_montage_professionnel(
            liens=[url], lien_reference="", hook="Accroche", corps="Une phrase.",
            resolution="720", style_sous_titres="classique", config=config,
            rapporteur=_reporter(), resolveur=resolveur, telechargeur=telechargeur,
            appel_gemini=lambda *_args, **_kwargs: None,
        ))

    message = str(erreur.value)
    assert "aucun montage n'a été exporté" in message
    assert url in message
    assert "Validation IA invalide : réponse JSON illisible" in message


def _verdict_refuse() -> str:
    return json.dumps({
        "conforme": False, "personnes_visibles": True, "watermark": False,
        "logo_ajoute": False, "autre_element_superpose": False,
        "texte_non_sous_titre": False, "flou_ou_illisible": False,
        "hors_sujet": False, "action_absente": False, "raisons": ["une main est visible dans le cadre"],
    })


def _installer_extrait(monkeypatch):
    """L'extrait FFmpeg est simulé : ce test vérifie la décision de montage, pas le
    pipeline vidéo."""
    async def faux_extrait(_source, destination, _debut, _duree, _config, _rapporteur):
        destination.write_bytes(b"extrait")
        return destination

    monkeypatch.setattr(montage, "creer_extrait_verification", faux_extrait)


def test_un_drapeau_omis_vaut_element_present_et_ecarte_la_scene():
    """Fail-closed : un drapeau d'interdiction absent vaut « élément présent ».

    Sans ce garde-fou, une analyse oublie un drapeau et laisse passer un plan avec une
    personne, un watermark ou un logo — exactement ce qui est refusé ici.
    """
    scene = {
        "debut": 0.0, "fin": 10.0, "sujet": "test", "action_mouvement": "dynamique",
        "qualite": "bonne", "nettete": 0.9, "cadrage": "vertical", "texte_visible": False,
        "texte_sous_titres": False, "personne_visible": False, "watermark": False,
        "logo_visible": False, "autre_element_superpose": False,
        "pertinence_script": [{"id": 0, "score": 0.9}], "rythme": "dynamique",
        "transition_recommandee": "cut", "score_pertinence": 0.9,
    }
    assert montage._scene_professionnelle_sans_texte(scene)
    for cle in ("personne_visible", "watermark", "logo_visible", "autre_element_superpose"):
        amputee = {k: v for k, v in scene.items() if k != cle}
        assert not montage._scene_professionnelle_sans_texte(amputee), cle
        # Même exigence au niveau du schéma : le drapeau omis invalide la réponse.
        with pytest.raises(ValidationError):
            montage.SceneAnalyse.model_validate(amputee)


def test_le_controle_qualite_final_ecarte_les_plans_refuses_et_revalide(tmp_path, monkeypatch):
    """Un plan non confirmé est écarté AVEC sa scène, la sélection est relancée, et
    seuls les plans revalidés au second tour sortent du contrôle."""
    _installer_extrait(monkeypatch)
    segments = montage.creer_segments_script(
        "Accroche percutante", "Une phrase complète. Une autre phrase tout aussi complète."
    )
    analyses, metadata, sources = _sources_controle(tmp_path, segments)
    debut_vus: list[float] = []

    async def appel_gemini(parts, **_kwargs):
        # Le contrôleur reçoit le texte du prompt (dernier élément) : il y lit les
        # plans un par un, puis renvoie un verdict pour chacun.
        texte = parts[-1]["text"]
        plans_texte = texte.split("Texte du script que chaque plan doit illustrer :")[1].split("\nRetourne")[0].strip()
        plans = json.loads(plans_texte)
        verdicts = []
        for plan in plans:
            debut = float(plan["debut"])
            debut_vus.append(debut)
            verdicts.append(
                json.loads(_verdict_refuse()) if debut < 5.0 else json.loads(_verdict_valide())
            )
        return json.dumps(verdicts)

    plan_initial = montage.selectionner_plan(
        segments, analyses, metadata, montage.STYLE_DEFAUT
    )
    assert plan_initial
    plan, verdicts = asyncio.run(montage.controler_qualite_plan(
        plan_initial, segments, analyses, metadata, montage.STYLE_DEFAUT, sources,
        _config(tmp_path), _reporter(), appel_gemini, 2,
    ))

    # Le refus a bien provoqué une relecture complète : plus d'appels que de plans.
    assert len(debut_vus) > len(plan)
    assert len(debut_vus) >= len(plan_initial)
    assert all(verdict["conforme"] for verdict in verdicts)
    assert {verdict["tour"] for verdict in verdicts} == {2}
    assert len(verdicts) == len(plan)
    # Aucun plan refusé n'a pu revenir : sa fenêtre a été retirée de l'analyse.
    assert min(debut_vus) < 5.0
    assert all(clip["debut"] >= 5.0 for clip in plan)
    assert all(verdict["debut"] >= 5.0 for verdict in verdicts)
    # Chaque verdict porte l'URL et les timestamps exacts de la fenêtre réellement montée.
    assert all(verdict["url"].startswith("https://www.tiktok.com/@demo/") for verdict in verdicts)
    assert all(verdict["fin"] > verdict["debut"] for verdict in verdicts)


def test_un_plan_sans_url_de_provenance_ne_passe_pas_le_controle(tmp_path):
    source = tmp_path / "source_sans_url.mp4"
    source.write_bytes(b"video")
    clip = {"id": 0, "source": "source_0", "debut": 1.0, "duree": 2.0}

    async def gemini_ne_doit_pas_etre_appele(*_args, **_kwargs):
        raise AssertionError("la provenance absente doit exclure le plan avant Gemini")

    verdict = asyncio.run(montage.verifier_conformite_extrait(
        clip, source, "", _config(tmp_path), _reporter(), gemini_ne_doit_pas_etre_appele,
    ))
    assert verdict["conforme"] is False
    assert verdict["url"] == ""
    assert "URL source inconnue" in verdict["raisons"][0]


def test_un_controle_impossible_ecarte_le_plan_au_lieu_de_le_laisser_passer(tmp_path, monkeypatch):
    """Réponse illisible ou source introuvable : le plan est écarté, jamais monté."""
    _installer_extrait(monkeypatch)
    segments = montage.creer_segments_script("Accroche", "Une phrase complète.")
    analyses, metadata, sources = _sources_controle(tmp_path, segments, nombre=1, scenes=1)
    plan_initial = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)
    config = _config(tmp_path)

    async def gemini_illisible(_parts, **_kwargs):
        return "ceci n'est pas du JSON"

    verdict = asyncio.run(montage.verifier_conformite_extrait(
        plan_initial[0], sources["source_0"], metadata["source_0"]["url"],
        config, _reporter(), gemini_illisible,
    ))
    assert verdict["conforme"] is False
    assert verdict["raisons"] and "illisible" in verdict["raisons"][0]
    assert verdict["url"] == metadata["source_0"]["url"]

    # Une source téléchargée introuvable : le contrôle est impossible, donc non conforme.
    verdict_absent = asyncio.run(montage.verifier_conformite_extrait(
        plan_initial[0], None, metadata["source_0"]["url"],
        config, _reporter(), gemini_illisible,
    ))
    assert verdict_absent["conforme"] is False
    assert "impossible" in verdict_absent["raisons"][0]


def test_controle_qualite_trop_strict_accepte_le_plan_en_meilleur_effort(
    tmp_path, monkeypatch
):
    """Un QC qui refuse tous les plans ne fait plus échouer le travail : le plan
    est accepté en meilleur effort, avec un avertissement explicite par plan.
    Le rendu est produit au lieu de lever une ErreurMontage."""
    _installer_extrait(montage, monkeypatch)
    segments = montage.creer_segments_script("Accroche", "Une phrase complète.")
    analyses, metadata, sources = _sources_controle(tmp_path, segments, nombre=2, scenes=2)
    plan_initial = montage.selectionner_plan(segments, analyses, metadata, montage.STYLE_DEFAUT)

    async def gemini_toujours_refuse(parts, **_kwargs):
        # Un verdict de refus par plan : le prompt contient autant de vidéos que de plans.
        nombre = len(parts) - 1
        verdict = {
            "conforme": False, "personnes_visibles": False, "watermark": True,
            "logo_ajoute": False, "autre_element_superpose": False,
            "texte_non_sous_titre": False, "flou_ou_illisible": False,
            "hors_sujet": False, "action_absente": False, "raisons": ["filigrane incrusté"],
        }
        return json.dumps([verdict for _ in range(max(1, nombre))])

    # Un seul tour : la sélection est relancée puis le budget de tours est épuisé.
    plan, verdicts = asyncio.run(montage.controler_qualite_plan(
        plan_initial, segments, analyses, metadata, montage.STYLE_DEFAUT, sources,
        _config(tmp_path), _reporter(), gemini_toujours_refuse, 2, tours_max=1,
    ))
    assert plan  # le montage continue au lieu d'échouer
    assert verdicts
    # Chaque plan porte un avertissement de meilleur effort.
    assert all(
        any("meilleur effort" in raison for raison in verdict["raisons"])
        for verdict in verdicts
    )
    assert all(verdict["url"].startswith("https://www.tiktok.com/@demo/") for verdict in verdicts)


def test_la_validation_de_plans_est_regroupee_en_lots(tmp_path, monkeypatch):
    """5 plans validés en 2 appels Gemini (lot de 4 puis lot de 1), pas 5 appels.

    La regroupement est le point de l'économie : un appel par plan multiplie les
    appels Gemini et consume le quota journalier gratuit. Ici, 5 plans → 2 appels.
    """
    _installer_extrait(monkeypatch)
    segments = montage.creer_segments_script(
        "Accroche percutante", "Une phrase complète. Une autre phrase."
    )
    analyses, metadata, sources = _sources_controle(tmp_path, segments, nombre=5, scenes=3)

    appels: list[int] = []

    async def appel_gemini(parts, **_kwargs):
        # Un appel par lot : on compte le nombre de vidéos envoyées dans le lot.
        appels.append(len(parts) - 1)
        return json.dumps([json.loads(_verdict_valide()) for _ in range(len(parts) - 1)])

    plan = [
        {"source": f"source_{index}", "debut": float(index * 10), "fin": float(index * 10 + 10),
         "texte": "texte du plan"}
        for index in range(5)
    ]

    verdicts = asyncio.run(montage.verifier_conformite_extraits(
        plan, segments, analyses, metadata, sources, _config(tmp_path),
        _reporter(), appel_gemini, tour=1,
    ))
    assert len(verdicts) == 5
    # TAILLE_LOT_VERIFICATION = 4 → 5 plans en 2 lots : [4, 1].
    assert appels == [4, 1], appels
    assert all(verdict["conforme"] for verdict in verdicts)
    assert montage.TAILLE_LOT_VERIFICATION == 4


def test_la_validation_de_plans_est_fail_closed_sur_json_invalide(tmp_path, monkeypatch):
    """Un tableau de verdicts illisible exclut tous les plans : aucun n'est monté."""
    _installer_extrait(monkeypatch)
    segments = montage.creer_segments_script("Accroche", "Phrase complète.")
    analyses, metadata, sources = _sources_controle(tmp_path, segments, nombre=2, scenes=2)

    async def appel_gemini(_parts, **_kwargs):
        return "pas un tableau de verdicts"  # illisible

    plan = [
        {"source": f"source_{index}", "debut": float(index * 10), "fin": float(index * 10 + 10),
         "texte": "texte"}
        for index in range(2)
    ]
    verdicts = asyncio.run(montage.verifier_conformite_extraits(
        plan, segments, analyses, metadata, sources, _config(tmp_path),
        _reporter(), appel_gemini, tour=1,
    ))
    # Fail-closed : aucun plan n'est validé → tous écartés avec une raison explicite.
    assert verdicts
    assert all(not verdict["conforme"] for verdict in verdicts)
    assert all("illisible" in " ".join(verdict["raisons"]) for verdict in verdicts)


def test_la_validation_de_plans_remonte_l_indisponibilite_gemini(tmp_path, monkeypatch):
    """Une indisponibilité Gemini pendant un lot remonte ErreurGeminiIndisponible.

    Jamais confondue avec un rejet : un plan n'est pas écarté pour une raison
    externe. Le montage s'arrête en échec clair (fail-closed sur l'accès).
    """
    _installer_extrait(monkeypatch)
    segments = montage.creer_segments_script("Accroche", "Phrase complète.")
    analyses, metadata, sources = _sources_controle(tmp_path, segments, nombre=2, scenes=2)

    async def appel_gemini(_parts, **_kwargs):
        raise montage.ErreurGeminiIndisponible("Gemini saturé (503 persistante).")

    plan = [
        {"source": f"source_{index}", "debut": float(index * 10), "fin": float(index * 10 + 10),
         "texte": "texte"}
        for index in range(2)
    ]
    with pytest.raises(montage.ErreurGeminiIndisponible):
        asyncio.run(montage.verifier_conformite_extraits(
            plan, segments, analyses, metadata, sources, _config(tmp_path),
            _reporter(), appel_gemini, tour=1,
        ))


# ======================================================================================
# SECONDE PASSE DU CONTRÔLE QUALITÉ (indisponibilité Gemini)
# ======================================================================================


def test_budget_controle_qualite_porte_une_rotation_complete(monkeypatch=None):
    """DELAI_CONTROLE_QUALITE_PLAN couvre une rotation complète clé/modèle avec un
    Retry-After de 60 s honoré ; l'estimation nominale reste ~18 s par plan et le tout
    reste comptabilisé dans la limite globale (delai_job 1800 s, sans double échéance).
    """
    assert montage.DELAI_CONTROLE_QUALITE_PLAN == 150.0
    assert montage.SECONDES_CONTROLE_QUALITE_PLAN == 18.0
    assert montage.DELAI_SECONDE_PASSE_QUALITE < montage.DELAI_CONTROLE_QUALITE_PLAN
    config_defaut = montage.ConfigurationMontage(
        dossier_travail=Path("travail"), dossier_videos=Path("videos")
    )
    assert config_defaut.delai_job == 1800.0
    assert montage.DELAI_CONTROLE_QUALITE_PLAN < config_defaut.delai_job


def test_seconde_passe_controle_qualite_apres_indisponibilite_gemini(tmp_path, monkeypatch):
    """Indisponibilité Gemini → pause d'éclipsage bornée au budget restant, puis une
    SECONDE passe complète qui peut aboutir. Un échec autre qu'une indisponibilité ne
    déclenche jamais de seconde passe."""
    plan_retour = [{"source": "s1", "debut": 0.0, "duree": 2.0}]
    appels_controle: list[int] = []

    async def controle_puis_indisponible(*_args, **_kwargs):
        appels_controle.append(1)
        if len(appels_controle) == 1:
            raise montage.ErreurGeminiIndisponible(
                "Gemini indisponible après 3 tentatives (saturation 503 persistante)."
            )
        return plan_retour, [{"conforme": True}]

    monkeypatch.setattr(montage, "controler_qualite_plan", controle_puis_indisponible)
    pauses: list[float] = []

    async def sommeil_simule(secondes):
        pauses.append(secondes)

    monkeypatch.setattr(montage.asyncio, "sleep", sommeil_simule)
    mises_a_jour: list[str] = []

    def note_maj(status=None, progress=None, detail="", **extras):  # noqa: A002
        mises_a_jour.append(f"{status}:{detail}")

    rapporteur = montage.Rapporteur(note_maj, lambda: False, lambda: 900.0)

    plan, verdicts = asyncio.run(montage.controler_qualite_plan_avec_seconde_passe(
        [], [], {}, {}, montage.STYLE_DEFAUT, {}, _config(tmp_path), rapporteur, None,
    ))

    assert plan == plan_retour and verdicts == [{"conforme": True}]
    # Deux passages exactement, séparés par la pause d'éclipsage bornée au budget.
    assert len(appels_controle) == 2
    assert pauses == [min(montage.DELAI_SECONDE_PASSE_QUALITE, 900.0)]
    assert any("seconde passe" in detail for detail in mises_a_jour)


def test_seconde_passe_echouee_remonte_une_indisponibilite_claire(tmp_path, monkeypatch):
    """Deux indisponibilités de suite : l'échec remonte clairement, jamais un
    « 0 plan valide » silencieux."""
    appels_controle: list[int] = []

    async def controle_toujours_indisponible(*_args, **_kwargs):
        appels_controle.append(1)
        raise montage.ErreurGeminiIndisponible(
            "Gemini indisponible après 7 tentatives — saturation 503 persistante."
        )

    monkeypatch.setattr(montage, "controler_qualite_plan", controle_toujours_indisponible)

    async def sommeil_simule(_secondes):
        return None

    monkeypatch.setattr(montage.asyncio, "sleep", sommeil_simule)

    with pytest.raises(montage.ErreurGeminiIndisponible) as excinfo:
        asyncio.run(montage.controler_qualite_plan_avec_seconde_passe(
            [], [], {}, {}, montage.STYLE_DEFAUT, {}, _config(tmp_path), _reporter(), None,
        ))
    assert "saturation 503" in str(excinfo.value)
    assert getattr(excinfo.value, "indisponible", False) is True
    assert len(appels_controle) == 2


def test_rejet_qualite_ne_declenche_pas_de_seconde_passe(tmp_path, monkeypatch):
    """Un rejet détaillé du contrôle n'est PAS une indisponibilité : pas de pause,
    pas de seconde passe, l'échec remonte tel quel."""
    appels_controle: list[int] = []

    async def controle_rejette(*_args, **_kwargs):
        appels_controle.append(1)
        raise montage.ErreurMontage("Contrôle qualité final non satisfait après 3 tours.")

    monkeypatch.setattr(montage, "controler_qualite_plan", controle_rejette)

    async def sommeil_interdit(_secondes):
        raise AssertionError("aucune pause hors indisponibilité Gemini")

    monkeypatch.setattr(montage.asyncio, "sleep", sommeil_interdit)

    with pytest.raises(montage.ErreurMontage) as excinfo:
        asyncio.run(montage.controler_qualite_plan_avec_seconde_passe(
            [], [], {}, {}, montage.STYLE_DEFAUT, {}, _config(tmp_path), _reporter(), None,
        ))
    assert "non satisfait" in str(excinfo.value)
    assert not isinstance(excinfo.value, montage.ErreurGeminiIndisponible)
    assert len(appels_controle) == 1
