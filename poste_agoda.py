"""Poste prix : tourne sur le PC de Gab et fait le travail sur Agoda et Trip.com à la place du serveur.

Pourquoi ? Agoda bloque les connexions qui viennent d'un serveur. Depuis ton PC (ta connexion
internet de la maison), ton agent marchait déjà. Donc :
  - le serveur garde l'app, les mails et l'horaire de la baisse du soir ;
  - quand il y a quelque chose à faire sur Agoda, il le met en attente ;
  - ce programme, sur ton PC, vient chercher le travail toutes les 20 secondes, le fait,
    et renvoie le compte rendu au serveur (tu le vois dans l'app).

Lancement : double-clic sur lancer_poste_agoda.bat (garde la fenêtre ouverte, tu peux la réduire).
La première fois, il te demande l'adresse de ton agent (celle qui finit par /mcp) et la garde dans .env.
"""
import asyncio
import json
import os
import socket
import sys
import time
import traceback

import httpx
from dotenv import load_dotenv

DOSSIER = os.path.dirname(os.path.abspath(__file__))
# Sur ton PC, les fichiers sont rangés en sous-dossiers (« 1 - Agent IA… », « 2 - App… »).
# RACINE est le dossier principal, celui qui contient .env et venv.
PARENT = os.path.dirname(DOSSIER)
RACINE = PARENT if not os.path.exists(os.path.join(DOSSIER, ".env")) and (
    os.path.exists(os.path.join(PARENT, ".env")) or os.path.isdir(os.path.join(PARENT, "venv"))) else DOSSIER
os.chdir(RACINE)
# Python doit pouvoir trouver le code de l'agent IA dans les autres sous-dossiers.
for nom in sorted(os.listdir(RACINE)):
    chemin = os.path.join(RACINE, nom)
    if os.path.isdir(chemin) and not nom.startswith((".", "_")) and nom not in ("venv", "logs") and \
            any(f.endswith(".py") for f in os.listdir(chemin)):
        sys.path.append(chemin)
sys.path.insert(0, DOSSIER)
os.environ.setdefault("DOSSIER_LOGS", os.path.join(RACINE, "logs"))
FICHIER_ENV = os.path.join(RACINE, ".env")
load_dotenv(FICHIER_ENV)

ATTENTE = 20  # secondes entre deux visites au serveur
NOM_POSTE = socket.gethostname()


def adresse_agent():
    adresse = os.getenv("AGENT_URL", "").strip()
    if adresse:
        return adresse
    print("Colle l'adresse de ton agent (elle commence par https:// et finit par /mcp), puis Entrée :")
    adresse = input("> ").strip()
    if not (adresse.startswith("https://") and adresse.endswith("/mcp")):
        sys.exit("Ce n'est pas la bonne adresse. Relance et colle l'adresse qui finit par /mcp.")
    with open(FICHIER_ENV, "a", encoding="utf-8") as f:
        f.write(f"\nAGENT_URL={adresse}\n")
    print("Adresse enregistrée dans .env (tu n'auras plus à la donner).")
    return adresse


class Serveur:
    """Parle au serveur de l'agent (protocole MCP, comme l'app)."""

    def __init__(self, adresse):
        self.adresse = adresse
        self.client = httpx.Client(timeout=60)

    def appeler(self, outil, arguments=None):
        reponse = self.client.post(self.adresse, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": outil, "arguments": arguments or {}},
        }, headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"})
        reponse.raise_for_status()
        texte = reponse.text
        if texte.lstrip().startswith("{"):
            message = json.loads(texte)
        else:  # réponse en flux : lignes « data: {...} »
            message = next(json.loads(l[5:]) for l in texte.splitlines() if l.startswith("data:"))
        if "error" in message:
            raise RuntimeError(message["error"].get("message", str(message["error"])))
        resultat = message["result"]
        if resultat.get("isError"):
            raise RuntimeError(resultat["content"][0].get("text", "erreur"))
        if resultat.get("structuredContent") is not None:
            return resultat["structuredContent"]
        return json.loads(resultat["content"][0]["text"])


def faire_travail(serveur, travail):
    """Fait un travail Agoda sur ce PC et renvoie le résultat au serveur."""
    travail_id, type_ = travail["id"], travail.get("type", "prix")
    lignes = []

    def journal(texte):
        ligne = f"{time.strftime('%H:%M:%S')} {texte}"
        print(ligne)
        lignes.append(ligne)
        try:
            serveur.appeler("poste_journal", {"travail_id": travail_id, "lignes": [ligne]})
        except Exception:
            pass  # le compte rendu final repartira de toute façon

    if type_ == "diagnostic":
        import application_prix  # noqa: F401 (ajoute les sous-dossiers Agoda / Trip.com au chemin)
        from lecture_agoda import diagnostic
        p = travail.get("params") or {}
        try:
            resultat = asyncio.run(diagnostic(p.get("propriete"), p.get("date_debut"), p.get("date_fin"), journal))
            serveur.appeler("poste_terminer", {"travail_id": travail_id, "etat": "termine", "resultat": resultat})
        except Exception as e:
            journal(f"Erreur : {type(e).__name__} : {str(e)[:300]}")
            serveur.appeler("poste_terminer", {"travail_id": travail_id, "etat": "erreur"})
        return

    from application_prix import appliquer_donnees
    from compte_rendu import CompteRendu
    try:
        cr = asyncio.run(appliquer_donnees(travail["donnees"], journal))
    except Exception as e:
        cr = CompteRendu()
        cr.erreur("Agent (PC)", e)
        journal(f"Erreur : {type(e).__name__} : {str(e)[:300]}")
        traceback.print_exc()
    cr.sauvegarder()  # copie aussi sur ton PC, dans logs/
    serveur.appeler("poste_terminer", {"travail_id": travail_id, "etat": "erreur" if cr.erreurs else "termine",
                                       "compte_rendu": cr.en_dict()})
    print("Compte rendu envoyé :", cr.resume())


def main():
    serveur = Serveur(adresse_agent())
    print(f"Poste prix (Agoda + Trip.com) démarré sur {NOM_POSTE}. Je regarde s'il y a du travail toutes les {ATTENTE} secondes.")
    print("Laisse cette fenêtre ouverte (tu peux la réduire). Pour arrêter : ferme-la.")
    dernier_message = 0
    while True:
        try:
            travail = serveur.appeler("poste_prendre_travail", {"poste": NOM_POSTE}).get("travail")
            if travail:
                print(f"\nTravail reçu ({travail.get('type', 'prix')}), je m'en occupe…")
                faire_travail(serveur, travail)
            elif time.time() - dernier_message > 3600:
                print(time.strftime("%H:%M"), "Rien à faire pour l'instant, j'attends.")
                dernier_message = time.time()
        except httpx.HTTPError as e:
            print(time.strftime("%H:%M"), f"Serveur injoignable ({type(e).__name__}), je réessaie dans {ATTENTE} s.")
        except Exception as e:
            print(time.strftime("%H:%M"), f"Problème : {type(e).__name__} : {str(e)[:200]}")
        time.sleep(ATTENTE)


if __name__ == "__main__":
    main()
