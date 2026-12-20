# ChiroTool v0.9.0 : fiabilité, AudioMoth, performances

Release du 2026-12-20.

Cette release remplace la Latest [v0.8.6](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.6). Elle reprend un audit complet du code : le nettoyage, l'envoi, les identifications et le registre sont plus sûrs, les fichiers AudioMoth sont nommés correctement, le nettoyage et le scan vont beaucoup plus vite. Toute la chaîne est testée de bout en bout contre un portail Vigie-Chiro simulé.

On remplace l'exe. Dossiers, manifests, registre, Suivi, WAV et participations déjà créées restent.

## ⚠️ Vous avez utilisé la 0.8.6 ou une version précédente ?

La mise à jour ne change aucune donnée. Mais l'audit de cette version a trouvé, dans la 0.8.6 et avant, des défauts qui ont pu toucher certaines nuits, dans des cas précis. Ils sont corrigés pour la suite ; ce qui est déjà parti sur le portail, ou déjà supprimé, ne change pas tout seul. Voici quoi vérifier, selon ce que vous avez fait.

**Sur le portail Vigie-Chiro** (ces valeurs se corrigent sur le portail) :

- **Hauteur de micro.** Le formulaire de participation proposait 2 m. Si vous ne l'avez pas changée, c'est 2 m qui est parti.
- **Nuits envoyées en lot.** Pour un SM4BAT dont la carte n'avait pas été formatée, le Summary couvre plusieurs nuits : dates et températures envoyées ont pu venir d'une autre nuit. Sans heures connues, ChiroTool inscrivait 20 h à 6 h, parfois avec un jour de décalage. Le n° de série de l'enregistreur ne partait pas.
- **Carré changé à la main.** Point posé sur la carte, puis n° de carré de la nuit corrigé avant l'envoi : la participation a pu être créée sur l'ancien carré.
- **Participation en double.** Un manifest illisible un instant (disque USB ou réseau) était remplacé par un manifest vide ; renvoyer ensuite la nuit a pu créer une seconde participation.
- **Identifications envoyées.** Une identification modifiée dans Excel après son envoi restait « envoyée » sans repartir : rouvrez « Valider », la ligne y apparaît maintenant « modifiée », à renvoyer. Les identifications d'un son à deux taxons ne partaient jamais (corrigé pour les tableurs téléchargés avec la 0.9.0).

**Sur votre disque** :

- **Nettoyer une nuit sans son propre dossier `Data_k`** (dossier `Data_k` commun à la campagne, ou supprimé à la main) : après la seconde confirmation (« nuit quasi exclusivement du bruit »), les WAV bruts de la nuit ont pu être supprimés, sans passer par la corbeille. Seule une sauvegarde peut les rendre.
- **Dossier `_doublons_casse` dans une nuit.** Un renommage qui ne changeait que la casse (`.WAV`, n° de série) y a déplacé tous les WAV, et la nuit semblait vide. Rien n'est perdu : remettez les WAV dans la nuit et relancez « Préparer ».
- **Deux copies validées pour une nuit.** Les initiales de la copie validée changeaient selon le réseau (pseudo du portail en ligne, nom Windows hors ligne). Une nuit peut donc avoir deux copies, par exemple `…_KG.xlsx` et `…_KE.xlsx` : le travail fait hors ligne est dans la seconde. Fixez vos initiales dans Préférences → Général.
- **Fichier Suivi Excel**, si vous en utilisez un : deux traitements simultanés pouvaient le rendre illisible, et « Nettoyer » remplaçait le commentaire saisi. ChiroTool garde les 20 dernières copies datées dans `_backups`, à côté du fichier.

**Synthèses et graphes déjà exportés** : la Synthèse ignorait le taxon corrigé par le validateur du MNHN, et l'interprétation `_Vu` de l'onglet Activité mélangeait les nuits d'un même tableur. Si un rapport s'appuie sur l'un des deux, refaites l'export avec la 0.9.0.

## ✨ Nouveautés

