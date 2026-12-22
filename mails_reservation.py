"""Lit les mails de réservation (Airbnb, Booking, Agoda, Expedia, Trip.com, Traveloka)
dans la boîte Gmail de Cherry Blossom, avec le même accès que l'agent utilise déjà
pour le lien de connexion Agoda (AGODA_USERNAME + GMAIL_APP_PASSWORD).

Pourquoi ici et pas dans l'app ? Dans l'app, Claude peut se brancher sur un autre de tes
comptes Gmail. Ici, c'est toujours la boîte Cherry Blossom.

Lecture seule : on ouvre la boîte en mode « readonly », rien n'est marqué comme lu.
"""
import email
import imaplib
import os
import re
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from html import unescape

# Même recherche que l'app (syntaxe de recherche Gmail, comprise par IMAP grâce à X-GM-RAW).
RECHERCHE = (
    '((from:automated@airbnb.com subject:(confirmed OR cancelled OR canceled OR updated)) '
    'OR from:booknotif@expedia.com '
    'OR (from:booking.com subject:(booking OR reservation OR cancellation OR cancelled)) '
    'OR (from:agoda.com subject:(booking OR confirmed OR cancellation OR cancelled)) '
    'OR (from:trip.com subject:(booking OR reservation OR order OR cancellation)) '
    'OR (from:traveloka.com subject:(booking OR reservation))) '
    'newer_than:{jours}d -subject:review -subject:payout -subject:invoice -subject:"sign-in" -subject:verification'
)

TAILLE_TEXTE = 9000


def _entete(valeur):
    try:
        return str(make_header(decode_header(valeur or "")))
    except Exception:
        return valeur or ""


def _texte(msg):
    """Le texte lisible du mail : la partie texte brut, sinon le HTML sans les balises."""
    brut, html = None, None
    for partie in msg.walk():
        type_ = partie.get_content_type()
        if partie.get_content_maintype() == "multipart" or partie.get("Content-Disposition", "").startswith("attachment"):
            continue
        if type_ not in ("text/plain", "text/html"):
            continue
        try:
            contenu = partie.get_payload(decode=True).decode(partie.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if type_ == "text/plain" and brut is None:
            brut = contenu
        elif type_ == "text/html" and html is None:
            html = contenu
    if brut and len(brut.strip()) > 200:
        texte = brut
    elif html:
        texte = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", html)
        texte = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|td|h\d|li)>", "\n", texte)
        texte = unescape(re.sub(r"<[^>]+>", " ", texte))
    else:
        texte = brut or ""
    texte = re.sub(r"[ \t\u00a0\u034f\u200b]+", " ", texte)
    texte = re.sub(r"\n\s*\n+", "\n", texte)
    return texte.strip()[:TAILLE_TEXTE]


def _dossier_tous_les_messages(boite):
    """« Tous les messages » : son nom change avec la langue de Gmail, on le trouve par son drapeau \\All."""
    statut, lignes = boite.list()
    for ligne in lignes or []:
        texte = ligne.decode(errors="replace")
        if "\\All" in texte:
            nom = re.search(r'"([^"]+)"\s*$', texte) or re.search(r"(\S+)\s*$", texte)
            if nom:
                return '"' + nom.group(1) + '"'
    return "INBOX"


def chercher(jours=21, maximum=40):
    """Renvoie les mails de réservation récents, du plus récent au plus ancien.

    Un seul mail par fil de discussion (le plus récent). Les identifiants sont ceux de Gmail
    (les mêmes que dans l'app), pour que l'app sache lesquels elle a déjà traités.
    """
    jours = max(1, min(int(jours), 60))
    boite = imaplib.IMAP4_SSL("imap.gmail.com")
    try:
        boite.login(os.getenv("AGODA_USERNAME"), os.getenv("GMAIL_APP_PASSWORD"))
        boite.select(_dossier_tous_les_messages(boite), readonly=True)
        statut, donnees = boite.uid("SEARCH", "X-GM-RAW", '"' + RECHERCHE.format(jours=jours).replace('"', '\\"') + '"')
        if statut != "OK":
            raise RuntimeError(f"Recherche Gmail refusée : {statut}")
        uids = donnees[0].split()[::-1]  # les plus récents d'abord
        fils, vus = [], set()
        for uid in uids:
            if len(fils) >= maximum:
                break
            statut, morceaux = boite.uid("FETCH", uid, "(X-GM-THRID X-GM-MSGID BODY.PEEK[])")
            if statut != "OK" or not morceaux or not isinstance(morceaux[0], tuple):
                continue
            entete, corps = morceaux[0]
            infos = entete.decode(errors="replace")
            thrid = re.search(r"X-GM-THRID (\d+)", infos)
            msgid = re.search(r"X-GM-MSGID (\d+)", infos)
            fil = format(int(thrid.group(1)), "x") if thrid else uid.decode()
            if fil in vus:
                continue
            vus.add(fil)
            msg = email.message_from_bytes(corps)
            try:
                date = parsedate_to_datetime(msg.get("Date")).isoformat()
            except Exception:
                date = ""
            fils.append({
                "id": fil,
                "message_id": format(int(msgid.group(1)), "x") if msgid else "",
                "subject": _entete(msg.get("Subject")),
                "sender": _entete(msg.get("From")),
                "date": date,
                "text": _texte(msg),
            })
        return fils
    finally:
        try:
            boite.logout()
        except Exception:
            pass
