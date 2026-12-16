#!/usr/bin/env python3
"""ALTARYS SAV - plateforme de suivi de chantier en visite 360°.

Un seul fichier, aucune dependance : Python 3.9 ou plus recent suffit.

    python3 serveur.py                  demarre sur le port 8080
    python3 serveur.py --port 80        autre port

  /         espace client (code d'acces)
  /admin    administration (villas, visites, photos, codes, equipe)

Les donnees (base + photos) sont dans le dossier  donnees/  : c'est lui qu'il faut sauvegarder.
"""
import os, re, sys, json, time, sqlite3, secrets, hashlib, hmac, shutil, argparse, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from urllib.parse import urlparse, unquote

ICI = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ICI, "web")
DON = os.environ.get("ALTARYS_DONNEES", os.path.join(ICI, "donnees"))
MEDIA = os.path.join(DON, "media")
# derrière un proxy HTTPS (Caddy, nginx, Render…) : l'adresse du visiteur est celle que le proxy ajoute en dernier
# à X-Forwarded-For. À n'activer que derrière un proxy, sinon un visiteur pourrait se donner l'adresse qu'il veut.
PROXY = os.environ.get("ALTARYS_PROXY", "") not in ("", "0")
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"          # sans 0/O ni 1/I
MAX_JSON, MAX_IMAGE, MAX_PDF = 256 * 1024, 16 * 1024 * 1024, 25 * 1024 * 1024
DUREE_ADMIN, DUREE_CLIENT = 12 * 3600, 30 * 24 * 3600
TYPES = {".html": "text/html; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg",
         ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".pdf": "application/pdf", ".ico": "image/x-icon", ".json": "application/json"}

