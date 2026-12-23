from dotenv import load_dotenv
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters
from parser import parser_message
from application_prix import appliquer_donnees, resume_lisible
import os

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_ID = os.getenv("TELEGRAM_CHAT_ID")
                           

async def message_demarrage(application):
    await application.bot.send_message(TELEGRAM_ID, "Salut je suis ton agent qui change les prix automatiquement")
    
async def gerer_message(update, context): 
    if "attente_confirmation" in context.user_data:
        if update.message.text == "OK":
            donnees = context.user_data["attente_confirmation"]

            # Tout le travail sur Agoda (toutes les périodes, toutes les propriétés)
            # est fait par appliquer_donnees(), le même code que pour l'app.
            # Il renvoie un compte rendu : ce qui est fait, ce qui a raté, ce qui reste.
            await update.message.reply_text("C'est parti, je change les prix sur Agoda…")
            cr = await appliquer_donnees(donnees, print)
            cr.sauvegarder()
            del context.user_data["attente_confirmation"]
            await update.message.reply_text(texte_compte_rendu(cr))

    else:
        texte = update.message.text
        resultat = parser_message(texte)
        context.user_data["attente_confirmation"] = resultat
        await update.message.reply_text(resume_lisible(resultat) + "\n\nÉcris OK pour lancer.")


def texte_compte_rendu(cr):
    """Le compte rendu en quelques lignes pour Telegram."""
    infos = cr.en_dict()
    lignes = [("✅ " if not infos["erreurs"] and not infos["non_faites"] else "⚠️ ") + infos["resume"]]
    if infos["non_faites"] and infos["derniere_reussite"]:
        lignes.append("Arrêté après : " + infos["derniere_reussite"])
    for erreur in infos["erreurs"]:
        lignes.append(f"❌ {erreur['etape']}" + (f" ({erreur['propriete']})" if erreur["propriete"] else "") + f" : {erreur['quoi']}")
    pas_faites = infos["non_faites"]
    if pas_faites:
        lignes.append("Pas faites :")
        lignes += ["  • " + e for e in pas_faites]
    return "\n".join(lignes)[:4000]


app = ApplicationBuilder().token(TOKEN).post_init(message_demarrage).build()
app.add_handler(MessageHandler(filters.TEXT, gerer_message))
app.run_polling()