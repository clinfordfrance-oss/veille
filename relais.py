"""Reçoit les messages WhatsApp de wacli (webhook local) et les recopie dans le groupe Telegram à sujets.
Messages clients : postés par le bot, avec notification. Nos messages : rien (le Mac les poste depuis le compte de Tayeb),
mais ils servent à créer le sujet et à trouver le prénom et le numéro de commande pour le titre.
État (numéro -> sujet) dans etat/sujets.json, sauvegardé chiffré avec la session."""

import http.server, json, os, re, sqlite3, threading, time, urllib.parse, urllib.request, uuid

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


DB = os.environ.get("WA_DB", "store/wacli.db")
METHODE = {"image": ("sendPhoto", "photo"), "video": ("sendVideo", "video"), "audio": ("sendVoice", "voice"), "sticker": ("sendPhoto", "photo")}


def envoyer_fichier(methode, champ, chemin, **p):
    b = uuid.uuid4().hex
    corps = b""
    for k, v in p.items():
        corps += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    corps += f'--{b}\r\nContent-Disposition: form-data; name="{champ}"; filename="{os.path.basename(chemin)}"\r\n\r\n'.encode()
    corps += open(chemin, "rb").read() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{methode}", corps,
                                 {"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=120))["result"]
    except urllib.error.HTTPError as e:
        print("telegram", methode, e.code, e.read().decode()[:200], flush=True)
    except Exception as e:
        print("telegram", methode, e, flush=True)


def chemin_media(chat, mid):
    # wacli sync --download-media écrit local_path dans sa base ; on attend jusqu'à 3 min
    for _ in range(60):
        try:
            c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
            r = c.execute("select local_path, media_type from messages where chat_jid=? and msg_id=?", (chat, mid)).fetchone()
            c.close()
            if r and r[0] and os.path.exists(r[0]):
                return r
        except Exception as e:
            print("db", e, flush=True)
        time.sleep(3)
    return None


def relayer_media(chat, mid, th, entete, legende):
    r = chemin_media(chat, mid) if mid else None
    cap = (entete + ("\n" + legende if legende else ""))[:1024]
    if r:
        methode, champ = METHODE.get(r[1] or "", ("sendDocument", "document"))
        if envoyer_fichier(methode, champ, r[0], chat_id=GROUPE, message_thread_id=th, caption=cap) or \
           envoyer_fichier("sendDocument", "document", r[0], chat_id=GROUPE, message_thread_id=th, caption=cap):
            print("media", chat[-20:-15], r[1], flush=True)
            return
    print("MEDIA PERDU", chat[:-15][-4:], mid, flush=True)
    tg("sendMessage", chat_id=GROUPE, message_thread_id=th,
       text=f"{cap}\n⚠️ Pièce jointe non récupérée : l'ouvrir dans WhatsApp Business."[:4096])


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
    if m.get("Media"):
        md = m["Media"] or {}
        legende = m.get("Text") or md.get("Caption") or ""
        threading.Thread(target=relayer_media, daemon=True,
                         args=(chat, m.get("ID") or m.get("MsgID"), th, f"👤 Client · {heure} · 📎 {md.get('Type') or 'pièce jointe'}", legende)).start()
        print("client", tel[-4:], flush=True)
        return
    tg(
        "sendMessage",
        chat_id=GROUPE,
        message_thread_id=th,
        text=f"👤 Client · {heure}\n{txt}"[:4096],
        disable_web_page_preview="true",
    )
    print("client", tel[-4:], flush=True)


def illisible(ligne):
    # wacli n'a pas pu déchiffrer un message : jamais de trou silencieux, on prévient dans le sujet du client
    m = re.search(r"from (\d+)@(lid|s\.whatsapp\.net)", ligne)
    if not m:
        return
    tel = m.group(1)
    if m.group(2) == "lid":
        try:
            c = sqlite3.connect(f"file:{os.environ.get('WA_SESSION', 'store/session.db')}?mode=ro", uri=True, timeout=5)
            r = c.execute("select pn from whatsmeow_lid_map where lid=?", (tel,)).fetchone()
            c.close()
            tel = r[0].split("@")[0].split(":")[0] if r else None
        except Exception as e:
            print("lid", e, flush=True)
            tel = None
    heure = time.strftime("%d/%m %H:%M", time.localtime())
    txt = f"⚠️ Client · {heure}\nMessage reçu mais illisible ici. L'ouvrir dans WhatsApp Business."
    th = sujet(tel) if tel else None
    if th:
        tg("sendMessage", chat_id=GROUPE, message_thread_id=th, text=txt)
    else:
        tg("sendMessage", chat_id=GROUPE, text=txt + f"\n(expéditeur {m.group(1)}@{m.group(2)})")
    print("ILLISIBLE", (tel or m.group(1))[-4:], flush=True)


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(s):
        b = s.rfile.read(int(s.headers.get("Content-Length", 0)))
        s.send_response(200)
        s.end_headers()
        try:
            if s.path == "/illisible":
                return illisible(b.decode(errors="replace"))
            traiter(json.loads(b))
        except Exception as e:
            print("erreur", e, flush=True)

    def log_message(s, *a):
        pass


if __name__ == "__main__":
    http.server.HTTPServer(("127.0.0.1", 8787), H).serve_forever()
