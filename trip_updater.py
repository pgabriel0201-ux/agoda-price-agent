"""Change les prix sur Trip.com eBooking (même idée que agoda_updater.py pour Agoda).

Comment ça marche, en simple :
1. Connexion : le navigateur garde la connexion dans le dossier « profil_trip »
   (comme ton navigateur habituel). Si Trip.com demande de se reconnecter,
   l'agent choisit « Email Code », demande le code, le lit dans Gmail et le tape.
   Si Trip.com affiche une vérification (puzzle, glisser...), l'agent ne la
   contourne pas : il attend que TU la fasses dans la fenêtre (5 minutes max).
2. Pour chaque établissement : il ouvre la page « Bulk Edit » → « Update Rates »
   (menu Rates & Availability), choisit l'établissement en haut de la page, puis :
   dates (From / To), jours de la semaine, « Select all » (tous les types de
   chambre), « Set a custom rate » → prix → « Save ».
"""
import asyncio
import email
import email.utils
import imaplib
import os
import random
import re
import time
from datetime import date
from email.header import decode_header, make_header

from dotenv import load_dotenv

load_dotenv()
GMAIL_ADRESSE = os.getenv("AGODA_USERNAME")          # la boîte Gmail de Cherry Blossom
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD")
TRIP_EMAIL = os.getenv("TRIP_EMAIL") or GMAIL_ADRESSE  # l'adresse du compte Trip.com

# Dossier où le navigateur garde la connexion Trip.com (sur ton PC, à côté de .env).
def _dossier_principal():
    """Remonte depuis ce fichier jusqu'au dossier qui contient .env (le dossier principal sur ton PC)."""
    dossier = os.path.dirname(os.path.abspath(__file__))
    for _ in range(4):
        if os.path.exists(os.path.join(dossier, ".env")):
            return dossier
        dossier = os.path.dirname(dossier)
    return os.path.dirname(os.path.abspath(__file__))


DOSSIER_PROFIL = os.getenv("DOSSIER_PROFIL_TRIP") or os.path.join(_dossier_principal(), "profil_trip")

URL_ACCUEIL = "https://ebooking.trip.com/home/oversea"
URL_CALENDRIER = "https://ebooking.trip.com/calendar/rateplan"
# Page « Bulk Edit » → « Update Rates » : un seul formulaire pour tous les types de chambre.
URL_BULK_PRIX = "https://ebooking.trip.com/rateplan/batchSetRoomPrice?microJump=true"
ATTENTE_CONNEXION_MANUELLE = 300  # secondes

# Identifiants Trip.com (eBooking) : un établissement pour les chambres, un pour la maison entière.
PROPRIETES_TRIP = {
    "NTMK": {"chambres": "129690149", "maison": "134533272"},
    "CALMETTE": {"chambres": "129684486", "maison": "130794680"},
    "BV_84": {"chambres": "134185263", "maison": "134185253"},
    "BV_242": {"chambres": "129709066", "maison": "130794427"},
}

# Cases des jours sur la page « Update Rates ».
NOM_JOUR = {"Sun": "SUNDAY", "Mon": "MONDAY", "Tue": "TUESDAY", "Wed": "WEDNESDAY",
            "Thu": "THURSDAY", "Fri": "FRIDAY", "Sat": "SATURDAY"}


def _pause(mini=0.8, maxi=1.8):
    time.sleep(random.uniform(mini, maxi))


# ------------------------------------------------------------------ connexion

