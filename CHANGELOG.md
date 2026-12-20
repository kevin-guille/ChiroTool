# Changelog

Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/).
Les versions publiées suivent le SemVer du fichier `version.py` / tags GitHub.

## [0.9.0] - 2026-12-20

`version.py` = `0.9.0` (build 2026-12-20). `ChiroTool.exe` :
29927357 octets, FileVersion 0.9.0.0, SHA-256
`59781E869F6BC69511B466BD7E22F0F43DDE0B8DA40A4BA15E2FDC7A1A9396E2`
(`dist/0.9.0/ChiroTool.exe`, construit depuis `9785e1e`).

- **Logiciel externe** : aucun logiciel d'écoute ou de validation n'est
  plus nommé, ni dans l'interface (Synthèse, CSV nuits, bulles d'aide),
  ni dans le tutoriel, le README, la page et les notes de version du
  dépôt. La fonction reste : « Logiciel externe pour écouter » dans les
  Préférences, CSV par nuit, Interprétation `_Vu`. Le dossier
  `chirosurf/` des nuits garde son nom.
- **Build** : `build_exe.ps1` écrit dans `dist\<version>\` et ne vide plus
  tout `dist\`. Il affiche la taille, la FileVersion et le SHA-256. Il
  refuse un arbre avec des modifications non committées, écrit le commit
  dans les propriétés de l'exe (Commentaires) et `SHA256SUMS.txt` à côté
  de l'exe. `ChiroTool.spec` refuse une extension Rust qui ne vient pas du
  `rust_ext/src/lib.rs` actuel (`CHIROTOOL_BUILD_NO_RUST=1` : build sans
  elle). L'extension Rust passe en 0.2.2 (issue #22, constat 41) :
  `build_exe.ps1` la recompile depuis `rust_ext/src/lib.rs`. Une extension
  plus ancienne installée à part est ignorée par TE×10, qui passe en
  Python avec un avertissement dans le journal.
- **CI** : permissions en lecture seule, job Windows Python 3.13,
  `cargo test` sur `rust_ext`.

Correctifs de l'audit du 2026-12-18 :

- **Nettoyer** :
  - ne vise que le miroir TE×10 de la nuit, trouvé comme le fait le scan.
    Sans miroir, le dossier des WAV n'est nettoyé que si le tableur porte
    leurs noms : une nuit sans `Data_k` local ne perd plus ses WAV bruts ;
  - refuse une nuit dont le tableur n'a aucun contact (analyse en échec
    sur le portail malgré l'état FINI), dès la simulation ;
  - lit le tableur de la participation de la nuit, copie de validation
    comprise, jamais celui d'une participation écartée. La vérification
    relit le tableur annoté réellement produit, sur le dossier nettoyé ;
  - un WAV que le portail n'a jamais reçu n'est plus supprimé comme
    silencieux : il est gardé et compté à part (« absents du portail,
    gardés »). Cela vaut pour les tableurs téléchargés avec cette version ;
  - en lot : simulation de chaque nuit, puis aperçu chiffré (WAV supprimés
    sur WAV présents, volume, nuits refusées ou déjà nettoyées), réponse
    Non par défaut. Une nuit qui supprimerait plus de 80 % de ses WAV se
    nettoie seule, avec sa confirmation ;
  - `_stats_before_cleanup.json` n'est écrit qu'après la suppression. Une
    vérification en échec ne laisse plus la nuit « nettoyée » ;
  - la confirmation montre le dossier nettoyé et le nombre de WAV retrouvés
    dans le tableur. Les Préférences décrivent la règle réelle : une
    identification saisie n'est pas soumise au seuil, un « noise » corrigé
    en espèce est gardé.
- **Manifest** : un manifest illisible (fichier abîmé, disque USB ou
  réseau momentanément indisponible) n'est plus remplacé par un manifest
  vide. La phase s'arrête avec un message, rien n'est écrit.
- **Renommage** : un renommage qui ne change que la casse (`.WAV`, série)
  ne met plus l'unique copie du fichier en quarantaine.
- **Suivi Excel** : deux écritures simultanées ne corrompent plus le
  classeur. Le commentaire saisi est gardé, le récapitulatif s'ajoute à
  la suite. Série et micro sont relus dans Feuil2 quand la cellule est
  une formule RECHERCHEV sans valeur, et ces formules ne sont plus
  remplacées.
- **TE×10** : Python et Rust donnent les mêmes tranches, octet pour octet.
  Un WAV flottant est refusé aussi en Rust. Un WAV tronqué ou vide est
  une erreur de ce fichier, la préparation continue. Deux tranches au
  même nom : une seule est écrite, l'autre est signalée en avertissement
  de Préparer.
- **Préparer** : une expansion coupée (ChiroTool fermé, PC éteint) est
  repérée. La nuit affiche « TE×10 interrompu », l'Upload est refusé et
  Préparer reprend l'expansion ; l'Historique la montre « commencé, pas
  terminé ». Des WAV déjà en TE×10 (fréquence déjà divisée par 10) sont
  refusés, rien n'est renommé ni écrit.
- **Envoi** :
  - un Summary SM4 qui couvre plusieurs nuits est borné à la nuit de la
    méta ; le n° de série de la méta part aussi ;
  - un identifiant de carré mémorisé sans son n°, ou pour un autre n°,
    est relu sur le portail ; la recherche d'un carré ne retient que le
    protocole Point Fixe ;
  - une finalisation déjà faite (réponse 409) compte comme un succès ;
  - lot relancé : une nuit déjà envoyée sans son tableur passe en
    attente puis en téléchargement ; le bilan la compte « déjà envoyée »,
    plus « ignorée » ;
  - la hauteur de micro n'est plus pré-remplie à 2, ni dans le formulaire
    ni par Mes matériels : vide, elle n'est pas envoyée ;
  - une recherche de carré coupée (réseau, jeton expiré) n'annonce plus
    « aucun carré, créez-le » ;
  - sans heures connues, la fin par défaut vaut 06:00 pile ;
  - la reprise d'un envoi relève les fichiers déjà reçus en une requête.
- **Registre et Sync** :
  - un nouvel état du portail est écrit, un état vide n'efface rien ;
    « envoyé » seulement si le traitement est lancé ou fini ;
  - l'appariement approximatif ne relie plus deux participations à la
    même nuit ; les participations des autres protocoles (Carré,
    Routier…) sont écartées ;
  - une nuit qui porte la participation d'un fantôme reprend sa ligne ;
  - « Importer un .db » complète une nuit connue au lieu de la réécrire ;
    « Nettoyer les doublons » garde tous les champs renseignés ;
  - copie horodatée de `registry.db` dans `_chirotool/backups/` avant une
    fusion ou un dédoublonnage ;
  - une Sync impossible (jeton, réseau) s'affiche en échec. Le tableur
    d'une nuit du portail est rangé dans `_Nuits_du_portail/`, que le
    scan ignore.
- **Synthèse et Activité** : le taxon du validateur prime sur celui de
  l'observateur, puis sur Tadarida. Dans l'Activité, l'interprétation
  `_Vu` se calcule nuit par nuit, comme dans la Synthèse. « Toute la
  participation » additionne les nuits. Un `_Vu` réenregistré par Excel
  est lu, la virgule décimale est acceptée. 14 codes du portail absents
  de la liste des espèces sont classés (Barobt et Myogla ne sont plus des
  chiroptères ; Anoalp et Anosp vont aux orthoptères, Gligli aux
  micromammifères).
- **Identifications envoyées** :
  - deux taxons d'un même son sont appariés par leur code Tadarida
    (tableurs téléchargés avec cette version). Une ligne encore impossible
    à apparier n'est plus comptée dans « Envoyer tout » ni marquée en
    erreur à chaque envoi ;
  - les initiales de la copie de validation sont devinées une seule fois,
    sans le portail, ou reprises d'une copie déjà validée, puis gardées ;
    elles se lisent et se changent dans Préférences → Général (1 à 5
    lettres) ;
  - une ligne changée dans Excel après envoi apparaît « modifiée » ;
  - pendant un envoi, la saisie et la fermeture de la fenêtre sont
    refusées ; jeton expiré ou réseau coupé : le lot s'arrête et donne le
    nombre de lignes non envoyées ;
  - nuit recalculée sur le portail (contacts introuvables) : le lot
    s'arrête, rien n'est marqué envoyé, et le message dit que le portail a
    effacé les identifications de la nuit et où restent les vôtres, au lieu
    de conseiller un retéléchargement qui ne réglait rien ;
  - un code saisi est ramené à la casse du référentiel, un taxon sans
    confiance est signalé.
- **Carte** :
  - après l'ajout d'un point, le carré est relu : un ajout fait au même
    moment sur un autre poste est signalé. Un carré dont un point porte
    des habitats accepte de nouveau un point. Un carré verrouillé affiche
    un message clair ;
  - la fenêtre « Ajouter un point » ne se ferme plus pendant la création
    sur le portail ; un second clic pendant la recherche du carré ne
    déplace plus le marqueur ;
  - pendant la frappe, la recherche ne suggère que des communes
    (geo.api.gouv.fr) ; adresses et lieux-dits se cherchent avec Entrée
    ou « Rechercher ».
- **Sécurité** :
  - un texte qui commence par `=` (registre `.db` ou Suivi importé,
    portail) n'est plus écrit comme une formule, ni dans les exports, ni
    dans la copie de validation, le tableur annoté du nettoyage ou le
    Suivi ;
  - un identifiant lu sur disque qui n'a pas la forme d'un identifiant
    du portail est refusé avant toute requête ;
  - `http://` n'est accepté que vers la machine locale ;
  - une coupure pendant l'envoi ne recopie plus l'adresse S3 signée dans
    les messages ni dans `chirotool.log` ;
  - `pipeline.py --token` avertit que le jeton reste dans l'historique.
