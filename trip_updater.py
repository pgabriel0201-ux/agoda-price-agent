"""Change les prix sur Trip.com eBooking (même idée que agoda_updater.py pour Agoda).

Comment ça marche, en simple :
1. Connexion : le navigateur garde la connexion dans le dossier « profil_trip »
   (comme ton navigateur habituel). Si Trip.com demande de se reconnecter,
   l'agent choisit « Email Code », demande le code, le lit dans Gmail et le tape.
   Si Trip.com affiche une vérification (puzzle, glisser...), l'agent ne la
   contourne pas : il attend que TU la fasses dans la fenêtre (5 minutes max).
2. Pour chaque établissement : il le choisit en haut de la page, ouvre le
   calendrier, et pour chaque type de chambre clique « Bulk Edit » :
   dates (du / au), jours de la semaine, puis « Rate » → prix → « Save Changes ».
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
ATTENTE_CONNEXION_MANUELLE = 300  # secondes

# Identifiants Trip.com (eBooking) : un établissement pour les chambres, un pour la maison entière.
PROPRIETES_TRIP = {
    "NTMK": {"chambres": "129690149", "maison": "134533272"},
    "CALMETTE": {"chambres": "129684486", "maison": "130794680"},
    "BV_84": {"chambres": "134185263", "maison": "134185253"},
    "BV_242": {"chambres": "129709066", "maison": "130794427"},
}

# Cases des jours dans « Bulk Edit » : 0 = dimanche … 6 = samedi.
NUMERO_JOUR = {"Sun": "0", "Mon": "1", "Tue": "2", "Wed": "3", "Thu": "4", "Fri": "5", "Sat": "6"}

TIROIR = ".he-trip-kit-ui-drawer-content-wrapper"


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

async def choisir_etablissement(page, hotel_id):
    """Choisit l'établissement dans le menu en haut de la page (la page se recharge)."""
    await page.goto(URL_CALENDRIER)
    await page.wait_for_load_state("domcontentloaded")
    await page.locator("button", has_text="Bulk Edit").first.wait_for(timeout=30000)
    carte = page.locator(f'[he-click="trip_multi-stores-change-hotel-{hotel_id}"]')
    # Ouvrir le menu des établissements (en haut, à côté du logo Trip eBooking)
    await page.locator(".he-micro-selected .he-micro-trip-ui-select-selector").first.click(timeout=15000)
    await asyncio.sleep(1.5)
    for _ in range(12):  # la liste défile : on la fait descendre jusqu'à trouver la carte
        if await carte.count() > 0:
            break
        await page.evaluate("""() => { for (const e of document.querySelectorAll('[class*=virtual-scroll]')) e.scrollTop += 200; }""")
        await asyncio.sleep(0.5)
    if await carte.count() == 0:
        raise RuntimeError(f"Établissement {hotel_id} introuvable dans le menu Trip.com.")
    await carte.first.evaluate("e => e.click()")
    await asyncio.sleep(5)
    await page.wait_for_load_state("domcontentloaded")
    await page.locator("button", has_text="Bulk Edit").first.wait_for(timeout=30000)
    await asyncio.sleep(2)


# ------------------------------------------------------------------ dates du tiroir « Bulk Edit »

MOIS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _texte_date(jour):
    return f"{MOIS_EN[jour.month - 1]} {jour.day}, {jour.year}"


async def _choisir_date(page, tiroir, numero_champ, jour):
    """Ouvre le calendrier du champ (0 = du, 1 = au) et clique le bon jour."""
    champ = tiroir.locator('input[placeholder="Select date"]').nth(numero_champ)
    if await champ.input_value() == _texte_date(jour):
        return
    await champ.click()
    await asyncio.sleep(0.6)
    panneau = page.locator(".he-trip-kit-ui-picker-dropdown:visible").last
    cellule = panneau.locator(f'td[title="{jour.isoformat()}"]')
    for _ in range(26):
        if await cellule.count() > 0 and await cellule.first.is_visible():
            break
        await panneau.locator(".he-trip-kit-ui-picker-header-next-btn").first.click()
        await asyncio.sleep(0.3)
    await cellule.first.click()
    await asyncio.sleep(0.6)
    valeur = await champ.input_value()
    if valeur != _texte_date(jour):
        raise RuntimeError(f"Date mal prise : « {valeur} » au lieu de « {_texte_date(jour)} »")


