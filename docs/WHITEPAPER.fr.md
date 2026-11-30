# UniFi Talk Directory Bridge

**Livre blanc de configuration et d'exploitation**

Version de référence : v1.0.0 | 30 novembre 2026  
Projet communautaire, licence MIT | Auteur du projet : SepuLeVrai

## Résumé exécutif

UniFi Talk Directory Bridge rend accessible l'annuaire centralisé d'UniFi Talk à des téléphones SIP de générations différentes, sans modifier la console ni remplacer le serveur de téléphonie. Le bridge est auto-hébergé et fonctionne en lecture seule. Il s'adresse aux administrateurs de petites infrastructures, laboratoires, réseaux domestiques avancés et parcs de terminaux hérités.

Le déploiement standard est un seul projet Docker Compose composé de quatre services. La gestion quotidienne des contacts, de la synchronisation, des équipements Polycom et des identifiants s'effectue depuis une interface Web locale. Un cinquième service LDAP reste optionnel.

Ce document couvre l'installation initiale, la migration d'une installation existante, la configuration des terminaux, les opérations courantes, les incidents et la recette. Il décrit la première version publique v1.0.0, pas une certification universelle. Les vérifications matérielles encore ouvertes sont détaillées au chapitre 10. Tous les noms d'hôtes, adresses et identifiants présentés sont fictifs ou réservés à la documentation. Aucun secret réel ni export de contacts n'est fourni.

## 1. Architecture et principes

```text
                       UniFi OS / Talk
                              |
                     HTTPS - lecture API
                              |
                     +-----------------+
                     | sync            |
                     +--------+--------+
                              |
                      SQLite persistant
                              |
          +-------------------+-------------------+
          |                   |                   |
       admin               polycom             gigaset
       8081                 8082                8080
       WebUI                XML / CFG           HTTP / XML
          |                   |                   |
     Administrateur      VVX / SoundPoint     Base DECT IP

                 ldap : 1389, profil optionnel
```

| Service | Rôle | Port hôte par défaut |
| --- | --- | --- |
| sync | Authentification UniFi, lecture des contacts et mise à jour du cache | Aucun |
| admin | WebUI, planification, exports, journal et secrets | 8081 |
| polycom | Annuaire local, provisioning XML/CFG Basic et Digest | 8082 |
| gigaset | Consultation et recherche inversée HTTP/XML | 8080 |
| ldap | Annuaire LDAPv3 optionnel | 1389 |

Une seule image Python est construite et partagée par les conteneurs. Les données SQLite et les fichiers privés sont stockés sur l'hôte. Le bridge ne transporte pas la voix, ne crée pas de compte SIP, ne publie pas de firmware et ne modifie aucun trunk.

Le worker utilise une session HTTPS UniFi OS et lit uniquement l'API de contacts `GET /proxy/talk/api/contacts`. L'ouverture de session est le seul POST vers la console. L'interface API est non officielle et peut évoluer. Un échec de synchronisation préserve le dernier cache valide. Une réponse vide ne remplace pas un cache peuplé par défaut ; une réponse non vide mais incomplète ne peut cependant pas être distinguée avec certitude d'une suppression légitime.

## 2. Prérequis et plan réseau

- Hôte Linux ou NAS Synology compatible Docker Engine et Compose v2 ; accès administrateur pour le déploiement initial.
- Console UniFi OS avec Talk opérationnel et compte local dédié disposant des droits Talk View Only. Créer ce compte dans UniFi OS, pas dans le bridge.
- Origine HTTPS de la console, nom résolvable dans les conteneurs et certificat vérifiable. En présence d'une CA privée, disposer de son certificat public PEM ; ne jamais copier sa clé privée.
- Réseau local de confiance, accès restreint aux ports d'annuaire et d'administration, pas de publication Internet.
- Téléphones déjà enregistrés auprès de leur système SIP. Sauvegarder la configuration et les contacts locaux avant tout changement de provisioning.

