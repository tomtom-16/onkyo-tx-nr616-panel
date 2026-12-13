# Corrections de l’audit Onkyo

## Démarrage et réseau

Le panneau principal écoute par défaut sur `127.0.0.1:8770`. L’ampli lit les fichiers sur le serveur média, qui écoute par défaut sur le LAN au port 8765. Les lanceurs macOS et Windows configurent ces deux écoutes séparément. Si un déploiement passait déjà `--bind`, cette adresse reste aussi celle du serveur média jusqu’à ce que `--media-bind` soit renseigné.

```sh
python3 onkyo_web.py --default-host 192.168.1.34 --media ./media \
  --bind 127.0.0.1 --media-bind 0.0.0.0
```

L’adresse enregistrée depuis les réglages prime sur `--default-host`. Pour désigner explicitement un autre ampli pour un lancement, utiliser `--host`. Avec Docker ou Unraid, monter `/config` en écriture pour conserver l’adresse lors du remplacement du conteneur. Si une ancienne installation monte le fichier JSON seul, monter son répertoire à la place pour permettre le remplacement atomique.

Compose et le modèle Unraid activent explicitement l’accès au panneau depuis le LAN. Pour cette utilisation, définir `ONKYO_PANEL_PASSWORD` dans l’environnement de déploiement. Le compte est `onkyo` par défaut et peut être réglé avec `ONKYO_PANEL_USER`. Pour chiffrer les identifiants en transit, passer par un proxy HTTPS qui conserve l’en-tête `Host` public. Le port média reste indépendant de l’authentification du panneau. `ONKYO_MEDIA_ALLOW_FROM` permet de limiter les téléchargements à l’adresse de l’ampli ou à des réseaux CIDR séparés par des virgules.

La découverte valide d’abord les réponses SSDP. Si aucun Onkyo n’est identifié, elle teste le port eISCP dans le `/24` de l’interface qui mène à l’ampli configuré. Sur un autre plan d’adressage, fournir la plage IPv4 locale avec `--discovery-network`, par exemple `192.168.10.0/23`. La limite est de 1 024 adresses.

L’interface secondaire `onkyo_cast.py ui` écoute également en local par défaut. Son option `--ui-bind` configure le panneau et l’option globale `--bind` configure le serveur média.

## État de l’ampli, médiathèque et API

- La découverte et l’arrêt de la lecture dans le panneau principal utilisent `POST` avec un objet JSON. L’interface secondaire utilise aussi `POST` pour la lecture, la pause, la reprise, l’arrêt et le volume. Elle attend `{"file":"piste.flac"}` pour le cast et `{"level":24}` pour le volume.
- Le volume affiché provient d’une réponse eISCP. Un écart avec la valeur demandée apparaît dans le panneau principal. Une réponse de commande ou de cast retardée ne peut plus renseigner l’état du nouvel ampli après un changement d’hôte.
- « Dernière réponse » avance à la réception d’une trame. Les tentatives eISCP s’espacent en cas de panne. Le suivi DLNA tourne indépendamment dans le panneau principal. L’interface secondaire partage une seule connexion eISCP et un seul état entre ses onglets.
- `GET /api/state` et `GET /api/status` servent l’état de leurs panneaux respectifs. Les intégrations qui lisaient leur champ `files` doivent le remplacer par `GET /api/files`, qui renvoie un tableau de chemins. Cette route met la liste en cache pendant 10 secondes et fournit un `ETag`. Les onglets limitent les rafraîchissements en arrière-plan et les requêtes simultanées.
- Le serveur média sert les fichiers audio. Il prend en charge les plages d’octets simples, y compris les suffixes, et envoie le fichier entier pour une unité inconnue ou une demande de plages multiples.

## Vérification

```sh
python3 -B -m unittest discover -s tests -v
```

La CI exécute aussi les scripts JavaScript localisés et vérifie les requêtes émises par les boutons. Les tests simulent les réponses de l’ampli et les échanges HTTP. Pour valider une installation sur matériel réel, vérifier la découverte avec d’autres appareils SSDP présents, le cast d’un fichier local suivi de l’arrêt, le volume, la veille réseau et la conservation de l’adresse après redémarrage.
