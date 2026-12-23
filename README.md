# Agoda Price Agent

This project automatically updates prices on Agoda from a message sent to a Telegram bot.

I built it to help grow my family's business: I was the one changing prices by hand every time, which took a lot of time away from more important parts of the business.

**Project status:** this project is not finished yet. By my own estimate it is about 80% complete (see the Status section below for what works and what is still missing).

## How it works

1. You send a price message to the Telegram bot.
2. Groq parses the message into structured JSON, and the bot sends it back to you.
3. You review the JSON. If everything is correct, you confirm by replying "OK".
4. The bot logs into the Agoda Partner Portal and Playwright updates the prices automatically.

The confirmation step is a safety rule: the bot never touches Agoda without an explicit "OK".

## Status

**Working**
- Reads a price message and returns structured JSON (dates, weekday price, weekend price, one or several properties).
- Waits for the user's "OK" before doing anything on Agoda.
- Checks every property name before opening the browser, and stops with a message on Telegram if one is unknown.
- Logs into the Agoda Partner Portal. When Agoda asks for an email verification, the bot reads the verification email over IMAP and opens the sign-in link.
- Updates every room of a property, for weekdays and weekends, or for the weekend only.
- Opens a room before changing its price, when Agoda shows it as closed.
- Updates all four properties in one run when the message does not name any property (tested once).
- Closes an Agoda popup that appears while the bot is working (seen once; the popup is intermittent).

**Known limitation**
- The Agoda popup appears at unpredictable moments. The bot now tries to close it at a few key steps, but a popup that appears between two checks can still block it.

**In progress**
- Whole-house prices (one room per property, different logic).
- Special dates (for example public holidays) written in the message.
- Better logging than console messages.
- Automated tests.

**Not included**
- Other platforms (Expedia, Trip.com).

## Tech stack

- Python 3.11
- python-telegram-bot (async)
- Groq API (the model parses the message into JSON)
- Playwright (async API) to control the browser
- `imaplib` (standard library) to read the verification email

## Setup

1. Clone the repository and create a virtual environment:
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   playwright install chromium
   ```
2. Copy `.env.example` to `.env` and fill in your own values (Telegram bot token, Groq API key, Agoda login, Gmail app password).
3. Edit the `PROPRIETES` dictionary in `agoda_updater.py` with your own property, room and rate plan IDs.
4. Run the bot:
   ```
   python bot.py
   ```

The Gmail account needs 2-Step Verification enabled to create an app password.

## Notes

- This tool runs on my family's own Agoda account, on our own properties, and asks for a confirmation before every change.
- Agoda's login flow changes sometimes (password, one-time code, email link), so the login code may need updating.
- I have not checked Agoda's terms of use on automation. Read them before using this on your own account.
- Never commit your `.env` file: it contains your passwords and tokens.

## Connexion à l'app Cherry Blossom

L'onglet **Prix** de l'app Cherry Blossom peut piloter l'agent à la place de Telegram (Telegram continue de marcher avec `bot.py`).

- `serveur_app.py` : petit serveur MCP local que l'app appelle (`analyser_prix`, `lancer_changement_prix`, `etat_changement_prix`).
- `application_prix.py` : la même logique que `bot.py` après le « OK ».

Installation (une fois) :
1. `venv\Scripts\pip install mcp==2.3.0`
2. Dans l'app Claude (bureau) : Paramètres → Développeur → Modifier la config, puis ajouter dans `claude_desktop_config.json` :
   ```json
   {
     "mcpServers": {
       "agent-prix": {
         "command": "C:\\Users\\Gab\\OneDrive\\Documents\\GABRIEL\\Agent changement prix\\venv\\Scripts\\python.exe",
         "args": ["C:\\Users\\Gab\\OneDrive\\Documents\\GABRIEL\\Agent changement prix\\serveur_app.py"]
       }
     }
   }
   ```
3. Redémarrer l'app Claude, ouvrir l'app Cherry Blossom dedans, onglet Prix.

L'app n'applique rien sur Agoda sans le bouton « Confirmer ».

## Version en ligne (utilisable depuis n'importe quel iPhone)

L'agent peut tourner sur un serveur avec le `Dockerfile` : il démarre alors en mode « serveur » (`AGENT_MODE=serveur`), avec Chromium sans écran.

Variables à régler sur l'hébergeur (jamais dans le code) :
`GROQ_API_KEY`, `AGODA_USERNAME`, `AGODA_PASSWORD`, `GMAIL_APP_PASSWORD`, et `AGENT_SECRET` (au moins 24 lettres ou chiffres, inventé par toi).

L'adresse de l'agent est alors `https://<ton-serveur>/<AGENT_SECRET>/mcp`. Garde-la secrète : quiconque la connaît peut appeler l'agent.
Dans Claude : Paramètres → Connecteurs → Ajouter un connecteur personnalisé, nom **Agent prix**, avec cette adresse.