Exemple de plan logique (adresses TEST-NET fictives) :

| Élément | Exemple |
| --- | --- |
| Console | https://console.example.test |
| Adresse console | 192.0.2.10 |
| Adresse hôte Docker | 192.0.2.20 |
| WebUI | http://192.0.2.20:8081/ |
| Provisioning Polycom | http://192.0.2.20:8082/ |
| Annuaire Gigaset | http://192.0.2.20:8080/gigaset/search |

Le profil de référence de ce guide utilise HTTP sur un réseau local explicitement approuvé, sans Web Station ni reverse proxy. HTTP ne chiffre ni les contacts ni les mots de passe transmis ; limiter les flux au réseau d'administration et aux téléphones autorisés. HTTPS reste possible pour les listeners qui le supportent. Le lien sortant vers UniFi OS conserve dans tous les cas sa validation HTTPS.

## 3. Installation initiale

### 3.1 Récupérer la release

Télécharger les sources de la version choisie depuis la page Releases du projet, et les extraire dans un dossier de projet. Pour une installation CLI avec Git :

```sh
git clone --branch v1.0.0 \
  https://github.com/SepuLeVrai/unifi-talk-directory-bridge.git
cd unifi-talk-directory-bridge
cp .env.example .env
chmod 600 .env
```

Sur un NAS sans Git, télécharger l'archive Source code (tar.gz) de cette même release. Ne pas extraire par-dessus une installation existante sans sauvegarde. Les commandes suivantes supposent un shell compatible POSIX, sauf la saisie masquée de mot de passe qui utilise Bash. Pour DSM, conserver les sources, les données et les secrets dans des répertoires distincts.

### 3.2 Préparer les volumes privés

Exemple de structure, à adapter à la racine réellement choisie :

```text
bridge-private/
  data/
    directory.sqlite         # créé par le bridge
  config/
    admin/password
    talk/password
    talk/ca.pem              # uniquement si CA privée
    polycom/password
    gigaset/password         # si authentification active
    ldap/password            # si LDAP actif et authentifié
    managed/
      talk/
      polycom/
      gigaset/
      ldap/
```

Créer les répertoires avant le premier démarrage. Utiliser un UID/GID dédié non root, identique à BRIDGE_UID et BRIDGE_GID, autorisé à écrire dans data et dans les seuls répertoires de configuration administrables. Pour une installation neuve, exemple depuis une session habilitée :

```sh
PRIVATE=/path/to/bridge-private
BUID=10001
BGID=10001
umask 077
mkdir -p "$PRIVATE/data" "$PRIVATE/config"
for service in admin talk polycom gigaset ldap; do
  mkdir -p "$PRIVATE/config/$service"
done
for service in talk polycom gigaset ldap; do
  mkdir -p "$PRIVATE/config/managed/$service"
done
chown -R "$BUID:$BGID" "$PRIVATE"
find "$PRIVATE" -type d -exec chmod 700 {} +
```

Ne pas appliquer ce changement récursif à un répertoire partagé ou à une installation déjà existante. Sur DSM, contrôler les ACL et les permissions effectives, sans exécuter les services en root.

### 3.3 Initialiser les secrets

Uniquement pour une installation neuve, créer des fichiers distincts. Ne jamais écraser des mots de passe existants. Les commandes génèrent des valeurs aléatoires sans les afficher :

```sh
umask 077
(
  set -eu
  set -C
  openssl rand -hex 16 > "$PRIVATE/config/admin/password"
  openssl rand -hex 15 > "$PRIVATE/config/polycom/password"
  openssl rand -hex 15 > "$PRIVATE/config/gigaset/password"
  openssl rand -hex 15 > "$PRIVATE/config/ldap/password"
)
```

Le mot de passe du compte Talk est celui créé sur la console. Avec Bash, saisir ce mot de passe sans le placer dans l'historique de commandes :