# ------------------------------------------------------------------ base
verrou = threading.RLock()
os.makedirs(MEDIA, exist_ok=True)
db = sqlite3.connect(os.path.join(DON, "altarys.db"), check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS admins  (id INTEGER PRIMARY KEY, nom TEXT UNIQUE NOT NULL, sel BLOB, hash BLOB, cree INTEGER);
CREATE TABLE IF NOT EXISTS sessions(jeton TEXT PRIMARY KEY, admin_id INTEGER REFERENCES admins(id) ON DELETE CASCADE, expire INTEGER);
CREATE TABLE IF NOT EXISTS villas  (id INTEGER PRIMARY KEY, nom TEXT NOT NULL, client TEXT DEFAULT '', code TEXT UNIQUE NOT NULL, dossier TEXT UNIQUE NOT NULL, cree INTEGER);
CREATE TABLE IF NOT EXISTS acces   (jeton TEXT PRIMARY KEY, villa_id INTEGER REFERENCES villas(id) ON DELETE CASCADE, expire INTEGER);
CREATE TABLE IF NOT EXISTS visites (id INTEGER PRIMARY KEY, villa_id INTEGER REFERENCES villas(id) ON DELETE CASCADE, date TEXT NOT NULL,
                                    etape TEXT DEFAULT '', avancement INTEGER, depart TEXT, publie INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS scenes  (id INTEGER PRIMARY KEY, visite_id INTEGER REFERENCES visites(id) ON DELETE CASCADE, sid TEXT NOT NULL,
                                    nom TEXT NOT NULL, yaw REAL DEFAULT 0, ordre INTEGER DEFAULT 0, liens TEXT DEFAULT '[]', hd INTEGER DEFAULT 0, pret INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS reclamations(id INTEGER PRIMARY KEY, villa_id INTEGER REFERENCES villas(id) ON DELETE CASCADE, visite_id INTEGER, sid TEXT,
                                    yaw REAL, pitch REAL, texte TEXT, statut TEXT DEFAULT 'recue', reponse TEXT DEFAULT '', cree INTEGER, maj INTEGER);
CREATE TABLE IF NOT EXISTS projets(id INTEGER PRIMARY KEY, nom TEXT NOT NULL, plan INTEGER DEFAULT 0, cree INTEGER);
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, villa_id INTEGER REFERENCES villas(id) ON DELETE CASCADE, titre TEXT, taille INTEGER, cree INTEGER);
""")
for _t, _c, _d in [("villas", "vu", "INTEGER"), ("villas", "plan", "INTEGER DEFAULT 0"), ("visites", "phase", "INTEGER DEFAULT 0"),
                   ("scenes", "infos", "TEXT DEFAULT '[]'"), ("scenes", "px", "REAL"), ("scenes", "py", "REAL"),
                   ("reclamations", "photo_c", "INTEGER DEFAULT 0"), ("reclamations", "photo_a", "INTEGER DEFAULT 0"), ("reclamations", "confirme", "INTEGER"),
                   ("villas", "projet_id", "INTEGER"), ("villas", "lx", "REAL"), ("villas", "ly", "REAL")]:
    if _c not in [r["name"] for r in db.execute("PRAGMA table_info(%s)" % _t)]:        # mise a niveau d'une base existante
        db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (_t, _c, _d)); db.commit()

def q(sql, *a):
    with verrou:
        return db.execute(sql, a).fetchall()

def q1(sql, *a):
    r = q(sql, *a)
    return r[0] if r else None

def ex(sql, *a):
    with verrou:
        c = db.execute(sql, a); db.commit(); return c.lastrowid

def propre(code): return "".join(ch for ch in str(code).upper() if ch.isalnum())

def nouveau_code():
    while True:
        c = "".join(secrets.choice(ALPHABET) for _ in range(12))
        if not q1("SELECT 1 FROM villas WHERE code=?", c): return c

def joli(code): return "-".join(code[i:i + 4] for i in range(0, len(code), 4))

def hacher(mdp, sel): return hashlib.pbkdf2_hmac("sha256", mdp.encode(), sel, 300000, 32)

def creer_admin(nom, mdp):
    sel = secrets.token_bytes(16)
    return ex("INSERT INTO admins(nom,sel,hash,cree) VALUES(?,?,?,?)", nom, sel, hacher(mdp, sel), int(time.time()))

class Erreur(Exception):
    def __init__(self, code, msg): self.code, self.msg = code, msg

# ------------------------------------------------------------------ fiches
def scene_json(s):
    return {"id": s["id"], "sid": s["sid"], "nom": s["nom"], "yaw": s["yaw"], "ordre": s["ordre"],
            "liens": json.loads(s["liens"] or "[]"), "hd": bool(s["hd"]), "pret": bool(s["pret"]),
            "infos": json.loads(s["infos"] or "[]"), "plan": [s["px"], s["py"]] if s["px"] is not None else None,
            "v": version_photo(dossier_visite(s["visite_id"]), str(s["visite_id"]), s["sid"])}

def dossier_visite(visite_id):
    x = q1("SELECT villas.dossier FROM visites JOIN villas ON villas.id=visites.villa_id WHERE visites.id=?", visite_id)
    return x["dossier"] if x else ""

def plan_url(villa): return "/media/%s/plan.jpg?v=%d" % (villa["dossier"], villa["plan"]) if villa["plan"] else None

def documents_json(villa_id):
    return [{"id": d["id"], "titre": d["titre"], "taille": d["taille"]} for d in q("SELECT * FROM documents WHERE villa_id=? ORDER BY cree DESC, id DESC", villa_id)]

def reclam_json(x):
    return {"id": x["id"], "visite": str(x["visite_id"]), "sid": x["sid"], "yaw": x["yaw"], "pitch": x["pitch"], "texte": x["texte"],
            "statut": x["statut"], "reponse": x["reponse"] or "", "cree": x["cree"], "confirme": x["confirme"],
            "photo": "/sav/%d/c.jpg?v=%d" % (x["id"], x["photo_c"]) if x["photo_c"] else None,
            "apres": "/sav/%d/a.jpg?v=%d" % (x["id"], x["photo_a"]) if x["photo_a"] else None}

def reclams_client(villa_id):
    return [reclam_json(x) for x in q("SELECT * FROM reclamations WHERE villa_id=? ORDER BY cree DESC, id DESC", villa_id)]

def version_photo(dossier, visite, sid):
    """Change dès qu'une photo de l'espace est remplacée : le navigateur, qui garde les photos un an, recharge alors la nouvelle."""
    v = 0
    for x in ("pv", "lo", "hi"):
        try: v = max(v, int(os.path.getmtime(os.path.join(MEDIA, dossier, visite, "%s_%s.jpg" % (sid, x)))))
        except OSError: pass
    return v

def fiche_client(villa):
    visites = []
    for v in q("SELECT * FROM visites WHERE villa_id=? AND publie=1 ORDER BY date, id", villa["id"]):
        sc = q("SELECT * FROM scenes WHERE visite_id=? AND pret=1 ORDER BY ordre, id", v["id"])
        if not sc: continue
        ids = {s["sid"] for s in sc}
        visites.append({"date": v["date"], "dossier": str(v["id"]), "etape": v["etape"] or None,
                        "avancement": v["avancement"], "phase": v["phase"] or 0, "depart": v["depart"] if v["depart"] in ids else sc[0]["sid"],
                        "scenes": [{"id": s["sid"], "nom": s["nom"], "yaw": s["yaw"], "hd": bool(s["hd"]), "v": version_photo(villa["dossier"], str(v["id"]), s["sid"]),
                                    "infos": json.loads(s["infos"] or "[]"), "plan": [s["px"], s["py"]] if s["px"] is not None else None,
                                    "liens": [l for l in json.loads(s["liens"] or "[]") if l[0] in ids]} for s in sc]})
    return {"villa": {"nom": villa["nom"]}, "base": "/media/" + villa["dossier"] + "/", "visites": visites, "plan": plan_url(villa),
            "documents": documents_json(villa["id"]), "reclamations": reclams_client(villa["id"])}

def supprimer_dossier(*parts):
    p = os.path.join(MEDIA, *parts)
    if os.path.commonpath([os.path.abspath(p), MEDIA]) == MEDIA and p != MEDIA:
        shutil.rmtree(p, ignore_errors=True)

# ------------------------------------------------------------------ anti-devinette
essais, verrou_essais = {}, threading.Lock()
def trop_d_essais(ip, ajouter=False, fenetre=600, maxi=8):
    now = time.time()
    with verrou_essais:
        l = [t for t in essais.get(ip, []) if now - t < fenetre]
        if ajouter: l.append(now)
        essais[ip] = l
        return len(l) >= maxi

# ------------------------------------------------------------------ serveur
class Requete(BaseHTTPRequestHandler):
    server_version = "Altarys"; sys_version = ""; protocol_version = "HTTP/1.1"

    def ip(self):
        if PROXY:
            f = self.headers.get("X-Forwarded-For", "")
            if f.strip(): return f.split(",")[-1].strip()
        return self.client_address[0]

    def log_message(self, fmt, *a):
        if "/media/" not in self.path and "/assets/" not in self.path:
            sys.stderr.write("%s  %s\n" % (time.strftime("%d/%m %H:%M:%S"), fmt % a))

    # --- outils
    def temoin(self, nom):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c[nom].value if nom in c else None

    def poser(self, nom, valeur, duree):
        sur = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        self.temoins.append(f"{nom}={valeur}; Path=/; HttpOnly; SameSite=Lax; Max-Age={duree}{sur}")

    def envoyer(self, code, corps=b"", type_="application/json", cache="no-store"):
        if isinstance(corps, (dict, list)): corps = json.dumps(corps, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", type_); self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", cache); self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin"); self.send_header("X-Frame-Options", "SAMEORIGIN")
        for t in self.temoins: self.send_header("Set-Cookie", t)
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(corps)

    def fichier(self, chemin, cache):
        try:
            with open(chemin, "rb") as f: data = f.read()
        except OSError:
            raise Erreur(404, "Introuvable.")
        self.envoyer(200, data, TYPES.get(os.path.splitext(chemin)[1].lower(), "application/octet-stream"), cache)

    def corps(self, maxi):
        n = int(self.headers.get("Content-Length") or 0)
        if n > maxi: raise Erreur(413, "Fichier trop volumineux.")
        self.lu = True
        return self.rfile.read(n) if n else b""

    def donnees(self):
        try: d = json.loads(self.corps(MAX_JSON) or b"{}")
        except ValueError: raise Erreur(400, "Requête illisible.")
        if not isinstance(d, dict): raise Erreur(400, "Requête illisible.")
        return d

    def admin(self):
        j = self.temoin("altarys_a")
        r = j and q1("SELECT a.id, a.nom FROM sessions s JOIN admins a ON a.id=s.admin_id WHERE s.jeton=? AND s.expire>?", j, int(time.time()))
        if not r: raise Erreur(401, "Session expirée. Reconnectez-vous.")
        return r

    def villa_cliente(self):
        j = self.temoin("altarys_c")
        return j and q1("SELECT v.* FROM acces a JOIN villas v ON v.id=a.villa_id WHERE a.jeton=? AND a.expire>?", j, int(time.time()))

    # --- aiguillage
    def traiter(self):
        self.temoins = []; self.lu = False
        chemin = urlparse(self.path).path
        if int(self.headers.get("Content-Length") or 0) > 0: self.close_connection = True   # rouvert si le corps est lu
        try:
            if self.command not in ("GET", "HEAD") and self.headers.get("X-Altarys") != "1":
                raise Erreur(403, "Requête refusée.")
            for methode, motif, fn in ROUTES:
                if methode == self.command or (self.command == "HEAD" and methode == "GET"):
                    m = re.fullmatch(motif, chemin)
                    if m:
                        fn(self, *m.groups())
                        if self.lu: self.close_connection = False
                        return
            raise Erreur(404, "Introuvable.")
        except Erreur as e:
            self.corps_ignore()
            self.envoyer(e.code, {"erreur": e.msg})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:                                   # ne jamais exposer le detail
            sys.stderr.write("ERREUR %s %s : %r\n" % (self.command, chemin, e))
            self.envoyer(500, {"erreur": "Erreur du serveur."})

    def corps_ignore(self):
        self.close_connection = True

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = traiter

# ------------------------------------------------------------------ pages et photos
def page_client(r): r.fichier(os.path.join(WEB, "index.html"), "no-cache")
def page_admin(r): r.fichier(os.path.join(WEB, "admin.html"), "no-cache")

def ressource(r, nom):
    if not re.fullmatch(r"[\w.-]+", nom): raise Erreur(404, "Introuvable.")
    r.fichier(os.path.join(WEB, "assets", nom), "public, max-age=86400")

def media(r, dossier, visite, nom):
    autorise = False
    v = r.villa_cliente()
    if v and v["dossier"] == dossier: autorise = True
    if not autorise:
        try: r.admin(); autorise = True
        except Erreur: pass
    if not autorise: raise Erreur(403, "Accès refusé.")
    r.fichier(os.path.join(MEDIA, dossier, visite, nom), "private, max-age=31536000, immutable")

def peut_voir(r, villa_id):
    v = r.villa_cliente()
    if v and v["id"] == villa_id: return True
    try: r.admin(); return True
    except Erreur: return False

def media_plan(r, dossier):
    v = q1("SELECT * FROM villas WHERE dossier=?", dossier)
    if not v or not peut_voir(r, v["id"]): raise Erreur(403, "Accès refusé.")
    r.fichier(os.path.join(MEDIA, dossier, "plan.jpg"), "private, max-age=31536000, immutable")

def document(r, i):
    d = q1("SELECT d.*, v.dossier FROM documents d JOIN villas v ON v.id=d.villa_id WHERE d.id=?", int(i))
    if not d or not peut_voir(r, d["villa_id"]): raise Erreur(403, "Accès refusé.")
    r.fichier(os.path.join(MEDIA, d["dossier"], "docs", "%d.pdf" % d["id"]), "private, no-cache")

def reclam_dossier(i):
    x = q1("SELECT x.*, v.dossier FROM reclamations x JOIN villas v ON v.id=x.villa_id WHERE x.id=?", int(i))
    if not x: raise Erreur(404, "Demande introuvable.")
    return x

def sav_photo(r, i, cote):
    x = reclam_dossier(i)
    if not peut_voir(r, x["villa_id"]): raise Erreur(403, "Accès refusé.")
    r.fichier(os.path.join(MEDIA, x["dossier"], "sav", "%d_%s.jpg" % (x["id"], cote)), "private, max-age=31536000, immutable")

def ecrire_photo_sav(r, x, cote):
    data = r.corps(MAX_IMAGE)
    if data[:3] != b"\xff\xd8\xff": raise Erreur(400, "La photo doit être une image JPEG.")
    d = os.path.join(MEDIA, x["dossier"], "sav"); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, ".tmp_%d_%s" % (x["id"], cote)), "wb") as f: f.write(data)
    os.replace(os.path.join(d, ".tmp_%d_%s" % (x["id"], cote)), os.path.join(d, "%d_%s.jpg" % (x["id"], cote)))
    ex("UPDATE reclamations SET photo_%s=?, maj=? WHERE id=?" % cote, int(time.time()), int(time.time()), x["id"])

def reclam_du_client(r, i):
    v = r.villa_cliente()
    if not v: raise Erreur(401, "Code requis.")
    x = reclam_dossier(i)
    if x["villa_id"] != v["id"]: raise Erreur(403, "Accès refusé.")
    return v, x

def reclam_photo(r, i):
    v, x = reclam_du_client(r, i)
    if x["statut"] == "reglee": raise Erreur(400, "Cette demande est déjà réglée.")
    ecrire_photo_sav(r, x, "c"); r.envoyer(200, reclams_client(v["id"]))

def reclam_confirmer(r, i):
    v, x = reclam_du_client(r, i)
    if x["statut"] != "reglee": raise Erreur(400, "Cette demande n’est pas encore réglée.")
    if not x["confirme"]: ex("UPDATE reclamations SET confirme=? WHERE id=?", int(time.time()), x["id"])
    r.envoyer(200, reclams_client(v["id"]))

# ------------------------------------------------------------------ client
def reclam_creer(r):
    v = r.villa_cliente()
    if not v: raise Erreur(401, "Code requis.")
    d = r.donnees(); texte = str(d.get("texte", "")).strip()
    if not 3 <= len(texte) <= 600: raise Erreur(400, "Décrivez le problème en quelques mots.")
    try: vid, yaw, pitch = int(d.get("visite") or 0), float(d.get("yaw")), max(-89.0, min(89.0, float(d.get("pitch"))))
    except (TypeError, ValueError): raise Erreur(400, "Emplacement illisible.")
    vis = q1("SELECT id FROM visites WHERE id=? AND villa_id=? AND publie=1", vid, v["id"])
    if not vis or not q1("SELECT 1 FROM scenes WHERE visite_id=? AND sid=?", vid, str(d.get("sid"))): raise Erreur(400, "Emplacement inconnu.")
    if q1("SELECT COUNT(*) n FROM reclamations WHERE villa_id=? AND statut!='reglee'", v["id"])["n"] >= 40:
        raise Erreur(429, "Trop de demandes en cours.")
    ex("INSERT INTO reclamations(villa_id,visite_id,sid,yaw,pitch,texte,cree,maj) VALUES(?,?,?,?,?,?,?,?)",
       v["id"], vid, str(d.get("sid")), round(yaw, 1), round(pitch, 1), texte, int(time.time()), int(time.time()))
    r.envoyer(200, reclams_client(v["id"]))

def acces_entrer(r):
    ip = r.ip()
    if trop_d_essais(ip): raise Erreur(429, "Trop d’essais. Patientez dix minutes avant de réessayer.")
    code = propre(r.donnees().get("code", ""))
    v = q1("SELECT * FROM villas WHERE code=?", code) if len(code) >= 8 else None
    if not v:
        trop_d_essais(ip, ajouter=True)
        raise Erreur(404, "Ce code ne correspond à aucune villa. Vérifiez la saisie ou contactez votre conseiller ALTARYS.")
    j = secrets.token_urlsafe(32)
    ex("DELETE FROM acces WHERE expire<?", int(time.time()))
    ex("INSERT INTO acces VALUES(?,?,?)", j, v["id"], int(time.time()) + DUREE_CLIENT)
    r.poser("altarys_c", j, DUREE_CLIENT)
    ex("UPDATE villas SET vu=? WHERE id=?", int(time.time()), v["id"])
    r.envoyer(200, fiche_client(v))

def acces_reprendre(r):
    v = r.villa_cliente()
    if not v: raise Erreur(401, "Code requis.")
    ex("UPDATE villas SET vu=? WHERE id=?", int(time.time()), v["id"])
    r.envoyer(200, fiche_client(v))

def acces_sortir(r):
    j = r.temoin("altarys_c")
    if j: ex("DELETE FROM acces WHERE jeton=?", j)
    r.poser("altarys_c", "", 0); r.envoyer(200, {})

# ------------------------------------------------------------------ administration : comptes
def verifier_identifiants(d):
    nom, mdp = str(d.get("nom", "")).strip(), str(d.get("mdp", ""))
    if not 2 <= len(nom) <= 60: raise Erreur(400, "Indiquez un nom (2 caractères au moins).")
    if len(mdp) < 8: raise Erreur(400, "Le mot de passe doit compter au moins 8 caractères.")
    return nom, mdp

def ouvrir_session(r, admin_id):
    j = secrets.token_urlsafe(32)
    ex("DELETE FROM sessions WHERE expire<?", int(time.time()))
    ex("INSERT INTO sessions VALUES(?,?,?)", j, admin_id, int(time.time()) + DUREE_ADMIN)
    r.poser("altarys_a", j, DUREE_ADMIN)

def a_etat(r):
    try: a = r.admin(); moi = {"id": a["id"], "nom": a["nom"]}
    except Erreur: moi = None
    r.envoyer(200, {"configure": bool(q1("SELECT 1 FROM admins")), "admin": moi,
                    "sav": q1("SELECT COUNT(*) n FROM reclamations WHERE statut='recue'")["n"] if moi else 0})

def a_premier(r):
    with verrou:
        if q1("SELECT 1 FROM admins"): raise Erreur(403, "L’administration est déjà configurée.")
        nom, mdp = verifier_identifiants(r.donnees())
        ouvrir_session(r, creer_admin(nom, mdp))
    r.envoyer(200, {})

def a_connexion(r):
    ip = "a:" + r.ip()
    if trop_d_essais(ip): raise Erreur(429, "Trop d’essais. Patientez dix minutes avant de réessayer.")
    d = r.donnees()
    a = q1("SELECT * FROM admins WHERE nom=? COLLATE NOCASE", str(d.get("nom", "")).strip())
    if not a or not hmac.compare_digest(hacher(str(d.get("mdp", "")), a["sel"]), a["hash"]):
        trop_d_essais(ip, ajouter=True)
        raise Erreur(401, "Nom ou mot de passe incorrect.")
    ouvrir_session(r, a["id"]); r.envoyer(200, {})

def a_deconnexion(r):
    j = r.temoin("altarys_a")
    if j: ex("DELETE FROM sessions WHERE jeton=?", j)
    r.poser("altarys_a", "", 0); r.envoyer(200, {})

def a_equipe(r):
    r.admin(); r.envoyer(200, [dict(x) for x in q("SELECT id, nom, cree FROM admins ORDER BY nom")])

def a_equipe_ajouter(r):
    r.admin(); nom, mdp = verifier_identifiants(r.donnees())
    if q1("SELECT 1 FROM admins WHERE nom=? COLLATE NOCASE", nom): raise Erreur(409, "Ce nom est déjà utilisé.")
    creer_admin(nom, mdp); a_equipe(r)

def a_equipe_retirer(r, i):
    moi = r.admin()
    if int(i) == moi["id"]: raise Erreur(400, "Vous ne pouvez pas retirer votre propre compte.")
    ex("DELETE FROM admins WHERE id=?", int(i)); a_equipe(r)

# ------------------------------------------------------------------ administration : villas
def villa_ou_404(i):
    v = q1("SELECT * FROM villas WHERE id=?", int(i))
    if not v: raise Erreur(404, "Villa introuvable.")
    return v

def villa_json(v):
    vis = q("SELECT v.*, (SELECT COUNT(*) FROM scenes s WHERE s.visite_id=v.id AND s.pret=1) n FROM visites v WHERE villa_id=? ORDER BY date DESC, id DESC", v["id"])
    return {"id": v["id"], "nom": v["nom"], "client": v["client"], "code": joli(v["code"]), "dossier": v["dossier"],
            "vu": v["vu"], "plan": plan_url(v), "documents": documents_json(v["id"]),
            "projet_id": v["projet_id"], "lot": [v["lx"], v["ly"]] if v["lx"] is not None else None,
            "sav": q1("SELECT COUNT(*) n FROM reclamations WHERE villa_id=? AND statut!='reglee'", v["id"])["n"],
            "visites": [{"id": x["id"], "date": x["date"], "etape": x["etape"], "avancement": x["avancement"],
                         "publie": bool(x["publie"]), "scenes": x["n"]} for x in vis]}

def a_villas(r):
    r.admin(); r.envoyer(200, [villa_json(v) for v in q("SELECT * FROM villas ORDER BY cree DESC, id DESC")])

def champs_villa(d):
    nom = str(d.get("nom", "")).strip()
    if not 1 <= len(nom) <= 80: raise Erreur(400, "Donnez un nom à la villa.")
    return nom, str(d.get("client", "")).strip()[:120]

def a_villa_creer(r):
    r.admin(); nom, client = champs_villa(r.donnees())
    i = ex("INSERT INTO villas(nom,client,code,dossier,cree) VALUES(?,?,?,?,?)", nom, client, nouveau_code(), secrets.token_hex(12), int(time.time()))
    r.envoyer(200, villa_json(villa_ou_404(i)))

def a_villa(r, i): r.admin(); r.envoyer(200, villa_json(villa_ou_404(i)))

def a_villa_modifier(r, i):
    r.admin(); v = villa_ou_404(i); nom, client = champs_villa(r.donnees())
    ex("UPDATE villas SET nom=?, client=? WHERE id=?", nom, client, v["id"]); a_villa(r, i)

def a_villa_supprimer(r, i):
    r.admin(); v = villa_ou_404(i)
    ex("DELETE FROM villas WHERE id=?", v["id"]); supprimer_dossier(v["dossier"]); r.envoyer(200, {})

def a_villa_code(r, i):
    r.admin(); v = villa_ou_404(i)
    ex("UPDATE villas SET code=? WHERE id=?", nouveau_code(), v["id"])
    ex("DELETE FROM acces WHERE villa_id=?", v["id"]); a_villa(r, i)       # l'ancien code ne vaut plus rien

# ------------------------------------------------------------------ administration : visites et espaces
def date_valide(s):
    s = str(s or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s): raise Erreur(400, "Indiquez la date de la visite.")
    return s

def visite_ou_404(i):
    v = q1("SELECT * FROM visites WHERE id=?", int(i))
    if not v: raise Erreur(404, "Visite introuvable.")
    return v

def visite_json(v):
    villa = villa_ou_404(v["villa_id"])
    return {"id": v["id"], "date": v["date"], "etape": v["etape"] or "", "avancement": v["avancement"], "depart": v["depart"],
            "phase": v["phase"] or 0, "plan": plan_url(villa),
            "publie": bool(v["publie"]), "villa": {"id": villa["id"], "nom": villa["nom"]},
            "base": "/media/%s/%d/" % (villa["dossier"], v["id"]),
            "scenes": [scene_json(s) for s in q("SELECT * FROM scenes WHERE visite_id=? ORDER BY ordre, id", v["id"])]}

def a_visite_creer(r, i):
    r.admin(); v = villa_ou_404(i)
    n = ex("INSERT INTO visites(villa_id,date) VALUES(?,?)", v["id"], date_valide(r.donnees().get("date")))
    r.envoyer(200, visite_json(visite_ou_404(n)))

def a_visite(r, i): r.admin(); r.envoyer(200, visite_json(visite_ou_404(i)))

def a_visite_modifier(r, i):
    r.admin(); v = visite_ou_404(i); d = r.donnees()
    av = d.get("avancement", v["avancement"])
    try: av = None if av in (None, "") else max(0, min(100, int(av)))
    except (TypeError, ValueError): raise Erreur(400, "L’avancement est un nombre entre 0 et 100.")
    try: phase = max(0, min(4, int(d.get("phase", v["phase"] or 0) or 0)))
    except (TypeError, ValueError): phase = 0
    ex("UPDATE visites SET date=?, etape=?, avancement=?, depart=?, publie=?, phase=? WHERE id=?",
       date_valide(d.get("date", v["date"])), str(d.get("etape", v["etape"] or ""))[:120], av,
       d.get("depart", v["depart"]), 1 if d.get("publie", v["publie"]) else 0, phase, v["id"])
    a_visite(r, i)

def a_visite_supprimer(r, i):
    r.admin(); v = visite_ou_404(i); villa = villa_ou_404(v["villa_id"])
    ex("DELETE FROM visites WHERE id=?", v["id"]); ex("DELETE FROM reclamations WHERE visite_id=?", v["id"])
    supprimer_dossier(villa["dossier"], str(v["id"])); r.envoyer(200, {})

def scene_ou_404(i):
    s = q1("SELECT * FROM scenes WHERE id=?", int(i))
    if not s: raise Erreur(404, "Espace introuvable.")
    return s

def a_scene_creer(r, i):
    r.admin(); v = visite_ou_404(i)
    nom = str(r.donnees().get("nom", "")).strip()[:80] or "Espace"
    ordre = (q1("SELECT COALESCE(MAX(ordre),0) m FROM scenes WHERE visite_id=?", v["id"])["m"]) + 1
    n = ex("INSERT INTO scenes(visite_id,sid,nom,ordre) VALUES(?,?,?,?)", v["id"], "s" + secrets.token_hex(4), nom, ordre)
    r.envoyer(200, scene_json(scene_ou_404(n)))

def a_scene_image(r, i, qualite):
    r.admin(); s = scene_ou_404(i); v = visite_ou_404(s["visite_id"]); villa = villa_ou_404(v["villa_id"])
    data = r.corps(MAX_IMAGE)
    if data[:3] != b"\xff\xd8\xff": raise Erreur(400, "Seules les photos JPEG sont acceptées.")
    d = os.path.join(MEDIA, villa["dossier"], str(v["id"])); os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s_%s.tmp" % (s["sid"], qualite))
    with open(tmp, "wb") as f: f.write(data)
    os.replace(tmp, os.path.join(d, "%s_%s.jpg" % (s["sid"], qualite)))
    if qualite == "hi": ex("UPDATE scenes SET hd=1 WHERE id=?", s["id"])
    if all(os.path.exists(os.path.join(d, "%s_%s.jpg" % (s["sid"], x))) for x in ("lo", "pv")):
        ex("UPDATE scenes SET pret=1 WHERE id=?", s["id"])
        if not v["depart"]: ex("UPDATE visites SET depart=? WHERE id=?", s["sid"], v["id"])
    r.envoyer(200, scene_json(scene_ou_404(i)))

def a_scene_modifier(r, i):
    r.admin(); s = scene_ou_404(i); d = r.donnees()
    connus = {x["sid"] for x in q("SELECT sid FROM scenes WHERE visite_id=?", s["visite_id"])}
    liens = json.loads(s["liens"] or "[]")
    if "liens" in d:
        liens = []
        for l in d["liens"][:8]:
            if isinstance(l, list) and len(l) >= 3 and l[0] in connus and l[0] != s["sid"]:
                liens.append([l[0], round(float(l[1]), 1), round(max(-89.0, min(-3.0, float(l[2]))), 1)])
    infos = json.loads(s["infos"] or "[]")
    if "infos" in d:
        infos = []
        for x in d["infos"][:12]:
            if isinstance(x, list) and len(x) >= 3 and str(x[2]).strip():
                infos.append([round(float(x[0]), 1), round(max(-89.0, min(89.0, float(x[1]))), 1), str(x[2]).strip()[:300]])
    px, py = s["px"], s["py"]
    if "plan" in d:
        if d["plan"] is None: px = py = None
        else: px, py = max(0.0, min(1.0, float(d["plan"][0]))), max(0.0, min(1.0, float(d["plan"][1])))
    ex("UPDATE scenes SET nom=?, yaw=?, ordre=?, liens=?, infos=?, px=?, py=? WHERE id=?", str(d.get("nom", s["nom"])).strip()[:80] or s["nom"],
       float(d.get("yaw", s["yaw"])), int(d.get("ordre", s["ordre"])), json.dumps(liens), json.dumps(infos, ensure_ascii=False), px, py, s["id"])
    r.envoyer(200, scene_json(scene_ou_404(i)))

def a_scene_supprimer(r, i):
    r.admin(); s = scene_ou_404(i); v = visite_ou_404(s["visite_id"]); villa = villa_ou_404(v["villa_id"])
    ex("DELETE FROM scenes WHERE id=?", s["id"])
    for x in q("SELECT id, liens FROM scenes WHERE visite_id=?", v["id"]):       # retirer les cercles qui y menaient
        l = json.loads(x["liens"] or "[]"); l2 = [k for k in l if k[0] != s["sid"]]
        if len(l2) != len(l): ex("UPDATE scenes SET liens=? WHERE id=?", json.dumps(l2), x["id"])
    if v["depart"] == s["sid"]:
        reste = q1("SELECT sid FROM scenes WHERE visite_id=? AND pret=1 ORDER BY ordre, id", v["id"])
        ex("UPDATE visites SET depart=? WHERE id=?", reste["sid"] if reste else None, v["id"])
    for x in ("hi", "lo", "pv"):
        try: os.remove(os.path.join(MEDIA, villa["dossier"], str(v["id"]), "%s_%s.jpg" % (s["sid"], x)))
        except OSError: pass
    ex("DELETE FROM reclamations WHERE visite_id=? AND sid=?", v["id"], s["sid"])
    a_visite(r, v["id"])

# ------------------------------------------------------------------ administration : plan, documents, SAV
def a_plan(r, i):
    r.admin(); v = villa_ou_404(i); data = r.corps(MAX_IMAGE)
    if data[:3] != b"\xff\xd8\xff": raise Erreur(400, "Le plan doit être une image.")
    d = os.path.join(MEDIA, v["dossier"]); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, ".plan.tmp"), "wb") as f: f.write(data)
    os.replace(os.path.join(d, ".plan.tmp"), os.path.join(d, "plan.jpg"))
    ex("UPDATE villas SET plan=? WHERE id=?", int(time.time()), v["id"]); a_villa(r, i)

def a_plan_retirer(r, i):
    r.admin(); v = villa_ou_404(i)
    ex("UPDATE villas SET plan=0 WHERE id=?", v["id"])
    ex("UPDATE scenes SET px=NULL, py=NULL WHERE visite_id IN (SELECT id FROM visites WHERE villa_id=?)", v["id"])
    try: os.remove(os.path.join(MEDIA, v["dossier"], "plan.jpg"))
    except OSError: pass
    a_villa(r, i)

def a_document_ajouter(r, i):
    r.admin(); v = villa_ou_404(i); data = r.corps(MAX_PDF)
    if data[:5] != b"%PDF-": raise Erreur(400, "Seuls les fichiers PDF sont acceptés.")
    titre = unquote(r.headers.get("X-Titre", "")).strip()[:120] or "Document"
    n = ex("INSERT INTO documents(villa_id,titre,taille,cree) VALUES(?,?,?,?)", v["id"], titre, len(data), int(time.time()))
    d = os.path.join(MEDIA, v["dossier"], "docs"); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "%d.pdf" % n), "wb") as f: f.write(data)
    a_villa(r, i)

def a_document_retirer(r, i):
    r.admin(); d = q1("SELECT d.*, v.dossier FROM documents d JOIN villas v ON v.id=d.villa_id WHERE d.id=?", int(i))
    if not d: raise Erreur(404, "Document introuvable.")
    ex("DELETE FROM documents WHERE id=?", d["id"])
    try: os.remove(os.path.join(MEDIA, d["dossier"], "docs", "%d.pdf" % d["id"]))
    except OSError: pass
    a_villa(r, d["villa_id"])

def a_reclamations(r):
    r.admin()
    lignes = q("""SELECT x.*, v.nom villa, v.dossier, vi.date, s.nom scene FROM reclamations x JOIN villas v ON v.id=x.villa_id
                  LEFT JOIN visites vi ON vi.id=x.visite_id LEFT JOIN scenes s ON s.visite_id=x.visite_id AND s.sid=x.sid
                  ORDER BY (x.statut='reglee'), x.cree DESC, x.id DESC""")
    r.envoyer(200, [dict(reclam_json(x), villa=x["villa"], villa_id=x["villa_id"], date=x["date"], scene=x["scene"],
                         image=("/media/%s/%s/%s_lo.jpg" % (x["dossier"], x["visite_id"], x["sid"])) if x["scene"] else None) for x in lignes])

def a_reclamation_modifier(r, i):
    r.admin(); d = r.donnees(); x = q1("SELECT * FROM reclamations WHERE id=?", int(i))
    if not x: raise Erreur(404, "Demande introuvable.")
    statut = d.get("statut", x["statut"])
    if statut not in ("recue", "encours", "reglee"): raise Erreur(400, "Statut inconnu.")
    ex("UPDATE reclamations SET statut=?, reponse=?, maj=? WHERE id=?", statut, str(d.get("reponse", x["reponse"] or "")).strip()[:600], int(time.time()), x["id"])
    a_reclamations(r)

def a_reclamation_supprimer(r, i):
    r.admin(); x = reclam_dossier(i)
    ex("DELETE FROM reclamations WHERE id=?", x["id"])
    for c in ("c", "a"):
        try: os.remove(os.path.join(MEDIA, x["dossier"], "sav", "%d_%s.jpg" % (x["id"], c)))
        except OSError: pass
    a_reclamations(r)

def a_reclamation_photo(r, i):
    r.admin(); ecrire_photo_sav(r, reclam_dossier(i), "a"); a_reclamations(r)

# ------------------------------------------------------------------ administration : projets
PLANS = os.path.join(DON, "projets"); os.makedirs(PLANS, exist_ok=True)

def projet_ou_404(i):
    p = q1("SELECT * FROM projets WHERE id=?", int(i))
    if not p: raise Erreur(404, "Projet introuvable.")
    return p

def projet_json(p, detail=False):
    d = {"id": p["id"], "nom": p["nom"], "plan": "/plans/projet/%d.jpg?v=%d" % (p["id"], p["plan"]) if p["plan"] else None,
         "villas": q1("SELECT COUNT(*) n FROM villas WHERE projet_id=?", p["id"])["n"]}
    if detail:
        d["villas"] = [villa_json(v) for v in q("SELECT * FROM villas WHERE projet_id=? ORDER BY nom", p["id"])]
        d["libres"] = [{"id": v["id"], "nom": v["nom"]} for v in q("SELECT id, nom FROM villas WHERE projet_id IS NULL ORDER BY nom")]
    return d

def nom_projet(d):
    nom = str(d.get("nom", "")).strip()
    if not 1 <= len(nom) <= 80: raise Erreur(400, "Donnez un nom au projet.")
    return nom

def a_projets(r): r.admin(); r.envoyer(200, [projet_json(p) for p in q("SELECT * FROM projets ORDER BY nom")])
def a_projet(r, i): r.admin(); r.envoyer(200, projet_json(projet_ou_404(i), True))

def a_projet_creer(r):
    r.admin(); n = ex("INSERT INTO projets(nom,cree) VALUES(?,?)", nom_projet(r.donnees()), int(time.time())); a_projet(r, n)

def a_projet_modifier(r, i):
    r.admin(); p = projet_ou_404(i); ex("UPDATE projets SET nom=? WHERE id=?", nom_projet(r.donnees()), p["id"]); a_projet(r, i)

def a_projet_supprimer(r, i):
    r.admin(); p = projet_ou_404(i)
    ex("UPDATE villas SET projet_id=NULL, lx=NULL, ly=NULL WHERE projet_id=?", p["id"]); ex("DELETE FROM projets WHERE id=?", p["id"])
    try: os.remove(os.path.join(PLANS, "%d.jpg" % p["id"]))
    except OSError: pass
    r.envoyer(200, {})

def a_projet_plan(r, i):
    r.admin(); p = projet_ou_404(i); data = r.corps(MAX_IMAGE)
    if data[:3] != b"\xff\xd8\xff": raise Erreur(400, "Le plan doit être une image.")
    with open(os.path.join(PLANS, ".%d.tmp" % p["id"]), "wb") as f: f.write(data)
    os.replace(os.path.join(PLANS, ".%d.tmp" % p["id"]), os.path.join(PLANS, "%d.jpg" % p["id"]))
    ex("UPDATE projets SET plan=? WHERE id=?", int(time.time()), p["id"]); a_projet(r, i)

def a_projet_villas(r, i):
    r.admin(); p = projet_ou_404(i)
    for v in r.donnees().get("ids", [])[:500]: ex("UPDATE villas SET projet_id=?, lx=NULL, ly=NULL WHERE id=?", p["id"], int(v))
    a_projet(r, i)

def a_villa_lot(r, i):
    r.admin(); v = villa_ou_404(i); d = r.donnees()
    if "projet_id" in d:
        pid = d["projet_id"]
        if pid in (None, "", 0, "0"): ex("UPDATE villas SET projet_id=NULL, lx=NULL, ly=NULL WHERE id=?", v["id"])
        else: ex("UPDATE villas SET projet_id=?, lx=NULL, ly=NULL WHERE id=?", projet_ou_404(pid)["id"], v["id"])
    if "lot" in d:
        if d["lot"] is None: ex("UPDATE villas SET lx=NULL, ly=NULL WHERE id=?", v["id"])
        else: ex("UPDATE villas SET lx=?, ly=? WHERE id=?", max(0.0, min(1.0, float(d["lot"][0]))), max(0.0, min(1.0, float(d["lot"][1]))), v["id"])
    a_villa(r, i)

def plan_projet(r, i):
    r.admin(); r.fichier(os.path.join(PLANS, "%d.jpg" % int(i)), "private, max-age=31536000, immutable")

# ------------------------------------------------------------------ administration : tableau de bord
def a_bord(r):
    r.admin(); now = int(time.time()); mois = time.strftime("%Y-%m-%d", time.localtime(now - 30 * 86400))
    un = lambda sql, *a: q1(sql, *a)["n"]
    regl = q("SELECT maj-cree d FROM reclamations WHERE statut='reglee'")
    villas = q("""SELECT v.id, v.nom, v.client, v.vu, (SELECT MAX(date) FROM visites x WHERE x.villa_id=v.id AND x.publie=1) derniere FROM villas v ORDER BY v.nom""")
    court = lambda v: {"id": v["id"], "nom": v["nom"], "client": v["client"], "vu": v["vu"], "derniere": v["derniere"]}
    r.envoyer(200, {
        "villas": len(villas), "visites": un("SELECT COUNT(*) n FROM visites WHERE publie=1"),
        "espaces": un("SELECT COUNT(*) n FROM scenes s JOIN visites v ON v.id=s.visite_id WHERE v.publie=1 AND s.pret=1"),
        "sav": {k: un("SELECT COUNT(*) n FROM reclamations WHERE statut=?", k) for k in ("recue", "encours", "reglee")},
        "confirmees": un("SELECT COUNT(*) n FROM reclamations WHERE confirme IS NOT NULL"),
        "delai": round(sum(x["d"] for x in regl) / len(regl) / 86400.0, 1) if regl else None,
        "sans_visite": [court(v) for v in villas if not v["derniere"]],
        "a_revisiter": [court(v) for v in villas if v["derniere"] and v["derniere"] < mois],
        "jamais_vu": [court(v) for v in villas if v["derniere"] and not v["vu"]],
        "absents": [court(v) for v in villas if v["derniere"] and v["vu"] and now - v["vu"] > 30 * 86400]})

N = r"(\d+)"
ROUTES = [
    ("GET", r"/", page_client), ("GET", r"/admin/?", page_admin), ("GET", r"/assets/([^/]+)", ressource),
    ("GET", r"/media/([0-9a-f]{8,40})/(\d+)/(s[0-9a-z]{1,12}_(?:hi|lo|pv)\.jpg)", media),
    ("GET", r"/media/([0-9a-f]{8,40})/plan\.jpg", media_plan), ("GET", r"/docs/" + N, document),
    ("POST", r"/api/reclamations", reclam_creer), ("GET", r"/sav/" + N + r"/(c|a)\.jpg", sav_photo),
    ("PUT", r"/api/reclamations/" + N + "/photo", reclam_photo), ("POST", r"/api/reclamations/" + N + "/confirmer", reclam_confirmer),
    ("PUT", r"/api/admin/reclamations/" + N + "/photo", a_reclamation_photo),
    ("GET", r"/api/admin/projets", a_projets), ("POST", r"/api/admin/projets", a_projet_creer),
    ("GET", r"/api/admin/projets/" + N, a_projet), ("PUT", r"/api/admin/projets/" + N, a_projet_modifier), ("DELETE", r"/api/admin/projets/" + N, a_projet_supprimer),
    ("PUT", r"/api/admin/projets/" + N + "/plan", a_projet_plan), ("POST", r"/api/admin/projets/" + N + "/villas", a_projet_villas),
    ("PUT", r"/api/admin/villas/" + N + "/lot", a_villa_lot), ("GET", r"/plans/projet/" + N + r"\.jpg", plan_projet),
    ("GET", r"/api/admin/bord", a_bord),
    ("PUT", r"/api/admin/villas/" + N + "/plan", a_plan), ("DELETE", r"/api/admin/villas/" + N + "/plan", a_plan_retirer),
    ("POST", r"/api/admin/villas/" + N + "/documents", a_document_ajouter), ("DELETE", r"/api/admin/documents/" + N, a_document_retirer),
    ("GET", r"/api/admin/reclamations", a_reclamations), ("PUT", r"/api/admin/reclamations/" + N, a_reclamation_modifier),
    ("DELETE", r"/api/admin/reclamations/" + N, a_reclamation_supprimer),
    ("POST", r"/api/acces", acces_entrer), ("GET", r"/api/acces", acces_reprendre), ("POST", r"/api/sortie", acces_sortir),
    ("GET", r"/api/admin/etat", a_etat), ("POST", r"/api/admin/premier", a_premier),
    ("POST", r"/api/admin/connexion", a_connexion), ("POST", r"/api/admin/deconnexion", a_deconnexion),
    ("GET", r"/api/admin/equipe", a_equipe), ("POST", r"/api/admin/equipe", a_equipe_ajouter), ("DELETE", r"/api/admin/equipe/" + N, a_equipe_retirer),
    ("GET", r"/api/admin/villas", a_villas), ("POST", r"/api/admin/villas", a_villa_creer),
    ("GET", r"/api/admin/villas/" + N, a_villa), ("PUT", r"/api/admin/villas/" + N, a_villa_modifier), ("DELETE", r"/api/admin/villas/" + N, a_villa_supprimer),
    ("POST", r"/api/admin/villas/" + N + "/code", a_villa_code), ("POST", r"/api/admin/villas/" + N + "/visites", a_visite_creer),
    ("GET", r"/api/admin/visites/" + N, a_visite), ("PUT", r"/api/admin/visites/" + N, a_visite_modifier), ("DELETE", r"/api/admin/visites/" + N, a_visite_supprimer),
    ("POST", r"/api/admin/visites/" + N + "/scenes", a_scene_creer),
    ("PUT", r"/api/admin/scenes/" + N + r"/image/(hi|lo|pv)", a_scene_image),
    ("PUT", r"/api/admin/scenes/" + N, a_scene_modifier), ("DELETE", r"/api/admin/scenes/" + N, a_scene_supprimer),
]

# ------------------------------------------------------------------ reprise de l'ancienne version
def importer(fiche_json, dossier_tours):
    f = json.load(open(fiche_json, encoding="utf-8"))
    code = propre(f.get("code") or "") or nouveau_code()
    if q1("SELECT 1 FROM villas WHERE code=?", code): sys.exit("Cette villa est déjà importée (code %s)." % joli(code))
    dossier = secrets.token_hex(12)
    vid = ex("INSERT INTO villas(nom,client,code,dossier,cree) VALUES(?,?,?,?,?)", f["villa"]["nom"], "", code, dossier, int(time.time()))
    for v in f["visites"]:
        n = ex("INSERT INTO visites(villa_id,date,etape,avancement,depart,publie) VALUES(?,?,?,?,?,1)", vid, v["date"], v.get("etape") or "", v.get("avancement"), v.get("depart"))
        dest = os.path.join(MEDIA, dossier, str(n)); os.makedirs(dest, exist_ok=True)
        for k, s in enumerate(v["scenes"]):
            hd = 0
            for x in ("hi", "lo", "pv"):
                src = os.path.join(dossier_tours, v["dossier"], "%s_%s.jpg" % (s["id"], x))
                if os.path.exists(src):
                    shutil.copyfile(src, os.path.join(dest, "%s_%s.jpg" % (s["id"], x))); hd = hd or (x == "hi")
            ex("INSERT INTO scenes(visite_id,sid,nom,yaw,ordre,liens,hd,pret) VALUES(?,?,?,?,?,?,?,1)", n, s["id"], s["nom"], s.get("yaw", 0), k + 1, json.dumps(s.get("liens", [])), 1 if hd else 0)
    print("Villa importée : %s   code %s" % (f["villa"]["nom"], joli(code)))

def importer_liste():
    """Cree les villas listees dans donnees/a-importer.txt (une par ligne, client facultatif apres ';')."""
    p = os.path.join(DON, "a-importer.txt")
    if not os.path.exists(p): return
    try:
        lignes = open(p, encoding="utf-8").read().splitlines()
        connus = {r["nom"].strip().lower() for r in q("SELECT nom FROM villas")}
        n = 0
        for l in lignes:
            parts = [x.strip() for x in re.split(r"[;\t]", l)]
            nom, client = parts[0][:80], (parts[1][:120] if len(parts) > 1 else "")
            if not nom or nom.lower() in connus: continue
            ex("INSERT INTO villas(nom,client,code,dossier,cree) VALUES(?,?,?,?,?)", nom, client, nouveau_code(), secrets.token_hex(12), int(time.time()))
            connus.add(nom.lower()); n += 1
        os.replace(p, os.path.join(DON, "importe-%s.txt" % time.strftime("%Y%m%d-%H%M%S")))
        print("Liste importée : %d villa(s) créée(s)." % n, flush=True)
    except Exception as e:
        sys.stderr.write("ERREUR import de la liste : %r\n" % (e,))

def importer_projet():
    """Cree un projet depuis donnees/a-importer-projet.json : {"nom":..., "plan":"fichier.jpg", "lots":{"nom de villa":[x,y]}}."""
    p = os.path.join(DON, "a-importer-projet.json")
    if not os.path.exists(p): return
    try:
        d = json.load(open(p, encoding="utf-8")); nom = str(d["nom"]).strip()[:80]
        pr = q1("SELECT * FROM projets WHERE nom=? COLLATE NOCASE", nom)
        pid = pr["id"] if pr else ex("INSERT INTO projets(nom,cree) VALUES(?,?)", nom, int(time.time()))
        src = os.path.join(DON, os.path.basename(str(d.get("plan") or "")))
        if d.get("plan") and os.path.exists(src):
            shutil.copyfile(src, os.path.join(PLANS, "%d.jpg" % pid)); ex("UPDATE projets SET plan=? WHERE id=?", int(time.time()), pid)
        n = 0
        for nv, pos in (d.get("lots") or {}).items():
            v = q1("SELECT id FROM villas WHERE nom=? COLLATE NOCASE", str(nv).strip())
            if not v: continue
            ex("UPDATE villas SET projet_id=?, lx=?, ly=? WHERE id=?", pid, max(0.0, min(1.0, float(pos[0]))), max(0.0, min(1.0, float(pos[1]))), v["id"]); n += 1
        os.replace(p, os.path.join(DON, "importe-projet-%s.json" % time.strftime("%Y%m%d-%H%M%S")))
        print("Projet importé : %s, %d villa(s) placée(s) sur le plan de masse." % (nom, n), flush=True)
    except Exception as e:
        sys.stderr.write("ERREUR import du projet : %r\n" % (e,))

def importer_visite():
    """Cree une visite depuis donnees/a-importer-visite.json : {"villa":..., "date":"AAAA-MM-JJ", "publie":true,
    "scenes":[{"nom":..., "fichier":"x1"}]} ; les images x1_lo.jpg, x1_pv.jpg (et x1_hi.jpg) sont dans donnees/depot/."""
    p = os.path.join(DON, "a-importer-visite.json")
    if not os.path.exists(p): return
    try:
        d = json.load(open(p, encoding="utf-8"))
        v = q1("SELECT * FROM villas WHERE nom=? COLLATE NOCASE", str(d["villa"]).strip())
        if not v: raise ValueError("villa inconnue : %s" % d["villa"])
        n = ex("INSERT INTO visites(villa_id,date,publie) VALUES(?,?,?)", v["id"], date_valide(d["date"]), 1 if d.get("publie") else 0)
        dest = os.path.join(MEDIA, v["dossier"], str(n)); os.makedirs(dest, exist_ok=True); premier = None; k = 0
        for sc in d.get("scenes", []):
            base = os.path.join(DON, "depot", os.path.basename(str(sc["fichier"])))
            if not (os.path.exists(base + "_lo.jpg") and os.path.exists(base + "_pv.jpg")): continue
            sid = "s" + secrets.token_hex(4); hd = os.path.exists(base + "_hi.jpg"); k += 1
            for x in ("hi", "lo", "pv"):
                if os.path.exists("%s_%s.jpg" % (base, x)): shutil.copyfile("%s_%s.jpg" % (base, x), os.path.join(dest, "%s_%s.jpg" % (sid, x)))
            ex("INSERT INTO scenes(visite_id,sid,nom,yaw,ordre,hd,pret) VALUES(?,?,?,?,?,?,1)", n, sid, str(sc.get("nom") or "Espace %d" % k)[:80], float(sc.get("yaw") or 0), k, 1 if hd else 0)
            premier = premier or sid
        ex("UPDATE visites SET depart=? WHERE id=?", premier, n)
        os.replace(p, os.path.join(DON, "importe-visite-%s.json" % time.strftime("%Y%m%d-%H%M%S")))
        print("Visite importée : %s, %d espace(s)." % (v["nom"], k), flush=True)
    except Exception as e:
        sys.stderr.write("ERREUR import de la visite : %r\n" % (e,))
        try: os.replace(p, p + ".erreur")
        except OSError: pass

def importer_tour():
    """Cree une visite complete depuis donnees/a-importer-tour.json : {"villa":..., "date":..., "publie":true,
    "scenes":[{"cle":"a","nom":..., "fichier":"x1","yaw":0,"liens":[["b",yaw,pitch]]}]} ; images dans donnees/depot/.
    La villa est creee si elle n'existe pas."""
    p = os.path.join(DON, "a-importer-tour.json")
    if not os.path.exists(p): return
    try:
        d = json.load(open(p, encoding="utf-8")); nom = str(d["villa"]).strip()[:80]
        v = q1("SELECT * FROM villas WHERE nom=? COLLATE NOCASE", nom)
        if not v:
            ex("INSERT INTO villas(nom,client,code,dossier,cree) VALUES(?,?,?,?,?)", nom, "", nouveau_code(), secrets.token_hex(12), int(time.time()))
            v = q1("SELECT * FROM villas WHERE nom=? COLLATE NOCASE", nom)
        n = ex("INSERT INTO visites(villa_id,date,publie) VALUES(?,?,?)", v["id"], date_valide(d["date"]), 1 if d.get("publie") else 0)
        dest = os.path.join(MEDIA, v["dossier"], str(n)); os.makedirs(dest, exist_ok=True); sids = {}; k = 0
        for sc in d.get("scenes", []):
            base = os.path.join(DON, "depot", os.path.basename(str(sc["fichier"])))
            if not (os.path.exists(base + "_lo.jpg") and os.path.exists(base + "_pv.jpg")): continue
            sid = "s" + secrets.token_hex(4); hd = os.path.exists(base + "_hi.jpg"); k += 1; sids[str(sc.get("cle", k))] = sid
            for x in ("hi", "lo", "pv"):
                if os.path.exists("%s_%s.jpg" % (base, x)): shutil.copyfile("%s_%s.jpg" % (base, x), os.path.join(dest, "%s_%s.jpg" % (sid, x)))
            ex("INSERT INTO scenes(visite_id,sid,nom,yaw,ordre,hd,pret) VALUES(?,?,?,?,?,?,1)", n, sid, str(sc.get("nom") or "Espace %d" % k)[:80], float(sc.get("yaw") or 0), k, 1 if hd else 0)
        for sc in d.get("scenes", []):
            sid = sids.get(str(sc.get("cle")))
            liens = [[sids[str(l[0])], round(float(l[1]), 1), round(max(-89.0, min(-3.0, float(l[2]))), 1)] for l in sc.get("liens", []) if str(l[0]) in sids]
            if sid and liens: ex("UPDATE scenes SET liens=? WHERE visite_id=? AND sid=?", json.dumps(liens), n, sid)
        depart = sids.get(str(d.get("depart"))) or (list(sids.values())[0] if sids else None)
        ex("UPDATE visites SET depart=? WHERE id=?", depart, n)
        os.replace(p, os.path.join(DON, "importe-tour-%s.json" % time.strftime("%Y%m%d-%H%M%S")))
        print("Visite importée : %s, %d espace(s). Code d'accès : %s" % (v["nom"], k, joli(v["code"])), flush=True)
    except Exception as e:
        sys.stderr.write("ERREUR import de la visite : %r\n" % (e,))
        try: os.replace(p, p + ".erreur")
        except OSError: pass

def surveiller():
    while True:
        importer_liste(); importer_projet(); importer_visite(); importer_tour(); time.sleep(3)

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="ALTARYS SAV - suivi de chantier 360°")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    p.add_argument("--hote", default="0.0.0.0")
    p.add_argument("--importer", nargs=2, metavar=("FICHE.json", "DOSSIER_TOURS"))
    a = p.parse_args()
    if a.importer: importer(*a.importer); sys.exit()
    s = ThreadingHTTPServer((a.hote, a.port), Requete); s.daemon_threads = True
    print("ALTARYS SAV en service :  http://localhost:%d   (administration : /admin)" % a.port)
    if not q1("SELECT 1 FROM admins"): print("Première mise en route : ouvrez /admin pour créer le premier compte.")
    threading.Thread(target=surveiller, daemon=True).start()
    try: s.serve_forever()
    except KeyboardInterrupt: print("\nArrêt.")
