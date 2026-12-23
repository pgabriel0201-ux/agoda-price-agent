"""Baisse du soir : chaque jour à 17h (heure du Vietnam), le prix des chambres de la nuit même
baisse automatiquement, sauf les jours mis dans la liste « dates exclues ».

Les réglages sont gardés dans reglages/baisse_soir.json, pour survivre aux redémarrages.
On les change depuis l'app (outil baisse_soir_regler) : activer/désactiver, prix, heure,
ajouter ou retirer des dates exclues.

Ce fichier ne parle ni à Agoda ni à Trip.com : il dit seulement QUAND agir et QUOI envoyer.
C'est serveur_app.py qui lance le vrai changement avec application_prix.py.
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone

DOSSIER_REGLAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reglages")
FICHIER = os.path.join(DOSSIER_REGLAGES, "baisse_soir.json")

# Le Vietnam est à UTC+7 toute l'année (pas d'heure d'été).
HEURE_VIETNAM = timezone(timedelta(hours=7))

# Après cette heure, on ne lance plus la baisse du jour (trop tard pour servir à quelque chose).
HEURE_LIMITE = 23

# Si la baisse rate (Agoda en panne, connexion refusée…), on réessaie une fois, 15 minutes plus tard.
ESSAIS_MAX = 2
ATTENTE_AVANT_NOUVEL_ESSAI = timedelta(minutes=15)

PAR_DEFAUT = {
    "actif": True,
    "heure": "17:00",
    "prix": 748750,  # 599000 net après les 20 % de commission Agoda (choisi par Gab le 22/12/2026)
    "proprietes": ["NTMK", "CALMETTE", "BV_84", "BV_242"],
    "plateformes": ["agoda", "trip"],  # Gab, 23/12/2026 : la baisse s'applique aussi sur Trip.com (même prix)
    "dates_exclues": ["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"],
    "historique": {},  # "2026-12-22": {"essais": 1, "dernier_essai": "...", "resultat": "termine"}
}

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEURE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def maintenant():
    return datetime.now(HEURE_VIETNAM)


def lire():
    try:
        with open(FICHIER, encoding="utf-8") as f:
            reglages = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        reglages = {}
    return {**json.loads(json.dumps(PAR_DEFAUT)), **reglages}


def ecrire(reglages):
    os.makedirs(DOSSIER_REGLAGES, exist_ok=True)
    # On ne garde que les 30 derniers jours d'historique.
    historique = reglages.get("historique") or {}
    reglages["historique"] = {j: historique[j] for j in sorted(historique)[-30:]}
    temporaire = FICHIER + ".tmp"
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump(reglages, f, ensure_ascii=False, indent=2)
    os.replace(temporaire, FICHIER)


def _verifier_date(texte):
    texte = str(texte).strip()
    if not _DATE.match(texte):
        raise ValueError(f"Date « {texte} » : utilise le format AAAA-MM-JJ, par exemple 2026-12-29.")
    try:
        datetime.strptime(texte, "%Y-%m-%d")  # refuse le 2026-02-30
    except ValueError:
        raise ValueError(f"Date « {texte} » : ce jour n'existe pas.") from None
    return texte


def regler(actif=None, prix=None, heure=None, ajouter_dates_exclues=None, retirer_dates_exclues=None):
    """Change les réglages et renvoie les nouveaux. Lève ValueError si une valeur est mauvaise."""
    reglages = lire()
    if actif is not None:
        reglages["actif"] = bool(actif)
    if prix is not None:
        prix = int(prix)
        if not 100000 <= prix <= 50000000:
            raise ValueError("Le prix doit être entre 100000 et 50000000 VND.")
        reglages["prix"] = prix
    if heure is not None:
        m = _HEURE.match(str(heure).strip())
        if not m or int(m.group(1)) >= HEURE_LIMITE:
            raise ValueError(f"Heure « {heure} » : utilise HH:MM, avant {HEURE_LIMITE}:00 (ex. 17:00).")
        reglages["heure"] = f"{int(m.group(1)):02d}:{m.group(2)}"
    exclues = set(reglages["dates_exclues"])
    exclues |= {_verifier_date(d) for d in (ajouter_dates_exclues or [])}
    exclues -= {_verifier_date(d) for d in (retirer_dates_exclues or [])}
    reglages["dates_exclues"] = sorted(exclues)
    ecrire(reglages)
    return reglages


def a_faire(reglages, instant=None):
    """Dit s'il faut lancer la baisse maintenant. Renvoie (oui/non, raison)."""
    instant = instant or maintenant()
    jour = instant.strftime("%Y-%m-%d")
    if not reglages["actif"]:
        return False, "désactivée"
    if not reglages.get("prix"):
        return False, "prix pas encore choisi"
    if jour in reglages["dates_exclues"]:
        return False, f"le {jour} est dans les dates exclues"
    h, m = map(int, reglages["heure"].split(":"))
    if (instant.hour, instant.minute) < (h, m):
        return False, f"pas encore {reglages['heure']}"
    if instant.hour >= HEURE_LIMITE:
        return False, f"trop tard (après {HEURE_LIMITE}:00)"
    suivi = reglages["historique"].get(jour) or {}
    if suivi.get("resultat") == "termine":
        return False, "déjà faite aujourd'hui"
    if suivi.get("resultat") == "en_cours" and suivi.get("dernier_essai"):
        # « en cours » depuis plus de 30 min = l'agent a sûrement redémarré pendant le travail : on compte un essai raté.
        if instant - datetime.fromisoformat(suivi["dernier_essai"]) < timedelta(minutes=30):
            return False, "en cours"
    if suivi.get("essais", 0) >= ESSAIS_MAX:
        return False, "déjà essayée deux fois aujourd'hui"
    if suivi.get("dernier_essai"):
        dernier = datetime.fromisoformat(suivi["dernier_essai"])
        if instant - dernier < ATTENTE_AVANT_NOUVEL_ESSAI:
            return False, "attente avant un nouvel essai"
    return True, "c'est l'heure"


def donnees_du_jour(reglages, instant=None):
    """Le même format que analyser_prix : un seul jour, toutes les chambres, un seul prix."""
    jour = (instant or maintenant()).strftime("%Y-%m-%d")
    prix = reglages["prix"]
    return {
        "plateformes": list(reglages.get("plateformes") or ["agoda", "trip"]),
        "date_debut": jour,
        "date_fin": jour,
        "blocs": [{"proprietes": list(reglages["proprietes"]), "semaine": {"prix": prix}, "weekend": {"prix": prix}}],
        "maisons": [],
    }


def noter(jour, **infos):
    reglages = lire()
    suivi = reglages["historique"].setdefault(jour, {})
    suivi.update(infos)
    ecrire(reglages)


def prochaine_baisse(reglages, instant=None):
    """Date et heure de la prochaine baisse prévue (texte), en sautant les dates exclues."""
    if not reglages["actif"] or not reglages.get("prix"):
        return None
    instant = instant or maintenant()
    h, m = map(int, reglages["heure"].split(":"))
    for i in range(0, 60):
        jour = (instant + timedelta(days=i)).date()
        texte = jour.isoformat()
        if texte in reglages["dates_exclues"]:
            continue
        if i == 0:
            suivi = reglages["historique"].get(texte) or {}
            if suivi.get("resultat") == "termine" or instant.hour >= HEURE_LIMITE:
                continue
        return f"{texte} à {h:02d}:{m:02d}"
    return None