```bash
read -r -s -p "Talk password: " TALK_SECRET
printf '\n'
if [ -n "$TALK_SECRET" ]; then
  (umask 077; set -C; printf '%s' "$TALK_SECRET" \
    > "$PRIVATE/config/talk/password")
fi
unset TALK_SECRET
```

Copier éventuellement le certificat public de la CA dans config/talk/ca.pem. Donner aux fichiers les propriétaires et permissions requis (0600 pour les mots de passe) :

```sh
chown -R "$BUID:$BGID" "$PRIVATE/config"
find "$PRIVATE/config" -type f -exec chmod 600 {} +
```

Les secrets générés doivent rester accessibles seulement à l'administrateur autorisé. Le mot de passe Polycom est volontairement limité à 30 caractères hexadécimaux. Un SoundPoint IP450 a effectivement tronqué un mot de passe de 32 caractères à 31 ; le choix de 30 caractères a résolu le problème sans relâcher la validation serveur.

### 3.4 Configurer .env

Le fichier .env reste privé et n'est pas ajouté à Git. Remplacer les chemins et adresses d'exemple par les valeurs réelles. Exemple de profil local avec gestion des secrets activée :

```dotenv
BRIDGE_DATA_DIR=/path/to/bridge-private/data
BRIDGE_CONFIG_DIR=/path/to/bridge-private/config
BRIDGE_UID=10001
BRIDGE_GID=10001
TALK_URL=https://console.example.test
TALK_USERNAME=directory-service
TALK_CA_FILE=/run/config/ca.pem
DIRECTORY_REGION=FR

ADMIN_BIND_ADDRESS=192.0.2.20
ADMIN_HOST_PORT=8081
ADMIN_USERNAME=admin
ADMIN_ALLOW_PLAINTEXT=1
POLYCOM_BIND_ADDRESS=192.0.2.20
POLYCOM_HOST_PORT=8082
POLYCOM_USERNAME=polycom
POLYCOM_ALLOW_PLAINTEXT=1
GIGASET_BIND_ADDRESS=192.0.2.20
GIGASET_HOST_PORT=8080
GIGASET_USERNAME=reader
GIGASET_AUTH_REQUIRED=1
GIGASET_ALLOW_PLAINTEXT=1

ADMIN_PASSWORD_CHANGE=1
ADMIN_CONFIG_MODE=rw
ADMIN_SECRET_REVEAL=1
MANAGED_SECRETS=1
MANAGED_CONFIG_MODE=rw
LDAP_HEALTH_HOST=
```

Si la console utilise un certificat reconnu par le système, laisser TALK_CA_FILE vide. DIRECTORY_REGION correspond au pays de numérotation, pas à la langue de l'interface. Pour une base Gigaset ne supportant pas correctement l'authentification, GIGASET_AUTH_REQUIRED=0 active l'accès anonyme ; n'utiliser cette option que si le filtrage réseau limite réellement les lecteurs. Les quatre services sont actifs par défaut. Ne pas définir COMPOSE_PROFILES=ldap sauf besoin LDAP.

### 3.5 Résolution du nom de la console

Tester la résolution depuis sync et admin. Si le réseau utilise un nom non résolu par DNS (par exemple une résolution locale spécifique), ajouter les paramètres suivants au Compose actif, dans les sections services correspondantes. Les valeurs sont fictives :

```yaml
services:
  sync:
    extra_hosts:
      - "console.example.test:192.0.2.10"
  admin:
    extra_hosts:
      - "console.example.test:192.0.2.10"
```

Ce fragment complète le fichier Compose fourni, il ne le remplace pas. Conserver cette personnalisation dans un fichier local ou dans un override effectivement chargé par le gestionnaire de projets. Ne pas remplacer le nom HTTPS par une adresse IP qui ne correspondrait pas au certificat. La résolution doit fonctionner dans les deux conteneurs.

### 3.6 Construire et démarrer

Depuis le dossier source contenant compose.yaml et .env :

