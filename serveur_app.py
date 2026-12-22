"""Serveur MCP local : relie l'agent de prix à l'app Cherry Blossom.

L'app (ouverte dans l'app Claude sur cet ordinateur) appelle ces outils :
  - analyser_prix(message)            -> le JSON des prix, à vérifier
  - lancer_changement_prix(donnees)   -> démarre la mise à jour Agoda (après confirmation dans l'app)
  - etat_changement_prix(travail_id)  -> suivi étape par étape
  - baisse_soir_etat / baisse_soir_regler -> baisse automatique du soir (voir baisse_soir.py)

Rien n'est modifié sur Agoda sans que tu aies appuyé sur « Confirmer » dans l'app.

Deux façons de le lancer :
  - sur le PC : l'app Claude le démarre toute seule (voir README) ;
  - en ligne : AGENT_MODE=serveur et AGENT_SECRET=<secret> (voir Dockerfile).
"""
import asyncio
import copy
import os
import sys
import threading
import traceback
import uuid
from datetime import datetime

DOSSIER = os.path.dirname(os.path.abspath(__file__))
os.chdir(DOSSIER)
sys.path.insert(0, DOSSIER)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(DOSSIER, ".env"))

from mcp.server.mcpserver import MCPServer  # noqa: E402

serveur = MCPServer("agent-prix", instructions="Agent qui change les prix Cherry Blossom sur Agoda.")

TRAVAUX = {}
VERROU = threading.Lock()


class _Journal:
    """Remplace print() : stdout est réservé au protocole MCP."""

    def __init__(self):
        self.travail = None
        self.ligne = ""

    def write(self, texte):
        sys.__stderr__.write(texte)
        self.ligne += texte
        *lignes, self.ligne = self.ligne.split("\n")
        t = TRAVAUX.get(self.travail)
        if t is not None:
            t["details"].extend(l.strip() for l in lignes if l.strip())
            del t["details"][:-200]
        return len(texte)

    def flush(self):
        sys.__stderr__.flush()


JOURNAL = _Journal()


def _ajouter(travail_id, texte):
    TRAVAUX[travail_id]["journal"].append(f"{datetime.now():%H:%M:%S} {texte}")


def _executer(travail_id, donnees):
    from application_prix import appliquer_donnees

    JOURNAL.travail = travail_id
    try:
        cr = asyncio.run(appliquer_donnees(donnees, lambda texte: _ajouter(travail_id, texte)))
    except Exception as e:  # erreur imprévue : on la met quand même dans le compte rendu
        from compte_rendu import CompteRendu
        cr = CompteRendu()
        cr.erreur("Agent", e)
        _ajouter(travail_id, f"Erreur : {type(e).__name__} : {str(e)[:300]}")
        TRAVAUX[travail_id]["details"].append(traceback.format_exc()[-1500:])
    cr.sauvegarder()
    TRAVAUX[travail_id]["compte_rendu"] = cr.en_dict()
    TRAVAUX[travail_id]["fin"] = datetime.now().isoformat(timespec="seconds")
    TRAVAUX[travail_id]["etat"] = "erreur" if cr.erreurs else "termine"


def _travail_en_cours():
    return next((i for i, t in TRAVAUX.items() if t["etat"] == "en_cours"), None)


@serveur.tool(description="Analyse un message de prix (même format que sur Telegram) et renvoie le JSON à vérifier. Ne modifie rien sur Agoda.")
async def analyser_prix(message: str) -> dict:
    sys.stdout = JOURNAL
    from parser import parser_message
    from application_prix import preparer

    donnees = await asyncio.to_thread(parser_message, message)
    inconnus = preparer(copy.deepcopy(donnees))
    return {"donnees": donnees, "noms_inconnus": inconnus}


