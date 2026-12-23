"""Applique sur Agoda des prix déjà analysés (même logique que bot.py après le "OK").

Utilisé par serveur_app.py pour que l'app Cherry Blossom puisse lancer les
changements de prix. bot.py (Telegram) continue de fonctionner tel quel.

Nouveauté : si une propriété rate, l'agent continue avec les autres et note
l'erreur dans un compte rendu (voir compte_rendu.py).

Plusieurs plages de dates : le message peut donner une liste "periodes"
(ex. 23/12 à 999000, 24-29/12 à 1666000…). L'agent les fait dans l'ordre et
le compte rendu dit jusqu'où il est allé.
"""
import os
import sys
from datetime import date

# Sur ton PC, le code de chaque site est rangé dans un sous-dossier (« Agoda », « Trip.com », « Expedia »).
# On les ajoute au chemin de Python pour qu'il les trouve (sur le serveur, tout est dans le même dossier).
_ICI = os.path.dirname(os.path.abspath(__file__))
for _sous_dossier in ("Agoda", "Trip.com", "Expedia"):
    if os.path.isdir(os.path.join(_ICI, _sous_dossier)) and os.path.join(_ICI, _sous_dossier) not in sys.path:
        sys.path.insert(0, os.path.join(_ICI, _sous_dossier))

from playwright.async_api import async_playwright
from agoda_updater import connexion, _delai_humain, appliquer_prix_toutes_chambres, appliquer_prix_maisons, PROPRIETES
from compte_rendu import CompteRendu

JOURS_SEMAINE_SANS_WE = ["Mon", "Tue", "Wed", "Thu", "Sun"]
JOURS_WE = ["Fri", "Sat"]
TOUS_LES_JOURS = JOURS_SEMAINE_SANS_WE + JOURS_WE


def passages(bloc):
    """Liste des passages à faire sur Agoda pour un bloc de prix.

    - même prix en semaine et le week-end (ou un seul prix donné) : UN passage, tous les jours ;
    - prix différents : deux passages (semaine, puis week-end) ;
    - un seul des deux : seulement celui-là.
    Chaque passage est (libellé, prix, jours).
    """
    prix_semaine = (bloc.get("semaine") or {}).get("prix")
    prix_weekend = (bloc.get("weekend") or {}).get("prix")
    if prix_semaine and prix_weekend and str(prix_semaine) == str(prix_weekend):
        return [("tous les jours", prix_semaine, TOUS_LES_JOURS)]
    liste = []
    if prix_semaine:
        liste.append(("semaine", prix_semaine, JOURS_SEMAINE_SANS_WE))
    if prix_weekend:
        liste.append(("week-end", prix_weekend, JOURS_WE))
    return liste


def periodes(donnees):
    """Liste des périodes à traiter. Accepte le nouveau format ("periodes")
    et l'ancien (une seule plage : date_debut, date_fin, blocs, maisons)."""
    if donnees.get("periodes") is not None:
        return donnees["periodes"]
    return [{"date_debut": donnees.get("date_debut"), "date_fin": donnees.get("date_fin"),
             "blocs": donnees.get("blocs") or [], "maisons": donnees.get("maisons") or []}]


def jour_mois(texte):
    """"2026-12-24" devient "24/12"."""
    try:
        return date.fromisoformat(texte).strftime("%d/%m")
    except (TypeError, ValueError):
        return str(texte)


def libelle_dates(periode):
    debut, fin = jour_mois(periode.get("date_debut")), jour_mois(periode.get("date_fin"))
    return debut if debut == fin else f"{debut}→{fin}"


def preparer(donnees):
    """Remplace ["TOUTES"] par les 4 propriétés, vérifie les dates
    et renvoie la liste des problèmes (noms inconnus, dates illisibles)."""
    problemes = []
    for periode in periodes(donnees):
        try:
            if date.fromisoformat(periode.get("date_fin")) < date.fromisoformat(periode.get("date_debut")):
                problemes.append(f"dates à l'envers {periode.get('date_debut')} → {periode.get('date_fin')}")
        except (TypeError, ValueError):
            problemes.append(f"date illisible {periode.get('date_debut')} → {periode.get('date_fin')}")
        for bloc in periode.get("blocs") or []:
            if bloc.get("proprietes") == ["TOUTES"]:
                bloc["proprietes"] = list(PROPRIETES)
            for nom in bloc.get("proprietes") or []:
                if nom not in PROPRIETES:
                    problemes.append(nom)
        for maison in periode.get("maisons") or []:
            if maison.get("nom") not in PROPRIETES:
                problemes.append(maison.get("nom"))
    return problemes


NOMS_PLATEFORMES = {"agoda": "Agoda", "trip": "Trip.com", "expedia": "Expedia"}
# Sites utilisés quand le message n'en cite aucun.
PLATEFORMES_PAR_DEFAUT = ["agoda", "trip"]


def plateformes(donnees):
    """Sur quels sites changer les prix. Si rien n'est précisé : les sites par défaut."""
    liste = [p for p in (donnees.get("plateformes") or PLATEFORMES_PAR_DEFAUT) if p in NOMS_PLATEFORMES]
    return liste or list(PLATEFORMES_PAR_DEFAUT)