```sh
PROJECT=unifi-talk-directory-bridge
docker compose -p "$PROJECT" config --quiet
docker compose -p "$PROJECT" build sync
```

Si la gestion des secrets est activée, importer une fois les fichiers de démarrage avant de lancer les services, afin que les mots de passe soient également consultables depuis l'interface :

```sh
CONFIG="$PRIVATE/config"
docker compose -p "$PROJECT" run --rm --no-deps \
  -v "$CONFIG:/run/legacy:ro" \
  admin python -m bridge.import_secrets
```

L'import valide les candidats avant écriture, n'écrase aucun secret déjà géré et ne les affiche pas. Un ancien secret incompatible est refusé. Ne jamais contourner la validation par troncature. Le conteneur temporaire est supprimé automatiquement.

Choisir ensuite une seule des deux méthodes : lancement CLI ou Projet DSM.

```sh
docker compose -p "$PROJECT" up -d --no-build
docker compose -p "$PROJECT" ps
```

Dans Synology Container Manager, utiliser Projet > Créer, nom unifi-talk-directory-bridge, dossier contenant le Compose actif et son .env, source fichier Compose existant (selon version DSM, docker-compose.yml peut être requis). Renommer compose.yaml si nécessaire, ne pas maintenir deux copies divergentes. Désactiver Web Station et le portail Web. Démarrer le projet depuis DSM si l'objectif est de le gérer nativement depuis cette interface. Ne pas démarrer en parallèle un deuxième projet utilisant les mêmes ports.

Attendre quatre services healthy. Une vérification Docker healthy n'est pas une preuve de réussite de l'authentification UniFi. Ouvrir la WebUI, utiliser le mot de passe admin initial puis Synchronization > Synchronize now. Vérifier le succès dans Activity et la présence des contacts attendus.

## 4. Configuration et exploitation WebUI

| Menu | Usage |
| --- | --- |
| Dashboard | État du cache, dernière synchronisation et état TCP des adaptateurs |
| Contacts | Recherche locale, consultation et export VCF |
| Synchronization | Déclenchement manuel, calendrier, intervalle ou mode manuel |
| Directory clients | Clients observés, alias locaux, historique |
| Polycom provisioning | Registre MAC, profils, capacité, formats de numéros |
| Activity | Journal filtrable et actualisation automatique |
| Secrets Management | Gestion et consultation contrôlée des identifiants |
| Settings / About | Paramètres généraux et informations projet |

### 4.1 Compte de service UniFi Talk

Dans Secrets Management, saisir l'origine HTTPS et le compte local dédié. Si une CA privée est nécessaire, utiliser le certificat public PEM. Le bouton Test connection vérifie la connexion et la structure des contacts sans modifier SQLite ni enregistrer les nouveaux paramètres. Save configuration répète ce contrôle avant activation. En cas d'échec, l'ancienne configuration est conservée. Le worker relit les paramètres au prochain cycle. L'utilisateur doit ensuite lancer une synchronisation manuelle pour valider l'utilisation effective.

L'interface ne vérifie pas que le compte possède uniquement les droits View Only : cette restriction doit être appliquée côté UniFi OS. Modifier le secret dans le bridge ne change jamais le mot de passe du compte sur la console.

### 4.2 Génération et révélation des secrets

La WebUI permet de modifier le mot de passe admin (12 à 128 caractères), de gérer le compte Talk et les identifiants des adaptateurs. Le générateur produit 30 caractères hexadécimaux par tirage cryptographique dans le navigateur. Générer ou copier une valeur ne l'active pas : enregistrer explicitement la configuration. Après rotation Polycom ou Gigaset, mettre également à jour les terminaux concernés.

