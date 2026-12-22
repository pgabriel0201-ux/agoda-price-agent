"""Serveur MCP local : relie l'agent de prix à l'app Cherry Blossom.

L'app (ouverte dans l'app Claude sur cet ordinateur) appelle ces outils :
  - analyser_prix(message)            -> le JSON des prix, à vérifier
  - lancer_changement_prix(donnees)   -> démarre la mise à jour Agoda (après confirmation dans l'app)
  - etat_changement_prix(travail_id)  -> suivi étape par étape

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


@serveur.tool(description="Lance la mise à jour des prix sur Agoda avec un JSON renvoyé par analyser_prix. À appeler seulement après la confirmation de l'utilisateur.")
async def lancer_changement_prix(donnees: dict) -> dict:
    sys.stdout = JOURNAL
    with VERROU:
        en_cours = _travail_en_cours()
        if en_cours:
            return {"travail_id": en_cours, "deja_en_cours": True}
        travail_id = uuid.uuid4().hex[:10]
        TRAVAUX[travail_id] = {"etat": "en_cours", "journal": [], "details": [], "debut": datetime.now().isoformat(timespec="seconds")}
    _ajouter(travail_id, "Demande reçue depuis l'app.")
    threading.Thread(target=_executer, args=(travail_id, copy.deepcopy(donnees)), daemon=True).start()
    return {"travail_id": travail_id, "deja_en_cours": False}


@serveur.tool(description="Donne l'état d'une mise à jour de prix lancée avec lancer_changement_prix.")
async def etat_changement_prix(travail_id: str) -> dict:
    t = TRAVAUX.get(travail_id)
    if t is None:
        return {"etat": "inconnu", "journal": ["Ce travail n'existe pas (l'agent a peut-être redémarré)."], "details": []}
    return {"etat": t["etat"], "journal": t["journal"][-50:], "details": t["details"][-15:], "debut": t["debut"], "fin": t.get("fin"),
            "compte_rendu": t.get("compte_rendu")}


@serveur.tool(description="Renvoie les derniers comptes rendus des changements de prix (réussites, erreurs expliquées, que faire).")
async def comptes_rendus_recents(nombre: int = 10) -> dict:
    from compte_rendu import derniers

    return {"comptes_rendus": derniers(max(1, min(nombre, 50)))}


if __name__ == "__main__":
    if os.getenv("AGENT_MODE") == "serveur":
        # Mode en ligne : l'adresse contient un secret, seul qui la connaît peut appeler l'agent.
        secret = os.getenv("AGENT_SECRET", "")
        if len(secret) < 24 or not secret.isalnum():
            sys.exit("AGENT_SECRET doit contenir au moins 24 lettres ou chiffres.")
        serveur.run(
            "streamable-http",
            host="0.0.0.0",
            port=int(os.getenv("PORT", "8000")),
            streamable_http_path=f"/{secret}/mcp",
            stateless_http=True,
        )
    else:
        serveur.run()  # mode PC : lancé par l'app Claude sur l'ordinateur
