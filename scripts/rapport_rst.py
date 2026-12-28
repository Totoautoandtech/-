"""Génère le rapport de test RsT (run GitHub Actions).

Rassemble SHA, dernier état, pourcentage, erreur, mémoire, redémarrage et erreurs
Gemini par code — SANS aucune clé ni secret. Inscrit le rapport dans le dépôt pour
le commiter sur la branche « rapports-rst » (jamais sur main).
"""
import datetime
import json
import sys


def _rd(chemin: str) -> dict:
    try:
        with open(chemin, encoding="utf-8") as f:
            donnees = json.load(f)
            return donnees if isinstance(donnees, dict) else {}
    except Exception:
        return {}


def main() -> None:
    # sha_teste, job_id, job_final.json, sante.json, job_result.json, run_id
    args = sys.argv[1:]
    sha_teste = args[0] if len(args) > 0 else ""
    job_id = args[1] if len(args) > 1 else ""
    final = _rd(args[2] if len(args) > 2 else "/tmp/job_final.json")
    sante = _rd(args[3] if len(args) > 3 else "/tmp/sante.json")
    job_brute = _rd(args[4] if len(args) > 4 else "/tmp/job_result.json")
    run_id = args[5] if len(args) > 5 else ""

    # Dernier état : priorité au dernier état du suivi (statut final + erreur du
    # job), l'état enrichi de l'API en fallback (souvent 404 si le job a été purgé).
    dernier = job_brute if job_brute else final
    erreurs_gemini = dernier.get("erreurs_gemini_par_code") or {}
    rapport = {
        "run_id": int(run_id) if str(run_id).isdigit() else None,
        "sha_testé": sha_teste,
        "deployed_commit": final.get("deployed_commit") or sante.get("deployed_commit", ""),
        "serveur_demarrage": sante.get("server_started_at", ""),
        "timestamp_fin": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "job_id": job_id,
        "dernier_etat": dernier.get("status", ""),
        "pourcentage": dernier.get("progress", 0),
        "erreur": dernier.get("error", "") or dernier.get("detail", ""),
        "memoire_mo": dernier.get("memoire_mo", None),
        "reprise": bool(dernier.get("reprise", False)),
        "reprise_etape": dernier.get("reprise_etape", ""),
        "erreurs_gemini_par_code": erreurs_gemini if isinstance(erreurs_gemini, dict) else {},
        "rapport_manquant": dernier.get("rapport_manquant", []),
        "video_finale_produite": dernier.get("status") == "completed",
    }
    print(json.dumps(rapport, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