Les mots de passe existants restent masqués dans les pages ordinaires. Dans Reveal saved password, sélectionner un service, saisir de nouveau le mot de passe admin et révéler le secret. L'affichage est limité à 30 secondes et se masque au changement d'onglet ; un bouton permet de le masquer immédiatement. Cinq erreurs de réauthentification déclenchent un blocage temporaire. Le mot de passe admin lui-même n'est jamais révélé. Le presse-papiers et les outils de développement du navigateur ne sont pas effacés automatiquement.

Les paramètres gérés sont enregistrés atomiquement dans des fichiers privés par service, non chiffrés au repos, en dehors de SQLite. L'admin peut lire et écrire ces fichiers uniquement si l'option est activée. Chaque adaptateur ne reçoit que son répertoire géré en lecture seule. Aucune exposition du socket Docker n'est nécessaire.

### 4.3 Planification

Choisir le fuseau horaire IANA, les jours et les heures de synchronisation. La valeur initiale par défaut est minuit UTC chaque jour. En mode calendrier, une synchronisation manuelle ne décale pas la prochaine occurrence. En mode intervalle, le délai est mesuré depuis le dernier succès. En mode manuel, le worker attend une demande.

Il existe deux cycles indépendants : le téléchargement des contacts depuis Talk vers SQLite et le polling Polycom depuis chaque téléphone vers le bridge. Pour une mise à jour nocturne cohérente, laisser la synchronisation du cache précéder le renouvellement des annuaires des téléphones ; le polling relatif ne garantit pas une heure fixe. Gigaset lit le cache à la demande.

## 5. Polycom VVX et SoundPoint

### 5.1 Enregistrer le terminal

Sauvegarder intégralement le téléphone et ses contacts/speed dials. Dans Polycom provisioning > Add device, saisir les paramètres adaptés :

| Champ | Valeur de référence |
| --- | --- |
| MAC | Adresse MAC réelle du terminal, sans séparateurs ou normalisée |
| Name | Nom local du téléphone |
| Profile | VVX ou SoundPoint IP450/IP650 |
| Maximum directory entries | 500 au départ |
| Dial format | International (E.164), national ou brut selon le plan d'appel |
| Polling interval | 86400 secondes (24 h) |
| Enable file downloads | Activé après contrôle |
| Serve standalone master CFG | Seulement si le SIP est configuré indépendamment |

Le fichier comporte une entrée par numéro distinct, et non une entrée par personne. Des doublons de numéro sont omis selon un ordre déterministe. Une liste vide, un format non pris en charge ou un dépassement de capacité est refusé. Le VVX est plafonné à 500 ; la capacité SoundPoint configurable doit être confirmée sur le matériel.

### 5.2 Configurer le téléphone

Dans la WebUI du téléphone, rechercher Settings > Provisioning Server (libellés variables selon firmware). Exemple :

| Champ | Valeur |
| --- | --- |
| Server Type | HTTP |
| Server Address | 192.0.2.20:8082 |
| Server User | Identifiant défini dans Secrets Management |
| Server Password | Mot de passe dédié Polycom, 30 caractères recommandés |
| Boot Server / DHCP | Static, si le site ne fournit pas son propre provisioning |
| File Transmit Tries | 3 |
| Retry Wait | 1 |

Sauvegarder puis lancer une mise à jour de configuration ou un redémarrage logiciel. Ne jamais utiliser un factory reset pour ce test. Vérifier que l'enregistrement SIP reste actif.

Si le téléphone est déjà géré par un autre serveur de provisioning, ne pas le rediriger sans analyse : conserver le maître et les paramètres SIP existants, intégrer uniquement les paramètres d'annuaire et adapter CONTACTS_DIRECTORY selon le firmware. L'option standalone n'est appropriée que si l'enregistrement SIP est configuré indépendamment et préservé.

Le bridge ne sert que les fichiers autorisés pour la MAC enregistrée. Le maître standalone référence un fichier de paramètres d'annuaire et le nom de firmware standard, mais aucun binaire firmware n'est fourni.

```text
/<mac>.cfg
/<mac>-directory-settings.cfg
/<mac>-directory.xml
```

