#!/usr/bin/env bash
# Installe (ou met à jour) l'agent de prix Cherry Blossom sur un VPS Ubuntu/Debian.
#
# À lancer en root dans le terminal du VPS (Hostinger : VPS > Gérer > Web Console) :
#   curl -fsSL https://raw.githubusercontent.com/pgabriel0201-ux/agoda-price-agent/app-cherry-blossom/installer_vps.sh -o installer_vps.sh && bash installer_vps.sh
#
# Pour mettre à jour plus tard (nouveau code sur GitHub) : bash /opt/agent-prix/installer_vps.sh
#
# Ce que fait le script :
#   1. installe Docker s'il n'est pas là ;
#   2. télécharge le code de l'agent depuis GitHub dans /opt/agent-prix ;
#   3. te demande tes secrets UNE fois et les range dans /opt/agent-prix/.env (lisible par root seulement) ;
#   4. choisit une adresse web pour le serveur ;
#   5. construit et lance l'agent dans Docker ;
#   6. HTTPS : passe par Traefik s'il existe déjà (Docker Manager Hostinger), sinon lance Caddy ;
#      puis vérifie que l'agent répond et t'affiche l'adresse à coller dans Claude.
set -euo pipefail

DEPOT="https://github.com/pgabriel0201-ux/agoda-price-agent.git"
DOSSIER="${DOSSIER:-/opt/agent-prix}"
RESEAU="agent-prix-net"

etape() { echo; echo "==> $*"; }
stop() { echo; echo "ERREUR : $*"; exit 1; }

[ "$(id -u)" -eq 0 ] || stop "lance ce script en root (ou avec sudo)."

# ---------------------------------------------------------------- 1. Docker
etape "1/6 Docker"
if ! command -v git >/dev/null || ! command -v curl >/dev/null || ! command -v openssl >/dev/null; then
  apt-get update -qq
  apt-get install -y -qq git curl ca-certificates openssl >/dev/null
fi
if command -v docker >/dev/null 2>&1; then
  echo "Docker est déjà installé."
else
  echo "Installation de Docker (script officiel get.docker.com)..."
  curl -fsSL https://get.docker.com | sh
fi
docker info >/dev/null 2>&1 || stop "Docker ne répond pas. Essaie : systemctl start docker"

# ---------------------------------------------------------------- 2. Code
etape "2/6 Code de l'agent"
if [ -d "$DOSSIER/.git" ]; then
  git -C "$DOSSIER" fetch -q origin
else
  git clone -q "$DEPOT" "$DOSSIER"
fi
cd "$DOSSIER"
# Tant que la PR n'est pas fusionnée, le serveur n'existe que sur la branche app-cherry-blossom.
if git cat-file -e origin/main:serveur_app.py 2>/dev/null; then BRANCHE=main; else BRANCHE=app-cherry-blossom; fi
git checkout -q "$BRANCHE"
git reset -q --hard "origin/$BRANCHE"   # ne touche pas au .env (il n'est pas dans Git)
echo "Code à jour (branche $BRANCHE, version $(git rev-parse --short HEAD))."

# ---------------------------------------------------------------- 3. Secrets
etape "3/6 Secrets"
if [ -f .env ]; then
  echo "Fichier .env déjà présent : je le garde. (Pour le refaire : rm $DOSSIER/.env puis relance le script.)"
else
  echo "Tape tes informations. Pour les mots de passe, rien ne s'affiche quand tu tapes : c'est normal."
  read -rp  "Identifiant Agoda (ton adresse Gmail) : " AGODA_USERNAME
  read -rsp "Mot de passe Agoda : " AGODA_PASSWORD; echo
  read -rsp "Mot de passe d'application Gmail : " GMAIL_APP_PASSWORD; echo
  read -rsp "Clé API Groq : " GROQ_API_KEY; echo
  for v in AGODA_USERNAME AGODA_PASSWORD GMAIL_APP_PASSWORD GROQ_API_KEY; do
    [ -n "${!v}" ] || stop "$v est vide. Relance le script."
  done
  ( umask 077
    printf 'AGODA_USERNAME=%s\nAGODA_PASSWORD=%s\nGMAIL_APP_PASSWORD=%s\nGROQ_API_KEY=%s\n' \
      "$AGODA_USERNAME" "$AGODA_PASSWORD" "$GMAIL_APP_PASSWORD" "$GROQ_API_KEY" > .env )
  echo "Secrets enregistrés dans $DOSSIER/.env"