def _lancer(donnees, origine):
    """Démarre un changement de prix dans un fil à part. Un seul à la fois.

    Renvoie (travail_id, deja_en_cours).
    """
    with VERROU:
        en_cours = _travail_en_cours()
        if en_cours:
            return en_cours, True
        travail_id = uuid.uuid4().hex[:10]
        TRAVAUX[travail_id] = {"etat": "en_cours", "origine": origine, "journal": [], "details": [],
                               "debut": datetime.now().isoformat(timespec="seconds")}
    _ajouter(travail_id, f"Demande reçue ({origine}).")
    threading.Thread(target=_executer, args=(travail_id, copy.deepcopy(donnees)), daemon=True).start()
    return travail_id, False


@serveur.tool(description="Lance la mise à jour des prix sur Agoda avec un JSON renvoyé par analyser_prix. À appeler seulement après la confirmation de l'utilisateur.")
async def lancer_changement_prix(donnees: dict) -> dict:
    sys.stdout = JOURNAL
    travail_id, deja = _lancer(donnees, "app")
    return {"travail_id": travail_id, "deja_en_cours": deja}


@serveur.tool(description="Donne l'état d'une mise à jour de prix lancée avec lancer_changement_prix.")
async def etat_changement_prix(travail_id: str) -> dict:
    t = TRAVAUX.get(travail_id)
    if t is None:
        return {"etat": "inconnu", "journal": ["Ce travail n'existe pas (l'agent a peut-être redémarré)."], "details": []}
    return {"etat": t["etat"], "journal": t["journal"][-50:], "details": t["details"][-15:], "debut": t["debut"], "fin": t.get("fin"),
            "compte_rendu": t.get("compte_rendu"), "resultat": t.get("resultat")}


@serveur.tool(description="Renvoie les derniers comptes rendus des changements de prix (réussites, erreurs expliquées, que faire).")
async def comptes_rendus_recents(nombre: int = 10) -> dict:
    from compte_rendu import derniers

    return {"comptes_rendus": derniers(max(1, min(nombre, 50)))}


# ---------------------------------------------------------------- Mails de réservation (pour l'import de l'app)
@serveur.tool(description="Lit les mails de réservation récents (Airbnb, Booking, Agoda, Expedia, Trip.com, Traveloka) dans la boîte Gmail de Cherry Blossom. Lecture seule. Renvoie un mail par fil : id (identifiant Gmail du fil), subject, sender, date, text.")
async def mails_reservations(jours: int = 21) -> dict:
    from mails_reservation import chercher

    try:
        fils = await asyncio.to_thread(chercher, jours)
    except Exception as e:
        from compte_rendu import expliquer
        quoi, que_faire = expliquer(e, "Lecture de Gmail")
        return {"erreur": quoi, "que_faire": que_faire, "threads": []}
    return {"threads": fils}


# ---------------------------------------------------------------- Diagnostic du calendrier Agoda (lecture seule)
def _executer_diagnostic(travail_id, propriete, date_debut, date_fin):
    from lecture_agoda import diagnostic

    JOURNAL.travail = travail_id
    t = TRAVAUX[travail_id]
    try:
        t["resultat"] = asyncio.run(diagnostic(propriete, date_debut, date_fin, lambda texte: _ajouter(travail_id, texte)))
        t["etat"] = "termine"
    except Exception as e:
        _ajouter(travail_id, f"Erreur : {type(e).__name__} : {str(e)[:300]}")
        t["details"].append(traceback.format_exc()[-1500:])
        t["etat"] = "erreur"
    t["fin"] = datetime.now().isoformat(timespec="seconds")


@serveur.tool(description="Diagnostic en lecture seule : ouvre le calendrier Agoda d'une propriété (NTMK, CALMETTE, BV_84, BV_242) et note comment la page est construite, pour préparer l'affichage des prix dans l'app. Ne modifie rien sur Agoda. Suivre avec etat_changement_prix(travail_id) : le résultat est dans « resultat ».")
async def diagnostic_calendrier_agoda(propriete: str = "NTMK", date_debut: str | None = None, date_fin: str | None = None) -> dict:
    sys.stdout = JOURNAL
    with VERROU:
        en_cours = _travail_en_cours()
        if en_cours:
            return {"travail_id": en_cours, "deja_en_cours": True}
        travail_id = uuid.uuid4().hex[:10]
        TRAVAUX[travail_id] = {"etat": "en_cours", "origine": "diagnostic", "journal": [], "details": [],
                               "debut": datetime.now().isoformat(timespec="seconds")}
    _ajouter(travail_id, f"Diagnostic du calendrier {propriete}.")
    threading.Thread(target=_executer_diagnostic, args=(travail_id, propriete, date_debut, date_fin), daemon=True).start()
    return {"travail_id": travail_id, "deja_en_cours": False}


