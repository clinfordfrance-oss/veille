"""Reçoit les messages WhatsApp de wacli (webhook local) et les recopie dans le groupe Telegram à sujets.
Messages clients : postés par le bot, avec notification. Nos messages : rien (le Mac les poste depuis le compte de Tayeb),
mais ils servent à créer le sujet et à trouver le prénom et le numéro de commande pour le titre.
État (numéro -> sujet) dans etat/sujets.json, sauvegardé chiffré avec la session."""

import http.server, json, os, re, time, urllib.parse, urllib.request

TOKEN = os.environ["TG_TOKEN"]
GROUPE = os.environ["TG_GROUP"]
F = "etat/sujets.json"
etat = (
    json.load(open(F))
    if os.path.exists(F)
    else {"sujets": {}, "titres": {}, "infos": {}}
)


def sauver():
    json.dump(etat, open(F + ".tmp", "w"), ensure_ascii=False)
    os.replace(F + ".tmp", F)


def tg(methode, **p):
    for essai in range(4):
        try:
            r = urllib.request.urlopen(
                f"https://api.telegram.org/bot{TOKEN}/{methode}",
                urllib.parse.urlencode(p).encode(),
                timeout=20,
            )
            return json.load(r)["result"]
        except urllib.error.HTTPError as e:
            corps = e.read().decode()[:200]
            print("telegram", methode, e.code, corps, flush=True)
            if e.code == 429:
                time.sleep(
                    int(re.search(r"retry after (\d+)", corps).group(1)) + 1
                    if "retry after" in corps
                    else 5
                )
            elif e.code == 400:
                return None
        except Exception as e:
            print("telegram", methode, e, flush=True)
            time.sleep(3)
    return None


def joli(tel):
    if tel.startswith("33") and len(tel) == 11:
        n = "0" + tel[2:]
        return " ".join(n[i : i + 2] for i in range(0, 10, 2))
    return "+" + tel


def titre(tel):
    i = etat["infos"].get(tel, {})
    t = f"{i.get('prenom', 'Client')} · {joli(tel)}"
    return t + (f" · #{i['cde']}" if i.get("cde") else "")


def sujet(tel):
    if tel not in etat["sujets"]:
        r = tg("createForumTopic", chat_id=GROUPE, name=titre(tel)[:128])
        if not r:
            return None
        etat["sujets"][tel] = r["message_thread_id"]
        etat["titres"][tel] = titre(tel)
        sauver()
        print("sujet créé", tel[-4:], flush=True)
    return etat["sujets"][tel]


def apprendre(tel, txt):
    i = etat["infos"].setdefault(tel, {})
    m = re.search(
        r"(?:Bonjour|Merci|Au fait|noté|souci|Parfait) ([A-Z][a-zéèïë]+)", txt
    )
    if m and "prenom" not in i:
        i["prenom"] = m.group(1)
    m = re.search(r"#(1\d{3})", txt)
    if m and "cde" not in i:
        i["cde"] = m.group(1)
    if tel in etat["sujets"] and titre(tel) != etat["titres"].get(tel):
        tg(
            "editForumTopic",
            chat_id=GROUPE,
            message_thread_id=etat["sujets"][tel],
            name=titre(tel)[:128],
        )
        etat["titres"][tel] = titre(tel)
    sauver()


def traiter(m):
    chat = m.get("Chat", "")
    if not chat.endswith("@s.whatsapp.net"):
        return  # groupes, statuts, chaînes : ignorés
    tel = chat.split("@")[0]
    if tel in ("0", "") or m.get("Revoked") or m.get("ReactionEmoji"):
        return
    txt = m.get("Text") or ""
    if not txt and m.get("Media"):
        txt = "📎 " + str((m["Media"] or {}).get("Type") or "pièce jointe")
    if not txt:
        return
    if m.get("FromMe"):
        apprendre(tel, txt)
        sujet(tel)
        return
    th = sujet(tel)
    heure = time.strftime("%d/%m %H:%M", time.localtime())
    tg(
        "sendMessage",
        chat_id=GROUPE,
        message_thread_id=th,
        text=f"👤 Client · {heure}\n{txt}"[:4096],
        disable_web_page_preview="true",
    )
    print("client", tel[-4:], flush=True)


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(s):
        b = s.rfile.read(int(s.headers.get("Content-Length", 0)))
        s.send_response(200)
        s.end_headers()
        try:
            traiter(json.loads(b))
        except Exception as e:
            print("erreur", e, flush=True)

    def log_message(s, *a):
        pass


if __name__ == "__main__":
    http.server.HTTPServer(("127.0.0.1", 8787), H).serve_forever()