- **AudioMoth** ([#22](https://github.com/kevin-guille/ChiroTool/issues/22)). Les tranches TE×10 d'un nom à millièmes gardent un seul bloc de 3 chiffres (`…_220000_000.wav` au lieu de `…_220000_000_000.wav`) et passent le contrôle des noms. Une nuit préparée avec la 0.8.6 et pas encore envoyée se répare en relançant « Préparer ». Une nuit déjà envoyée garde ses noms, ceux du portail.
- **Chemin trop long** ([#21](https://github.com/kevin-guille/ChiroTool/issues/21)). Sur un dossier profond (partage réseau), les fichiers de `Data_k` dépassaient la limite de Windows et la préparation s'arrêtait en cours de route. « Préparer » prévient maintenant avant de commencer, avec la marche à suivre. En lot, la nuit est ignorée avant tout renommage et le bilan la cite.
- **Nettoyer en lot.** Chaque nuit est d'abord simulée, puis un aperçu chiffré s'affiche : WAV supprimés sur WAV présents, volume, nuits refusées ou déjà nettoyées. La réponse par défaut est Non.
- **Expansion interrompue.** Une expansion coupée (ChiroTool fermé, PC éteint) est repérée. La nuit affiche « TE×10 interrompu », l'Upload est refusé et « Préparer » reprend l'expansion.
- **Initiales de la copie validée.** Elles se lisent et se changent dans Préférences → Général (1 à 5 lettres).
- **Exe vérifiable.** Le commit d'origine figure dans les propriétés de l'exe (Détails, Commentaires) et son empreinte SHA-256 est publiée ci-dessous. L'exe est construit avec des versions de bibliothèques figées et ne contient aucun chemin du poste de construction. Il pèse 29,9 Mo au lieu de 37,7 Mo : les bibliothèques dont ChiroTool ne se sert pas n'y sont plus.

## ⚡ Plus rapide

Mesures sur 40 nuits synthétiques (160 000 WAV) :

- **Nettoyer.** Une nuit de 3 865 WAV en 3,4 s au lieu de 15 s. Le tableur annoté d'une nuit de 14 860 contacts s'écrit en 3,5 s au lieu de 101 s.
- **Scan.** 40 nuits en 1,1 s au lieu de 4,4 s.
- **Onglet Activité.** 0,7 s au lieu de 2,5 s par calcul sur 300 000 contacts.
- **Export de nuits.** Estimation en 1,5 s au lieu de 6 s. Export xlsx du Registre en 0,45 s au lieu de 1,5 s.
- **Vérifier, récapitulatif du Nettoyage, CSV par nuit.** Plus d'accès disque par WAV : le gain se voit surtout sur disque USB.

## 🔧 Corrections

- **Nettoyer, plus sûr.** Il ne vise que le dossier `Data_k` de la nuit : une nuit sans `Data_k` local ne perd plus ses WAV bruts. Une nuit dont le tableur n'a aucun contact (analyse en échec sur le portail) est refusée dès la simulation. Un WAV que le portail n'a jamais reçu est gardé et compté à part (« absents du portail, gardés »). Une vérification en échec ne laisse plus la nuit « nettoyée ». Le tableur lu est celui de la participation de la nuit, copie validée comprise.
- **Manifest et Suivi.** Un manifest illisible (disque USB ou réseau momentanément absent) n'est plus remplacé par un manifest vide. Deux écritures simultanées ne corrompent plus le fichier Suivi, et ses formules RECHERCHEV sont gardées.
- **Renommage.** Un renommage qui ne change que la casse (`.WAV`, série) ne met plus le fichier en quarantaine.
- **TE×10.** Le moteur Python et l'extension Rust donnent les mêmes tranches, octet pour octet. Un WAV tronqué ou vide est une erreur de ce fichier, la préparation continue. Une date impossible dans un nom (30 février, 25 h) est refusée avec le nom en cause. Des WAV déjà en TE×10 sont refusés : rien n'est renommé ni écrit.
- **Envoi.** Un Summary qui couvre plusieurs nuits est borné à la nuit, et le n° de série part. La hauteur de micro n'est plus pré-remplie à 2 : vide, elle n'est pas envoyée. Une recherche de carré coupée (réseau, jeton expiré) n'annonce plus « aucun carré, créez-le ». Un lot relancé attend et télécharge les nuits déjà envoyées, comptées « déjà envoyées » au bilan.
- **Identifications envoyées.** Deux taxons d'un même son partent chacun sur leur contact. Une ligne modifiée dans Excel après envoi apparaît « modifiée ». Pendant un envoi, la saisie et la fermeture de la fenêtre sont refusées. Si le traitement de la nuit a été relancé sur le portail, l'envoi s'arrête et explique que le portail a effacé les identifications de cette nuit, et où restent les vôtres.
- **Registre et Sync.** Un état vide du portail n'efface plus rien. Deux participations ne sont plus reliées à la même nuit, et les participations des autres protocoles sont écartées. Une copie de `registry.db` est faite avant une fusion ou un dédoublonnage. Une Sync impossible (jeton, réseau) s'affiche en échec.
- **Synthèse et Activité.** Le taxon du validateur prime sur celui de l'observateur, puis sur Tadarida. Dans l'Activité aussi, l'interprétation `_Vu` se calcule nuit par nuit. 14 codes du portail absents de la liste des espèces sont classés.
- **Carte.** Un ajout de point fait au même moment sur un autre poste est signalé. La fenêtre « Ajouter un point » ne se ferme plus pendant la création. Pendant la frappe, la recherche ne propose que des communes ; adresses et lieux-dits se cherchent avec Entrée.
- **Sécurité.** Un texte qui commence par `=` n'est plus écrit comme une formule (exports, copie validée, tableur annoté du nettoyage, Suivi). Une coupure pendant l'envoi ne recopie plus l'adresse signée du stockage dans les messages ni dans `chirotool.log`. Un jeton collé est nettoyé (guillemets, espaces) et contrôlé avant d'être enregistré.
- **Interface.** Une fenêtre de suivi passée en arrière-plan revient devant à la fin du traitement. Fermer ChiroTool avec une vue Valider ouverte propose d'enregistrer. L'export de nuits compte parmi les traitements en cours. Le log Titley part avec la nuit exportée.

## 🗂️ Mise à jour des données

Rien à faire pour la mise à jour elle-même. Les vérifications sur les nuits déjà traitées sont en tête de ces notes.

- Dossiers, manifests et registre sont repris tels quels.
- « Absents du portail, gardés » et l'appariement de deux taxons d'un même son valent pour les tableurs téléchargés avec cette version.
- Nuit AudioMoth préparée avec la 0.8.6 : pas encore envoyée, relancez « Préparer » ; déjà envoyée, elle garde ses noms.
- Vérifiez vos initiales dans Préférences → Général : elles nomment la copie validée (`…_KG.xlsx`).
- La hauteur de micro n'est plus pré-remplie : saisissez-la dans le formulaire de participation ou dans Mes matériels.

## 📦 Installation

Téléchargez `ChiroTool.exe` ci-dessous (portable, Windows). Remplacez l'exe 0.8.6 : les dossiers de nuits déjà traités sont conservés.

Tutoriel : [https://kevin-guille.github.io/ChiroTool/](https://kevin-guille.github.io/ChiroTool/)

Changelog : [CHANGELOG.md](https://github.com/kevin-guille/ChiroTool/blob/main/CHANGELOG.md)

## ⚠️ Avertissement

Outil indépendant, compatible avec le protocole Vigie-Chiro Point Fixe via son API publique. Ce n'est pas un outil officiel du MNHN.

---

`ChiroTool.exe` : 29927357 octets, FileVersion 0.9.0.0, SHA-256 `59781E869F6BC69511B466BD7E22F0F43DDE0B8DA40A4BA15E2FDC7A1A9396E2`.
