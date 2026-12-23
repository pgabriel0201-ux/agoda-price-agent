"""Change les prix sur Expedia Partner Central (même idée que trip_updater.py pour Trip.com).

Comment ça marche, en simple :
1. Connexion : le navigateur garde la connexion dans le dossier « profil_expedia »
   (comme ton navigateur habituel). Si Expedia demande de se reconnecter, l'agent
   ne tape pas ton mot de passe : la fenêtre reste ouverte et il attend que TU te
   connectes (5 minutes max). Ton mot de passe n'est enregistré nulle part.
2. Pour chaque propriété : il ouvre directement la page
   « Rooms and rates → Bulk Rates and Restrictions » de cette fiche, puis :
   dates (Start / End) + jours → « Add to Calendar » → « Next Section »,
   coche les tarifs « Standard (S) » des bons types de chambre (studios OU maison),
   → « Next Section », tape le prix (Rate) → « Submit ».
Sur Expedia, la maison est dans la même fiche que les chambres : l'agent reconnaît
la maison au mot « House » (ou « Home ») dans le nom du type de chambre.
"""
import asyncio
import os
import random
import re
import time
from datetime import date

from dotenv import load_dotenv

load_dotenv()


def _dossier_principal():
    """Remonte depuis ce fichier jusqu'au dossier qui contient .env (le dossier principal sur ton PC)."""
    dossier = os.path.dirname(os.path.abspath(__file__))
    for _ in range(4):
        if os.path.exists(os.path.join(dossier, ".env")):
            return dossier
        dossier = os.path.dirname(dossier)
    return os.path.dirname(os.path.abspath(__file__))


DOSSIER_PROFIL = os.getenv("DOSSIER_PROFIL_EXPEDIA") or os.path.join(_dossier_principal(), "profil_expedia")

URL_BULK = "https://apps.expediapartnercentral.com/lodging/roomsandrates/bulkRates.html?htid={}"
ATTENTE_CONNEXION_MANUELLE = 300  # secondes

# Numéro de chaque fiche Expedia (« htid »). Les maisons sont dans la même fiche que les chambres.
# À confirmer par Gab (23/12/2026) : seule la fiche NTMK porte le nom de la propriété.
PROPRIETES_EXPEDIA = {
    "NTMK": "119727497",
    "CALMETTE": "103327065",
    "BV_242": "117955704",
    "BV_84": "128100869",
}

# Un type de chambre est « la maison » si son nom contient un de ces mots.
MOTS_MAISON = ("house", "home")


def _pause(mini=0.6, maxi=1.4):
    time.sleep(random.uniform(mini, maxi))


# ------------------------------------------------------------------ connexion

def _est_connecte(page):
    return "apps.expediapartnercentral.com" in page.url and "Logon" not in page.url


async def connexion_expedia(page, journal=print):
    """Ouvre Partner Central. Si la session est fermée, attend que Gab se connecte lui-même."""
    await page.goto(URL_BULK.format(PROPRIETES_EXPEDIA["NTMK"]))
    await page.wait_for_load_state("domcontentloaded")
    await asyncio.sleep(3)
    if _est_connecte(page):
        return True
    journal("Expedia demande de te reconnecter : connecte-toi dans la fenêtre Expedia (5 minutes max). "
            "L'agent ne tape pas ton mot de passe.")
    fin = time.time() + ATTENTE_CONNEXION_MANUELLE
    while time.time() < fin:
        await asyncio.sleep(3)
        if _est_connecte(page):
            journal("Connexion Expedia réussie.")
            return True
    return False


# ------------------------------------------------------------------ page « Bulk Rates and Restrictions »

def _texte_champ(jour):
    return jour.strftime("%m/%d/%Y")                       # ex. « 12/30/2026 »


def _texte_resume(jour):
    return f"{jour.strftime('%b')} {jour.day}, {jour.year}"  # ex. « Dec 30, 2026 »


async def _remplir_date(page, id_champ, jour):
    champ = page.locator(f"#{id_champ}")
    await champ.click()
    await champ.fill(_texte_champ(jour))
    await champ.press("Tab")
    await asyncio.sleep(0.4)
    await page.keyboard.press("Escape")  # ferme le petit calendrier s'il s'est ouvert


async def _choisir_jours(page, jours):
    for jour in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"):
        case = page.locator(f"#checkbox-{jour}")
        if await case.is_checked() != (jour in jours):
            await case.click(force=True)
            await asyncio.sleep(0.2)
        if await case.is_checked() != (jour in jours):
            raise RuntimeError("Les jours de la semaine ne sont pas bien cochés.")