Les paramètres clés sont `dir.local.readonly=1`, `up.useDirectoryNames=1`, `prov.polling.enabled=1`, `prov.polling.mode=rel` et `prov.polling.period=86400` par défaut. Si l'annuaire LDAP n'est plus nécessaire, désactiver Corporate Directory via la WebUI ou le paramètre compatible `feature.corporateDirectory.enabled=0`, sans modifier les comptes SIP. Vérifier l'activation de l'annuaire local sur le firmware utilisé.

### 5.3 Authentification et diagnostic

Le serveur annonce Digest MD5 avec qop=auth puis Basic. Les nonces Digest sont signés, expirent après cinq minutes et font l'objet d'un contrôle de rejeu. MD5 est conservé pour la compatibilité des anciens appareils ; ni Basic ni Digest ne chiffre le contenu de l'annuaire. Réserver ce trafic aux réseaux approuvés.

Le SoundPoint IP450 sous UC 4.0.15.1047 a produit des réponses Digest correspondant exactement aux 31 premiers caractères d'un secret de 32 caractères. Le problème a disparu après remplacement par un secret de 30 caractères. Il s'agit d'une observation sur ce firmware et non d'une limite constructeur démontrée pour tous les modèles. Ne jamais accepter automatiquement les mots de passe tronqués.

### 5.4 Recette de l'annuaire

Dans Activity, un événement config/success/200 indique un fichier de configuration servi et download/success/200 indique un transfert d'annuaire réussi, avec son nombre d'entrées. Ce dernier événement ne prouve pas l'installation sur le téléphone. Contrôler physiquement l'annuaire local, rechercher un nom, lancer un appel sortant et vérifier le nom affiché lors d'un appel entrant connu.

Un soft reset valide le téléchargement au redémarrage. Pour le polling périodique, laisser le téléphone allumé durant l'intervalle configuré, sans redémarrage ni actualisation manuelle ; rechercher ensuite une nouvelle entrée download/success correspondant à sa MAC. La recherche locale d'un appelant ne génère normalement pas de requête au bridge.

## 6. Gigaset C530 IP

Le Gigaset fonctionne différemment : la base interroge le bridge à la demande, notamment lors d'un appel entrant si le nom n'est pas déjà connu localement. Aucune copie complète périodique n'est nécessaire.

Dans la WebUI de la base : Settings > Directories > Online Directory > Additional Provider (selon firmware).

| Champ | Valeur de référence |
| --- | --- |
| Provider name | UniFi Talk |
| Server address | http://192.0.2.20:8080/gigaset/search |
| Authentication name | Identifiant Gigaset ou vide en mode anonyme |
| Authentication password | Secret Gigaset ou vide en mode anonyme |
| White Pages | Activé, nom Contacts UniFi |
| Yellow Pages | Désactivé |
| Display of caller's name | Yes si la recherche inversée est souhaitée |

Enregistrer. Sélectionner le fournisseur si le firmware le demande. Vérifier que l'annuaire en ligne est disponible sur les combinés. Tester avec un numéro connu du bridge mais absent de l'annuaire local du combiné, sinon la base peut ne pas interroger le serveur.

Dans Activity, search/number/success/200 et un résultat indiquent une correspondance renvoyée à la base. Des recherches simultanées sont possibles ; leur nombre ne prouve pas à lui seul combien de combinés affichent le nom. Le C530 IP a été confirmé en mode HTTP anonyme pour la recherche inversée et l'affichage du nom. L'authentification Basic et HTTPS restent à qualifier sur ce matériel précis.

## 7. LDAP optionnel

LDAP n'est requis ni pour l'annuaire local Polycom ni pour le Gigaset HTTP/XML. Il n'est pas démarré par défaut. Pour les clients compatibles LDAPv3, activer le profil uniquement si nécessaire, configurer ses permissions et son mode de transport, puis démarrer le service dans le même projet :

