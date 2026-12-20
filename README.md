<div align="center">

<img src="docs/captures/icon_256.png" width="104" alt="ChiroTool">

# ChiroTool

### Préparer, envoyer et suivre vos nuits chiroptères

Outil libre pour le protocole **[Vigie-Chiro Point Fixe](https://www.vigienature.fr/fr/chauves-souris)** (MNHN)

[![Version](https://img.shields.io/github/v/release/kevin-guille/ChiroTool?include_prereleases&label=version&color=1f6feb)](https://github.com/kevin-guille/ChiroTool/releases)
[![Téléchargements](https://img.shields.io/github/downloads/kevin-guille/ChiroTool/total.svg?label=t%C3%A9l%C3%A9chargements&color=2ea043)](https://github.com/kevin-guille/ChiroTool/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/kevin-guille/ChiroTool/tests.yml?branch=main&label=tests&color=2ea043)](https://github.com/kevin-guille/ChiroTool/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-1f6feb.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab.svg)](https://www.python.org/)
[![Windows](https://img.shields.io/badge/Windows-portable-0d419d.svg)](#installation)

**[⬇ v0.9.0](https://github.com/kevin-guille/ChiroTool/releases/latest)** ·
[v0.8.6](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.6) ·
**[📖 Tutoriel PDF](docs/ChiroTool-Tutoriel.pdf)** ·
**[💬 Ouvrir une issue](https://github.com/kevin-guille/ChiroTool/issues)**

Le badge Téléchargements compte les fichiers encore joints aux releases. Le PDF du tutoriel n'y est plus : il ne gonfle plus ce total. Il reste dans le dépôt et sur le site.

</div>

---

## Pourquoi ChiroTool ?

Sur une nuit Point Fixe, le parcours manuel est long et fragile :

> renommer → expansion TE×10 → créer la participation → uploader des centaines de WAV → attendre Tadarida → récupérer le xlsx → nettoyer dans un tableur → archiver.

**ChiroTool prépare, envoie, suit et archive les nuits, et produit une synthèse de campagne dans une application locale et portable**, pensée pour le terrain et le bureau d’études.

| Avant | Avec ChiroTool |
|-------|----------------|
| 5 à 6 logiciels pour les fichiers | **1 application** pour préparer, envoyer, suivre |
| Kaleidoscope pour le TE×10 | **TE×10 intégré** (Python, accélération Rust optionnelle) |
| Upload manuel, fragile | **Upload parallèle + reprise** sur coupure |
| Nettoyage « à la main » risqué | **Aperçu chiffré + garde-fous** avant toute suppression |
| Suivi campagne dispersé | **Registre multi-sites**, graphes, carte |

Idéal pour les **bureaux d’études**, **associations** et **observateurs** qui livrent des campagnes Vigie-Chiro fiables, traçables et plus rapides.

> ⚠️ **Outil indépendant** : ChiroTool utilise l’API publique Vigie-Chiro mais **n’est pas un outil officiel du MNHN**. Vos données restent sur votre poste ; le token ne quitte pas votre machine hors appels API légitimes.

---

## Nouveautés v0.9.0

La **v0.9.0** reprend un audit complet du code : nettoyage, envoi,
identifications et registre plus sûrs, fichiers AudioMoth bien nommés,
nettoyage et scan beaucoup plus rapides. Toute la chaîne est testée de
bout en bout contre un portail Vigie-Chiro simulé. Elle remplace la
[v0.8.6](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.6).

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 🎙️ | **AudioMoth** ([#22](https://github.com/kevin-guille/ChiroTool/issues/22)) | Les tranches TE×10 d'un nom à millièmes gardent un seul bloc de 3 chiffres et passent le contrôle des noms. Une nuit préparée avec la 0.8.6 et pas encore envoyée se répare en relançant « Préparer » |
| 📂 | **Chemin trop long** ([#21](https://github.com/kevin-guille/ChiroTool/issues/21)) | Sur un dossier profond (partage réseau), « Préparer » prévient avant de commencer, avec la marche à suivre, au lieu de s'arrêter en cours de route |
| 🧹 | **Nettoyer plus sûr** | Une nuit sans `Data_k` local ne perd plus ses WAV bruts, un tableur sans contact est refusé, un WAV jamais reçu par le portail est gardé. En lot : simulation de chaque nuit puis aperçu chiffré, réponse Non par défaut |
| ⚡ | **Plus rapide** | Nettoyer une nuit de 3 865 WAV : 3,4 s au lieu de 15 s. Scan de 40 nuits : 1,1 s au lieu de 4,4 s. Onglet Activité : 0,7 s au lieu de 2,5 s par calcul |
| ⏸️ | **Expansion interrompue** | ChiroTool fermé ou PC éteint pendant TE×10 : la nuit affiche « TE×10 interrompu », l'Upload est refusé et « Préparer » reprend |
| 🏷️ | **Identifications** | Deux taxons d'un même son partent chacun sur leur contact. Initiales de la copie validée dans Préférences → Général. Nuit recalculée sur le portail : l'envoi s'arrête et dit pourquoi |
| 🔒 | **Données et exe** | Un manifest illisible n'est plus remplacé par un manifest vide, le Suivi n'est plus corrompu par deux écritures, un texte en `=` n'est plus écrit comme une formule. Exe construit avec des versions figées, plus léger (29,9 Mo au lieu de 37,7), commit et SHA-256 vérifiables |

Rien à faire à la mise à jour : on remplace `ChiroTool.exe`. Dossiers,
manifests et registre sont repris tels quels. Une nuit AudioMoth préparée
avec la 0.8.6 et pas encore envoyée se répare en relançant « Préparer ».

> **Vous avez utilisé la 0.8.6 ou une version précédente ?** Des défauts
> corrigés ici ont pu toucher certaines nuits, dans des cas précis (hauteur
> de micro envoyée à 2 m, dates d'un envoi en lot, Nettoyer sans `Data_k`…).
> La liste des vérifications est en tête des
> [notes de version](docs/RELEASE_v0.9.0.md).

Note : [`docs/RELEASE_v0.9.0.md`](docs/RELEASE_v0.9.0.md).

## Nouveautés v0.8.6

La **v0.8.6** rend la carte, le scan et l'onglet Activité nettement plus
rapides, et surveille pour vous le jeton et les analyses en cours. Elle
remplace la [v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5).

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 🗺️ | **Carte plus rapide** | Les tuiles sont gardées sur le disque : une vue déjà vue s'affiche presque sans réseau. Vos sites connus apparaissent tout de suite, puis sont actualisés en arrière-plan |
| 📍 | **« 📍 Carte » depuis la vue session** | La carte va vraiment sur le point de la nuit, même sur le carré d'un autre observateur ou pas encore affiché. Point absent du portail : la carte se centre sur le carré et le dit |
| 🗂️ | **Fiche de point compacte** | Carré dans le titre, une ligne par nuit, fenêtre à la hauteur de son contenu. Défilement seulement quand la liste dépasse la place |
| 🔎 | **Recherche de commune** | Par nom ou par code postal, réponse quasi immédiate (service officiel geo.api.gouv.fr). Résultat « commune · code postal · département » |
| ⚡ | **Scan et Activité** | Scan environ 40 fois plus rapide en moyenne (un dossier de 14 nuits sur disque USB : 25 ms par nuit au lieu de plus d'une seconde). L'onglet Activité garde les tableurs déjà lus entre deux lancements |
| 🔑 | **Jeton et analyses** | Jeton vérifié à l'ouverture : s'il a expiré, un bandeau le dit avec « Renouveler le jeton ». ChiroTool ouvert, un bandeau « Analyse terminée » annonce les nuits dont le tableur est prêt (relancer « ☁ Upload » le télécharge) |
| ☁️ | **Upload sans doublon** | Après un délai dépassé, ChiroTool regarde le portail et reprend la participation créée au lieu d'en créer une seconde. La reprise ne renvoie que les WAV vraiment manquants |
| 🏷️ | **Points acceptés par le portail** | Un point hors A1 à H2 ou Z1, Z2… (C3, Z0) est refusé dès les métadonnées, avant renommage et expansion |
| 🔧 | **Vérifier / Réparer plus juste** | Une nuit seulement préparée renvoie vers ☁ Upload. Une analyse en erreur affiche la cause donnée par le portail. Le diagnostic n'écrit plus rien sans confirmation |
| 📋 | **Registre** | Le scan n'efface plus les commentaires ni les colonnes personnalisées. Après Préparer, la ligne suit le dossier renommé. « Nettoyer les doublons » traite aussi les renommages faits hors de ChiroTool (LupasRename…) |
| 💾 | **Caches dans le dossier local** | Cache des tuiles et des tableurs dans `%LOCALAPPDATA%\ChiroTool` : le profil itinérant n'a plus à transporter ces 100 à 300 Mo. Mode portable inchangé |

Rien à faire à la mise à jour : on remplace `ChiroTool.exe`. Dossiers,
manifests et registre sont repris tels quels, les caches sont déplacés
automatiquement. Revenir ensuite à la 0.8.5 est déconseillé : son premier
scan efface les commentaires et colonnes personnalisées du Registre.

Note : [`docs/RELEASE_v0.8.6.md`](docs/RELEASE_v0.8.6.md).
La v0.8.6 a été la release stable du 2026-11-30 jusqu'à la 0.9.0.

## Nouveautés v0.8

La **v0.8.5** (2026-10-26, Latest avant la 0.8.6,
[tag v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5),
SHA-256 `8759593FA5C0A6FA95CEE4A67C0FC68D84B93E6570673264A73C198079EC9502`)
a été la release stable jusqu'à la 0.8.6. L'exe sur la release a été remplacé le 2026-10-27
(même numéro). Un fichier téléchargé la veille n'a pas ce SHA.
Les builds 0.8.3 et 0.8.4 ne sont pas publiés :
cette note reprend leur contenu.
L'exe publié précédent reste la
[v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2).
Elle remplace la
[v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1).

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 📈 | **Activité** | Menu « Confiance min. » pour les lignes sans identification humaine. Celles déjà identifiées restent. La relecture d'un `_Vu` ne change pas ([#12](https://github.com/kevin-guille/ChiroTool/issues/12)) |
| ▶ | **Lot** | Une nuit déjà analysée sur le portail n'est plus listée WAV par WAV. Un Pass2 déjà écrit n'est pas réécrit Pass1. Le journal nomme les nuits ignorées. Un `Data_k` vide n'est plus un envoi réussi. Un jeton expiré arrête le lot. Une seule instance : la fenêtre de suivi ne bloque plus les autres nuits ([#14](https://github.com/kevin-guille/ChiroTool/issues/14), [#17](https://github.com/kevin-guille/ChiroTool/issues/17), [#18](https://github.com/kevin-guille/ChiroTool/issues/18)) |
| 🌡 | **Métadonnées** | Heures, températures, vent et couverture sur chaque nuit. L'envoi groupé les transmet sans formulaire. Deux nuits déjà renseignées restent distinctes ([#15](https://github.com/kevin-guille/ChiroTool/issues/15)) |
| 🗺️ | **Carte** | Un carré créé par quelqu'un d'autre apparaît s'il porte une de mes participations. Ces points restent cliquables dans les 5 km, en violet ([#19](https://github.com/kevin-guille/ChiroTool/issues/19)). Le fond OpenStreetMap s'identifie comme ChiroTool |
| 🔄 | **Sync API** | Le compteur avance sur l'interface. Appliquer n'a plus à retélécharger toute la liste. Fermer la fenêtre arrête sans écrire |
| 📊 | **Tableur** | Un enregistrement de validation réécrit un seul fichier, sans empiler `_AB` puis `_AB_AC` |
| 📤 | **Export** | Une nuit pas encore envoyée, qui porte déjà un identifiant d'un autre compte, est créée sur le compte qui envoie |

Les dossiers de nuits déjà en cours restent utilisables. On remplace
seulement `ChiroTool.exe`. Manifests, registre (`registry.db`, même
schéma), fichier Suivi, WAV, tableurs et participations déjà créées
ne sont pas migrés ni renvoyés. Un envoi coupé se reprend avec Upload.
La pastille verte reste lue sur le dossier de la nuit.

Note : [release v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5).

La **pré-release v0.8.2** (2026-09-24,
[tag v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2),
SHA-256 `5106C7F58CFE1741962454FF1EC1F218B123805328EC65002567E44BD5AB7CEB`)
reste l'exe publié précédent.

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 🗺️ | **Carte depuis les métadonnées** | « Choisir sur la carte » ouvre l'onglet Carte ([#13](https://github.com/kevin-guille/ChiroTool/issues/13)) |
| ☁️ | **Suivi d'upload** | Fermer la fenêtre de suivi rend les clics. Recliquer Upload rouvre aussi un lot. Fermer l'application pendant un traitement demande confirmation. L'historique se met à jour pendant l'envoi ([#11](https://github.com/kevin-guille/ChiroTool/issues/11)) |
| 🔧 | **Vérifier / Réparer** | Si le portail dit la nuit déjà analysée, les WAV ne sont plus comparés un par un. Le tableur manquant est téléchargé. Tadarida n'est pas relancée ([#14](https://github.com/kevin-guille/ChiroTool/issues/14)) |
| 📈 | **Activité** | Si les espèces cochées ne sont pas dans la nuit affichée, les plus présentes de cette nuit sont cochées. La case s'appelle « Interprétation _Vu » ([#12](https://github.com/kevin-guille/ChiroTool/issues/12)) |
| ▶ | **Batch Préparer** | Une nuit sans carré ou point est ignorée, pas comptée comme un succès. Une nuit déjà préparée n'est pas refaite |

Note : [release v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2).

La **v0.8.1** (release GitHub du 2026-09-19, ancienne Latest,
[tag v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1),
SHA-256 `14C620BC40BC1E2DB9059653B6830E5B107A1726DCF0107DB3D16BD4123B19AE`)
remplace la [v0.8.0](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.0).

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 🏷️ | **Participation Titley** | Série, type, micro, horaires et T° du `log_*.csv` envoyés à Vigie-Chiro ([#8](https://github.com/kevin-guille/ChiroTool/issues/8)) |
| ☁️ | **Upload unitaire** | Assistant visible tout de suite, plus de fenêtre noire sur un gros Data_k ([#9](https://github.com/kevin-guille/ChiroTool/issues/9)) |
| 📈 | **Activité** | Tableurs en mémoire ; relecture d'un `_Vu` et filtre chiros sans rescan ; `_Vu` racine et Data_k ; les autres carrés restent ([#10](https://github.com/kevin-guille/ChiroTool/issues/10)) |
| 🔌 | **Suivi d'upload** | Fermer la fenêtre = arrière-plan ; recliquer Upload la rouvre. Fermeture de l'exe et historique pendant l'envoi : pré-release 0.8.2 ([#11](https://github.com/kevin-guille/ChiroTool/issues/11)) |
| 📊 | **Relecture d'un `_Vu`** (dès 0.8.0) | Case dans la Synthèse et l'Activité. Le fichier est produit dans le logiciel externe ([#7](https://github.com/kevin-guille/ChiroTool/issues/7)) |
| 🏷️ | **Titley TE×10** (dès 0.8.0) | WAV > 5 s découpé **en entier** ([#4](https://github.com/kevin-guille/ChiroTool/issues/4)) |

Après un `_Vu`, « Identifications validées seulement » = contacts **écoutés**.
« Interprétation _Vu » relit ce fichier (bandes de confiance
Tadarida), dans la Synthèse **et** l'onglet Activité. La validation
Vigie-Chiro se fait dans le logiciel externe.

### v0.7 (rappel)

La **v0.7** sépare Synthèse et CSV nuits, lit les noms Titley, et reprend
[#4](https://github.com/kevin-guille/ChiroTool/issues/4) (Valider),
[#5](https://github.com/kevin-guille/ChiroTool/issues/5) (démarrage) et
[#6](https://github.com/kevin-guille/ChiroTool/issues/6) (WAC) :

| | Nouveauté | Bénéfice terrain |
|---|-----------|------------------|
| 📊 | **Synthèse** (xlsx, `_Vu` si présent) | Récapitulatif ChiroTool. Une pose qui passe minuit = **1** nuit ; menu Nuit seulement s’il y a **plusieurs soirs** |
| 🌊 | **CSV nuits** optionnel | CSV pour ouvrir la nuit **dans le logiciel externe**. **v0.7.1** : CSV à côté des WAV ; `_Vu` `Nuit_1_…`. **v0.7.2** : barre d’actions glissable |
| 🏷️ | **Titley** Anabat Swift / Ranger | Noms usine lus (la découpe 5 s intégrale est en v0.8) |
| 🔍 | **Valider** : tri, filtres, bilan `X / Y` | Lecture plus rapide d’une nuit |
| 📂 | Plus de **scan auto** au démarrage | SSD EXFAT endormi ne fige plus l’UI |
| 📅 | **Dates** : WAV font foi si Summary cumulé | Carte SD non formatée : plus de mauvaise nuit |

**v0.7.2** : barre d’actions sur une ligne (glissement si écran étroit) ; une pose soir + matin = une nuit en
Synthèse (plus de Nuit 1 / Nuit 2 à minuit). Note :
[release v0.7.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.7.2).

**v0.7.1** : ouvrir le CSV dans le logiciel externe le copie à côté des WAV ; `_Vu`
`Nuit_1_…` reconnus. [Release v0.7.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.7.1).

### v0.6 (rappel)

Vérifier / Réparer, export USB, pick + FOCUS carte, CSV multi-nuits, synthèse `_Vu` / proba min, météo non bloquante : voir le
[changelog](CHANGELOG.md).

👉 Détail : [Changelog](CHANGELOG.md) · [Tutoriel](docs/TUTORIEL.md) · [Releases](https://github.com/kevin-guille/ChiroTool/releases)

---

## Aperçu

<p align="center">
  <img src="docs/captures/05-fenetre-principale.png" width="820" alt="Fenêtre principale ChiroTool">
</p>

<p align="center">
  <img src="docs/captures/06-vue-session.png" width="400" alt="Vue session">
  &nbsp;
  <img src="docs/captures/11-recap-nettoyage.png" width="400" alt="Récapitulatif de nettoyage">
</p>

<p align="center">
  <img src="docs/captures/13-registre.png" width="400" alt="Registre de campagne">
  &nbsp;
  <img src="docs/captures/exemple-graphe-activite.png" width="400" alt="Graphe d'activité">
</p>

---

## Fonctionnalités

### Chaîne de traitement

- **Renommage automatique** au format Vigie-Chiro (Wildlife, AudioMoth expandé, Titley Swift/Ranger, auto-réparation de noms proches)
- **Expansion temporelle TE×10** intégrée, validée *bit-à-bit* (remplace Kaleidoscope) : tout le son est conservé (tranches de 5 s, y compris Titley / Wildlife > 5 s)
- **Participation + upload** via l’API (workers parallèles, reprise exacte des seuls WAV manquants, pas de participation en double après un délai dépassé, trigger compute ; dates WAV si le Summary couvre plusieurs jours)
- **Suivi Tadarida** et récupération des observations ; ChiroTool ouvert, un bandeau « Analyse terminée » signale les nuits prêtes
- **Vérifier / Réparer** une nuit (diagnostic API + disque sans écriture, alignement d'état, fetch / trigger avec confirmation ; code 409 = déjà enregistré, Tadarida peut partir ; cause affichée si l'analyse est en erreur ; une nuit seulement préparée renvoie vers ☁ Upload)
- **Nettoyage par seuils** (chiros / orthos / micromammifères / oiseaux) avec aperçu et garde-fous

### Après l’analyse

- **Validation contact par contact** (optionnelle) : raccourcis, tri, filtres, écoute dans un logiciel externe, envoi des identifications
- **Vue session** : bilan `X / Y` ; **Valider** · **Nettoyer** · **Synthèse**
- **Synthèse** de campagne par espèce + classes d'activité ChiroTool (`_Vu` optionnel ; menu Nuit seulement si plusieurs soirs)
- **CSV nuits** (optionnel) : CSV `chirosurf/Nuit{n}_…csv` pour l'ouvrir dans le logiciel externe
- **Graphes d’activité** ChiroTool (chiros seulement, taxons observateur, relecture d'un `_Vu`)
- **Registre de campagne** multi-sites (SQLite, export CSV / xlsx) : commentaires et colonnes personnalisées gardés au scan, suivi des dossiers renommés, « Nettoyer les doublons » pour les renommages faits hors de ChiroTool
- **Export portable de sessions** (clé USB / partage : Data_k ± Data + métadonnées + `chirosurf/` si présent). Sur l'autre poste : ouvrir `ChiroTool_export_…` puis Scanner (pas un sous-dossier `Data_k/`)
- **Carte OSM** : tuiles gardées sur le disque, pick depuis les meta (5 km), « 📍 Carte » qui centre sur la nuit (y compris carré d'un autre observateur), fiche de point compacte, recherche de commune par nom ou code postal, carrés STOC, create/reuse (seuls les points A1 à H2 ou Z1, Z2… acceptés par le portail sont proposés)

### Robustesse

- Application **locale et portable** (exe one-file ou Python)
- **Accélération Rust optionnelle** pour le TE×10 (fallback Python transparent)
- Mode **compatible antivirus** pour les postes verrouillés
- Pas de **scan automatique** du dernier dossier au démarrage (SSD EXFAT / volume endormi) ; option pour mémoriser seulement le chemin
- **Scan rapide** : le nom des fichiers est lu avant le disque (environ 40 fois plus rapide en moyenne sur un disque USB)
- **Jeton vérifié à l'ouverture** : bandeau et bouton « Renouveler le jeton » s'il a expiré
- Manifest de session + vérifications pour un traitement **idempotent**

---

## Enregistreurs compatibles

Tout enregistreur dont les fichiers sont **horodatés** dans le nom :

| Famille | Modèles / notes |
|---------|-----------------|
| **Wildlife Acoustics** | SM2 / SM3 / SM4(BAT) / Mini Bat (`SERIE_YYYYMMDD_HHMMSS.wav`). SM2 en **`.wac`** : conversion en WAV d’abord (ci-dessous). |
| **Autres horodatés** | Passive Recorder, Bat Recorder, etc. |
| **AudioMoth** | Fichiers *déjà expandés* via l’AudioMoth Configuration App (*File → Expand*). ChiroTool assure ensuite renommage + TE×10 (alternative à Kaleidoscope, devenu payant pour l’AudioMoth). |
| **Titley** | Anabat Swift / Ranger, nom usine `YYYY-MM-DD HH-MM-SS.wav` (espace ou underscore, n° d’enregistreur optionnel). Un WAV plus long que 5 s est découpé en entier. |

Les formats à noms **non datés** (ex. Peersonic, Pettersson D500x) nécessitent un renommage préalable (XnView vers `YYYYMMDD_HHMMSS.wav`).

Les fichiers compressés Wildlife **`.wac`** (SM2, parfois SM3) et **`.w4v`** ne sont **pas** décompressés. Convertissez-les en WAV horodatés `PREFIX_YYYYMMDD_HHMMSS` **avant** Préparer : Kaleidoscope Lite (sans licence Pro) ou WAC2WAV + *Split Triggers* ; expansion de sortie **×1** (le TE×10, c’est ChiroTool) ; **Disable noise filtering** ; **un WAV par trigger** (un pavé d’une heure par WAC = triggers non extraits). Même logique que l’AudioMoth `T.WAV` à expander. Détail : [tutoriel §12](docs/TUTORIEL.md#12--questions-fréquentes--dépannage).

---

## Installation

### Option A : Exe portable (recommandé sur le terrain)

1. Téléchargez **`ChiroTool.exe`** depuis la
   [dernière release](https://github.com/kevin-guille/ChiroTool/releases/latest) (v0.9.0).
2. Placez-le où vous voulez (clé USB, dossier campagne…).
3. Double-cliquez pour lancer.

**Mode portable** : créez un fichier vide `chirotool.cfg` à côté de l’exe  
→ config et préférences restent dans le même dossier. Le jeton reste propre
à chaque poste : il se saisit une fois sur chaque PC.

**Mode installé** : sans ce marqueur, la config va dans `%APPDATA%\ChiroTool\`.
Les caches (tuiles de la carte, tableurs déjà lus) vont dans
`%LOCALAPPDATA%\ChiroTool\` (v0.8.6), hors du profil itinérant. En mode
portable, ils restent à côté de l’exe.

Au premier lancement : choisissez le **dossier de travail**, puis renseignez le
**token Vigie-Chiro** (Préférences → API, ou assistant d’onboarding).

---

### Option B : Depuis les sources (Python 3.11+)

#### PowerShell

```powershell
git clone https://github.com/kevin-guille/ChiroTool.git
cd ChiroTool
python -m pip install -r requirements.txt
python gui_app.py
```

#### Git Bash

```bash
git clone https://github.com/kevin-guille/ChiroTool.git
cd ChiroTool
python -m pip install -r requirements.txt
python gui_app.py
```

### Token API (une fois par poste)

Le token s’obtient après connexion au
[portail Vigie-Chiro](https://vigiechiro.herokuapp.com/)
(`localStorage` → clé `auth-session-token`). **Ne le partagez jamais**
(voir [SECURITY.md](SECURITY.md)).

Le jeton est valable **14 jours**. ChiroTool le vérifie à l’ouverture : s’il
a expiré, un bandeau le dit, avec un bouton « Renouveler le jeton ».

**Via l’interface** (le plus simple) : *Préférences → API Vigie-Chiro*.

**Via la CLI** : saisie **masquée** (recommandé) :

```powershell
# PowerShell
python vigiechiro_api.py save-token
```

```bash
# Git Bash / terminal
python vigiechiro_api.py save-token
```

> ❌ Ne tapez pas le token dans une commande. `save-token VOTRE_TOKEN`
> (mode **déprécié**), `echo VOTRE_TOKEN | …` ou
> `$env:VIGIECHIRO_TOKEN = "…"` le laissent dans l’historique du shell ;
> en argument, il apparaît aussi dans la liste des processus.

Le token est stocké via le **Gestionnaire d’identifiants Windows** (ou DPAPI en secours).

### Accélération Rust (optionnelle)

Pour de gros volumes sur disque local rapide, compilez l’extension
`chirotool_fast` (environ ×2 mesuré sur disque NVMe local, aucun gain sur
disque USB).  
Sans elle, le TE×10 reste en **Python pur**, aucune action requise.

Voir [`rust_ext/README.md`](rust_ext/README.md).

---

## Utilisation en ligne de commande

Le moteur est **indépendant de l’interface** : tout peut tourner en CLI / scripts.

```bash
python scan.py [<racine>]                           # état des sessions
python vigiechiro_api.py save-token                 # token (saisie masquée)
python rename.py <session> --auto                   # renommage
python te10.py <dossier-des-WAV> <session>/Data_k   # expansion temporelle
python cleanup.py <session> --threshold-chiros 0.5  # nettoyage par seuils
python pipeline.py <session> --only prep            # une phase (prep, upload, wait, fetch, cleanup)
python vigiechiro_api.py resolve-carre <lat> <lon>  # carré STOC (lecture)
```

---

## Tutoriel & documentation

| Document | Public |
|----------|--------|
| 📘 [**Tutoriel PDF**](docs/ChiroTool-Tutoriel.pdf) | Utilisateurs (version publiée) |
| 📘 [**Tutoriel Markdown**](docs/TUTORIEL.md) | Utilisateurs (source du PDF) |
| 📝 [**Changelog**](CHANGELOG.md) | Versions & *Prévu* |
| 🤝 [**Contribuer**](CONTRIBUTING.md) | Contributeurs |

Captures sources : [`docs/captures/`](docs/captures/).

---

## Architecture

Moteur Python testable sans UI + interface CustomTkinter.

| Couche | Modules clés |
|--------|----------------|
| **Logique pure** | `chiro_core`, `naming`, `taxons`, `manifest`, `verify`, `vigiechiro_enums` |
| **Accès données** | `vigiechiro_api`, `credentials`, `registry`, `suivi`, `suivi_write` |
| **Opérations** | `scan`, `rename`, `te10`, `cleanup`, `pipeline` |
| **GUI** | `gui_app`, `gui_windowing`, `gui_validation`, `gui_map`, `gui_registry`, wizards… |
| **Natif (opt.)** | `rust_ext` → `chirotool_fast` |

Tests : `pytest tests/` (également en [CI GitHub Actions](https://github.com/kevin-guille/ChiroTool/actions)).

---

## Pour les naturalistes & bureaux d’études

Vous avez une saison Point Fixe devant vous ? **ChiroTool est fait pour ça.**

1. **[Téléchargez la v0.9.0](https://github.com/kevin-guille/ChiroTool/releases/latest)** (exe ou sources).
2. Traitez une nuit test de bout en bout
3. Envoyez un retour (bug, idée, besoin de formation)
   via une [**issue GitHub**](https://github.com/kevin-guille/ChiroTool/issues)
   ou en contactant l’auteur

Les retours terrain (BE, assos, observateurs) orientent directement la roadmap.
Le code est **libre (MIT)** : audit, adaptation interne, contribution bienvenus.
Voir [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## Sécurité

- Token chiffré localement (Credential Manager / DPAPI)
- Pas d’envoi du token ailleurs que vers l’API Vigie-Chiro (HTTPS)
- Signalement de vulnérabilité **en privé**, voir [`SECURITY.md`](SECURITY.md)

---

## Licence

Distribué sous licence **[MIT](LICENSE)** : usage, modification et redistribution libres.

---

## Crédits

- **Auteur** : [Kevin Guille](https://fr.linkedin.com/in/kevin-guille-764b6a150)
- **Projet** : personnel, développé sur temps personnel
- **Protocole & API** : [Vigie-Chiro / MNHN](https://www.vigienature.fr/fr/chauves-souris)

---

<div align="center">

🦇 **Bon traitement, et bonnes chauves-souris !**

[⬆ Télécharger](https://github.com/kevin-guille/ChiroTool/releases/latest)
·
[📖 Tutoriel](docs/ChiroTool-Tutoriel.pdf)
·
[💬 Issues](https://github.com/kevin-guille/ChiroTool/issues)

</div>
