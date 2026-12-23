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
from datetime import date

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


def etapes(donnees):
    """Toutes les étapes à faire, dans l'ordre : (période, type, propriété, libellé, prix, jours, texte).
    À appeler après preparer()."""
    liste = []
    for periode in periodes(donnees):
        dates = libelle_dates(periode)
        for bloc in periode.get("blocs") or []:
            for nom in bloc.get("proprietes") or []:
                for libelle, prix, jours in passages(bloc):
                    liste.append((periode, "chambres", nom, libelle, prix, jours,
                                  f"{dates} · {nom} : chambres, {libelle}, {prix} VND"))
        for maison in periode.get("maisons") or []:
            if maison.get("prix"):
                liste.append((periode, "maison", maison["nom"], "maison entière", maison["prix"], None,
                              f"{dates} · {maison['nom']} : maison entière, {maison['prix']} VND"))
    return liste


def resume_lisible(donnees):
    """Texte court à relire avant de confirmer (Telegram)."""
    lignes = []
    for periode in periodes(donnees):
        lignes.append(f"📅 {libelle_dates(periode)}")
        for bloc in periode.get("blocs") or []:
            noms = ", ".join(bloc.get("proprietes") or []).replace("TOUTES", "toutes les propriétés")
            for libelle, prix, _ in passages(bloc):
                lignes.append(f"   {noms} · chambres {libelle} : {prix}")
        for maison in periode.get("maisons") or []:
            lignes.append(f"   {maison.get('nom')} · maison entière : {maison.get('prix')}")
    return "\n".join(lignes) if lignes else "Aucun prix trouvé."


async def appliquer_donnees(donnees, journal):
    """Se connecte à Agoda et applique les prix, période par période.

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
            return cr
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
            return cr
        journal("Connexion réussie.")

        for numero, (periode, sorte, nom, libelle, prix, jours, texte) in enumerate(a_faire, 1):
            if page.is_closed():
                journal("Le navigateur s'est fermé : j'arrête ici.")
                cr.erreur("Navigateur", quoi="La fenêtre du navigateur s'est fermée pendant le travail.",
                          que_faire="Relance seulement les étapes « pas faites » ci-dessous.")
                break
            debut, fin = periode["date_debut"], periode["date_fin"]
            journal(f"[{numero}/{len(a_faire)}] {texte}…")
            try:
                if sorte == "chambres":
                    await appliquer_prix_toutes_chambres(page, nom, debut, fin, prix, jours)
                else:
                    await appliquer_prix_maisons(page, nom, debut, fin, prix)
                cr.reussite(texte, etape_prevue=texte)
                _delai_humain()
            except Exception as e:
                journal(f"Erreur sur « {texte} », je passe à la suite.")
                cr.erreur(f"{libelle_dates(periode)} · prix {libelle}", e, propriete=nom, etape_prevue=texte)

        await navigateur.close()
    journal(cr.resume())
    return cr