def _lire_code_trip(depuis, delai=90):
    """Cherche dans Gmail le dernier mail de Trip.com arrivé après `depuis` et renvoie le code à 6 chiffres."""
    fin = time.time() + delai
    while time.time() < fin:
        try:
            boite = imaplib.IMAP4_SSL("imap.gmail.com")
            boite.login(GMAIL_ADRESSE, GMAIL_APP_PASSWORD)
            boite.select("INBOX")
            statut, donnees = boite.search(None, '(FROM "trip.com")')
            numeros = donnees[0].split()[-5:]
            for numero in reversed(numeros):
                statut, contenu = boite.fetch(numero, "(RFC822)")
                msg = email.message_from_bytes(contenu[0][1])
                try:
                    recu = email.utils.parsedate_to_datetime(msg["Date"]).timestamp()
                except Exception:
                    recu = 0
                if recu < depuis - 30:
                    continue
                sujet = str(make_header(decode_header(msg.get("Subject", ""))))
                texte = sujet
                for partie in msg.walk():
                    if partie.get_content_type() in ("text/plain", "text/html"):
                        charset = partie.get_content_charset() or "utf-8"
                        texte += " " + partie.get_payload(decode=True).decode(charset, "ignore")
                texte = re.sub(r"<[^>]+>", " ", texte)
                code = re.search(r"(?<!\d)(\d{6})(?!\d)", texte)
                if code:
                    boite.logout()
                    return code.group(1)
            boite.logout()
        except imaplib.IMAP4.error:
            raise
        except OSError:
            pass
        time.sleep(4)
    return None


async def _est_connecte(page):
    return "/login" not in page.url


async def _verification_affichee(page):
    """Vrai si Trip.com montre une vérification anti-robot (on ne la fait pas à ta place)."""
    for texte in ("Slide", "slide", "puzzle", "Drag", "verify you are human", "安全验证"):
        try:
            if await page.get_by_text(texte).first.is_visible(timeout=300):
                return True
        except Exception:
            pass
    return False


async def _attendre_connexion_manuelle(page, journal):
    journal("Trip.com demande une vérification : fais-la dans la fenêtre Trip.com (5 minutes max).")
    fin = time.time() + ATTENTE_CONNEXION_MANUELLE
    while time.time() < fin:
        await asyncio.sleep(3)
        if await _est_connecte(page):
            journal("Connexion Trip.com réussie.")
            return True
    return False


async def connexion_trip(page, journal=print):
    """Ouvre eBooking. Se reconnecte avec le code reçu par mail si besoin. Renvoie True si connecté."""
    await page.goto(URL_ACCUEIL)
    await page.wait_for_load_state("domcontentloaded")
    await asyncio.sleep(3)
    if await _est_connecte(page):
        return True

    journal("Trip.com : connexion avec le code reçu par mail…")
    try:
        await page.get_by_text("Email Code", exact=True).click(timeout=10000)
        _pause()
        champ_mail = page.locator("input:visible").first
        await champ_mail.fill(TRIP_EMAIL)
        _pause()
        depuis = time.time()
        bouton_code = page.get_by_text(re.compile(r"^(Send|Get)( verification)? ?code$|^Send$", re.I)).first
        await bouton_code.click(timeout=10000)
        await asyncio.sleep(3)
        if await _verification_affichee(page):
            return await _attendre_connexion_manuelle(page, journal)
        code = await asyncio.to_thread(_lire_code_trip, depuis)
        if not code:
            journal("Le code Trip.com n'est pas arrivé dans Gmail.")
            return await _attendre_connexion_manuelle(page, journal)
        champ_code = page.locator("input:visible").nth(1)
        await champ_code.fill(code)
        _pause()
        await page.get_by_role("button", name=re.compile(r"^Sign in$", re.I)).click(timeout=10000)
        for _ in range(20):
            await asyncio.sleep(1)
            if await _est_connecte(page):
                journal("Connexion Trip.com réussie.")
                return True
        if await _verification_affichee(page):
            return await _attendre_connexion_manuelle(page, journal)
    except Exception as e:  # la page de connexion a peut-être changé : on laisse la main
        journal(f"Connexion automatique Trip.com impossible ({type(e).__name__}).")
    return await _attendre_connexion_manuelle(page, journal)


# ------------------------------------------------------------------ choix de l'établissement

