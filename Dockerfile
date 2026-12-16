# ALTARYS SAV — un seul fichier Python, aucune dépendance.
FROM python:3.12-slim
WORKDIR /app
COPY serveur.py ./
COPY web ./web
# données du dépôt (base, photos) : copiées dans /data au premier démarrage seulement
COPY donnees ./donnees-initiales
ENV ALTARYS_DONNEES=/data PORT=8080 ALTARYS_PROXY=1 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["sh", "-c", "if [ ! -f /data/altarys.db ]; then mkdir -p /data && cp -a /app/donnees-initiales/. /data/ && echo 'Donnees initiales copiees dans /data'; fi; exec python3 serveur.py"]
