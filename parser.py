import os
import json
from dotenv import load_dotenv
from groq import Groq
from datetime import date, datetime, timedelta

load_dotenv()
API_KEY = os.getenv("GROQ_API_KEY")

client = Groq(api_key=API_KEY)

def parser_message(message):
  aujourd_hui = date.today()
  annee_actuelle = aujourd_hui.year

  prompt = f"""Tu es un assistant qui extrait des informations de prix depuis un message en français.

Voici le message à analyser :
{message}

Nous sommes le {aujourd_hui.isoformat()} (année {annee_actuelle}).

Réponds UNIQUEMENT avec un objet JSON valide, sans aucun texte avant ou après, selon cette structure exacte :
{{
  "plateformes": ["agoda", "trip"],
  "periodes": [
    {{
      "date_debut": "...",
      "date_fin": "...",
      "blocs": [
        {{
          "proprietes": ["..."],
          "weekend": {{"jours_habituels": [...], "dates_speciales": [...], "prix": ...}},
          "semaine": {{"prix": ...}}
        }}
      ],
      "maisons": [
        {{"nom": "...", "prix": ...}}
      ]
    }}
  ]
}}

Pour "plateformes" (les sites où changer les prix) : si le message ne cite aucun site, mets ["agoda", "trip"]. Sinon mets seulement les sites cités, parmi : "agoda" (Agoda), "trip" (« Trip », « Trip.com », « Ctrip »), "expedia" (« Expedia », « Expedia.com »). Exemples : « Agoda : … » → ["agoda"] ; « Trip + Expedia : … » → ["trip", "expedia"].

Le message peut donner UNE seule plage de dates ou PLUSIEURS plages, chacune avec ses propres prix (souvent une plage par ligne). Fais une entrée dans "periodes" par plage de dates, dans l'ordre du message. Toutes les règles ci-dessous s'appliquent à chaque période.
Exemples de plages :
- "23/12 : 999 000" : une période d'un seul jour, date_debut = date_fin = 23/12.
- "24-29/12" ou "24/12 - 29/12" ou "du 24 au 29/12" : du 24/12 au 29/12.
- "10/01-31/01" : du 10/01 au 31/01.
- "31/12 + 01/01" : deux jours qui se suivent, donc UNE période du 31/12 au 01/01. Si les dates reliées par "+" ne se suivent pas (ex. "24/12 + 31/12"), fais une période par date, avec les mêmes prix.

Pour "date_debut" et "date_fin", utilise EXACTEMENT le format YYYY-MM-DD (année-mois-jour, avec des tirets), en te basant sur l'année {annee_actuelle} sauf si le message précise une autre année explicitement. Une date déjà passée (avant le {aujourd_hui.isoformat()}) appartient à l'année suivante : par exemple, en décembre, "01/01" ou "10/01" veut dire janvier {annee_actuelle + 1}.

Pour "dates_speciales", n'inclus QUE des dates écrites explicitement dans le message. Si le message ne mentionne aucune date spéciale, n'invente rien et mets une liste vide [].

Si le message donne un prix différent pour des dates spéciales, mets ce prix dans "prix_dates_speciales". S'il n'y a pas de dates spéciales, mets null.

Dans ce contexte (Vietnam), "WE" ou "weekend" signifie TOUJOURS vendredi et samedi, sauf si le message précise d'autres jours explicitement. Dans ce cas, "jours_habituels" vaut ["Vendredi", "Samedi"].

Si le message donne un seul prix sans distinguer semaine et weekend, mets ce même prix dans "semaine" et dans "weekend".

Si le message ne donne un prix que pour le weekend, mets "semaine" à null et remplis "weekend" normalement.

Tous les "prix" doivent être des nombres entiers en VND, sans guillemets, sans espaces ni séparateurs. La lettre "M" veut dire million : "1.6 M" ou "1,6 M" donne 1600000 et "1.8 M" donne 1800000. "888 000" donne 888000.

Pour "proprietes" dans chaque bloc, utilise UNIQUEMENT ces noms :
- "NTMK"
- "CALMETTE" (quelle que soit la casse)
- "BV_84" si le message écrit "BV 84", "BV84", "Bui Vien 84" ou "84 Bui Vien" ou juste ces mentions là en majuscule ou minuscule
- "BV_242" si le message écrit "BV 242", "BV242", "Bui Vien 242" ou "242 Bui Vien" ou juste ces mentions là en majuscule ou minuscule
Si le message mentionne "BV" ou "Bui Vien" avec un autre numéro, ou sans numéro, ne choisis aucune de ces propriétés : recopie le nom exactement comme il est écrit dans le message.
Si le message ne cite aucune propriété pour ces prix, mets ["TOUTES"].
Si plusieurs propriétés ont les mêmes prix, mets-les dans le même bloc. Si les prix diffèrent, fais un bloc par groupe de prix.

Les "maisons" et les "chambres" sont deux choses différentes. "/ chambre" ou "par chambre" après un prix veut dire un prix de chambre : il va dans "blocs". Remplis "maisons" uniquement si le message parle de maison(s), et mets alors une liste vide [] dans "blocs", sauf si le message donne aussi des prix pour les chambres. Ne mets jamais le même prix à la fois dans "blocs" et dans "maisons".

Pour "nom" dans "maisons", utilise UNIQUEMENT les mêmes noms que pour "proprietes" : "NTMK", "CALMETTE", "BV_84" ou "BV_242", avec les mêmes variantes d'écriture. Si le message écrit un autre nom, recopie-le tel quel.

Si une section (blocs ou maisons) est absente pour une période, mets une liste vide []."""

  chat = client.chat.completions.create(
  messages=[{"role": "user", "content": prompt}],
  model="openai/gpt-oss-120b",
  temperature=0,
  max_tokens=8000
  )

  reponse_brute = chat.choices[0].message.content

  donnees = json.loads(reponse_brute)

  return normaliser(donnees, aujourd_hui)