async def _choisir_jours(tiroir, jours):
    voulus = {NUMERO_JOUR[j] for j in jours}
    for numero in NUMERO_JOUR.values():
        case = tiroir.locator(f'input.he-trip-kit-ui-checkbox-input[value="{numero}"]')
        coche = await case.is_checked()
        if coche != (numero in voulus):
            await case.click(force=True)
            await asyncio.sleep(0.2)


async def _enregistrer(page, tiroir):
    """Clique « Save Changes » dans la partie Rate, confirme si Trip.com le demande, et vérifie."""
    bouton = tiroir.locator("button", has_text="Save Changes").first
    if await bouton.is_disabled():
        raise RuntimeError("Le bouton « Save Changes » reste grisé (prix non pris).")
    await bouton.click()
    await asyncio.sleep(1.5)
    # Fenêtre de confirmation éventuelle
    for nom in ("Confirm", "OK", "Yes", "Submit"):
        confirmer = page.locator(".he-trip-kit-ui-modal:visible button, [role=dialog]:visible button", has_text=nom)
        if await confirmer.count() > 0:
            await confirmer.first.click()
            await asyncio.sleep(1.5)
            break
    # Message d'erreur éventuel
    erreur = page.locator(".he-trip-kit-ui-message-error:visible, .he-trip-kit-ui-message-warning:visible")
    if await erreur.count() > 0:
        raise RuntimeError("Trip.com a refusé : " + (await erreur.first.inner_text())[:200])


async def _modifier_type_de_chambre(page, bouton, debut, fin, prix, jours):
    await bouton.scroll_into_view_if_needed()
    await bouton.click()
    tiroir = page.locator(TIROIR).filter(has_text="Save Changes").last
    await tiroir.locator('input[placeholder="Select date"]').first.wait_for(timeout=15000)
    nom = (await tiroir.inner_text()).split("\n")[0].strip()
    await _choisir_date(page, tiroir, 0, debut)
    await _choisir_date(page, tiroir, 1, fin)
    await _choisir_jours(tiroir, jours)
    # Ouvrir la partie « Rate » puis taper le prix
    champ_prix = tiroir.locator(".he-trip-kit-ui-input-number-input:visible").first
    if await champ_prix.count() == 0:
        await tiroir.get_by_text("Rate", exact=True).first.click()
        await asyncio.sleep(0.8)
    await champ_prix.fill(str(int(prix)))
    await asyncio.sleep(0.5)
    await _enregistrer(page, tiroir)
    # Fermer le tiroir
    fermer = page.locator(".he-trip-kit-ui-drawer-close:visible")
    if await fermer.count() > 0:
        await fermer.first.click()
    await asyncio.sleep(1)
    return nom


async def appliquer_prix_trip(page, nom_propriete, date_debut, date_fin, prix, jours, maison=False, journal=print):
    """Met le prix sur tous les types de chambre d'un établissement Trip.com, pour les dates et jours donnés."""
    hotel_id = PROPRIETES_TRIP[nom_propriete]["maison" if maison else "chambres"]
    debut, fin = date.fromisoformat(date_debut), date.fromisoformat(date_fin)
    await choisir_etablissement(page, hotel_id)
    boutons = page.locator("button", has_text="Bulk Edit")
    total = await boutons.count()
    if total == 0:
        raise RuntimeError("Aucun type de chambre trouvé dans le calendrier Trip.com.")
    faits = []
    for i in range(total):
        nom = await _modifier_type_de_chambre(page, boutons.nth(i), debut, fin, prix, jours)
        faits.append(nom)
        print("trip :", nom_propriete, nom, prix)
        _pause()
    return faits