@serveur.tool(description="Dernière photo et texte de la page Agoda gardés quand la connexion a raté (pour comprendre pourquoi). Lecture seule.")
async def derniere_capture_connexion() -> dict:
    import json as _json
    chemin = os.path.join(DOSSIER, "logs", "connexion_agoda.json")
    if not os.path.exists(chemin):
        return {"capture": None}
    with open(chemin, encoding="utf-8") as f:
        capture = _json.load(f)
    capture["date"] = datetime.fromtimestamp(os.path.getmtime(chemin)).isoformat(timespec="seconds")
    return {"capture": capture}


# ---------------------------------------------------------------- Mise à jour du code depuis GitHub
DEPOT_BRUT = "https://raw.githubusercontent.com/pgabriel0201-ux/agoda-price-agent/{branche}/{fichier}"
FICHIERS_CODE = ["serveur_app.py", "application_prix.py", "compte_rendu.py", "baisse_soir.py", "mails_reservation.py",
                 "lecture_agoda.py", "agoda_updater.py", "parser.py"]


@serveur.tool(description="Met à jour le code de l'agent depuis son dépôt GitHub (fichiers Python seulement), vérifie chaque fichier puis redémarre l'agent (environ 10 secondes). Refusé si un changement de prix est en cours. Les réglages et les secrets ne changent pas.")
async def mettre_a_jour_agent(branche: str = "app-cherry-blossom") -> dict:
    import py_compile
    import tempfile
    import urllib.request

    if branche not in ("main", "app-cherry-blossom"):
        return {"erreur": "Branche refusée (main ou app-cherry-blossom seulement)."}
    if _travail_en_cours():
        return {"erreur": "Un travail est en cours sur Agoda : réessaie quand il est fini."}
    nouveaux = {}
    def telecharger(nom):
        adresse = DEPOT_BRUT.format(branche=branche, fichier=nom) + "?v=" + uuid.uuid4().hex[:6]
        with urllib.request.urlopen(adresse, timeout=30) as rep:
            return rep.read().decode("utf-8")

    for nom in FICHIERS_CODE:
        try:
            texte = await asyncio.to_thread(telecharger, nom)
        except Exception as e:
            return {"erreur": f"{nom} : téléchargement impossible ({type(e).__name__}: {str(e)[:150]}). Rien n'a été changé."}
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(texte)
        try:
            py_compile.compile(f.name, doraise=True)
        except py_compile.PyCompileError as e:
            return {"erreur": f"{nom} ne se lit pas ({str(e)[:200]}). Rien n'a été changé."}
        finally:
            os.unlink(f.name)
        nouveaux[nom] = texte
    changes = []
    for nom, texte in nouveaux.items():
        chemin = os.path.join(DOSSIER, nom)
        ancien = open(chemin, encoding="utf-8").read() if os.path.exists(chemin) else None
        if ancien != texte:
            with open(chemin + ".nouveau", "w", encoding="utf-8") as f:
                f.write(texte)
            os.replace(chemin + ".nouveau", chemin)
            changes.append(nom)
    if changes:
        # Docker relance l'agent tout seul (--restart unless-stopped) avec le nouveau code.
        threading.Timer(1.5, lambda: os._exit(0)).start()
    return {"fichiers_mis_a_jour": changes, "redemarrage": bool(changes)}


