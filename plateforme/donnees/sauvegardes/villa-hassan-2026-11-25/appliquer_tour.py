# Villa Hassan (visite 3) : applique une visite décrite dans un fichier JSON.
#   {"depart": sid, "espaces": [[sid, nom, yaw de départ, [[sid visé, yaw, pitch], ...]], ...]}
# L'ordre de "espaces" devient l'ordre de la liste « Espaces ». Un espace retiré le 24/11 peut revenir :
# sa ligne et ses photos sont reprises de la sauvegarde du 24/11. Un espace absent du fichier est retiré
# (ses photos ne sont effacées que si la sauvegarde en a une copie identique).
# usage : python3 appliquer_tour.py <tour.json> <altarys.db> <dossier media de la visite> [--appliquer]
import sqlite3, json, sys, os, filecmp, shutil

VISITE = 3
SAUV = "/Users/original/Documents/360+/plateforme/donnees/sauvegardes/villa-hassan-2026-11-24"

def charger(f):
    t = json.load(open(f, encoding="utf-8"))
    return t["depart"], [(e[0], e[1], float(e[2]), [(l[0], float(l[1]), float(l[2])) for l in e[3]]) for e in t["espaces"]]

def verifier(depart, espaces, origine):
    sids = [e[0] for e in espaces]
    assert len(set(sids)) == len(sids), "doublon dans la liste"
    inconnus = set(sids) - set(origine)
    assert not inconnus, "sid inconnus (ni dans la base ni dans la sauvegarde) : %s" % inconnus
    assert depart in sids, "départ absent de la liste"
    liens = {e[0]: e[3] for e in espaces}
    for sid, l in liens.items():
        assert len(l) <= 8, (sid, "plus de 8 cercles")
        assert len({x[0] for x in l}) == len(l), (sid, "deux cercles vers le même espace")
        for c, yaw, pitch in l:
            assert c in liens and c != sid, (sid, c, "cible absente ou soi-même")
            assert -180 <= yaw <= 180 and -89 <= pitch <= -3, (sid, c, yaw, pitch)
    vus, pile = {depart}, [depart]                      # tout doit être atteignable depuis le départ en suivant les cercles
    while pile:
        for c, _, _ in liens[pile.pop()]:
            if c not in vus: vus.add(c); pile.append(c)
    seuls = [e[1] for e in espaces if e[0] not in vus]   # pas de cercle pour y entrer : seulement par la liste « Espaces »
    if seuls: print("  sans cercle d'entrée (accessibles par la liste) :", seuls)
    sans_retour = [(a, c) for a, l in liens.items() for c, _, _ in l if a not in {x[0] for x in liens[c]}]
    for e in espaces:                                  # deux cercles d'un même espace trop proches l'un de l'autre
        for i, a in enumerate(e[3]):
            for b in e[3][i + 1:]:
                if abs(((a[1] - b[1] + 540) % 360) - 180) < 8 and abs(a[2] - b[2]) < 6:
                    print("  attention : cercles proches dans %s : %s / %s" % (e[1], a, b))
    return sans_retour

def appliquer(db, media, depart, espaces):
    sauv = sqlite3.connect("file:%s/altarys.db?mode=ro" % SAUV, uri=True); sauv.row_factory = sqlite3.Row
    avant = {r["sid"]: dict(r) for r in sauv.execute("SELECT * FROM scenes WHERE visite_id=?", (VISITE,))}
    actuels = {r[0] for r in db.execute("SELECT sid FROM scenes WHERE visite_id=?", (VISITE,))}
    voulus = [e[0] for e in espaces]
    rendus, retires = [s for s in voulus if s not in actuels], [s for s in actuels if s not in voulus]
    for sid in rendus:                                 # photos d'abord, puis la ligne
        for q in ("lo", "pv"):
            src, dst = os.path.join(SAUV, "media-visite-3", "%s_%s.jpg" % (sid, q)), os.path.join(media, "%s_%s.jpg" % (sid, q))
            if not os.path.exists(dst): shutil.copy2(src, dst)
        a = avant[sid]
        db.execute("INSERT INTO scenes(visite_id,sid,nom,yaw,ordre,liens,hd,pret,infos,px,py) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (VISITE, sid, a["nom"], a["yaw"], a["ordre"], a["liens"], a["hd"], a["pret"], a["infos"], a["px"], a["py"]))
    for k, (sid, nom, yaw, liens) in enumerate(espaces):
        db.execute("UPDATE scenes SET nom=?, yaw=?, ordre=?, liens=? WHERE visite_id=? AND sid=?",
                   (nom, yaw, k + 1, json.dumps([[c, y, p] for c, y, p in liens]), VISITE, sid))
    for sid in retires:
        db.execute("DELETE FROM scenes WHERE visite_id=? AND sid=?", (VISITE, sid))
        db.execute("DELETE FROM reclamations WHERE visite_id=? AND sid=?", (VISITE, sid))
    db.execute("UPDATE visites SET depart=? WHERE id=?", (depart, VISITE))
    return rendus, retires

def effacer_photos(media, retires):
    gardees = []
    for sid in retires:
        for q in ("lo", "pv"):
            f, s = os.path.join(media, "%s_%s.jpg" % (sid, q)), os.path.join(SAUV, "media-visite-3", "%s_%s.jpg" % (sid, q))
            if os.path.exists(f):
                if os.path.exists(s) and filecmp.cmp(f, s, shallow=False): os.remove(f)
                else: gardees.append(f)
    return gardees

if __name__ == "__main__":
    fichier, chemin, media = sys.argv[1:4]
    depart, espaces = charger(fichier)
    db = sqlite3.connect(chemin, timeout=20); db.row_factory = sqlite3.Row
    sauv = sqlite3.connect("file:%s/altarys.db?mode=ro" % SAUV, uri=True)
    origine = {r[0] for r in sauv.execute("SELECT sid FROM scenes WHERE visite_id=?", (VISITE,))}
    noms = {e[0]: e[1] for e in espaces}
    sans_retour = verifier(depart, espaces, origine)
    print("espaces : %d, cercles : %d, départ : %s" % (len(espaces), sum(len(e[3]) for e in espaces), noms[depart]))
    print("cercles sans retour :", [(noms[a], noms[c]) for a, c in sans_retour] or "aucun")
    if "--appliquer" in sys.argv:
        with db: rendus, retires = appliquer(db, media, depart, espaces)
        gardees = effacer_photos(media, retires)
        print("remis :", [noms[s] for s in rendus] or "aucun", "| retirés :", retires or "aucun", "| photos gardées faute de copie :", gardees or "aucune")
        print("en base :", db.execute("SELECT count(*) FROM scenes WHERE visite_id=?", (VISITE,)).fetchone()[0], "espaces ; départ",
              db.execute("SELECT depart FROM visites WHERE id=?", (VISITE,)).fetchone()[0], "; intégrité", db.execute("PRAGMA integrity_check").fetchone()[0])