async def _attendre_formulaire(page):
    """Attend que le formulaire « Update Rates » soit affiché."""
    await page.locator('main input[placeholder="Select date"]').first.wait_for(timeout=30000)
    await page.locator('[he-click="BatchSetRoomPriceV2_save"]').wait_for(timeout=30000)
    await asyncio.sleep(1.5)


async def choisir_etablissement(page, hotel_id):
    """Ouvre « Bulk Edit » → « Update Rates » et choisit l'établissement dans le menu en haut (la page se recharge)."""
    await page.goto(URL_BULK_PRIX)
    await page.wait_for_load_state("domcontentloaded")
    await _attendre_formulaire(page)
    nom_actuel = page.locator(".he-micro-selected .he-micro-trip-ui-select-selection-item").first
    carte = page.locator(f'[he-click="trip_multi-stores-change-hotel-{hotel_id}"]')
    # Ouvrir le menu des établissements (en haut, à côté du logo Trip eBooking)
    await page.locator(".he-micro-selected .he-micro-trip-ui-select-selector").first.click(timeout=15000)
    await asyncio.sleep(1.5)
    for _ in range(12):  # si la liste est longue, on la fait descendre jusqu'à trouver la carte
        if await carte.count() > 0:
            break
        await page.evaluate("""() => { for (const e of document.querySelectorAll('[class*=virtual-scroll]')) e.scrollTop += 200; }""")
        await asyncio.sleep(0.5)
    if await carte.count() == 0:
        raise RuntimeError(f"Établissement {hotel_id} introuvable dans le menu Trip.com.")
    texte_carte = " ".join((await carte.first.inner_text()).split())
    await carte.first.evaluate("e => e.click()")
    await asyncio.sleep(5)
    await page.wait_for_load_state("domcontentloaded")
    if "batchSetRoomPrice" not in page.url:
        await page.goto(URL_BULK_PRIX)
    await _attendre_formulaire(page)
    nom = (await nom_actuel.get_attribute("title")) or ""
    # Sécurité : on vérifie que c'est bien le bon établissement avant de toucher aux prix.
    # (la carte du menu commence par le nom exact de l'établissement, suivi de la ville)
    if not nom or not texte_carte.startswith(nom + " Ho Chi Minh City"):
        raise RuntimeError(f"Le changement d'établissement n'a pas marché (page sur « {nom} »).")
    return nom


# ------------------------------------------------------------------ formulaire « Update Rates »
def _texte_date(jour):
    return f"{jour.strftime('%b')} {jour.day}, {jour.year}"   # ex. « Dec 23, 2026 »


async def _choisir_date(page, numero_champ, jour):
    """Ouvre le calendrier du champ (0 = From, 1 = To) et clique le bon jour."""
    champ = page.locator('main input[placeholder="Select date"]').nth(numero_champ)
    if await champ.input_value() == _texte_date(jour):
        return
    await champ.click()
    await asyncio.sleep(0.8)
    panneau = page.locator(".he-trip-kit-ui-picker-dropdown:visible").last
    cellule = panneau.locator(f'td[title="{jour.isoformat()}"]')
    for _ in range(26):
        if await cellule.count() > 0 and await cellule.first.is_visible():
            break
        await panneau.locator(".he-trip-kit-ui-picker-header-next-btn").first.click()
        await asyncio.sleep(0.3)
    await cellule.first.click()
    await asyncio.sleep(0.8)
    valeur = await champ.input_value()
    if valeur != _texte_date(jour):
        raise RuntimeError(f"Date mal prise : « {valeur} » au lieu de « {_texte_date(jour)} »")


async def _choisir_jours(page, jours):
    voulus = {NOM_JOUR[j] for j in jours}
    for nom in NOM_JOUR.values():
        case = page.locator(f'main input.he-trip-kit-ui-checkbox-input[value="{nom}"]')
        if await case.is_checked() != (nom in voulus):
            await case.click(force=True)
            await asyncio.sleep(0.2)
    for nom in NOM_JOUR.values():  # vérification
        if await page.locator(f'main input.he-trip-kit-ui-checkbox-input[value="{nom}"]').is_checked() != (nom in voulus):
            raise RuntimeError("Les jours de la semaine ne sont pas bien cochés.")


