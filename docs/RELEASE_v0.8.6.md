# ChiroTool v0.8.6 : carte, scan, suivi

Release du 2026-11-30.

Cette release remplace la Latest [v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5). Elle rend la carte, le scan et l'onglet Activité nettement plus rapides, surveille le jeton et les analyses en cours, et corrige ce que les premières nuits de la 0.8.5 ont montré.

On remplace l'exe. Dossiers, manifests, registre, Suivi, WAV et participations déjà créées restent.

## ✨ Nouveautés

- **📍 Carte depuis la vue session.** La carte va vraiment sur le point de la nuit. Avant, elle ne cherchait que dans les points déjà chargés : un carré d'un autre observateur, ou pas encore affiché, laissait la carte où elle était. Le carré de la nuit est maintenant lu sur le portail (une requête, au clic). Point absent du portail : la carte se centre sur le carré et le dit.
- **Fiche d'un point.** Plus compacte. Carré dans le titre, contrat et coordonnées sur une ligne, total, dernière nuit et saison sur une ligne, une ligne par nuit. La fenêtre prend la hauteur de son contenu (3 nuits : 275 px au lieu de 520) et tient compte de l'échelle d'affichage de Windows. La liste défile dès qu'elle dépasse la place.
- **Recherche de commune.** Par nom ou par code postal, via le service officiel geo.api.gouv.fr : quelques centièmes de seconde, contre 1 à 3 s pour Nominatim. Résultat « commune · code postal · département ». Nominatim reste le secours (lieux-dits, panne).
- **Jeton vérifié à l'ouverture.** Une requête légère. Jeton expiré : un bandeau le dit tout de suite, avec un bouton « Renouveler le jeton » (Préférences, onglet API). Nouvelle vérification à la fermeture des Préférences. Sans jeton ou sans réseau, rien n'est affiché.
- **Analyse terminée.** ChiroTool ouvert, les nuits en cours d'analyse sont vérifiées une minute après l'ouverture puis toutes les 10 minutes, une requête par nuit. Un bandeau annonce les analyses terminées (relancer « ☁ Upload » télécharge le tableur) ou en erreur (avec la cause). Fermé, il ne revient que pour une nouvelle nuit.
- **Registre, Nettoyer les doublons.** Traite aussi les lignes dont le dossier a disparu après un renommage hors de ChiroTool (LupasRename…) ou par une version précédente. Le commentaire et les colonnes passent à la nuit renommée quand elle est reconnue sans doute (même dossier parent, même nombre de WAV, une seule candidate). La ligne est ensuite archivée, jamais supprimée. Les nuits d'un disque débranché ne sont pas archivées.
- **Caches dans le dossier local.** Le cache des tuiles et celui des tableurs vont dans `%LOCALAPPDATA%\ChiroTool`. Le profil itinérant, souvent copié vers le serveur à chaque session en bureau d'études, n'a plus à transporter ces 100 à 300 Mo. Mode portable inchangé.

## ⚡ Plus rapide

- **Scan environ 40 fois plus rapide en moyenne.** Le nom des fichiers est lu d'abord, le disque ensuite. Sur un dossier de 14 nuits sur disque USB : environ 1 s par nuit avant, 25 ms en moyenne après (17 ms pour une nuit d'environ 1 000 WAV). Même gain pour la liste des WAV de Vérifier / Réparer.
- **Onglet Activité.** Les tableurs déjà lus sont gardés sur le disque entre deux lancements, relus seulement s'ils ont changé : 252 ms par tableur au premier lancement, 6 ms ensuite.
- **Carte.** Les tuiles sont gardées sur le disque : une vue déjà vue s'affiche presque sans réseau. Une connexion réutilisée au lieu d'une connexion neuve par tuile. Vos sites connus s'affichent tout de suite, puis sont actualisés en arrière-plan sans recentrer la carte. Au premier lancement, vos points arrivent dès la liste de vos sites, sans attendre l'historique des nuits.
- **Sync du Registre.** Pages lues 4 à la fois. Progression et annulation gardées. Une page en échec a une seconde tentative.

## 🔧 Corrections