# ---------------------------------------------------------------- Baisse du soir (17h)
def _boucle_baisse_soir():
    """Tourne en fond sur le serveur : toutes les 30 secondes, regarde s'il est l'heure de la baisse du soir."""
    import time
    import baisse_soir

    while True:
        try:
            reglages = baisse_soir.lire()
            oui, _raison = baisse_soir.a_faire(reglages)
            if oui:
                instant = baisse_soir.maintenant()
                jour = instant.strftime("%Y-%m-%d")
                travail_id, deja = _lancer(baisse_soir.donnees_du_jour(reglages, instant), f"baisse du soir {reglages['prix']} VND")
                # Si un autre changement est déjà en cours (lancé depuis l'app), on réessaie au prochain tour.
                if not deja:
                    essais = (reglages["historique"].get(jour) or {}).get("essais", 0) + 1
                    baisse_soir.noter(jour, essais=essais, dernier_essai=instant.isoformat(timespec="seconds"),
                                      resultat="en_cours", travail_id=travail_id, prix=reglages["prix"])
                    while TRAVAUX[travail_id]["etat"] == "en_cours":
                        time.sleep(5)
                    t = TRAVAUX[travail_id]
                    baisse_soir.noter(jour, resultat=t["etat"], fin=t.get("fin"))
        except Exception:
            sys.__stderr__.write("Baisse du soir : " + traceback.format_exc()[-800:] + "\n")
        time.sleep(30)


def _etat_baisse_soir():
    import baisse_soir

    reglages = baisse_soir.lire()
    oui, raison = baisse_soir.a_faire(reglages)
    aujourd_hui = baisse_soir.maintenant().strftime("%Y-%m-%d")
    return {
        "actif": reglages["actif"],
        "prix": reglages["prix"],
        "heure": reglages["heure"],
        "proprietes": reglages["proprietes"],
        "dates_exclues": reglages["dates_exclues"],
        "aujourd_hui": aujourd_hui,
        "aujourd_hui_statut": "à lancer" if oui else raison,
        "prochaine_baisse": baisse_soir.prochaine_baisse(reglages),
        "historique": dict(sorted(reglages["historique"].items())[-10:]),
        "heure_serveur_vietnam": baisse_soir.maintenant().strftime("%Y-%m-%d %H:%M"),
    }


@serveur.tool(description="État de la baisse du soir : chaque jour à l'heure choisie (17:00 par défaut, heure du Vietnam), le prix des chambres de la nuit même passe au prix choisi sur Agoda, sauf les dates exclues.")
async def baisse_soir_etat() -> dict:
    return _etat_baisse_soir()


@serveur.tool(description="Change la baisse du soir. Tous les champs sont facultatifs : actif (true/false), prix (VND, le montant tapé sur Agoda), heure (HH:MM, heure du Vietnam), ajouter_dates_exclues / retirer_dates_exclues (listes de dates AAAA-MM-JJ où la baisse ne s'applique pas).")
async def baisse_soir_regler(actif: bool | None = None, prix: int | None = None, heure: str | None = None,
                             ajouter_dates_exclues: list[str] | None = None, retirer_dates_exclues: list[str] | None = None) -> dict:
    import baisse_soir

    try:
        baisse_soir.regler(actif, prix, heure, ajouter_dates_exclues, retirer_dates_exclues)
    except ValueError as e:
        return {"erreur": str(e), **_etat_baisse_soir()}
    return _etat_baisse_soir()


if __name__ == "__main__":
    if os.getenv("AGENT_MODE") == "serveur":
        # Mode en ligne : l'adresse contient un secret, seul qui la connaît peut appeler l'agent.
        secret = os.getenv("AGENT_SECRET", "")
        if len(secret) < 24 or not secret.isalnum():
            sys.exit("AGENT_SECRET doit contenir au moins 24 lettres ou chiffres.")
        # La baisse du soir ne tourne que sur le serveur (allumé 24h/24), pas sur le PC.
        threading.Thread(target=_boucle_baisse_soir, daemon=True).start()
        serveur.run(
            "streamable-http",
            host="0.0.0.0",
            port=int(os.getenv("PORT", "8000")),
            streamable_http_path=f"/{secret}/mcp",
            stateless_http=True,
        )
    else:
        serveur.run()  # mode PC : lancé par l'app Claude sur l'ordinateur