fi
# Le code secret qui protège l'adresse de l'agent : créé une seule fois, au hasard (32 caractères).
grep -q '^AGENT_SECRET=' .env || echo "AGENT_SECRET=$(openssl rand -hex 16)" >> .env
chmod 600 .env
SECRET="$(grep '^AGENT_SECRET=' .env | tail -1 | cut -d= -f2-)"

# ---------------------------------------------------------------- 4. Adresse web
etape "4/6 Adresse web du serveur"
if [ -n "${DOMAINE:-}" ]; then
  :
elif [ -f .domaine ]; then
  DOMAINE="$(cat .domaine)"
else
  IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')"
  [ -n "$IP" ] || IP="$(hostname -I | awk '{print $1}')"
  HOTE="$(hostname -f 2>/dev/null || hostname)"
  # Le nom du VPS (ex. srvXXXX.hstgr.cloud) marche s'il pointe bien sur l'IP du serveur dans le DNS public.
  if curl -fsS "https://dns.google/resolve?name=${HOTE}&type=A" 2>/dev/null | grep -q "\"data\": *\"${IP}\""; then
    DOMAINE="$HOTE"
  else
    DOMAINE="${IP//./-}.sslip.io"   # nom gratuit qui pointe sur l'IP du serveur
  fi
fi
echo "$DOMAINE" > .domaine
echo "Adresse choisie : $DOMAINE"

# ---------------------------------------------------------------- 5. HTTPS : qui s'en occupe ?
etape "5/6 HTTPS"
# Si un Traefik tourne déjà (c'est le cas avec le Docker Manager de Hostinger), on passe par lui
# au lieu de lancer Caddy : les deux ne peuvent pas utiliser les ports 80 et 443 en même temps.
docker rm -f caddy-agent >/dev/null 2>&1 || true
TRAEFIK="$(docker ps --format '{{.Names}} {{.Image}}' | awk '$2 ~ /(^|\/)traefik(:|@|$)/ {print $1; exit}')"
if [ -n "$TRAEFIK" ]; then
  ARGS="$(docker inspect -f '{{join .Args "\n"}}' "$TRAEFIK" 2>/dev/null; docker exec "$TRAEFIK" cat /etc/traefik/traefik.yml /etc/traefik/traefik.yaml /traefik.yml 2>/dev/null || true)"
  # Valeurs du modèle Hostinger, remplacées par celles trouvées dans la config de Traefik si elles existent.
  ENTREE="websecure"; RESOLVEUR="letsencrypt"
  E="$(printf '%s\n' "$ARGS" | sed -n 's/^--entry[pP]oints\.\([^.=]*\)\.address=:443$/\1/p' | head -1)"; [ -n "$E" ] && ENTREE="$E"
  R="$(printf '%s\n' "$ARGS" | sed -n 's/^--certificates[rR]esolvers\.\([^.=]*\)\..*/\1/p' | head -1)"; [ -n "$R" ] && RESOLVEUR="$R"
  if docker network inspect traefik-proxy >/dev/null 2>&1; then RESEAU="traefik-proxy"
  else
    RESEAU="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' "$TRAEFIK" | grep -v '^bridge$' | grep -v '^$' | head -1)"
    # Traefik en mode « host » (branché directement sur le serveur) : il joint les conteneurs sur notre propre réseau.
    [ -z "$RESEAU" ] || [ "$RESEAU" = "host" ] && RESEAU="agent-prix-net"
  fi
  echo "Traefik trouvé ($TRAEFIK) : réseau $RESEAU, entrée $ENTREE, certificats $RESOLVEUR."
  # Règle très précise (ton adresse + ton code secret) : elle ne gêne aucun autre site servi par Traefik.
  ETIQUETTES=(
    --label "traefik.enable=true"
    --label "traefik.docker.network=$RESEAU"
    --label "traefik.http.routers.agentprix.rule=Host(\`$DOMAINE\`) && PathPrefix(\`/$SECRET\`)"
    --label "traefik.http.routers.agentprix.entrypoints=$ENTREE"
    --label "traefik.http.routers.agentprix.tls=true"
    --label "traefik.http.routers.agentprix.tls.certresolver=$RESOLVEUR"
    --label "traefik.http.services.agentprix.loadbalancer.server.port=8000"
  )
  MODE="traefik"