- **Pas de participation en double.** La création d'une participation, d'un site et le lancement de Tadarida ne sont plus relancés à l'aveugle après un délai dépassé. ChiroTool regarde les participations du carré sur le portail et reprend celle qui a été créée. Si cette vérification échoue aussi (réseau coupé), l'Upload le dit et demande de regarder le portail avant de relancer.
- **Reprise d'upload exacte.** La liste des WAV déjà envoyés vient du portail, avant même l'analyse. Seuls les fichiers manquants repartent.
- **Points refusés tôt.** Un point hors A1 à H2 ou Z1, Z2… (C3, Z0) est refusé dès les métadonnées. Avant, la nuit était renommée et expansée, puis chaque WAV refusé à l'envoi. L'ajout de point sur la carte ne propose plus que ces points.
- **Méta et fichiers.** L'Upload refuse de partir si le carré, le point ou le passage de la méta, ou le point du formulaire de participation, diffèrent des noms de `Data_k`. La fenêtre propose de reprendre la méta des fichiers : aucun fichier n'est touché. Préparer ne renomme plus des WAV déjà nommés avec un autre carré ou un autre point.
- **Vérifier / Réparer.** Une nuit seulement préparée renvoie vers ☁ Upload. Si le portail ne liste aucun fichier, le diagnostic propose de reprendre l'Upload. Une analyse en erreur affiche sa cause, l'état RETRY n'est plus relancé. Le diagnostic n'écrit plus rien avant confirmation. Une nuit déjà analysée affiche « non listé, non comparée » au lieu de « Serveur : 0 fichier ».
- **Registre.** Le scan n'efface plus les commentaires, les colonnes personnalisées, l'archivage, la météo ni les champs saisis. « Envoyé » et « analysé » ne redescendent plus. Après Préparer, la ligne de l'ancien dossier suit le nouveau nom. Clic droit « Modifier le commentaire » ouvre le texte existant.
- **Activité.** Le tableur téléchargé et sa copie de validation (`…_KG.xlsx`) ne sont plus additionnés. Une copie « … (1).xlsx » ou « … - Copie.xlsx » n'est plus comptée en plus. « Confiance min. » est grisé avec « taxons observateur ».
- **Dernier point de la carte.** Il ne remplit plus qu'une nuit sans carré ni point. Une nuit qui a déjà un carré (ou un point) ne reçoit plus le point d'un autre carré. Valider une nuit sur un autre point l'oublie, et le bouton « Oublier le dernier point » des métadonnées l'oublie à la main.
- **N° de carré** ([#21](https://github.com/kevin-guille/ChiroTool/issues/21)). « 4 » n'est plus complété en 000004. Seuls 5 chiffres (département 01 à 09) prennent un zéro.
- **Erreurs visibles** ([#21](https://github.com/kevin-guille/ChiroTool/issues/21)). La fenêtre de suivi affiche le texte de l'erreur et indique où se trouve `chirotool.log`.
- **Fermer ChiroTool pendant un traitement.** Le message nomme les traitements en cours, et la fermeture les arrête vraiment. L'envoi reprend au lancement suivant.
- **Lot.** Un échec d'attente Tadarida ou de téléchargement compte dans le bilan. La liste des nuits se rafraîchit à la fin du lot.

## 🗂️ Mise à jour des données

Rien à faire.

- Dossiers de nuits, manifests et registre sont repris tels quels.
- Les caches sont déplacés automatiquement de `%APPDATA%` vers `%LOCALAPPDATA%\ChiroTool`, une seule fois.
- Une nuit envoyée sur un mauvais carré avec la 0.8.5 redevient « à envoyer » après « reprendre la méta des fichiers ». La participation de l'ancien carré reste sur le portail, à supprimer.
- Le suivi d'un dossier renommé vaut pour les renommages faits par cette version. Les doublons plus anciens que « Nettoyer les doublons » ne reconnaît pas sans doute restent, à archiver à la main.
- **Revenir à la 0.8.5 est déconseillé** : son premier scan efface les commentaires et colonnes personnalisées du Registre.

## 📦 Installation

Téléchargez `ChiroTool.exe` ci-dessous (portable, Windows). Remplacez l'exe 0.8.5 : les dossiers de nuits déjà traités sont conservés.

Tutoriel : [https://kevin-guille.github.io/ChiroTool/](https://kevin-guille.github.io/ChiroTool/)

Changelog : [CHANGELOG.md](https://github.com/kevin-guille/ChiroTool/blob/main/CHANGELOG.md)

Validation Vigie-Chiro et relecture fine d'un `_Vu` : Pour ce type d'analyse, se reporter à ChiroSurf.

## ⚠️ Avertissement

Outil indépendant, compatible avec le protocole Vigie-Chiro Point Fixe via son API publique. Ce n'est pas un outil officiel du MNHN.

---

`ChiroTool.exe` : 37704949 octets, FileVersion 0.8.6.0, SHA-256 `66B9BE9ED4BBD7121581B955AC6C70D38D819D959C96AD2DBD772821E9EC6208`.