- **Interface** :
  - une fenêtre de suivi mise en arrière-plan revient devant à la fin du
    traitement, succès ou échec ; après une erreur, la liste est rescannée ;
  - fermer ChiroTool avec une vue Valider ouverte propose d'enregistrer ;
  - l'export de nuits compte parmi les traitements en cours (fermeture,
    second export, Nettoyer des mêmes nuits) ; ✎ Métadonnées est refusé
    pendant un traitement de la nuit ;
  - « Tester » le jeton hors réseau dit « portail injoignable » ; un jeton
    collé est nettoyé (guillemets, espaces) puis contrôlé (32 caractères,
    A à Z et 0 à 9) avant d'être enregistré ;
  - Mes matériels : un N° non entier ou en double est refusé, avec la
    ligne en cause ;
  - « Retirer du registre » sur une ligne liée au portail, commentée ou à
    colonne personnalisée propose d'archiver ;
  - « Ouvrir les préférences ? » depuis Valider ou CSV nuits les ouvre ;
  - l'ancien dossier `Ghosts/` n'est plus lu comme une nuit ;
  - l'étape d'expansion s'appelle « TE×10 » dans le détail d'une nuit.
- **Export de nuits** : le log Titley de la nuit part avec elle.
- **Documentation** : tutoriel, README et page alignés sur le code
  (validation, nettoyage et son aperçu en lot, reprise après fermeture,
  bandeau « Analyse terminée », mode portable, FAQ 0.7.2 et WAV déjà en
  TE×10, journal en mode portable, gain de l'extension Rust). La FAQ 0.7.2
  dit de garder le manifest d'une nuit déjà envoyée.
- **Construction de l'exe** : `build_exe.ps1` construit dans `.venv-build`
  avec les versions figées de `requirements-build.txt`, plus avec les
  paquets du poste. L'exe 0.8.6 contenait, dans l'extension Rust, le
  chemin du dossier personnel du poste de build (messages de panique des
  dépendances) : l'extension est maintenant recompilée sans ce chemin, et
  l'exe construit est relu entièrement (`build_checks.py --scan-exe`) ;
  un chemin personnel trouvé, il est supprimé. L'exe passe de 37,7 à
  29,9 Mo : les paquets du poste qu'il embarquait sans s'en servir
  (cryptography, pythonnet, brotli…) n'y sont plus ; defusedxml et lxml,
  dont openpyxl se sert pour lire et écrire les tableurs, restent. Une
  sortie redirigée (`Tee-Object`, fichier) n'arrête plus le build sur la
  progression des outils.
- **AudioMoth (issue #22)** : une tranche TE×10 d'un nom AudioMoth à
  millisecondes recevait un second bloc de 3 chiffres
  (`…_220000_000_000.wav`), refusé par le contrôle des noms. Elle garde
  maintenant un seul bloc (`…_220000_000.wav`), en Rust comme en Python ;
  la vérification de couverture suit la même règle. Le contrôle lit tous
  les noms et cite les doubles suffixes. Une nuit préparée avec une
  ancienne version et pas encore envoyée se répare en relançant Préparer :
  les tranches sont renommées si leur nom et leur taille correspondent
  exactement, sans rien écraser. Une nuit déjà envoyée garde ses noms,
  ceux du portail : Préparer s'arrête et le dit. Le scan ne prend plus un
  bloc `_NNN` pour une expansion faite quand la fréquence du WAV dit le
  contraire.
- **TE×10, deux moteurs alignés (constat 41)** : une date ou une heure
  impossible dans le nom (30 février, 25 h) est refusée avec le nom en
  cause, au lieu d'une autre date écrite par Rust. Rust lit les WAV 12 et
  20 bits octet par octet, comme Python ; au-delà de 4 octets par
  échantillon, la source est refusée.
- **Performances** (mesurées sur 40 nuits synthétiques, 160 000 WAV) :
  - Nettoyer écrit le tableur annoté en temps linéaire : 14 860 contacts,
    101 s avant, 3,5 s après. Une nuit de 3 865 WAV se nettoie en 3,4 s
    au lieu de 15 s ;
  - scan : chaque dossier d'une nuit est listé une fois, 40 nuits en
    1,1 s au lieu de 4,4 s ;
  - Activité : chaque nom de fichier est analysé une fois, 2,5 s
    devient 0,7 s par calcul sur 300 000 contacts ;
  - estimation de l'export : 6 s devient 1,5 s ; export xlsx du
    Registre : 1,5 s devient 0,45 s ;
  - récapitulatif du Nettoyage, Vérifier et CSV par nuit : plus d'appel
    disque par WAV, le gain se voit surtout sur disque USB.
- **Chemin trop long (issue #21)** : sur un dossier profond (partage
  réseau), une fois la nuit renommée, les fichiers de `Data_k` dépassaient
  259 caractères et la préparation s'arrêtait en cours de route. Préparer
  le signale maintenant avant de commencer, avec la marche à suivre ; en
  lot, la nuit est ignorée avant tout renommage. Rien ne change si Windows
  accepte les chemins longs.
- **Ligne de commande** : `pipeline.py --advance` est retiré ; l'interface
  enchaîne les phases, `pipeline.py --only PHASE` reste pour une phase.
- **Tests** : aucun test ne sort plus sur le réseau.
- **Dépôt** : les consignes internes, la spécification de conception, les
  échantillons d'utilisateurs et les notes de version 0.6.0 à 0.8.5 ne
  sont plus publiés dans le dépôt (les notes restent sur la page Releases).

## [0.8.6] - 2026-11-30

`version.py` = `0.8.6` (build 2026-11-30). `ChiroTool.exe` :
37704949 octets, FileVersion 0.8.6.0, SHA-256
`66B9BE9ED4BBD7121581B955AC6C70D38D819D959C96AD2DBD772821E9EC6208`
(`dist/0.8.6/ChiroTool.exe`, construit depuis `3d7f06a`). **Release
GitHub Latest** du 2026-11-30, tag `v0.8.6` sur `354156d`. Avant elle, builds
de test locaux, non publiés, sans tag : `0.8.6-rc.1` (2026-11-25, 37677094 octets, SHA-256
`E7499DD4A6257C562A5557DE7079790B84FFA1604839D759C2AC3D1A57D0F549`),
puis `0.8.6-rc.2` (2026-11-25, `dist/0.8.6-rc.2/ChiroTool.exe`,
37681809 octets, SHA-256
`4D52BACF78664818BFA3C6F787A0868DC84EB95030B68FBBC01C181619A074E2`),
avec le centrage « 📍 Carte » et la fiche de point compacte, puis
`0.8.6-rc.3` (2026-11-25, `dist/0.8.6-rc.3/ChiroTool.exe`, 37691167
octets, SHA-256
`2042A909FAB31F400412F1F3389D051249E2A2F2B67353F14E6623E4BDF1CC93`),
avec la section « Confort et suivi », puis `0.8.6-rc.4` (2026-11-25,
`dist/0.8.6-rc.4/ChiroTool.exe`, 37690923 octets, SHA-256
`A6A4BF0D31E193736CC746370ABDF9382B32A35FDE7DA8334DF6581481197CCA`),
avec le scan et le cache des tuiles accélérés, puis `0.8.6-rc.5`
(2026-11-25, `dist/0.8.6-rc.5/ChiroTool.exe`, 37695915 octets,
SHA-256
`E28AC57AA63153EDF5AFD6FB10D9B563C87A4442D881A53FAF7EDB363875DB7A`),
avec l'onglet Activité accéléré, puis `0.8.6-rc.6` (2026-11-25,
`dist/0.8.6-rc.6/ChiroTool.exe`, 37702227 octets, SHA-256
`1A7D032F9E3A848F783F764B1EA54527D71D268F736C094B4208DF6CBB3C8A1F`),
avec les corrections des deux dernières relectures.

### Dernier point de la carte (test terrain de la rc.6)

- Le point actif (dernier point créé ou réutilisé sur la carte) ne
  remplit plus qu'une nuit sans carré ni point. Avec un carré connu et
  sans point, il y ajoutait le point d'un autre carré.
- Valider une nuit sur un autre carré ou un autre point l'oublie : il
  ne revient plus sur les nuits suivantes pendant 7 jours.
- Bouton « Oublier le dernier point » dans les métadonnées. Il vide
  aussi le carré et le point s'ils venaient de lui.

### Confort et suivi

- **Caches dans le dossier local** : le cache des tuiles et celui des
  tableurs vont dans `%LOCALAPPDATA%\ChiroTool` (déplacés une fois depuis
  `%APPDATA%`). Le profil itinérant, souvent copié vers le serveur à
  chaque session en bureau d'études, n'a plus à transporter ces 100 à
  300 Mo. Mode portable inchangé (à côté de l'exe).
- **Cache des tableurs fiable** : une empreinte du contenu complète la
  date et la taille (un tableur remplacé par un autre de même taille et
  même date est relu) ; une base corrompue est mise de côté et recréée.
- **Sync du Registre** : une page en échec a une seconde tentative ; les
  nuits ajoutées pendant la lecture ne sont plus manquées.
- **Relecture du suivi et des doublons** :
  - une nuit nettoyée (ou analysée selon son manifest) n'est plus
    annoncée « Analyse terminée » parce que son tableur a été supprimé ;
  - les nuits les plus récentes sont vérifiées d'abord, un seul passage
    à la fois ; un jeton expiré en cours de passage fait apparaître son
    bandeau ;
  - l'annonce garde toutes les nuits à télécharger et retire celles dont
    le tableur est arrivé ; fermée, elle ne revient que pour une nouvelle
    nuit ;
  - relancer « ☁ Upload » sur une nuit déjà envoyée affiche « rien ne
    repart » au lieu de la confirmation d'envoi ;
  - « Nettoyer les doublons » n'archive plus les nuits d'un disque
    débranché (dossier de campagne absent), ne verse plus un commentaire
    sur une nuit déjà annotée, et indique l'origine du commentaire repris ;
  - fiche d'un point : la liste défile dès qu'elle dépasse la place,
    même sous 10 nuits ;
  - « 📍 Carte » : l'étoile de la nuit précédente disparaît pendant la
    recherche, un identifiant de carré périmé retrouve quand même le
    point, et mon carré n'est plus noté comme étranger au premier
    lancement ;
  - Préparer en échec affiche encore ce qui a été fait (WAV renommés).

- **Scan environ 40 fois plus rapide en moyenne** : la recherche du Summary, des
  tableurs, de `Data`/`Data_k` interrogeait le disque une fois par WAV.
  Le nom est maintenant lu d'abord, le disque ensuite. Mesuré sur un vrai
  dossier de 14 nuits (14 188 WAV, disque USB) : 1,2 à 1,5 s par nuit
  avant, 25 ms en moyenne après, 17 ms pour une nuit d'environ 1 000
  WAV (mesure indépendante : 1 065 ms puis 25 ms en moyenne ; 1 500
  nuits : moins d'une minute au lieu d'une demi-heure).
  Même correction pour la liste des WAV de Vérifier / Réparer et la
  recherche du tableur avant téléchargement.
- **Onglet Activité, ouverture** : les tableurs déjà lus sont gardés sur
  disque entre deux lancements (`observation_tables.db` dans la config de
  l'utilisateur), relus seulement s'ils ont changé. Mesuré : 252 ms par
  tableur au premier lancement, 6 ms ensuite (1 500 nuits : environ 7 min
  à chaque démarrage avant, une dizaine de secondes ensuite). Le
  rapatriement des `_Vu` ne regarde plus chaque WAV de `Data_k` (301 ms
  puis 1 ms par nuit) et ne crée plus de dossier `chirosurf/` vide.
- **Cache des tuiles** : plus de synchronisation disque à chaque tuile
  (base toujours cohérente, au pire les dernières tuiles retéléchargées
  après une coupure). Écriture 3 fois plus rapide sur disque USB.

- **Jeton vérifié à l'ouverture** : une requête légère. Jeton expiré, un
  bandeau le dit tout de suite avec un bouton « Renouveler le jeton »
  (Préférences, onglet API). Nouvelle vérification à la fermeture des
  Préférences. Sans jeton ou sans réseau, rien n'est affiché.
- **Analyse terminée** : ChiroTool ouvert, les seules nuits en cours
  d'analyse (participation connue, tableur absent) sont vérifiées une
  minute après l'ouverture puis toutes les 10 minutes, 30 au plus, une
  requête par nuit. Un bandeau annonce les analyses terminées (relancer
  « ☁ Upload » télécharge le tableur) ou en erreur (avec la cause). Une
  nuit suivie par une fenêtre ouverte est sautée ; pas de répétition.
- **Sync du Registre plus rapide** : pages lues 4 à la fois (1 500
  nuits : 4 vagues au lieu de 16 pages l'une après l'autre). Progression
  et annulation gardées.
- **Onglet Activité** : une copie « … (1).xlsx » ou « … - Copie.xlsx »
  n'est plus comptée en plus du tableur.
- **Préparer refusé** : la fenêtre n'affiche plus « rename : 0 OK » sous
  le message de refus.
- **Registre, doublons de renommage** : « Nettoyer les doublons » traite
  aussi les lignes dont le dossier a disparu après un renommage hors de
  ChiroTool (LupasRename…) ou par une version précédente. Le commentaire
  et les colonnes passent à la nuit renommée quand elle est reconnue sans
  doute (même dossier parent, même nombre de WAV, une seule candidate),
  puis la ligne est archivée, jamais supprimée.

### Nuits commencées avec la 0.8.5

- **Nuit envoyée sur un mauvais carré** : après « reprendre la méta des
  fichiers », la nuit redevient « à envoyer » (l'Upload répondait « déjà
  uploadé » et l'attente « pas encore envoyée »).
- **Nuit déjà envoyée** : l'Upload ne refait plus le contrôle méta /
  fichiers (rien ne repart) et envoie le point corrigé s'il y en a un.
- **Vérifier / Réparer** : si le portail ne liste aucun fichier, le
  diagnostic propose de reprendre l'Upload (et non de relancer l'analyse).
- **Registre** : le suivi d'un dossier renommé vaut pour les renommages
  faits par cette version. Les doublons laissés par des renommages
  antérieurs restent, à archiver à la main.
- **Retour à la 0.8.5 déconseillé** : son premier scan efface les
  commentaires et colonnes personnalisées du Registre (défaut corrigé ici).

### Carte, encore plus rapide

- **Fiche d'un point (popup)** : plus compacte. Carré dans le titre,
  contrat et coordonnées sur une ligne, total, dernière nuit et saison
  sur une ligne, une ligne par nuit. La fenêtre prend la hauteur de son
  contenu (3 nuits : 275 px au lieu de 520) ; défilement seulement
  au-delà de 10 nuits. La hauteur tient compte de l'échelle d'affichage
  de Windows (125 %…).

- **« 📍 Carte » depuis la vue session** : la carte va vraiment sur le
  point de la nuit. Avant, elle ne cherchait que dans les points déjà
  chargés : un carré d'un autre observateur, ou pas encore affiché,
  laissait la carte où elle était. Le carré de cette nuit est maintenant
  lu sur le portail (une requête, au clic) et ajouté à la carte. Point
  absent du portail : la carte se centre sur le carré et le dit. Le
  centrage attend que la carte soit affichée (il partait parfois trop
  tôt, au mauvais endroit).

- **Recherche de commune** : le service officiel geo.api.gouv.fr répond
  en quelques centièmes de seconde, contre 1 à 3 s pour Nominatim, sans
  limite d'une requête par seconde. Recherche par nom ou par code postal,
  résultat « commune · code postal · département ». Nominatim reste le
  secours (lieux-dits, panne). Suggestions après 250 ms de frappe.
- **Points du compte** : au premier lancement (rien en cache), tes points
  s'affichent dès que la liste de tes sites arrive, sans attendre
  l'historique des nuits. L'historique est lu en même temps que les
  sites, par pages de 99 lues 4 à la fois (1 500 nuits : 16 pages en
  4 vagues, au lieu de 30 pages l'une après l'autre). Les carrés des
  autres observateurs déjà connus partent dès le début.

### Lot 7 : onglet Activité

- **Activité doublée** : le tableur téléchargé et sa copie de validation
  (`…_KG.xlsx`) étaient additionnés. Un seul tableur par participation est
  lu, la copie à initiales en priorité (même règle que la validation).
  Une copie de sauvegarde dans un autre dossier n'est plus comptée deux
  fois.
- **Confiance min.** : le menu est grisé aussi avec « taxons observateur »,
  où le seuil Tadarida ne s'applique pas, et le sous-titre ne l'annonce
  plus dans ce cas.

### Lot 6 : API du portail et robustesse

- **Points refusés par le portail** : un point hors A1 à H2 ou Z1, Z2…
  (C3, Z0) est refusé dès les métadonnées. Avant, la nuit était renommée
  et expansée, puis chaque WAV était refusé à l'envoi.
- **Pas de participation en double** : la création d'une participation,
  d'un site et le lancement de Tadarida ne sont plus relancés à l'aveugle
  après un délai dépassé. ChiroTool regarde ce qui existe sur le portail
  et reprend la participation créée. La recherche se fait sur les
  participations du carré, pas sur tout l'historique du compte.
- **Reprise d'upload exacte** : la liste des WAV déjà envoyés vient de la
  route du portail prévue pour cela, avant même l'analyse. Seuls les
  fichiers manquants sont renvoyés.
- **Analyse en erreur** : la cause indiquée par le portail est affichée
  (attente et Vérifier / Réparer). L'état RETRY n'est plus relancé.
- **Compte** : le profil n'est plus lu dans une liste d'utilisateurs
  (risque de confondre deux comptes).
- **Jeton** : le tutoriel indique 14 jours de validité (et non 30).
- **Ajout de point sur la carte** : le formulaire ne propose et n'accepte
  que des points acceptés par le portail (après A1 et A2 vient B1, après
  H2 viennent Z1, Z2…). Une nuit déjà renommée avec un ancien point peut
  finir son expansion ; l'Upload s'arrête alors avant tout envoi, avec un
  message clair.
- **Création sans réponse et réseau coupé** : si la vérification sur le
  portail échoue aussi, l'Upload le dit et demande de regarder le portail
  avant de relancer, au lieu de recréer la participation. Une connexion
  refusée ou un nom introuvable (Wi-Fi coupé) sont relancés : la requête
  n'est pas partie.
- **Registre** : un dossier brut au nom générique (DATA, SD1) renommé ne
  reprend plus la ligne d'une autre nuit du même nom (même dossier
  parent, même carré, même jour et même participation exigés).

### Modifié

- **Libellés** : plus de tiret cadratin ni demi-cadratin dans les textes
  de l'application, du journal, de l'aide en ligne de commande, du
  tutoriel, du README et de la page Pages. Titres de fenêtres en
  « Préparation · nuit ». Menus « (à renseigner) », « (choisir un point
  récent) », « (national) ». Couverture « 0 à 25 % » (la valeur envoyée
  au portail ne change pas).
- **Validation et logiciel externe** : la validation Vigie-Chiro n'est
  plus décrite. Le fonctionnement interne du logiciel externe n'est plus
  détaillé. La validation contact par contact et l'envoi des
  identifications restent dans ChiroTool.
- Le PDF du tutoriel est régénéré. `docs/sitemap.xml` date la page et le
  PDF au 2026-11-25.

### Corrigé

- **Métadonnées et fichiers** (test terrain du 2026-11-23 : dossier Z5,
  méta Z4, participation créée en Z4). Préparer ne renomme plus des WAV
  déjà nommés avec un autre carré ou un autre point (même règle que le
  passage). L'Upload refuse de partir si le carré, le point ou le passage
  de la méta, ou le point gardé par le formulaire de participation,
  diffèrent des noms de `Data_k`. Un seul nom de fichier est lu. Le lot
  passe à la nuit suivante. Dans la fenêtre, un écart propose de reprendre
  la méta des fichiers : aucun fichier n'est touché, le GPS d'un autre
  point est retiré.
- **Méta et fichiers, suite de la relecture** : la méta et le point du
  formulaire de participation sont tous deux comparés aux fichiers (une
  méta Z4 passait si le formulaire disait Z5). Reprendre la méta des
  fichiers enregistre une méta complète, ce qui évite que la même
  question revienne. Si le carré change, la participation de l'ancien
  carré est écartée et signalée (elle reste sur le portail, à supprimer).
  Si seul le point change, l'Upload corrige une fois le point de la
  participation existante sur le portail (pas de PATCH à chaque reprise).
  Le carré du manifest est comparé avant d'être complété par le Suivi :
  une participation sur le bon carré n'est plus écartée à tort. Un point
  du formulaire identique à la méta n'est plus signalé deux fois.
- **Formulaire de métadonnées** : un point choisi (carte, point récent,
  dernier point créé) puis corrigé à la main n'écrit plus son carré, son
  point ni son GPS dans le manifest. Le menu des points récents n'affiche
  plus comme choisi un point qui n'est pas celui des champs. Une erreur
  n'est plus affichée deux fois.
- **Préparer** : une nuit déjà préparée n'est plus relancée et sa méta
  n'est plus réécrite. La confirmation n'annonce que ce qui sera fait.
  Enregistrer une méta différente des fichiers d'une nuit préparée
  demande confirmation.
- **N° de carré** (issue #21) : « 4 » n'est plus complété en 000004.
  Seuls 5 chiffres (département 01 à 09) prennent un zéro. Un carré qui
  commence par 00 est refusé.
- **Erreurs visibles** (issue #21) : la fenêtre de suivi affiche le texte
  de l'erreur, et non plus seulement « Terminé avec erreurs ». L'erreur
  est écrite dans `chirotool.log` avec la nuit, et la fenêtre indique où
  se trouve ce journal. Une erreur de renommage n'est plus affichée sous
  forme de liste Python.
- **Bouton Arrière-plan** : son texte suit la phase. Préparer, Nettoyer
  et l'envoi tournent sur ce PC. Seule l'attente de l'analyse parle des
  serveurs Vigie-Chiro. Recliquer sur l'action d'une nuit en arrière-plan
  rouvre sa fenêtre.
- **Lot** : un échec d'attente Tadarida ou de téléchargement en phase 2
  compte dans le bilan (la nuit sortait « OK »). La liste des nuits se
  rafraîchit à la fin du lot. Un clic sur Upload ne détruit plus la
  fenêtre d'un lot terminé. La progression de phase 2 compte des nuits,
  plus des minutes d'attente.
- **Journal de l'envoi** : les lignes « upload : n/total » des fils
  d'envoi et celles de la phase 2 du lot arrivent dans la fenêtre. Le
  téléchargement du tableur n'écrit plus une ligne illisible de retours
  chariot.
- **Fenêtre de suivi** : le fil de travail n'appelle plus l'interface,
  il passe par une file relue toutes les 100 ms. Un `TypeError` pendant
  un traitement ne relance plus ce traitement une seconde fois.
- **Fermer ChiroTool pendant un traitement** : le message nomme les
  traitements en cours, et la fermeture les arrête vraiment (le
  processus ne continue plus sans fenêtre). Les écritures restent
  atomiques, l'envoi reprend au lancement suivant.
- **Vérifier / Réparer sur une nuit seulement préparée** (test terrain du
  2026-11-23) : le bouton explique que la nuit n'est pas encore envoyée
  et renvoie vers ☁ Upload, au lieu de finir sur « ID participation
  manquant ». Les WAV ne sont plus listés tant qu'aucune participation
  n'est connue.
- **Diagnostic sans écriture** : la vérification « déjà enregistré »
  (une fiche créée puis supprimée sur le portail) ne tourne plus pendant
  le diagnostic. Lancer l'analyse reste proposé : la vérification se fait
  après confirmation, et rien n'est lancé si elle ne confirme pas.
- **Rapport de Vérifier / Réparer** : une nuit déjà analysée affiche
  « non listé, non comparée » au lieu de « Serveur : 0 fichier » et
  « 100 % (listing OK) ». Le drapeau « uploadé » d'une telle nuit n'est
  plus présenté comme une couverture vérifiée. Un tableur présent compte
  comme nuit analysée, et le drapeau « analysé » est posé quand le
  tableur est récupéré. Une lecture d'état en échec n'efface plus l'état
  portail connu dans le registre.
- **Registre : rien n'est plus effacé au scan.** Les commentaires, les
  colonnes personnalisées (facture, prix…), l'archivage, la météo et les
  champs saisis restent. Le scan ne met à jour que ce qui vient du
  disque et du manifest. « Envoyé » et « analysé » ne redescendent plus.
  L'identifiant de participation du manifest est enregistré.
- **Registre : dossier renommé.** Après Préparer, la ligne de l'ancien
  nom de dossier suit le nouveau nom, avec ses commentaires, au lieu de
  rester en doublon. Le manifest garde le nom de l'ancien dossier : la
  ligne de la nuit brute, créée au scan sans carré ni point, est
  retrouvée par ce nom. À défaut, une seule ligne de même participation
  ou de même carré, point, passage et jour ; sinon rien n'est deviné.
- **Vérifier / Réparer, portail injoignable** : quand l'état du
  traitement ne peut pas être lu, la relance de l'analyse n'est plus
  proposée. La fenêtre de diagnostic reste ouverte pendant les
  confirmations.
- **Préparer** : la fenêtre affiche le bilan (WAV renommés, tranches
  écrites). La confirmation d'un lot nomme l'action (« Préparer ») et
  non la clé interne.
- **Registre : clic droit « Modifier le commentaire »** ouvre le texte
  existant, comme le double-clic. Il ne l'efface plus.
- **Registre : import du Suivi Excel** sur une nuit déjà connue complète
  les champs vides sans rien effacer.
- **Registre : fusion de deux registres** : les colonnes personnalisées ne
  sont plus encodées deux fois (l'export xlsx plantait), une nuit
  seulement sur le portail reste marquée comme telle.
- **Registre : nettoyage des doublons** : la confirmation annonce le vrai
  nombre de fusions (elle disait 0). Deux participations différentes pour
  la même nuit ne sont plus fusionnées, elles sont signalées. Une entrée
  sans site/point/date n'est retirée que si elle est vide (ni
  participation, ni commentaire, ni colonne personnalisée, ni dossier).
  Les colonnes personnalisées des doublons sont reprises.
- **Carte : tuiles.** Une connexion réutilisée par fil au lieu d'une
  connexion neuve par tuile (mesuré : 1,4 s contre 24 ms la tuile), au
  plus 2 téléchargements simultanés vers OpenStreetMap. Les tuiles sont
  gardées sur le disque (`map_cache.db`, qui restait vide) : au 2e
  lancement, une vue déjà vue s'affiche presque sans réseau. Une tuile de
  plus de 7 jours est retéléchargée, et resservie si le réseau manque ou
  si le serveur répond une erreur (503, 429…). Une erreur passagère n'est
  pas mémorisée : la case est redemandée. Le cache est plafonné à
  20 000 tuiles.
- **Carte : points.** Les sites déjà connus s'affichent tout de suite
  (cache lié au jeton, un autre compte ne les voit pas), puis sont
  actualisés en arrière-plan sans recentrer la carte. Les carrés d'autres
  observateurs se chargent en parallèle. Un point créé apparaît sans
  recharger toute la carte. Deux actualisations rapprochées ne s'écrasent
  plus : seule la dernière compte. Un jeton expiré est annoncé comme tel, les
  points en cache restent.
- **Carte : choix d'un point.** Le filtre 5 km reste appliqué quand le
  zoom change ou que les sites arrivent. Valider un point ne fige plus
  l'interface en attendant le nom de la commune. Les boucles de
  surveillance du zoom ne s'accumulent plus.
- **Messages perdus** : cinq erreurs (ajout de point, carte, recherche de
  commune, téléchargement depuis le Registre, vérification de mise à
  jour) ne disparaissaient plus en silence. L'ajout de point ne reste
  plus bloqué sur « Création… ». Une erreur dans un clic est journalisée
  et signalée.

## [0.8.5] - 2026-10-26

`version.py` = `0.8.5` (build 2026-10-26). **Release GitHub Latest**
du 2026-10-26. Le tag `v0.8.5` pointe sur `fc44307`.
L'exe de cette release a été remplacé le 2026-10-27. Il correspond
à `331c7f6`, pas à l'arbre du tag. Un fichier 0.8.5 téléchargé
la veille n'est pas celui-ci.
Les builds locaux 0.8.3 (2026-10-18) et 0.8.4 (2026-10-22) ne sont pas
publiés. Cette version reprend leur contenu et ajoute le seuil de
confiance de l'onglet Activité et le raccourci des nuits déjà analysées
dans l'envoi groupé.
`ChiroTool.exe` : 37474903 octets, FileVersion 0.8.5.0, SHA-256
`8759593FA5C0A6FA95CEE4A67C0FC68D84B93E6570673264A73C198079EC9502`.
Elle remplace la Latest
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1).
L'exe publié précédent reste celui de la
[v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2).

### Ajouté

- **Activité** : menu « Confiance min. » (aucune, 50 %, 60 %, 70 %,
  75 %, 80 %, 90 %). Une ligne sans identification humaine est ignorée
  si sa proba Tadarida est absente ou sous le seuil. Une ligne avec
  taxon observateur ou validateur reste. Le menu est inutilisé quand
  « Identifications validées seulement » ou « Interprétation _Vu »
  est coché. La relecture d'un `_Vu` ne change pas.

### Corrigé

- **Envoi groupé** : si le portail dit la nuit TERMINE ou FINI, les WAV
  ne sont pas listés et ne sont pas renvoyés. Le tableur manquant est
  téléchargé sans attendre Tadarida. S'il est déjà dans le dossier, la
  nuit est marquée envoyée. Une lecture d'état en échec ne saute pas
  le listing. Un jeton expiré arrête toujours le lot.
- **Carte** : les tuiles OpenStreetMap partent avec le User-Agent
  ChiroTool, vers `https://tile.openstreetmap.org`. Le fond OSM ne
  s'affiche plus en « Access blocked ».

### Inchangé

- Une seule instance. Pendant un lot, la fenêtre de suivi reste ouverte
  et les autres nuits restent utilisables dans la même fenêtre.
- La pastille verte reste lue sur le dossier de la nuit.
- Une nuit que le portail marque déjà terminée n'est pas revérifiée
  fichier par fichier.

### Documentation

- Le tutoriel décrit l'exe 0.8.5. Le PDF est régénéré.
  `docs/sitemap.xml` date la page et le PDF au 2026-10-26.
  Note : [release v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5).
- Réponses postées le 2026-10-26 sur les issues #12 à #19.
  Fermées : #12, #14, #15, #16, #17, #18, #19. #13 reste ouverte.
  #16 est fermée sans relancer la nuit du 12 août 2026.

## [0.8.4] - 2026-10-22

**Non publiée.** Le tag `v0.8.4` n'est pas créé. Son contenu est livré
par la 0.8.5.

`version.py` = `0.8.4` (build 2026-10-22). **Pré-release locale**.
La 0.8.3 du 2026-10-18 n'est pas publiée. Cette version reprend
son contenu (lot, métadonnées, carte) et ajoute les trois correctifs
ci-dessous.
`ChiroTool.exe` : 37469168 octets, SHA-256
`EA70113C659FE8A5A8955BB278FFF59F3F71D18D09BC76C416F6FC010FF96A15`.
À la date de ce build, la Latest était la
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1).
L'exe publié précédent était celui de la
[v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2).

### Corrigé

- **Sync API** : le compteur des participations est rafraîchi sur le fil
  de l'interface, par paquets. Plusieurs centaines de nuits ne saturent
  plus la fenêtre. Fermer la fenêtre arrête la récupération sans écrire
  le registre. Appliquer le résultat n'a plus à retélécharger toute la liste.
- **Tableurs d'observations** : enregistrer une validation réécrit une
  seule copie `participation-<id>-observations_<initiales>.xlsx`.
  Ouvrir une copie déjà suffixée n'en empile plus une autre
  (`_AB` puis `_AB_AC`). Les chaînes déjà présentes sont retirées
  à l'enregistrement suivant, s'il existe un tableur plus simple.
  Le téléchargement d'origine et une copie à un seul suffixe restent.
- **Export vers un autre compte** : l'export copie le manifeste tel quel.
  Si ce manifeste contient déjà un identifiant de participation qui
  n'est pas éditable avec le jeton courant, l'envoi crée une
  participation sur le compte qui envoie. Un trou de réseau ou un
  jeton expiré laisse l'identifiant en place. Sans identifiant dans
  le manifeste, ce contrôle ne change rien.
- **Repris de la 0.8.3 non publiée** : lot (PassN déjà écrit, passage
  non pré-coché, journal des nuits ignorées, `Data_k` vide, jeton
  expiré, fenêtre de suivi non bloquante), heures et météo par nuit,
  points violets d'un carré créé par quelqu'un d'autre. Le détail
  reste dans la section 0.8.3 ci-dessous.

### Documentation

- Le tutoriel décrit l'exe 0.8.4 (parcours et section
  « Nouveautés v0.8.4 »). Le PDF est régénéré.
  `docs/sitemap.xml` date la page et le PDF au 2026-10-22.

## [0.8.3] - 2026-10-18

**Non publiée.** Le tag `v0.8.3` n'est pas créé. L'exe décrit ici
est le build local du 2026-10-18. Son contenu est livré par la 0.8.4.

`version.py` était `0.8.3` (build 2026-10-18). **Pré-release locale**.
`ChiroTool.exe` : 37463806 octets, SHA-256
`15AE87D81D04FF7F29116878625EF0C935E397194127E7FCA03AB4A0CBB80D33`.
La Latest reste
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)
tant que cette pré-release n'est pas promue.
Ces gardes ne sont pas dans l'exe 0.8.2 publié.

