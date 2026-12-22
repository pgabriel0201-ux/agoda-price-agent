"""Applique sur Agoda des prix déjà analysés (même logique que bot.py après le "OK").

Utilisé par serveur_app.py pour que l'app Cherry Blossom puisse lancer les
changements de prix. bot.py (Telegram) continue de fonctionner tel quel.

Nouveauté : si une propriété rate, l'agent continue avec les autres et note
l'erreur dans un compte rendu (voir compte_rendu.py).
"""
import os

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


def preparer(donnees):
    """Remplace ["TOUTES"] par les 4 propriétés et renvoie la liste des noms inconnus."""
    noms_inconnus = []
    for bloc in donnees.get("blocs") or []:
        if bloc.get("proprietes") == ["TOUTES"]:
            bloc["proprietes"] = list(PROPRIETES)
        for nom in bloc.get("proprietes") or []:
            if nom not in PROPRIETES:
                noms_inconnus.append(nom)
    for maison in donnees.get("maisons") or []:
        if maison.get("nom") not in PROPRIETES:
            noms_inconnus.append(maison.get("nom"))
    return noms_inconnus


async def appliquer_donnees(donnees, journal):
    """Se connecte à Agoda et applique les prix.

    journal(texte) reçoit chaque étape. Renvoie un CompteRendu.
    """
    cr = CompteRendu()
    if not donnees.get("blocs") and not donnees.get("maisons"):
        journal("Il n'y a rien à modifier.")
        cr.erreur("Vérification", quoi="Le message ne contient aucun prix.", que_faire="Réécris le message avec des dates et des prix.")
        return cr
    inconnus = preparer(donnees)
    if inconnus:
        journal("Noms inconnus : " + ", ".join(map(str, inconnus)) + ". Je ne touche à rien.")
        cr.erreur("Vérification", quoi="Noms de propriété inconnus : " + ", ".join(map(str, inconnus)) + ".",
                  que_faire="Utilise NTMK, Calmette, BV 84 ou BV 242 dans ton message.")
        return cr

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

        debut, fin = donnees["date_debut"], donnees["date_fin"]
        for bloc in donnees.get("blocs") or []:
            for nom in bloc["proprietes"]:
                for libelle, prix, jours in passages(bloc):
                    etape = f"Prix {libelle} des chambres"
                    journal(f"{nom} : prix {libelle} {prix}…")
                    try:
                        await appliquer_prix_toutes_chambres(page, nom, debut, fin, prix, jours)
                        cr.reussite(f"{nom} : chambres, {libelle}, {prix} VND")
                        _delai_humain()
                    except Exception as e:
                        journal(f"{nom} : erreur sur le prix {libelle}, je passe à la suite.")
                        cr.erreur(etape, e, propriete=nom)

        for maison in donnees.get("maisons") or []:
            if maison.get("prix"):
                nom = maison["nom"]
                journal(f"Maison {nom} : {maison['prix']}…")
                try:
                    await appliquer_prix_maisons(page, nom, debut, fin, maison["prix"])
                    cr.reussite(f"{nom} : maison entière, {maison['prix']} VND")
                except Exception as e:
                    journal(f"Maison {nom} : erreur, je passe à la suite.")
                    cr.erreur("Prix de la maison entière", e, propriete=nom)

        await navigateur.close()
    journal(cr.resume())
    return cr