```sh
docker compose -p "$PROJECT" --profile ldap up -d --no-build
```

Définir LDAP_HEALTH_HOST=ldap pour afficher son état dans l'admin. Le contexte de contacts est `ou=contacts,dc=directory,dc=example` et le DN de bind initial `cn=reader,dc=directory,dc=example`. Les identifiants peuvent être personnalisés via Secrets Management. LDAPS implicite est possible ; StartTLS, SASL et les écritures LDAP ne sont pas pris en charge. La compatibilité avancée des clients doit être validée sur chaque modèle.

## 8. Migration d'une ancienne installation et mises à jour

La migration de cinq conteneurs vers quatre n'impose ni réinitialisation de SQLite ni changement de mot de passe. Le nom de projet Docker est distinct du nom du dossier. Un nouveau projet nécessite de nouveaux conteneurs, pas une nouvelle base de données.

### 8.1 Préparer sans interruption

Identifier le nom de projet existant, les montages persistants, l'image de chaque ancien service et les personnalisations locales du Compose. Conserver l'ancien dossier et ses fichiers .env. Préparer les nouvelles sources dans un dossier séparé et vérifier que les chemins absolus data/config, UID/GID, ports, comptes, DNS et extra_hosts sont identiques aux paramètres utiles de l'ancien déploiement. Sauvegarder les images d'origine sous des tags locaux distincts si elles diffèrent. Ne jamais publier le Compose effectif contenant des paramètres privés.

Construire la nouvelle image sans arrêter les services anciens. Arrêter ensuite l'ancien projet, sauvegarder les répertoires data et config (SQLite arrêté, journaux inclus), vérifier que les archives sont lisibles et préparer les droits des répertoires managed. Conserver les anciens conteneurs arrêtés si un retour arrière immédiat est souhaité.

### 8.2 Basculer le projet

Importer les secrets avec la commande de la section 3.6. Contrôler les statuts de l'import avant de continuer. Créer le nouveau Projet DSM (ou démarrer en CLI sous un nom fixe). Ne pas activer LDAP si aucun client ne l'utilise. Vérifier les quatre conteneurs, les contacts, l'historique, les MAC, la planification, les secrets et la synchronisation manuelle avant d'effacer les anciens conteneurs.

Si la synchronisation échoue alors que les mots de passe et la CA sont identiques, vérifier la résolution du nom de la console. Un incident réel de migration provenait uniquement d'un extra_hosts perdu. Restaurer la personnalisation pour sync et admin, puis les recréer sans reconstruire l'image :

```sh
docker compose -p "$PROJECT" config --quiet
docker compose -p "$PROJECT" up -d --no-build \
  --no-deps --force-recreate sync admin
```

La commande doit utiliser le nom de projet réellement enregistré dans DSM. Ne pas lancer deux workers sur le même cache.

### 8.3 Sauvegarde et rollback

Conserver sources, .env, Compose personnalisé, image(s) et données/config. En cas d'échec, arrêter le nouveau projet avant de redémarrer les anciens conteneurs avec les images déjà présentes. Si des secrets ont été modifiés depuis la bascule, vérifier leur cohérence avec les fichiers legacy et les téléphones avant le rollback. Restaurer les données et la configuration sauvegardées uniquement si nécessaire et uniquement services arrêtés. Ne jamais utiliser down -v ni un nettoyage global des images/volumes pour une mise à jour.

Pour une nouvelle release, comparer les changements de Compose, préserver les options locales, construire l'image commune une seule fois puis recréer les services nécessaires. Une mise à jour documentaire seule ne nécessite pas de reconstruire les conteneurs.

## 9. Diagnostic et journal Activity