### Corrigé

- **Lot** : un WAV déjà nommé `Pass2` n'est plus réécrit `Pass1` si la
  méta dit 1. Le passage n'est plus pré-coché à 1. Un `Data_k` vide
  n'est plus un envoi réussi. Un jeton expiré arrête le lot, y compris
  les fichiers encore en file. La fenêtre de suivi ne bloque plus les
  autres nuits. Une nuit déjà dans le lot ne se relance pas.
  Les nuits cochées restent prises jusqu'à la fermeture de cette fenêtre.
  Les nuits non cochées restent utilisables. Le journal nomme chaque
  nuit ignorée. Une préparation qui laisse `Data_k` sans WAV est une
  erreur, pas un succès.

### Ajouté

- **Métadonnées** : le formulaire porte l'heure de début, l'heure de fin,
  les deux températures, le vent et la couverture. Re-deviner relit le log
  ou le Summary pour les heures et les températures. Le vent saisi reste.
  L'envoi groupé transmet ces valeurs sans ouvrir de formulaire et sans
  lister les WAV. Une heure vide n'est pas enregistrée comme 20:00.
  Deux nuits déjà renseignées restent distinctes : le lot et le correctif
  portail reprennent le carré, le point et les conditions de chaque nuit.
  Le dernier point créé ne remplit une nuit que si le carré ou le point
  manque encore, et seulement à l'ouverture du formulaire.