async def _section_suivante(page, nom):
    await page.locator(f'button[data-gaeventelement="{nom}"]:visible').first.click()
    await asyncio.sleep(2)


async def _choisir_types_de_chambre(page, maison):
    """Coche le tarif « Standard (S) » (standalone) de chaque studio, ou de la maison. Renvoie les noms cochés."""
    cases = page.locator("input.ratePlanCheckbox.rateplanType-standalone")
    await cases.first.wait_for(timeout=20000)
    choisis = []
    for i in range(await cases.count()):
        case = cases.nth(i)
        nom = await case.evaluate(
            "e => (e.closest('.headerAccordionContainer')?.innerText || '').split('\\n')[0].trim()")
        est_maison = any(m in nom.lower() for m in MOTS_MAISON)
        if est_maison == maison:
            if not await case.is_checked():
                await case.click(force=True)
                await asyncio.sleep(0.2)
            choisis.append(nom)
        elif await case.is_checked():
            await case.click(force=True)
    if not choisis:
        raise RuntimeError("Aucun type de " + ("maison" if maison else "chambre") + " trouvé dans cette fiche Expedia.")
    return choisis


async def appliquer_prix_expedia(page, nom_propriete, date_debut, date_fin, prix, jours, maison=False, journal=print):
    """Met le prix sur les studios (ou la maison) d'une fiche Expedia, pour les dates et jours donnés."""
    htid = PROPRIETES_EXPEDIA[nom_propriete]
    debut, fin = date.fromisoformat(date_debut), date.fromisoformat(date_fin)
    await page.goto(URL_BULK.format(htid))
    await page.wait_for_load_state("domcontentloaded")
    if not _est_connecte(page):
        raise RuntimeError("Expedia n'est plus connecté.")
    await page.locator("#startDate").wait_for(timeout=30000)
    await asyncio.sleep(1.5)

    # 1. Dates et jours
    await _remplir_date(page, "startDate", debut)
    await _remplir_date(page, "endDate", fin)
    await _choisir_jours(page, jours)
    await page.locator("#addToCalendarButton").click()
    await asyncio.sleep(1)
    await _section_suivante(page, "editDateRangeNextSectionButton")
    resume = await page.locator("body").inner_text()
    attendu = f"{_texte_resume(debut)} - {_texte_resume(fin)}"
    if attendu not in resume:
        raise RuntimeError(f"Les dates n'ont pas été prises (attendu « {attendu} »).")

    # 2. Types de chambre
    choisis = await _choisir_types_de_chambre(page, maison)
    await _section_suivante(page, "editRatePlansRangeNextSectionButton")

    # 3. Prix : « Update rates », pas de restrictions, le même prix tous les jours choisis
    if not await page.locator("#update-rates").is_checked():
        await page.locator("#update-rates").click(force=True)
    if await page.locator("#update-restrictions").is_checked():
        await page.locator("#update-restrictions").click(force=True)
    if not await page.locator("#updateMethodSelectAllDaysSelected").is_checked():
        await page.locator("#updateMethodSelectAllDaysSelected").click(force=True)
    champ_prix = page.locator("input.rate-input:visible").first
    await champ_prix.fill(str(int(prix)))
    await champ_prix.press("Tab")
    await asyncio.sleep(0.6)
    if re.sub(r"\D", "", await champ_prix.input_value()) != str(int(prix)):
        raise RuntimeError(f"Prix mal pris : « {await champ_prix.input_value()} »")

    # 4. Envoyer
    await page.locator("#submitButton").click()
    await asyncio.sleep(4)
    for nom in ("Confirm", "OK", "Yes", "Submit", "Continue"):  # fenêtre de confirmation éventuelle
        bouton = page.locator("[role=dialog]:visible button, .modal:visible button", has_text=nom)
        if await bouton.count() > 0:
            await bouton.first.click()
            await asyncio.sleep(3)
            break
    alerte = page.locator("[role=alert]:visible, .alert-error:visible, .error-message:visible, .uitk-error-summary:visible")
    if await alerte.count() > 0:
        texte = (await alerte.first.inner_text()).strip()
        if texte and not re.search(r"success|saved|updated", texte, re.I):
            raise RuntimeError("Expedia a refusé : " + texte[:200])
    print("expedia :", nom_propriete, choisis, prix)
    _pause()
    return choisis
