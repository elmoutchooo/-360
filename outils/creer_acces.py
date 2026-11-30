#!/usr/bin/env python3
"""ALTARYS SAV - cree (ou met a jour) l'acces d'un client a SA villa.

Usage :  python3 outils/creer_acces.py villas/ma-villa.json  [dossier_du_site]

La fiche de la villa (JSON en clair, a garder HORS du site) est chiffree avec le
code d'acces du client, puis ecrite dans  <site>/acces/<empreinte>.json.
Sans le code, la fiche est illisible et le dossier des photos introuvable.
Si la fiche n'a pas encore de "code" ni de "base", ils sont generes et
enregistres dans la fiche.
"""
import sys, os, json, base64, hashlib, secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sans 0/O ni 1/I
N = 150000

def propre(c): return "".join(ch for ch in c.upper() if ch.isalnum())

def main():
    if len(sys.argv) < 2: sys.exit(__doc__)
    src = sys.argv[1]; site = sys.argv[2] if len(sys.argv) > 2 else "web"
    fiche = json.load(open(src, encoding="utf-8"))
    change = False
    if not fiche.get("code"):
        c = "".join(secrets.choice(ALPHABET) for _ in range(12))
        fiche["code"] = "-".join(c[i:i+4] for i in (0, 4, 8)); change = True
    if not fiche.get("base"):
        fiche["base"] = "tours/" + secrets.token_hex(12) + "/"; change = True
    if change: json.dump(fiche, open(src, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    code = propre(fiche["code"])
    public = {k: v for k, v in fiche.items() if k != "code"}
    ident = hashlib.sha256(("altarys-sav|id|" + code).encode()).hexdigest()[:32]
    sel, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    cle = hashlib.pbkdf2_hmac("sha256", code.encode(), sel, N, 32)
    data = AESGCM(cle).encrypt(iv, json.dumps(public, ensure_ascii=False, separators=(",", ":")).encode(), None)
    b = lambda x: base64.b64encode(x).decode()
    os.makedirs(os.path.join(site, "acces"), exist_ok=True)
    out = os.path.join(site, "acces", ident + ".json")
    json.dump({"n": N, "s": b(sel), "i": b(iv), "d": b(data)}, open(out, "w"))
    print("Villa   :", fiche["villa"]["nom"])
    print("Code    :", fiche["code"])
    print("Photos  :", os.path.join(site, fiche["base"]))
    print("Fichier :", out)

if __name__ == "__main__": main()