- **Carte** : un carré créé par quelqu'un d'autre apparaît s'il porte
  une de mes participations, ou s'il est déjà mémorisé. En choix de point,
  ces points restent cliquables dans les 5 km (violet). Les miens restent verts.

### Documentation

- Le tutoriel décrit l'exe 0.8.3 (parcours et section
  « Nouveautés v0.8.3 »). Le PDF est régénéré.
  `docs/sitemap.xml` date la page et le PDF au 2026-10-18.
  Le résumé affiché par un moteur de recherche suit quand il revient,
  pas au moment du commit.

## [0.8.2] - 2026-09-24

`version.py` = `0.8.2` (build 2026-09-24). **Pré-release** GitHub
[v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2)
(SHA-256 `5106C7F58CFE1741962454FF1EC1F218B123805328EC65002567E44BD5AB7CEB`).
La Latest reste
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)
tant que cette pré-release n'est pas promue.

### Corrigé

- **Carte depuis les métadonnées** (issue
  [#13](https://github.com/kevin-guille/ChiroTool/issues/13)) :
  « Choisir sur la carte » cherchait la carte sur la fenêtre du formulaire,
  d'où « Onglet Carte indisponible » alors que l'onglet marche. Le bouton
  remonte maintenant jusqu'à la fenêtre principale.
- **Suivi d'upload** (issue
  [#11](https://github.com/kevin-guille/ChiroTool/issues/11)) :
  fermer la fenêtre de suivi rend les clics à la fenêtre principale.
  Un batch en cours se rouvre en recliquant Upload (sur une session du
  lot, ou sur le bouton batch).
- **Vérifier / Réparer** (issue
  [#14](https://github.com/kevin-guille/ChiroTool/issues/14)) :
  si le portail dit la nuit déjà analysée, on ne compare plus les WAV
  un par un. Le tableur manquant est téléchargé. « à reprendre » veut
  dire : participation connue, tableur absent. Si plusieurs dossiers
  miroir existent, c'est le plus fourni qui compte. Tadarida n'est pas
  relancée si la nuit est déjà analysée.
- **Fermeture et historique** (issue
  [#11](https://github.com/kevin-guille/ChiroTool/issues/11)) :
  fermer ChiroTool pendant un traitement demande confirmation.
  L'onglet Historique se met à jour tout seul tant que le traitement
  tourne.
- **Activité** (issue
  [#12](https://github.com/kevin-guille/ChiroTool/issues/12)) :
  si les taxons cochés ne sont pas dans la nuit affichée, les plus
  présents de cette nuit sont cochés (le bouton Top 5 aussi).
  Le calcul de relecture du `_Vu` ne change pas. La case s'appelle
  « Interprétation _Vu ». « Identifications validées seulement » est le
  même libellé en Synthèse et en Activité.
- **CSV par nuit** : le bouton dit « Ouvrir le dossier des CSV ». Le
  dialogue et le récap d'export ne citent plus le nom du dossier.
- **Batch Préparer** (interne, SPEC §0.6) : une nuit ignorée n'est plus
  comptée dans les OK. Log Titley : pas de listing des WAV, ni dans
  l'auto-détection. L'horaire du log n'est pas remplacé par une ligne
  Suivi. Le fichier Suivi n'est ouvert qu'une fois pour tout le lot.
  Une nuit déjà renommée et déjà expansée n'est pas retraitée.
  Une erreur de lecture du manifest ou du Suivi va dans `chirotool.log`.
- **Pastille d'expansion** : un `Data_k` déjà présent compte comme
  expansion faite. Des tranches de 5 s manquantes ne la font plus
  passer en « Data_k incomplet », et ne bloquent plus Upload,
  Vérifier / Réparer ni Valider. Une nuit déjà marquée préparée
  n'est pas retraitée. S'il y a plusieurs miroirs, c'est le plus
  fourni qui compte.
- **Dossiers déjà en cours** : on remplace seulement l'exe. Manifest,
  registre (schéma inchangé), Suivi Excel, WAV et participations déjà
  créées restent. Un envoi coupé se reprend. Une nuit déjà analysée
  n'est pas relancée. L'historique en direct n'écrit pas dans le registre.

### Documentation

- Textes visibles : plus de « Méthode MNHN » comme nom de case, plus de
  nom de logiciel externe dans le message d'ouverture d'une nuit sans WAV.
- Capture de validation retirée du tutoriel (`14-validation.png`).
  À reprendre plus tard depuis l'interface réelle.

## [0.8.1] - 2026-09-19

`version.py` = `0.8.1` (build 2026-09-19). Release GitHub **Latest**
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)
(SHA-256 `14C620BC40BC1E2DB9059653B6830E5B107A1726DCF0107DB3D16BD4123B19AE`).
Cumul depuis le 10 septembre : export USB Data_k-only, participation Titley
([#8](https://github.com/kevin-guille/ChiroTool/issues/8)), retours du 16
septembre ([#9](https://github.com/kevin-guille/ChiroTool/issues/9),
[#10](https://github.com/kevin-guille/ChiroTool/issues/10)).
Issue [#11](https://github.com/kevin-guille/ChiroTool/issues/11) : réouverture
du suivi livrée ; fermeture de l'exe et historique live restent ouverts.

### Ajouté

- **Participation Titley / issue #8** : le wizard envoie le n° de série
  (`detecteur_enregistreur_serie`), le type et le micro à Vigie-Chiro.
  Un `log_*.csv` Titley dans la session préremplit les horaires
  (`Recording start` / `stop`) et les T° de la fenêtre d'enregistrement.
  `Anabat Ranger` est dans la liste des détecteurs. Le micro n'est pas
  inventé depuis le log (parc matériel, ou saisie).

### Corrigé

- **Upload unitaire / wizard vide (issue #9)** : la fenêtre « Nouvelle
  participation » s'affiche tout de suite. Le pré-remplissage (log Titley,
  Summary) tourne ensuite. Un Data_k de plusieurs milliers de WAV sur
  disque externe ne laisse plus une fenêtre noire. S'il y a un log Titley,
  les WAV ne sont plus listés ni avant le wizard (`inspect_summary_vs_wav`
  sauté) ni pour le pré-remplissage.
- **Activité (issue #10)** : les tableurs sont lus une fois et gardés en
  mémoire. Cocher « Interprétation _Vu » / chiros / taxons observateur ne relit plus le
  disque. Un `_Vu` à la racine de session ou dans `Data_k/` est pris en
  compte. Cocher « Interprétation _Vu » ne fait plus disparaître les autres carrés de la
  liste. Le premier scan ne descend plus dans les milliers de WAV.
- **Suivi d'upload** : fermer la fenêtre pendant l'envoi la met en
  arrière-plan. Recliquer Upload la rouvre. Le bouton Arrière-plan est
  disponible dès le début, pas seulement pendant l'attente Tadarida.
- **Export USB / réintégration** : un scan d'un paquet Data_k-only (ou d'une
  nuit dont les bruts Data/ ont été nettoyés) prenait le dossier `Data_k/`
  pour la session. Les Excel, le Summary et le manifest restaient invisibles,
  les pastilles restaient jaunes, et **Vérifier / Réparer** affichait
  « pas d'ID participation dans le manifest ». Le parent est maintenant la
  session ; l'ID peut aussi être relu depuis
  `participation-<id>-observations.xlsx`.
- **Pastille jaune après nettoyage** : si les bruts sont encore là, le
  contrôle Titley comparait Data_k (déjà purgé) aux WAV 384 kHz et
  reculait TE×10. La pastille restait jaune et **Préparer** ressortait,
  alors que Vérifier / Réparer disait « aucune action ». Le contrôle ne
  s'applique plus une fois `_stats_before_cleanup.json` présent.
- **T° saisies à la main** : si elles diffèrent du Summary / log Titley,
  elles sont conservées à la réouverture du wizard et envoyées (POST, ou
  PATCH si la participation existe déjà). Le cache plat du manifest est
  normalisé avant l'API (batch / reprise).
- **Vérifier / Réparer** : si la participation est déjà analysée, compare
  série / type / micro / horaires / T° au portail. Champs absents (ou T°
  forcées, ou horaires Titley) : PATCH sans relancer Tadarida. Un PATCH
  météo / matériel est **annulé** si le portail n'est pas lisible (Eve
  remplacerait tout le sous-document).
- **Reprise d'upload** : si les WAV sont déjà sur le serveur et que Tadarida
  est PLANIFIE / EN_COURS / TERMINE / FINI, on ne relance plus `compute`
  (le flag local n'était pas toujours posé). Lecture d'état en échec : pas
  de trigger.

### Tests

- Prefill Titley sans lister Data_k. Découverte `_Vu` en racine et dans
  Data_k. Cache tableurs (pas de relecture si mtime inchangé). `_Vu` en mode « Interprétation _Vu »
  vide n'est pas remplacé par l'xlsx. TE×10 Titley inchangé. Reprise
  d'upload : pas de `trigger_compute` si PLANIFIE / EN_COURS / TERMINE / FINI.
  320 tests. Fixture Titley versionnée :
  `tests/fixtures/titley_log_overnight.csv` (CI, le log terrain reste gitignoré).

### Documentation

- Release GitHub Latest [v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)
  (2026-09-19). SHA-256 `14C620BC40BC1E2DB9059653B6830E5B107A1726DCF0107DB3D16BD4123B19AE`.

## [0.8.0] - 2026-09-06

Issue [#7](https://github.com/kevin-guille/ChiroTool/issues/7) : relecture
d'un fichier `_Vu` produit dans le logiciel externe, dans la Synthèse **et** l'onglet
Activité (bandes de confiance Tadarida). Issue [#4](https://github.com/kevin-guille/ChiroTool/issues/4) :
TE×10 Titley, tout le son. Exe reconstruit le 2026-09-08 et le 2026-09-09
(version inchangée). **Publiée** GitHub le 2026-09-09 en pre-release
([v0.8.0](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.0),
SHA-256 `225FD7B1D96740724459A76DB46601FDBC26F667F9D988897023AA3E71964ED7`).
Bilan issues : SPEC §0.1 (#4) et §0.2 (#7).

### Ajouté

- **Synthèse, relecture d'un `_Vu`** (issue
  [#7](https://github.com/kevin-guille/ChiroTool/issues/7)) : case distincte
  dans 📊 Synthèse. Le fichier est produit dans le logiciel externe. Bandes de
  **confiance Tadarida** (pas le temps). Si une validation concordante
  atteint la bande qui couvre 75 % des contacts de l'espèce, toute
  l'espèce est retenue ; sinon, seulement les bandes qui contiennent un
  contact écouté. « Identifications validées seulement » reste les lignes
  écoutées. SPEC P8.
- **Activité, même relecture** (issue #7 / P8, rebuild 2026-09-09) :
  même case que la Synthèse (`iter_mnhn_contacts`). Distinct de « Validés
  humains seulement ». Sans `_Vu`, rappel dans la barre de statut.
  Ce n'est pas l'évaluation d'activité du logiciel externe.

### Corrigé

- **Activité** : un `_Vu` (nuit 1) ne fait plus disparaître les autres
  nuits du tableur. Le `_Vu` remplace **cette nuit seulement**.
- **Synthèse, relecture `_Vu`** : cases ignorées tant que le tableur n'est pas
  chargé ; colonne **Seuil _Vu** dans le tableau ; export CSV avec
  `Atteint_75` / `F75` / pool / proba illisibles ; libellé de source
  nuit par nuit en cumul ; avertissement si la source n'est pas un
  `_Vu`. Un `_Vu` illisible ou sans colonnes Vigie-Chiro
  affiche le nom du fichier et replie sur le tableur.
- **Upload code 409** : un WAV déjà enregistré n'est plus un échec. Il est
  sauté et Tadarida peut partir. Cas typique : l'envoi a créé les fiches,
  puis s'est interrompu (réseau ou saturation) avant l'analyse.
- **Vérifier / Réparer** : si le portail n'arrive pas à lister les fichiers,
  sonde les noms Data_k. Tous déjà enregistrés (code 409) : propose de
  lancer Tadarida au lieu d'un re-upload bloqué. Si l'analyse sort 0 contact,
  le son n'est probablement pas sur le serveur (nouvelle participation).
- **Afficher le bureau (Win+D)** : les fenêtres de progression / wizards
  réapparaissent en recliquant ChiroTool (plus besoin de tuer le process).
  Sous Windows, elles ont aussi une icône dans la barre des tâches.
- **TE×10 Titley / Wildlife (issue #4, rebuild 2026-09-09)** : le moteur
  Rust n'incrémentait pas l'heure des tranches de 5 s en fin de nom.
  Un WAV de 12 à 15 s ne gardait que les 5 premières secondes. Un Data_k
  tronqué n'est plus marqué « TE×10 fait » (upload grisé).

### Tests

- Bandes / F75 (graphe 102 / 71 / 78), bande F75 sautée, correction
  Eptser → MyoGT, fixture Nuit_1 de l'issue #3 (`Pippip` 184, `Pipkuh` 73).
- `_Vu` nuit 1 + xlsx nuit 2 : les deux nuits restent dans Activité.
- Upload 409 = déjà enregistré ; repair sonde titres ; restauration
  des fenêtres après Afficher le bureau.
- Activité avec « Interprétation _Vu » : totaux graphe = Synthèse (71 / 102). TE×10 Titley :
  3 dest distincts, Data_k tronqué refusé.

### Documentation

- Pre-release GitHub [v0.8.0](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.0)
  (2026-09-09). Remplacée par [v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)
  (Latest).

## [0.7.2] - 2026-09-01

Correctifs terrain après 0.7.0 / pre-release 0.7.1
([#7](https://github.com/kevin-guille/ChiroTool/issues/7)).

### Corrigé

- **Vue session** : barre d'actions sur **une ligne**, glissement horizontal
  si le panneau est trop étroit (plus rien de coupé après 📍 Carte). Dans
  **CSV nuits**, les boutons ▶ / 📈 / Synthèse passent sous le libellé,
  alignés à gauche.
- **Synthèse / nuit biologique (D12)** : une pose qui passe **minuit**
  (soir + matin) est **une** nuit. Plus de sélecteur « Nuit 1 / Nuit 2 »
  fantôme (l'ancien fallback date calendaire sans heure scindait à minuit).
  Les vraies participations multi-nuits (2 soirs) restent scindées à midi.

### Tests

- Pose 21 h → 6 h = 1 slice ; suffixe / espace dans le nom ; Titley overnight ;
  ligne sans horodatage n'invente pas une Nuit 2.

### Documentation

- SPEC D12 (règle de nuit, anti-patterns) ; tutoriel §8/§9/FAQ ; README ;
  landing ; note sur la [release v0.7.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.7.2).

## [0.7.1] - 2026-08-31

Issue [#7](https://github.com/kevin-guille/ChiroTool/issues/7)
(liaison avec le logiciel externe).

### Corrigé

- **Ouvrir le CSV** (fenêtre nuits) : le CSV est copié à côté des WAV
  (`Data_k/` sinon `Data/`) avant lancement. Un CSV isolé dans
  `chirosurf/`, sans les sons, ne s'ouvrait pas
  (*no files matched glob pattern*). S'il n'y a aucun WAV, l'ouverture
  est refusée avec un message clair (nuit déjà nettoyée).
- **`_Vu` hors ChiroTool** : reconnaissance de `Nuit1_`, `Nuit_1_` et
  `Nuit_1-` ; un `_Vu` collé dans `chirosurf/` ou écrit par le logiciel externe
  dans `Data_k/` (à côté du CSV ouvert) est listé, rapatrié vers
  `chirosurf/`, et lu par Synthèse / Activité.

### Tests

- Nommage de l'issue #3 (`Nuit_1-observations_Vu.csv`) + préfixe avant
  `participation`.
- Staging CSV → `Data_k/` ; refus sans WAV ; harvest `_Vu`.

### Documentation

- Tutoriel §8 B + FAQ issue #7 ; landing / README / SPEC / CONTRIBUTING.
- Note de pre-release sur la [release v0.7.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.7.1)
  (SHA-256 de l'exe).

## [0.7.0] - 2026-08-30

Retours issues [#4](https://github.com/kevin-guille/ChiroTool/issues/4),
[#5](https://github.com/kevin-guille/ChiroTool/issues/5),
[#6](https://github.com/kevin-guille/ChiroTool/issues/6).

### Ajouté

- **Valider** : tri au clic sur les en-têtes (asc / desc / ordre d'origine) ;
  filtre « Taxon observateur renseigné uniquement » ; filtre **Chiros
  seulement** (issue #4).
- **Vue session** : bilan `X / Y` contacts avec taxon observateur (xlsx en
  arrière-plan, cache) et nombre d'identifications déjà envoyées si sidecar.
- **Synthèse** : sélecteur de **nuit biologique** (indépendant du logiciel externe) ;
  `_Vu` lu s'il existe ; cumul multi-nuits sans classes d'activité
  (contacts/nuit).
- **CSV nuits** : ouverture du CSV brut dans le logiciel externe et du `_Vu`
  depuis la liste des nuits et depuis Valider (issue #4.8).
  **Optionnel** : préparer l'ouverture dans le logiciel externe, pas une validation
  faite par ChiroTool. Distinct de la Synthèse.
- **Activité** : filtres **Chiros seulement** et **Taxons observateur** ;
  lecture des CSV `_Vu` (issue #4.9 et #4.10).
- **Titley Swift / Ranger** (issue #4) : noms usine `YYYY-MM-DD HH-MM-SS`
  (espace ou underscore, ± n° d'enregistreur) lus au renommage ; TE×10
  incrémente l'heure des tranches ; **Préparer s'arrête** si aucun nom
  n'est lisible.

### Corrigé

- **Valider** : le 2e clic sur un en-tête conserve le tri (callback heading
  reposé après mise à jour du libellé ▲ / ▼).
- **Vue session** : bouton **Nettoyer** à droite de **Valider** (issue #4.5) ;
  **📊 Synthèse** (récapitulatif ChiroTool) avant **🌊 CSV nuits**
  (ouverture d'un CSV dans le logiciel externe).
- **Upload / participation** : libellés Vent et Couverture nuageuse lisibles
  (titre + aide empilés, plus superposés).
- **Démarrage** (issue #5) : plus de scan auto du dernier dossier (EXFAT /
  SSD endormi figeait l'UI et grisait Parcourir). Préférences → Général :
  « Garder en mémoire le dernier dossier » (coché par défaut) ; décoché,
  le chemin n'est plus restauré. Parcourir reste cliquable pendant un scan.
- **Dates Summary vs une nuit** (Jeanne) : si le Summary ne correspond pas
  aux WAV (carte SD non formatée, pose cumulée), **avertissement** à la
  préparation et avant l'upload ; dates (et T° si recoupement) prises sur
  les fichiers ; une participation déjà créée au mauvais jour n'est plus
  réutilisée.

### Documentation

- Tutoriel + PDF : distinction Synthèse / CSV nuits ; coupure **midi** (nuit
  biologique) ; Titley ; dates Summary ≠ WAV ; démarrage sans scan auto ;
  SM2 / `.wac` / `.w4v` (issue [#6](https://github.com/kevin-guille/ChiroTool/issues/6)).
- README + landing GitHub Pages : v0.7.

### Tests

- TE×10 : un WAV de 15 s raw produit **3** segments (pas de troncature).
- Cohérence synthèse / compteur observateur sur le `_Vu` Nuit_1 issue #3.
- Titley : parse noms, rename, TE×10 15 s sans collision, stop si illisible.
- Dates Jeanne : Summary multi-jours → WAV ; participation périmée non réutilisée.
- Nuit biologique : coupure midi ; sélecteur Synthèse (Nuit 1 / toutes).

## [0.6.0] - 2026-08-07

Issue [#3](https://github.com/kevin-guille/ChiroTool/issues/3) (retours terrain).

### Ajouté

- **Vérifier / Réparer** (une nuit) : diagnostic local ↔ serveur, alignement
  flags, fetch xlsx / relance Tadarida **avec confirmations**.
- **Export portable de sessions** (Registre → Sessions USB) : Data_k ± Data +
  métadonnées, estimation de volume, paquet horodaté.
- **PointSelection** + GPS dans le **manifest** (lat/lon, site_id, commune).
- **Mode pick carte** depuis l’assistant métadonnées (« 🗺️ Choisir sur la carte… ») :
  commune, points dans **5 km**, create/reuse → champs remplis.
- **FOCUS 📍 Carte** : recentrage sans full-API (manifest → active_point → cache),
  marqueurs du projet/dossier + highlight de la nuit.
- **CSV multi-nuits** (lazy) : bouton **🌊 CSV nuits** → dossier
  `chirosurf/Nuit{n}_…-observations.csv` (nuit biologique, coupure midi)
  pour ouvrir le CSV dans le logiciel externe ; un `_Vu` déjà produit est reconnu.
  La synthèse ChiroTool reste à part.
- **Synthèse** : filtre **proba Tadarida minimale** ; source xlsx ou `_Vu`.
- Modules `point_selection.py`, `chirosurf_nights.py` (tests unitaires).

### Corrigé

- **Point actif** create **et** reuse (y compris autre observateur) mémorisé
  pour le wizard meta (parcours carte → préparer).
- Upload « tous WAV déjà sur serveur » : plus de flag `uploaded` silencieux ;
  journalisation `trigger_compute`.
- **📍 FOCUS carte** : ne plus être écrasé par le chargement API (vue France) ;
  pin rose unique `★ Zx` / `★ Zx · N nuits` ; **🔄 Recharger sites** sort du
  FOCUS et montre tous les sites ; fiche point avec bouton bas toujours visible.
- **Vérifier / Réparer** (retours beta) :
  - pagination `/fichiers` + **`max_results=99`** (plafond Eve) ;
  - fallback titres via `/participations/<id>/donnees` ;
  - token **401** : message clair, pas de re-upload massif fantôme ;
  - couverture = WAV **encore dans Data_k** ; purges nettoyage = info
    « sur serveur seul » (ex. 185 fichiers).
- **Météo participation non bloquante** (retours terrain) : vent / couverture
  et T° vides n'empêchent plus l'upload ; Summary continue de préremplir les
  T° ; pas de valeur inventée ; complétion possible plus tard sur le portail.

### Documentation

- Tutoriel v0.6 (meta/carte FOCUS, CSV nuits, repair/token, météo
  optionnelle, FAQ) + PDF régénéré.
- SPEC, samples issue #3, CONTRIBUTING, README, landing GitHub Pages.

### Suite possible (post-0.8)

Ne pas relire le 1er message des issues
[#4](https://github.com/kevin-guille/ChiroTool/issues/4) (SPEC §0.1) et
[#7](https://github.com/kevin-guille/ChiroTool/issues/7) (SPEC §0.2) comme
backlog. **Pas plusieurs exe** (D14) : le mode Batch enchaîne les nuits
dans une instance.

- Robustesse / UX **mode batch** (données complémentaires participation,
  template avant lot, journal d'upload).
- Export multi-nuits compilé (espèces × nuits).
- Fusion `_Vu` → xlsx (choix produit : la relecture d'un `_Vu`
  n'alimente pas l'envoi Vigie-Chiro aujourd'hui).
- Modes export formalisés Léger / Travail / Complet.

## [0.5.0] - 2026-07-19

Voir la [release GitHub](https://github.com/kevin-guille/ChiroTool/releases) et
le message de tag `v0.5.0` (token sécurisé, nettoyage renforcé, envoi des
identifications, synthèse / activité, etc.).