| Symptôme | Lecture / action |
| --- | --- |
| sync failure (upstream) | Vérifier résolution DNS, connectivité, certificat et compte Talk ; le cache reste lisible |
| gaierror | Résolution du nom de console impossible ; vérifier DNS et extra_hosts dans sync et admin |
| auth / started / 401 | Challenge HTTP normal, attendre le résultat de la requête authentifiée |
| auth / denied / 401 | Vérifier identifiant, secret, longueur SoundPoint et rotation récente |
| config / success / 200 | Fichier de configuration servi |
| download / success / 200 | Annuaire servi ; contrôler son installation sur le téléphone |
| download / failure / 404 | Vérifier MAC, activation et nom du fichier ; certains fallback globaux ne sont volontairement pas servis |
| 405 | Écriture refusée par le service lecture seule |
| 409 | Annuaire non exportable (capacité, liste vide ou format non pris en charge) |
| gigaset search / number / 200 | Recherche inverse ; vérifier le nombre de correspondances et l'affichage réel |

Exemples de commandes non destructives :

```sh
docker compose -p "$PROJECT" ps
docker compose -p "$PROJECT" exec -T sync \
  python -m bridge.sync --status
docker compose -p "$PROJECT" logs --tail=50 sync
docker compose -p "$PROJECT" exec -T sync \
  getent hosts console.example.test
docker compose -p "$PROJECT" exec -T admin \
  getent hosts console.example.test
```

L'IP source observée dans Activity peut être celle de la passerelle Docker à cause du NAT. Utiliser la MAC du provisioning pour distinguer les Polycom lorsque disponible. Le journal conserve les 1000 derniers événements ; un événement ancien peut disparaître. Il ne contient pas les valeurs des recherches ni les identifiants secrets. Ne pas communiquer de traces brutes contenant des en-têtes HTTP Authorization, des noms de contacts, des fichiers CFG privés ou des mots de passe.

## 10. Qualification et limitations connues

État de référence au 30 novembre 2026. Résultats opérateur sur une installation réelle, complétés par les tests automatisés sur données synthétiques. Ne pas assimiler une compatibilité observée à une certification générale.

| Équipement ou fonction | État |
| --- | --- |
| Synology Container Manager, 4 conteneurs | Confirmé |
| Migration des données et des secrets | Confirmé |
| Synchronisation manuelle depuis WebUI | Confirmé |
| Changement et révélation des secrets WebUI | Confirmé par l'opérateur |
| Gigaset C530 IP, recherche inverse et nom appelant | Confirmé par l'opérateur |
| VVX 500, UC 5.9.8.5760, transfert XML/CFG | Confirmé |
| SoundPoint IP450, UC 4.0.15.1047, transfert Digest XML/CFG | Confirmé |
| Polycom, provisioning après soft reset | Confirmé |
| VVX et IP450, recherche locale et identification entrante | À valider |
| Polycom, polling périodique sans intervention | À valider |
| IP650 | Profil prévu, matériel non testé |

Pour une recette de site, vérifier aussi la recherche manuelle Gigaset, les formats de numéros sur tous les trunks, les appels sortants depuis l'annuaire, les contacts multiples, l'intégrité de SIP après provisioning et le redémarrage du projet. Les CI vérifient les mécanismes logiciels ; elles ne reproduisent pas toutes les particularités des firmwares réels. La v1.0.0 est publiée avec ces vérifications explicitement ouvertes ; les éventuels correctifs seront livrés dans une version de maintenance.

## 11. Documents de référence

Les détails techniques et les mises à jour sont maintenus dans le dépôt :

- [Déploiement Docker et Synology](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/docker.md)
- [Gestion des secrets](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/secrets.md)
- [Polycom](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/polycom.md)
- [Gigaset](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/gigaset.md)
- [LDAP](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/ldap.md)
- [Qualification et limites](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/blob/v1.0.0/docs/qualification.md)
- [Releases et code source](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/releases)

Projet indépendant, non affilié à Ubiquiti, HP Poly ou Gigaset. Les marques appartiennent à leurs titulaires. Les configurations de production, contacts et secrets ne doivent jamais être publiés dans les issues GitHub.
