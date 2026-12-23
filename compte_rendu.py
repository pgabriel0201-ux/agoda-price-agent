"""Compte rendu des erreurs de l'agent, écrit en français simple.

Chaque changement de prix produit un compte rendu :
  - ce qui a marché (propriété par propriété),
  - ce qui a raté, à quelle étape, la cause probable et quoi faire.
Il est renvoyé à l'app et gardé dans logs/comptes_rendus.jsonl.
"""
import json
import os
from datetime import datetime

# DOSSIER_LOGS peut être choisi par le programme qui lance (ex. le .bat sur le PC).
DOSSIER_LOGS = os.getenv("DOSSIER_LOGS") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")


def expliquer(erreur, etape):
    """Transforme une erreur Python en explication compréhensible."""
    nom = type(erreur).__name__
    texte = str(erreur)
    # Le nom de l'étape dit sur quel site on était (« Trip.com · 30/12 · … » ou une étape Agoda).
    if "Trip" in str(etape):
        site, fichier = "Trip.com", "trip_updater.py"
    elif "Expedia" in str(etape):
        site, fichier = "Expedia", "expedia_updater.py"
    else:
        site, fichier = "Agoda", "agoda_updater.py"
    if nom == "TimeoutError" or "Timeout" in texte:
        return (f"{site} n'a pas affiché à temps l'élément que l'agent attendait.",
                f"Souvent une fenêtre pop-up qui cache la page, une page lente, ou {site} qui a changé un bouton. "
                f"Relance une fois. Si l'erreur revient au même endroit, le sélecteur de ce bouton est à mettre à jour dans {fichier}.")
    if nom == "KeyError":
        return (f"Le nom {texte} n'existe pas dans la liste des propriétés de {fichier}.",
                "Vérifie l'orthographe dans ton message, ou ajoute ce nom dans PROPRIETES.")
    if "imap" in type(erreur).__module__ or "AUTHENTICATIONFAILED" in texte:
        return (f"L'agent n'a pas pu lire Gmail pour récupérer le code ou le lien de connexion {site}.",
                "Vérifie GMAIL_APP_PASSWORD (mot de passe d'application Google) dans les réglages de l'agent.")
    if "net::" in texte or "ERR_" in texte:
        return (f"La page {site} ne s'est pas chargée (problème de réseau).",
                "Vérifie la connexion internet du serveur ou du PC, puis relance.")
    if "Executable doesn't exist" in texte:
        return ("Le navigateur Chromium de Playwright n'est pas installé.",
                "Sur le PC : lance « playwright install chromium ». Sur le serveur, l'image Docker l'inclut déjà.")
    return (f"Erreur inattendue pendant l'étape « {etape} ».",
            "Relance une fois. Si elle revient, envoie le détail technique à Claude pour qu'il corrige le code.")


class CompteRendu:
    def __init__(self):
        self.debut = datetime.now()
        self.reussites = []
        self.erreurs = []
        self.prevu = []      # toutes les étapes prévues, dans l'ordre
        self.faites = set()  # étapes terminées (réussies ou en erreur)
        self.ratees = set()  # étapes en erreur

    def prevoir(self, etapes):
        """Note la liste des étapes prévues, pour savoir ensuite jusqu'où l'agent est allé."""
        self.prevu = list(etapes)

    def reussite(self, texte, etape_prevue=None):
        self.reussites.append(texte)
        if etape_prevue:
            self.faites.add(etape_prevue)

    def non_faites(self):
        """Étapes prévues que l'agent n'a pas atteintes (arrêt en cours de route)."""
        return [e for e in self.prevu if e not in self.faites]

    def derniere_reussite(self):
        return self.reussites[-1] if self.reussites else None

    def erreur(self, etape, erreur=None, quoi=None, que_faire=None, propriete=None, etape_prevue=None):
        if etape_prevue:
            self.faites.add(etape_prevue)
            self.ratees.add(etape_prevue)
        if erreur is not None:
            q, f = expliquer(erreur, etape)
            quoi, que_faire = quoi or q, que_faire or f
        self.erreurs.append({
            "heure": datetime.now().strftime("%H:%M:%S"),
            "etape": etape,
            "propriete": propriete,
            "quoi": quoi,
            "que_faire": que_faire,
            "detail_technique": f"{type(erreur).__name__}: {str(erreur)[:400]}" if erreur is not None else None,
        })

    def resume(self):
        total = f" sur {len(self.prevu)}" if self.prevu else ""
        if not self.erreurs and not self.non_faites():
            return f"Tout s'est bien passé ({len(self.reussites)} étape(s) réussie(s){total})."
        if not self.reussites:
            return f"Échec : {len(self.erreurs)} erreur(s), rien n'a été modifié."
        return f"Terminé avec {len(self.erreurs)} erreur(s) : {len(self.reussites)} étape(s) réussie(s){total}, voir le détail."

    def en_dict(self):
        return {
            "date": self.debut.isoformat(timespec="seconds"),
            "resume": self.resume(),
            "reussites": self.reussites,
            "erreurs": self.erreurs,
            "derniere_reussite": self.derniere_reussite(),
            "non_faites": self.non_faites(),
            # chaque étape prévue avec son état : "fait", "erreur" ou "pas_fait"
            "etapes": [{"texte": e, "etat": "erreur" if e in self.ratees else "fait" if e in self.faites else "pas_fait"}
                       for e in self.prevu],
        }

    def sauvegarder(self):
        try:
            os.makedirs(DOSSIER_LOGS, exist_ok=True)
            with open(os.path.join(DOSSIER_LOGS, "comptes_rendus.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(self.en_dict(), ensure_ascii=False) + "\n")
        except OSError:
            pass  # pas grave si le disque n'est pas accessible (serveur)


def derniers(n=10):
    """Lit les n derniers comptes rendus enregistrés."""
    try:
        with open(os.path.join(DOSSIER_LOGS, "comptes_rendus.jsonl"), encoding="utf-8") as f:
            lignes = f.readlines()[-n:]
        return [json.loads(l) for l in reversed(lignes)]
    except (OSError, json.JSONDecodeError):
        return []