def normaliser(donnees, aujourd_hui=None):
  """Range toujours les prix dans une liste "periodes" et corrige les années.

  - Ancien format (une seule plage : date_debut, date_fin, blocs, maisons) : devient une période.
  - Une date passée de plus de 7 jours passe à l'année suivante (ex. "10/01" écrit en décembre).
  - Une fin avant le début (ex. 31/12 → 01/01) : la fin passe à l'année suivante.
  - Les périodes sont triées par date de début.
  """
  aujourd_hui = aujourd_hui or date.today()
  # Aucun site écrit dans le message = tous les sites.
  plateformes = [p for p in (donnees.get("plateformes") or ["agoda", "trip"]) if p in ("agoda", "trip", "expedia")] or ["agoda", "trip"]
  if "periodes" not in donnees:
    donnees = {"periodes": [{
      "date_debut": donnees.get("date_debut"),
      "date_fin": donnees.get("date_fin") or donnees.get("date_debut"),
      "blocs": donnees.get("blocs") or [],
      "maisons": donnees.get("maisons") or [],
    }]}

  for periode in donnees["periodes"]:
    periode.setdefault("blocs", [])
    periode.setdefault("maisons", [])
    periode["blocs"] = periode["blocs"] or []
    periode["maisons"] = periode["maisons"] or []
    if not periode.get("date_fin"):
      periode["date_fin"] = periode.get("date_debut")
    try:
      debut = date.fromisoformat(periode["date_debut"])
      fin = date.fromisoformat(periode["date_fin"])
    except (TypeError, ValueError):
      continue  # date illisible : on laisse tel quel, l'app et le bot la montreront
    if debut < aujourd_hui - timedelta(days=7):
      debut = _annee_suivante(debut)
      fin = _annee_suivante(fin)
    while fin < debut:
      fin = _annee_suivante(fin)
    periode["date_debut"] = debut.isoformat()
    periode["date_fin"] = fin.isoformat()

  donnees["periodes"].sort(key=lambda p: str(p.get("date_debut")))
  donnees["plateformes"] = plateformes
  return donnees


def _annee_suivante(jour):
  try:
    return jour.replace(year=jour.year + 1)
  except ValueError:  # 29 février
    return jour.replace(year=jour.year + 1, day=28)

if __name__ == "__main__":
    message_test = """Pour le 10/04/2027,pour les maisons BV 84 : 15199000 / jour, BV 242 : 8999000 / jour, NTMK: 24599000/jour et Calmette: 18399000/jour"""

    resultat = parser_message(message_test)
    print(resultat)