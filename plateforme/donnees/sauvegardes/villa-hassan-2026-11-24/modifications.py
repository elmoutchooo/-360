# Villa Hassan : nettoyage de la visite (doublons retirés, espaces renommés, cercles posés aux portes).
# usage : python3 hassan_tour.py <chemin altarys.db> [--appliquer]
import sqlite3, json, sys

VISITE = 3
# sid -> (nouveau nom, yaw de départ, [(sid visé, yaw, pitch), ...]) ; l'ordre de ce tableau devient l'ordre de la liste « Espaces »
GARDER = [
 ("sb2a0e375", "Extérieur – Portail", 5, [("se0a0bb04", 7, -18)]),
 ("se0a0bb04", "Extérieur – Entrée", -75, [("sfca5194e", -85, -30), ("sb2a0e375", 132, -14), ("s5df9a094", 20, -13)]),
 ("s5df9a094", "Extérieur – Cour", -45, [("se0a0bb04", -138, -12), ("s67e0c5c2", -6, -9)]),
 ("sfca5194e", "RDC – Hall d’entrée", 0, [("se0a0bb04", -170, -18), ("se3bd7a59", 0, -13), ("s2f475abc", 40, -15)]),
 ("se3bd7a59", "RDC – Séjour", 0, [("sfca5194e", 172, -12), ("s5f40eae6", 11, -14), ("s2f475abc", 104, -29), ("s0d5bcd01", -47, -12)]),
 ("s5f40eae6", "RDC – Salle à manger", 45, [("se3bd7a59", -70, -16), ("s2f475abc", -125, -12), ("s2a24d96d", 20, -12), ("s92e1bcbc", 105, -14)]),
 ("s2f475abc", "RDC – Cuisine", -15, [("se3bd7a59", -103, -22), ("s5f40eae6", -61, -13), ("sfca5194e", 165, -20)]),
 ("s0d5bcd01", "RDC – Escalier", 0, [("sd272940d", 0, -45), ("s5f40eae6", -165, -13), ("se3bd7a59", -140, -10), ("s0ae62273", 103, -13)]),
 ("s0ae62273", "RDC – Couloir", 0, [("s0d5bcd01", -176, -14), ("sdc18d1a6", -2, -11), ("sd13f945d", 13, -19)]),
 ("sdc18d1a6", "RDC – Chambre 1", 30, [("s0ae62273", -137, -22), ("s53c54368", -76, -22)]),
 ("s53c54368", "RDC – Dressing 1", -80, [("sdc18d1a6", 165, -22), ("sffddda70", 27, -36)]),
 ("sffddda70", "RDC – Salle de bain 1", 20, [("s53c54368", 150, -33)]),
 ("sde6d2491", "RDC – Chambre 2", 10, [("s2a24d96d", 140, -27)]),
 ("s2a24d96d", "RDC – Dressing 2", -80, [("sde6d2491", 12, -24), ("s4b73f8c3", 52, -33), ("s5f40eae6", 124, -32)]),
 ("s4b73f8c3", "RDC – Salle de bain 2", 20, [("s2a24d96d", 170, -30)]),
 ("s511e6685", "RDC – Chambre d’enfant", 40, [("sd13f945d", -175, -22)]),
 ("sd13f945d", "RDC – Dressing 3", 60, [("s511e6685", 0, -17), ("se5841356", -27, -33), ("s0ae62273", 158, -45)]),
 ("se5841356", "RDC – Salle de bain 3", -30, [("sd13f945d", 175, -30)]),
 ("sd272940d", "Sous-sol – Escalier", -40, [("s0d5bcd01", -112, -37), ("sd76576dd", -45, -13), ("s08f04414", 136, -12)]),
 ("sd76576dd", "Sous-sol – Grand salon", -30, [("sd272940d", -170, -9), ("s67e0c5c2", 14, -9), ("sc03fb62d", -58, -11)]),
 ("sc03fb62d", "Sous-sol – Cellier", -45, [("sd76576dd", -165, -22)]),
 ("s08f04414", "Sous-sol – Couloir", -37, [("sd272940d", 142, -9), ("s973a32eb", 22, -40), ("sf69d2c45", -36, -11), ("sd5f5b3cb", -158, -28)]),
 ("s973a32eb", "Sous-sol – Spa et salle de sport", 0, [("s08f04414", -19, -12), ("s09121e2c", 163, -33)]),
 ("s09121e2c", "Sous-sol – Salle de bain", -30, [("s973a32eb", -155, -38)]),
 ("sf69d2c45", "Sous-sol – Chambre", -20, [("s08f04414", 131, -15), ("s18d908ba", 113, -17), ("sd5f5b3cb", -140, -25)]),
 ("s18d908ba", "Sous-sol – Dressing", 0, [("sb0bc659b", 3, -28), ("sf69d2c45", 178, -20)]),
 ("sb0bc659b", "Sous-sol – Salle de bain de la chambre", 0, [("s18d908ba", -172, -28)]),
 ("s67e0c5c2", "Sous-sol – Patio du salon", -85, [("sd76576dd", -85, -25), ("s5df9a094", 118, -30)]),
 ("sd5f5b3cb", "Sous-sol – Patio des chambres", 35, [("sf69d2c45", 62, -14), ("s08f04414", 118, -12), ("sf134fc3f", 0, -28)]),
 ("sf134fc3f", "Jardin – Pelouse", -70, [("sd5f5b3cb", -108, -9), ("s912d698c", -128, -6)]),
 ("s92e1bcbc", "Piscine – Terrasse", -30, [("s5f40eae6", -160, -14), ("s912d698c", 8, -8)]),
 ("s912d698c", "Piscine – Plage", -40, [("s92e1bcbc", -88, -7), ("sf134fc3f", -11, -7)]),
]
DEPART = "sb2a0e375"
# sid retiré -> raison (pour le compte rendu)
RETIRER = {
 "s2f470f5f": "Extérieur – Allée : simple passage entre l’entrée et la cour, rien de plus à voir",
 "s2e6cb596": "Extérieur – Porte d’entrée : même cour et même porte que « Cour », avec une bâche et une poubelle",
 "s968ce087": "RDC – Cuisine, rangements : deuxième vue de la cuisine, à deux mètres de la première",
 "s33f6daf4": "RDC – Chambre 1 : deuxième vue de la même chambre (gardé : la vue côté salon, plus large)",
 "s4d9032df": "RDC – Dressing 2 : deuxième vue du même dressing",
 "s2b7912e5": "RDC – Dégagement : c’est l’entrée de la chambre du sous-sol, déjà montrée",
 "s03b32077": "Sous-sol – Couloir : même endroit que « Sous-sol – Escalier »",
 "s6b755460": "Sous-sol – Grand salon : même pièce, trois vues ; une seule gardée",
 "s5cc1d292": "Sous-sol – Bureau : même pièce que le grand salon",
 "sce06dec9": "Sous-sol – Chambre 1 : même chambre que « Chambre 2 »",
 "s2fa79a52": "Sous-sol – Salle de sport : même pièce que le spa",
 "s73937b23": "Sous-sol – Patio, côté chambre : même patio que « Escalier du patio »",
 "se7a46192": "Sous-sol – Escalier du patio, vue haute : même patio que « Patio »",
 "s33f56ea4": "Jardin – Terrasse : même terrasse que « Piscine – Terrasse », avec barbecue et tricycle",
 "s7d6f9d10": "Jardin – Descente vers le sous-sol : une personne apparaît dans la photo",
 "sc21c5721": "Jardin – Accès au sous-sol : herbes folles, palette et regards au sol",
 "s6f6b4d90": "Piscine – Bassin : même bout de piscine que « Plage », avec un mur de parpaings au premier plan",
}