## Comptes rendus d'erreurs

`compte_rendu.py` écrit, après chaque changement de prix, ce qui a marché et ce qui a raté (étape, propriété, cause probable, que faire).
Si une propriété rate, l'agent continue avec les autres. Les comptes rendus sont gardés dans `logs/comptes_rendus.jsonl` et affichés dans l'onglet Prix de l'app.

### Installation automatique sur un VPS (Hostinger, Ubuntu)

Dans le terminal du VPS (hPanel > VPS > Gérer > Web Console), en root :

```
curl -fsSL https://raw.githubusercontent.com/pgabriel0201-ux/agoda-price-agent/app-cherry-blossom/installer_vps.sh -o installer_vps.sh && bash installer_vps.sh
```

Le script installe Docker, demande les secrets une seule fois (rangés dans /opt/agent-prix/.env), lance l'agent et Caddy (HTTPS automatique), puis affiche l'adresse à ajouter dans Claude comme connecteur « Agent prix ».
Pour mettre à jour : `bash /opt/agent-prix/installer_vps.sh`.

## Baisse du soir (automatique, sur le serveur)

Chaque jour à 17:00 (heure du Vietnam), l'agent met le prix des chambres de la nuit même au prix choisi, sur les 4 propriétés (pas les maisons entières), sauf les dates exclues.
Tout se règle dans l'app, onglet Prix, carte « Baisse du soir » : prix tapé sur Agoda, heure, activer/désactiver, jours sans baisse.
Si la baisse rate, l'agent réessaie une fois 15 minutes plus tard ; le résultat est dans les comptes rendus.
Les réglages sont dans reglages/baisse_soir.json (gardé sur le VPS dans /opt/agent-prix/reglages).

## Plusieurs plages de dates dans un message

Tu peux écrire une plage par ligne, chacune avec son prix :

```
23/12 : 999 000 / chambre
24-29/12 : 1 666 000 / chambre
31/12 + 01/01 : 2 999 000 / chambre
10/01-31/01 : 1 666 000 / chambre
```

L'agent les fait dans l'ordre (date par date, propriété par propriété).
Les dates de janvier écrites en décembre passent toutes seules à l'année suivante.
À la fin, le compte rendu donne l'état de chaque étape : faite, erreur, ou pas faite.
L'app affiche une notification (verte si tout est bon, rouge sinon avec ce qui n'a pas été changé),
et Telegram envoie le même résumé.

## Trip.com

Écris le site dans ton message : « Trip : 24-29/12 : 1 666 000 / chambre » (Trip.com seulement)
ou « Agoda : … » (Agoda seulement). Sans site écrit, l'agent change TOUS les sites (Agoda et Trip.com).
La baisse du soir (17h) ne touche qu'Agoda.

Sur Trip.com eBooking, l'agent choisit chaque établissement en haut de la page, puis pour chaque
type de chambre utilise « Bulk Edit » (dates, jours, Rate, Save Changes).
La connexion est gardée dans le dossier `profil_trip`. Si Trip.com demande de se reconnecter,
l'agent utilise « Email Code » et lit le code dans Gmail. Si une vérification anti-robot apparaît,
il ne la contourne pas : il attend que tu la fasses dans la fenêtre (5 minutes).