def etapes(donnees):
    """Toutes les étapes à faire, dans l'ordre : (plateforme, période, type, propriété, libellé, prix, jours, texte).
    Toutes les étapes Agoda d'abord, puis toutes celles de Trip.com (une seule connexion par site).
    À appeler après preparer()."""
    liste = []
    for plateforme in plateformes(donnees):
        site = NOMS_PLATEFORMES[plateforme]
        for periode in periodes(donnees):
            dates = libelle_dates(periode)
            for bloc in periode.get("blocs") or []:
                for nom in bloc.get("proprietes") or []:
                    for libelle, prix, jours in passages(bloc):
                        liste.append((plateforme, periode, "chambres", nom, libelle, prix, jours,
                                      f"{site} · {dates} · {nom} : chambres, {libelle}, {prix} VND"))
            for maison in periode.get("maisons") or []:
                if maison.get("prix"):
                    liste.append((plateforme, periode, "maison", maison["nom"], "maison entière", maison["prix"], TOUS_LES_JOURS,
                                  f"{site} · {dates} · {maison['nom']} : maison entière, {maison['prix']} VND"))
    return liste


def resume_lisible(donnees):
    """Texte court à relire avant de confirmer (Telegram)."""
    lignes = ["🌐 " + " + ".join(NOMS_PLATEFORMES[p] for p in plateformes(donnees))]
    for periode in periodes(donnees):
        lignes.append(f"📅 {libelle_dates(periode)}")
        for bloc in periode.get("blocs") or []:
            noms = ", ".join(bloc.get("proprietes") or []).replace("TOUTES", "toutes les propriétés")
            for libelle, prix, _ in passages(bloc):
                lignes.append(f"   {noms} · chambres {libelle} : {prix}")
        for maison in periode.get("maisons") or []:
            lignes.append(f"   {maison.get('nom')} · maison entière : {maison.get('prix')}")
    return "\n".join(lignes)


async def appliquer_donnees(donnees, journal):
    """Se connecte à chaque site demandé (Agoda, Trip.com) et applique les prix, période par période.

    journal(texte) reçoit chaque étape. Renvoie un CompteRendu qui dit ce qui
    a été fait, ce qui a raté et ce qui n'a pas pu être atteint.
    """
    cr = CompteRendu()
    problemes = preparer(donnees)
    if problemes:
        journal("Problème dans le message : " + ", ".join(map(str, problemes)) + ". Je ne touche à rien.")
        cr.erreur("Vérification", quoi="Problème dans le message : " + ", ".join(map(str, problemes)) + ".",
                  que_faire="Utilise NTMK, Calmette, BV 84 ou BV 242 et des dates claires (ex. 24-29/12), puis relance.")
        return cr
    a_faire = etapes(donnees)
    if not a_faire:
        journal("Il n'y a rien à modifier.")
        cr.erreur("Vérification", quoi="Le message ne contient aucun prix.", que_faire="Réécris le message avec des dates et des prix.")
        return cr
    cr.prevoir([e[-1] for e in a_faire])
    journal(f"{len(a_faire)} étape(s) prévue(s) sur {len(periodes(donnees))} période(s).")

    async with async_playwright() as p:
        deja = 0  # pour numéroter les étapes de 1 à N sur tous les sites
        for plateforme in plateformes(donnees):
            les_etapes = [e for e in a_faire if e[0] == plateforme]
            numeros = (deja, len(a_faire))
            if plateforme == "agoda":
                await _faire_agoda(p, les_etapes, cr, journal, numeros)
            elif plateforme == "trip":
                await _faire_trip(p, les_etapes, cr, journal, numeros)
            elif plateforme == "expedia":
                await _faire_expedia(p, les_etapes, cr, journal, numeros)
            deja += len(les_etapes)
    journal(cr.resume())
    return cr


async def _faire_les_etapes(page, les_etapes, cr, journal, appliquer, numeros=(0, None)):
    deja, total = numeros
    for numero, (plateforme, periode, sorte, nom, libelle, prix, jours, texte) in enumerate(les_etapes, 1):
        if page.is_closed():
            journal("Le navigateur s'est fermé : j'arrête ici.")
            cr.erreur("Navigateur", quoi="La fenêtre du navigateur s'est fermée pendant le travail.",
                      que_faire="Relance seulement les étapes « pas faites » ci-dessous.")
            return
        journal(f"[{deja + numero}/{total or len(les_etapes)}] {texte}…")
        try:
            await appliquer(sorte, nom, periode["date_debut"], periode["date_fin"], prix, jours)
            cr.reussite(texte, etape_prevue=texte)
            _delai_humain()
        except Exception as e:
            journal(f"Erreur sur « {texte} », je passe à la suite.")
            try:  # photo de la page pour comprendre l'erreur (logs/erreur_agoda.jpg ou erreur_trip.jpg)
                from lecture_agoda import capturer_page
                await capturer_page(page, f"erreur_{plateforme}")
            except Exception:
                pass
            cr.erreur(f"{NOMS_PLATEFORMES[plateforme]} · {libelle_dates(periode)} · prix {libelle}", e, propriete=nom, etape_prevue=texte)