def verifier(db):
    ids = {s["sid"]: s for s in db.execute("SELECT * FROM scenes WHERE visite_id=?", (VISITE,))}
    gardes = [g[0] for g in GARDER]
    assert len(set(gardes)) == len(gardes), "doublon dans GARDER"
    assert not set(gardes) & set(RETIRER), "un espace est à la fois gardé et retiré"
    assert set(gardes) | set(RETIRER) == set(ids), "espaces oubliés : %s" % (set(ids) - set(gardes) - set(RETIRER) or (set(gardes) | set(RETIRER)) - set(ids))
    liens = {g[0]: g[3] for g in GARDER}
    for sid, l in liens.items():
        assert len(l) <= 8 and len({x[0] for x in l}) == len(l), sid
        for c, yaw, pitch in l: assert c in liens and c != sid and -180 <= yaw <= 180 and -89 <= pitch <= -3, (sid, c)
    vus, pile = {DEPART}, [DEPART]                     # tout doit être atteignable depuis le départ en suivant les cercles
    while pile:
        for c, _, _ in liens[pile.pop()]:
            if c not in vus: vus.add(c); pile.append(c)
    assert vus == set(gardes), "non atteignables : %s" % (set(gardes) - vus)
    sans_retour = [(a, c) for a, l in liens.items() for c, _, _ in l if a not in {x[0] for x in liens[c]}]
    return ids, sans_retour

def appliquer(db):
    ids, _ = verifier(db)
    for k, (sid, nom, yaw, liens) in enumerate(GARDER):
        db.execute("UPDATE scenes SET nom=?, yaw=?, ordre=?, liens=? WHERE visite_id=? AND sid=?",
                   (nom, float(yaw), k + 1, json.dumps([[c, float(y), float(p)] for c, y, p in liens]), VISITE, sid))
    for sid in RETIRER:
        db.execute("DELETE FROM scenes WHERE visite_id=? AND sid=?", (VISITE, sid))
        db.execute("DELETE FROM reclamations WHERE visite_id=? AND sid=?", (VISITE, sid))
    db.execute("UPDATE visites SET depart=? WHERE id=?", (DEPART, VISITE))

if __name__ == "__main__":
    db = sqlite3.connect(sys.argv[1], timeout=20); db.row_factory = sqlite3.Row
    ids, sans_retour = verifier(db)
    print("gardés : %d, retirés : %d, cercles : %d" % (len(GARDER), len(RETIRER), sum(len(g[3]) for g in GARDER)))
    print("cercles sans retour :", [(ids[a]["nom"], ids[c]["nom"]) for a, c in sans_retour] or "aucun")
    if "--appliquer" in sys.argv:
        with db: appliquer(db)
        print("appliqué :", db.execute("SELECT count(*) FROM scenes WHERE visite_id=?", (VISITE,)).fetchone()[0], "espaces ; départ", db.execute("SELECT depart FROM visites WHERE id=?", (VISITE,)).fetchone()[0])
