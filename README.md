# ALTARYS SAV — suivi de chantier en visite 360°

Espace client (visite 360° de la villa, demandes SAV) et administration, dans un seul serveur Python sans dépendance.

> **Repo privé.** `donnees/altarys.db` contient les codes d'accès des clients en clair, et `donnees/media/` les photos des villas.

## Contenu

```
serveur.py     le serveur (Python 3.9 ou plus, rien à installer)
web/           index.html (clients), admin.html (administration), assets/ (logo)
donnees/       la base (altarys.db), les photos (media/), les plans de projets (projets/) — À SAUVEGARDER
Dockerfile     pour la mise en ligne
```

## Lancer en local

```sh
python3 serveur.py              # http://localhost:8080   (autre port : --port 8000)
```

- Clients : `http://localhost:8080/` avec le code de la villa
- Administration : `http://localhost:8080/admin`

## Mettre en ligne

Le serveur a besoin d'un **disque permanent** : les demandes SAV, les photos ajoutées et les comptes sont écrits dans `donnees/`.
Un hébergement sans disque permanent perd tout à chaque redéploiement.

### Avec Docker (Render, Railway, Fly.io, un VPS…)

```sh
docker build -t altarys-sav .
docker run -d --name altarys -p 8080:8080 -v altarys-data:/data altarys-sav
```

- Monter un volume sur **`/data`**. Au premier démarrage, la base et les photos du dépôt y sont copiées ; ensuite le volume est la référence (un nouveau déploiement ne l'écrase pas).
- Le port est lu dans `PORT` (8080 par défaut).
- Render : *New → Web Service → Docker*, ajouter un *Disk* monté sur `/data`.
- Fly.io : `fly launch`, puis `fly volumes create data` et `[mounts] source="data" destination="/data"`.

### Adresse en ligne : sav.altaryslittlemountain.com

`render.yaml` décrit le service Render (Docker, disque `/data`, domaine `sav.altaryslittlemountain.com`).

1. Render : *New → Blueprint*, choisir ce repo : le service `altarys-sav` est créé avec son disque.
2. Namecheap : *Domain List → altaryslittlemountain.com → Manage → Advanced DNS → Add new record* :
   `CNAME Record` · Host `sav` · Value `altarys-sav.onrender.com` (l'adresse `.onrender.com` affichée par Render) · TTL Automatic.
3. Render : *Settings → Custom Domains* → *Verify*. Le certificat HTTPS est fourni automatiquement.

### Sur un VPS sans Docker

```sh
git clone <ce repo> /opt/altarys && cd /opt/altarys
ALTARYS_PROXY=1 python3 serveur.py --port 8080
```

puis HTTPS avec Caddy (`/etc/caddy/Caddyfile`) :

```
sav.altaryslittlemountain.com {
    reverse_proxy 127.0.0.1:8080
}
```

### Variables

| Variable | Rôle |
|---|---|
| `PORT` | port d'écoute (8080) |
| `ALTARYS_DONNEES` | dossier des données (`./donnees`, `/data` dans Docker) |
| `ALTARYS_PROXY=1` | **uniquement derrière un proxy HTTPS** : l'adresse du visiteur est lue dans `X-Forwarded-For` (blocage après 8 codes faux, par visiteur et non pour tout le monde). Déjà activé dans le Dockerfile. |

HTTPS est obligatoire en ligne : sans lui, codes et mots de passe circulent en clair. Le proxy doit transmettre `X-Forwarded-Proto` (Caddy, nginx, Render et Fly le font).

## Utilisation

1. Villas > Nouvelle villa : le code d'accès du client est généré aussitôt.
2. Dans la villa > Nouvelle visite : choisir la date.
3. Déposer les photos 360° (JPEG de la caméra). Le navigateur prépare les tailles web et retire le GPS.
4. Nommer les espaces, choisir celui de départ.
5. Relier les espaces : cliquer au sol dans la vue 360°, choisir la destination, « Ajouter le cercle ».
6. « Publier la visite » : le client la voit. Tant qu'elle est en brouillon, il ne voit rien.
7. Envoyer le code au client (« Copier le message pour le client »).

### Fonctions

- **SAV** : le client touche un endroit dans sa visite et décrit le problème ; la demande arrive dans l'onglet « SAV » de l'administration (statuts Reçue, En cours, Réglée).
- **Points d'info** : mode « Points d'info » dans une visite, cliquer sur un élément et écrire le commentaire.
- **Plan** : image du plan dans la fiche de la villa, puis placer chaque espace sur le plan.
- **Avant / après** : donner le même nom à un espace d'une visite à l'autre et régler sa « vue d'arrivée » sur le même repère.
- Phase du chantier, avancement, documents PDF, bouton WhatsApp, dernière connexion du client.
- **Français / anglais** : écrire « Entrée | Entrance » pour qu'un texte suive la langue du client.
- **Villas en nombre** : « Importer une liste » dans Villas, ou déposer `donnees/a-importer.txt` (une villa par ligne).

## Sécurité

- Un code n'ouvre qu'une villa ; les photos ne sont servies qu'au client de cette villa ou à un administrateur.
- Huit codes faux en dix minutes bloquent l'adresse pendant dix minutes.
- « Générer un nouveau code » coupe immédiatement l'ancien.
- Mot de passe administrateur oublié : un autre membre de l'équipe retire le compte et le recrée dans « Équipe ».