async def _cliquer_radio(page, he_click):
    radio = page.locator(f'[he-click="{he_click}"]')
    await radio.click()
    await asyncio.sleep(0.4)
    if not await radio.locator("input").is_checked():
        raise RuntimeError(f"Option « {he_click} » pas cochée.")


async def _enregistrer(page):
    """Clique « Save », confirme si Trip.com le demande, et vérifie qu'il n'y a pas d'erreur."""
    bouton = page.locator('[he-click="BatchSetRoomPriceV2_save"]')
    if await bouton.is_disabled():
        raise RuntimeError("Le bouton « Save » reste grisé (une case n'est pas remplie).")
    await bouton.click()
    await asyncio.sleep(2)
    # Fenêtre de confirmation éventuelle
    for nom in ("Confirm", "OK", "Yes", "Submit", "Save"):
        confirmer = page.locator(".he-trip-kit-ui-modal:visible button, [role=dialog]:visible button", has_text=nom)
        if await confirmer.count() > 0:
            await confirmer.first.click()
            await asyncio.sleep(2)
            break
    erreur = page.locator(".he-trip-kit-ui-message-error:visible, .he-trip-kit-ui-message-warning:visible")
    if await erreur.count() > 0:
        raise RuntimeError("Trip.com a refusé : " + (await erreur.first.inner_text())[:200])


async def appliquer_prix_trip(page, nom_propriete, date_debut, date_fin, prix, jours, maison=False, journal=print):
    """Met le prix sur tous les types de chambre d'un établissement Trip.com, pour les dates et jours donnés."""
    hotel_id = PROPRIETES_TRIP[nom_propriete]["maison" if maison else "chambres"]
    debut, fin = date.fromisoformat(date_debut), date.fromisoformat(date_fin)
    nom_hotel = await choisir_etablissement(page, hotel_id)
    # 1. Dates : From, puis To (Trip.com remplit To tout seul avec la même date)
    await _choisir_date(page, 0, debut)
    await page.keyboard.press("Escape")
    await asyncio.sleep(0.4)
    await _choisir_date(page, 1, fin)
    await page.keyboard.press("Escape")
    # 2. Jours de la semaine
    await _choisir_jours(page, jours)
    # 3. Tous les types de chambre (« Select all »)
    tout = page.locator("main label", has_text="Select all").first
    if not await tout.locator("input").is_checked():
        await tout.click()
        await asyncio.sleep(1)
    texte = await page.locator("main").inner_text()
    combien = re.search(r"Selected\s*(\d+)", texte)
    if not combien or int(combien.group(1)) == 0:
        raise RuntimeError("Aucun type de chambre sélectionné.")
    # 4. Même prix pour tous, pas de prix week-end à part, et « Set a custom rate »
    #    (attention : par défaut Trip.com est sur « Increase rates », qui AJOUTERAIT le montant au prix)
    await _cliquer_radio(page, "BatchSetRoomPriceV2_uniform_radio")
    await _cliquer_radio(page, "BatchSetRoomPriceV2_WeekendNo_radio")
    await _cliquer_radio(page, "BatchSetRoomPriceV2_chargeType_set_radio")
    champ_prix = page.locator("main .he-trip-kit-ui-input-number-input:visible").first
    await champ_prix.fill(str(int(prix)))
    await champ_prix.press("Tab")
    await asyncio.sleep(0.6)
    if re.sub(r"\D", "", await champ_prix.input_value()) != str(int(prix)):
        raise RuntimeError(f"Prix mal pris : « {await champ_prix.input_value()} »")
    # 5. Enregistrer
    await _enregistrer(page)
    print("trip :", nom_propriete, nom_hotel, combien.group(1), "types de chambre", prix)
    _pause()
    return [f"{nom_hotel} ({combien.group(1)} types de chambre)"]
