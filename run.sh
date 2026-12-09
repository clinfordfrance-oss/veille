#!/bin/bash
# Veille WhatsApp Clinford sur GitHub Actions : wacli relié comme appareil, webhook -> relais.py -> Telegram.
# État chiffré (session WhatsApp + sujets) sur la branche « etat », resauvé toutes les 15 min et à la fin.
set -u
DUREE=${DUREE:-340m}
S=$PWD/store; mkdir -p $S etat
sauver() {
  sqlite3 $S/session.db ".backup '$PWD/etat/session.db'" || return 1
  tar czf - etat | openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:WA_KEY -out /tmp/etat.enc || return 1
  D=$(mktemp -d); cp /tmp/etat.enc $D/etat.enc
  (cd $D && git init -q -b etat && git add etat.enc && git -c user.name=bot -c user.email=bot@local commit -qm etat \
    && git push -qf "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" etat) && echo "état sauvé $(date +%H:%M)"
  rm -rf $D
}
# restaurer
git fetch -q origin etat && git show origin/etat:etat.enc > /tmp/etat.enc \
  && openssl enc -d -aes-256-cbc -pbkdf2 -pass env:WA_KEY -in /tmp/etat.enc | tar xzf - && cp etat/session.db $S/session.db \
  || { echo "ÉCHEC restauration état"; exit 1; }
python3 relais.py & RP=$!
sleep 1
timeout $DUREE wacli --store $S sync --follow --download-media --webhook http://127.0.0.1:8787/ --webhook-allow-private --max-messages 5000 --max-reconnect 0 \
  2> >(tee /dev/stderr | grep --line-buffered "could not read message" | while IFS= read -r l; do curl -s -X POST --data-binary "$l" http://127.0.0.1:8787/illisible; done) &
WP=$!
while kill -0 $WP 2>/dev/null; do
  for i in $(seq 90); do kill -0 $WP 2>/dev/null || break; sleep 10; done
  sauver
done
wait $WP; echo "wacli fini ($?)"
sleep 2; sauver; kill $RP
