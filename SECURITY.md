# Politique de sécurité

## Token Vigie-Chiro : ne jamais le partager

ChiroTool utilise un **token d'API Vigie-Chiro** (équivalent d'un mot de passe
de votre compte). Il est stocké **chiffré** via le gestionnaire d'identifiants
de Windows (Credential Manager / DPAPI) et **n'apparaît jamais en clair** dans
les fichiers du projet ni dans les logs.

**Ne collez jamais votre token** dans une issue, une pull request, une capture
d'écran ou un fichier de log partagé. Si vous pensez l'avoir exposé,
**régénérez-le** depuis le portail Vigie-Chiro.

### Saisir le token en ligne de commande

Si vous utilisez la CLI, **évitez de mettre le token directement dans la
commande** : il resterait visible dans l'historique du shell et la liste des
processus. Utilisez la **saisie interactive masquée** :
`python vigiechiro_api.py save-token` (le token est demandé sans s'afficher
à l'écran).

Un pipe (`echo VOTRE_TOKEN | …`) ou une variable d'environnement tapée à
la main (`$env:VIGIECHIRO_TOKEN = "…"`) laissent eux aussi le token dans
l'historique du shell. La variable `VIGIECHIRO_TOKEN` reste lue si un
outil la définit sans qu'elle soit tapée.

Passer le token en argument (`save-token VOTRE_TOKEN`, ou `--token VOTRE_TOKEN`
de `vigiechiro_api.py` et de `pipeline.py`) reste possible mais
**déconseillé** : l'application affiche alors un avertissement.

### Connexion et journaux

Le token ne part qu'en HTTPS. HTTP n'est accepté que vers la machine locale
(localhost, 127.0.0.1, ::1), pour les tests. Les messages d'erreur et
`chirotool.log` ne contiennent ni le token ni les adresses de dépôt signées :
une coupure pendant l'envoi n'y laisse que le type d'erreur et le nom du
serveur. Relisez quand même un journal avant de le coller dans une issue
(contrats, numéros de carrés).

## Fichiers reçus d'un autre poste

Un registre `.db` ou un Suivi importé, et les tableurs du portail, sont
traités comme des données. Une cellule qui commence par `=` (ou `+`, `-`,
`@` dans un CSV) n'est jamais écrite comme une formule : exports, tableur
téléchargé, copie de validation, tableur annoté du nettoyage et Suivi. Un
identifiant lu sur disque (manifest, `.sync.json`, registre) ne part vers le
portail que s'il a la forme d'un identifiant Vigie-Chiro (24 caractères
hexadécimaux).

## Carte et services en ligne

L'onglet Carte télécharge ses fonds auprès d'OpenStreetMap et cherche les
communes auprès de geo.api.gouv.fr, puis de Nominatim (OpenStreetMap) sur
Entrée ou « Rechercher ». Ces services reçoivent la zone affichée et le
texte cherché. L'assistant de métadonnées leur envoie aussi les coordonnées
de vos points récents, pour afficher le nom de leur commune. Ils ne
reçoivent ni votre token, ni vos contrats, ni vos fichiers.

## Vérifier un exe

Depuis la version qui suit la 0.8.6, chaque exe construit par
`build_exe.ps1` vient d'un arbre propre. Son commit figure dans ses
propriétés (Détails, Commentaires) et dans `SHA256SUMS.txt` à côté de l'exe.
Vérification : `Get-FileHash ChiroTool.exe -Algorithm SHA256`
sous Windows, ou `sha256sum -c SHA256SUMS.txt`. L'extension Rust embarquée
vient du `rust_ext/src/lib.rs` du même commit. Les paquets embarqués ont les
versions de `requirements-build.txt` au même commit, et l'exe ne contient
aucun chemin du poste de build (`python build_checks.py --scan-exe
ChiroTool.exe` le vérifie).

## Données sensibles

Avant de partager une capture, un log ou un fichier d'exemple, masquez :

- les **noms de contrats / clients** ;
- les **numéros de sites** précis et **coordonnées GPS** des points d'écoute
  (information de conservation sensible).

## Signaler une vulnérabilité

Si vous découvrez une faille de sécurité, **n'ouvrez pas d'issue publique**.
Contactez le mainteneur en privé via son profil
[GitHub](https://github.com/kevin-guille) (ou son
[LinkedIn](https://fr.linkedin.com/in/kevin-guille-764b6a150)) en décrivant le
problème. Un correctif sera publié dès que possible.

## Bonnes pratiques utilisateur

- Gardez ChiroTool et ses dépendances à jour.
- Ne committez jamais `credentials.json`, `materiels.json`, `registry.db` ni vos
  fichiers de données : ils sont exclus par le `.gitignore`.