else
  if command -v ss >/dev/null && ss -ltnH '( sport = :80 or sport = :443 )' | grep -q .; then
    ss -ltnp '( sport = :80 or sport = :443 )'
    stop "un autre programme utilise déjà le port 80 ou 443 (voir ci-dessus). Envoie cette capture à Claude."
  fi
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
  fi
  ETIQUETTES=()
  MODE="caddy"
  echo "Pas de Traefik : j'utiliserai Caddy pour le HTTPS."
fi
docker network inspect "$RESEAU" >/dev/null 2>&1 || docker network create "$RESEAU" >/dev/null

# ---------------------------------------------------------------- 6. Agent
etape "6/6 Construction et lancement de l'agent (la 1re fois : 5 à 10 minutes)"
docker build -q -t agent-prix . >/dev/null
mkdir -p logs reglages
docker rm -f agent-prix >/dev/null 2>&1 || true
docker run -d --name agent-prix --restart unless-stopped --init --shm-size=1g \
  --network "$RESEAU" "${ETIQUETTES[@]}" --env-file .env -v "$DOSSIER/logs:/app/logs" -v "$DOSSIER/reglages:/app/reglages" agent-prix >/dev/null
sleep 5
docker ps --filter name=^agent-prix$ --filter status=running -q | grep -q . \
  || { docker logs --tail 30 agent-prix; stop "l'agent s'est arrêté (voir ci-dessus)."; }
echo "Agent lancé."

if [ "$MODE" = "caddy" ]; then
  mkdir -p caddy
  printf '%s {\n\treverse_proxy agent-prix:8000\n}\n' "$DOMAINE" > caddy/Caddyfile
  docker run -d --name caddy-agent --restart unless-stopped --network "$RESEAU" \
    -p 80:80 -p 443:443 \
    -v "$DOSSIER/caddy/Caddyfile:/etc/caddy/Caddyfile:ro" \
    -v caddy_data:/data -v caddy_config:/config caddy:2 >/dev/null
fi

URL="https://${DOMAINE}/${SECRET}/mcp"
echo "Obtention du certificat HTTPS..."
CODE=000
for _ in $(seq 1 30); do
  # On pose une vraie question à l'agent (« initialize ») : 200 = l'agent répond bien en HTTPS.
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 ${CURL_OPTS:-} -X POST "$URL" \
    -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"installateur","version":"1"}}}' || true)"
  [ "$CODE" = "200" ] && break
  sleep 3
done
if [ "$CODE" != "200" ]; then
  echo "Dernière réponse : $CODE"
  if [ "$MODE" = "caddy" ]; then docker logs --tail 20 caddy-agent; else docker logs --tail 20 "$TRAEFIK" 2>&1 | grep -i -E "agentprix|acme|error" | tail -10; fi
  stop "le HTTPS ne répond pas encore. Vérifie le pare-feu Hostinger (ports 80 et 443 ouverts), puis relance le script."
fi

echo
echo "================================================================"
echo " C'est en ligne !"
echo
echo " Adresse à coller dans Claude (Personnaliser > Connecteurs >"
echo " Ajouter un connecteur personnalisé), nom : Agent prix"
echo
echo "   $URL"
echo
echo " Garde cette adresse pour toi : elle contient ton code secret."
echo " Journal de l'agent :  docker logs -f agent-prix"
echo " Mettre à jour     :  bash $DOSSIER/installer_vps.sh"
echo "================================================================"