async def _faire_agoda(p, les_etapes, cr, journal, numeros=(0, None)):
    etape = "Ouverture du navigateur"
    try:
        navigateur = await p.chromium.launch(headless=os.getenv("NAVIGATEUR_SANS_ECRAN") == "1")
        page = await navigateur.new_page()
        etape = "Connexion à Agoda"
        journal("Connexion à Agoda…")
        ok = await connexion(page)
    except Exception as e:
        journal(f"Erreur : {etape}.")
        cr.erreur(etape, e)
        return
    if not ok:
        journal("Connexion échouée.")
        try:
            from lecture_agoda import capturer_page
            await capturer_page(page)
        except Exception:
            pass
        cr.erreur("Connexion à Agoda", quoi="Agoda a refusé la connexion ou le mail de vérification n'est pas arrivé en 60 secondes.",
                  que_faire="Vérifie AGODA_USERNAME, AGODA_PASSWORD et GMAIL_APP_PASSWORD, puis relance.")
        await navigateur.close()
        return
    journal("Connexion réussie.")

    async def appliquer(sorte, nom, debut, fin, prix, jours):
        if sorte == "chambres":
            await appliquer_prix_toutes_chambres(page, nom, debut, fin, prix, jours)
        else:
            await appliquer_prix_maisons(page, nom, debut, fin, prix)

    await _faire_les_etapes(page, les_etapes, cr, journal, appliquer, numeros)
    await navigateur.close()


async def _faire_trip(p, les_etapes, cr, journal, numeros=(0, None)):
    from trip_updater import connexion_trip, appliquer_prix_trip, DOSSIER_PROFIL

    etape = "Ouverture du navigateur (Trip.com)"
    try:
        os.makedirs(DOSSIER_PROFIL, exist_ok=True)
        # Profil gardé sur le disque : la connexion Trip.com reste d'une fois sur l'autre.
        contexte = await p.chromium.launch_persistent_context(DOSSIER_PROFIL, headless=os.getenv("NAVIGATEUR_SANS_ECRAN") == "1",
                                                               viewport={"width": 1366, "height": 850})
        page = contexte.pages[0] if contexte.pages else await contexte.new_page()
        etape = "Connexion à Trip.com"
        ok = await connexion_trip(page, journal)
    except Exception as e:
        journal(f"Erreur : {etape}.")
        cr.erreur(etape, e)
        return
    if not ok:
        try:
            from lecture_agoda import capturer_page
            await capturer_page(page, "connexion_trip")
        except Exception:
            pass
        cr.erreur("Connexion à Trip.com", quoi="La connexion à Trip.com eBooking n'a pas abouti en 5 minutes.",
                  que_faire="Relance et connecte-toi dans la fenêtre Trip.com quand elle s'ouvre (code par mail).")
        await contexte.close()
        return

    async def appliquer(sorte, nom, debut, fin, prix, jours):
        await appliquer_prix_trip(page, nom, debut, fin, prix, jours, maison=(sorte == "maison"), journal=journal)

    await _faire_les_etapes(page, les_etapes, cr, journal, appliquer, numeros)
    await contexte.close()


async def _faire_expedia(p, les_etapes, cr, journal, numeros=(0, None)):
    from expedia_updater import connexion_expedia, appliquer_prix_expedia, DOSSIER_PROFIL, PROPRIETES_EXPEDIA

    etape = "Ouverture du navigateur (Expedia)"
    try:
        os.makedirs(DOSSIER_PROFIL, exist_ok=True)
        # Profil gardé sur le disque : la connexion Expedia reste d'une fois sur l'autre.
        contexte = await p.chromium.launch_persistent_context(DOSSIER_PROFIL, headless=os.getenv("NAVIGATEUR_SANS_ECRAN") == "1",
                                                               viewport={"width": 1366, "height": 850})
        page = contexte.pages[0] if contexte.pages else await contexte.new_page()
        etape = "Connexion à Expedia"
        ok = await connexion_expedia(page, journal)
    except Exception as e:
        journal(f"Erreur : {etape}.")
        cr.erreur(etape, e)
        return
    if not ok:
        try:
            from lecture_agoda import capturer_page
            await capturer_page(page, "connexion_expedia")
        except Exception:
            pass
        cr.erreur("Connexion à Expedia", quoi="La connexion à Expedia Partner Central n'a pas abouti en 5 minutes.",
                  que_faire="Relance et connecte-toi toi-même dans la fenêtre Expedia quand elle s'ouvre.")
        await contexte.close()
        return

    async def appliquer(sorte, nom, debut, fin, prix, jours):
        if nom not in PROPRIETES_EXPEDIA:
            raise KeyError(nom)
        await appliquer_prix_expedia(page, nom, debut, fin, prix, jours, maison=(sorte == "maison"), journal=journal)

    await _faire_les_etapes(page, les_etapes, cr, journal, appliquer, numeros)
    await contexte.close()
