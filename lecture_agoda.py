"""Lecture (sans rien modifier) du calendrier des prix sur Agoda YCS.

Étape 1 (ce fichier, pour l'instant) : un « diagnostic » qui ouvre le calendrier d'une
propriété et note comment la page est construite (les données que la page reçoit d'Agoda et
les repères de la page). Claude s'en sert pour écrire ensuite la vraie lecture des prix,
sans deviner. Rien n'est cliqué à part la fermeture des pop-ups, rien n'est enregistré sur Agoda.
"""
import json
import os
import re
from datetime import date, timedelta

from playwright.async_api import async_playwright

from agoda_updater import PROPRIETES, connexion, naviguer_vers_calendrier, fermer_popup

# DOSSIER_LOGS peut être choisi par le programme qui lance (ex. le .bat sur le PC).
DOSSIER_LOGS = os.getenv("DOSSIER_LOGS") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

# Petit script lancé dans la page : résume les repères data-testid (les chiffres remplacés par #)
# avec deux exemples de texte pour chacun.
_RESUME_PAGE = r"""
() => {
  const groupes = {};
  for (const el of document.querySelectorAll('[data-testid]')) {
    const id = el.getAttribute('data-testid');
    const cle = id.replace(/\d+/g, '#');
    const g = groupes[cle] || (groupes[cle] = {nombre: 0, exemples: []});
    g.nombre++;
    if (g.exemples.length < 2) {
      g.exemples.push({id, texte: (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 120)});
    }
  }
  return groupes;
}
"""


async def capturer_page(page, nom="connexion_agoda"):
    """Photo + texte de la page à un moment donné (ex. connexion ratée), gardés dans logs/ pour comprendre."""
    import base64
    os.makedirs(DOSSIER_LOGS, exist_ok=True)
    infos = {"adresse": page.url[:300], "texte": "", "cadres": []}
    try:
        infos["texte"] = re.sub(r"\s+", " ", await page.inner_text("body"))[:3000]
    except Exception as e:
        infos["texte"] = f"(illisible : {type(e).__name__})"
    for cadre in page.frames[1:6]:
        try:
            infos["cadres"].append({"adresse": cadre.url[:200], "texte": re.sub(r"\s+", " ", await cadre.inner_text("body"))[:1500]})
        except Exception:
            pass
    try:
        image = await page.screenshot(type="jpeg", quality=55, full_page=False)
        with open(os.path.join(DOSSIER_LOGS, nom + ".jpg"), "wb") as f:
            f.write(image)
        infos["image_jpeg_base64"] = base64.b64encode(image).decode()
    except Exception as e:
        infos["image_erreur"] = f"{type(e).__name__}: {str(e)[:150]}"
    with open(os.path.join(DOSSIER_LOGS, nom + ".json"), "w", encoding="utf-8") as f:
        json.dump(infos, f, ensure_ascii=False)
    return infos


async def diagnostic(propriete="NTMK", date_debut=None, date_fin=None, journal=print):
    propriete = (propriete or "NTMK").upper().replace(" ", "_")
    if propriete not in PROPRIETES:
        raise ValueError(f"Propriété inconnue : {propriete}. Choisis parmi {', '.join(PROPRIETES)}.")
    date_debut = date_debut or date.today().isoformat()
    date_fin = date_fin or (date.fromisoformat(date_debut) + timedelta(days=6)).isoformat()

    reponses = []

    async def noter_reponse(rep):
        try:
            type_ = rep.headers.get("content-type", "")
            if "json" not in type_ or len(reponses) >= 60:
                return
            corps = await rep.text()
            req = rep.request
            reponses.append({
                "url": rep.url[:300],
                "methode": req.method,
                "envoi": (req.post_data or "")[:600],
                "statut": rep.status,
                "taille": len(corps),
                "debut": corps[:4000],
            })
        except Exception as e:  # une réponse illisible ne doit pas arrêter le diagnostic
            reponses.append({"url": rep.url[:300], "erreur": f"{type(e).__name__}: {str(e)[:150]}"})

    async with async_playwright() as p:
        navigateur = await p.chromium.launch(headless=os.getenv("NAVIGATEUR_SANS_ECRAN") == "1")
        try:
            page = await navigateur.new_page()
            journal("Connexion à Agoda…")
            ok = await connexion(page)
            await page.wait_for_timeout(5000)
            if not ok or "login" in page.url:
                capture = await capturer_page(page)
                journal("Connexion ratée : photo de la page gardée (logs/connexion_agoda.jpg).")
                return {"connexion": "echec", "capture": capture}
            journal("Connexion réussie. Ouverture du calendrier…")
            await page.wait_for_timeout(4000)
            page.on("response", noter_reponse)
            await naviguer_vers_calendrier(page, propriete, "chambres", date_debut, date_fin)
            await fermer_popup(page)
            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            await page.wait_for_timeout(3000)
            resume = await page.evaluate(_RESUME_PAGE)
            texte = re.sub(r"\s+", " ", await page.inner_text("body"))[:6000]
            resultat = {
                "propriete": propriete,
                "date_debut": date_debut,
                "date_fin": date_fin,
                "adresse_page": page.url[:300],
                "reponses_json": reponses,
                "reperes_page": resume,
                "texte_page": texte,
            }
        finally:
            await navigateur.close()

    os.makedirs(DOSSIER_LOGS, exist_ok=True)
    with open(os.path.join(DOSSIER_LOGS, "diagnostic_agoda.json"), "w", encoding="utf-8") as f:
        json.dump(resultat, f, ensure_ascii=False, indent=1)
    journal(f"Diagnostic terminé : {len(reponses)} réponses notées, {len(resume)} repères.")
    return resultat
