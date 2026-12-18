# Spécification parcours : PointSelection, carte, logiciel externe (post-0.5)

| | |
|--|--|
| **Publié** | **v0.8.6**, Latest GitHub (2026-11-30, tag sur `354156d`) : §0.11 à §0.19, lots 1 à 7, carte, confort et suivi, scan et caches, point actif. Builds de test `0.8.6-rc.1` à `rc.6`, empreintes dans `CHANGELOG.md`. Exe final : 37704949 octets, SHA-256 `66B9BE9ED4BBD7121581B955AC6C70D38D819D959C96AD2DBD772821E9EC6208` (`docs/RELEASE_v0.8.6.md`). |
| **Statut** | **Livré** : v0.6.0 à **v0.8.1** (ancienne Latest, 2026-09-19). **Pré-release v0.8.2** (2026-09-24) : #11 gel du suivi batch, #13 choix sur la carte, #14 avancement du diagnostic, message Activité #12, libellés. **v0.8.5** (2026-10-26, ancienne Latest, tag sur `fc44307`) : les 0.8.3 et 0.8.4 ne sont pas publiées. Gardes de lot §0.6 lignes 5 à 8, journal, `Data_k` vide, #15, #19 (§0.8), sync, tableur, export (§0.9), seuil Activité #12 et listing du lot #14 (§0.10). Une seule instance (D14). L'asset exe a été remplacé le 2026-10-27 : il correspond à `331c7f6` (tuiles OSM), pas à l'arbre du tag. |
| **Ouvert** | **#13 seulement**, laissée ouverte le 2026-10-26 comme Benjamin l'a demandé. #12, #14, #15, #17, #18 et #19 sont fermées le même jour, réponses postées, correctifs dans l'exe 0.8.5. #16 est fermée aussi : la réponse dit que la pastille lit le dossier, et que la nuit du 12 août 2026 (carré 430827, Z1, passage 2) n'est pas relancée. Ne pas la rouvrir comme un oubli, et ne pas la compter comme réparée. #4, #7, #8, #9, #10 : ne pas relire le premier message (SPEC §0.1 à §0.4). #11 fermée. |
| **Date** | 2026-08-04 (conception) · 2026-08-07 (v0.6) · 2026-08-30 (v0.7) · 2026-09-03 (D13) · 2026-09-06 (P8) · 2026-09-08 (exe 0.8.0 : 409 + Win+D) · 2026-09-09 (Titley TE×10, Activité avec relecture du `_Vu`, pre-release GitHub [v0.8.0](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.0)) · 2026-09-10 (0.8.1 : scan export + pastille TE + #8) · 2026-09-16 (0.8.1 : #9 wizard, #10 Activité) · 2026-09-19 (Latest GitHub [v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1)) · 2026-09-24 (pré-release [v0.8.2](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.2)) · 2026-10-18 (build local v0.8.3, non publié) · 2026-10-22 (build local v0.8.4, non publié : §0.8 et §0.9) · 2026-10-26 (Latest GitHub [v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5), tag sur `fc44307` : §0.10, seuil Activité, listing du lot, réponses #12 à #19, #13 seule ouverte) · 2026-10-27 (asset v0.8.5 remplacé, commit `331c7f6`, tag inchangé : tuiles OSM) |
| **Contexte** | Issue [#3](https://github.com/kevin-guille/ChiroTool/issues/3) (retours terrain) + retours carte / meta + issues [#4](https://github.com/kevin-guille/ChiroTool/issues/4) / [#7](https://github.com/kevin-guille/ChiroTool/issues/7) / [#8](https://github.com/kevin-guille/ChiroTool/issues/8) / [#9](https://github.com/kevin-guille/ChiroTool/issues/9) / [#10](https://github.com/kevin-guille/ChiroTool/issues/10) / [#11](https://github.com/kevin-guille/ChiroTool/issues/11) |
| **Principe** | Pragmatisme — une vérité disque, peu de fichiers, parcours unifiés, libellés humains d’abord |

Ce document **prime** sur l’improvisation au codage. En cas de doute : revenir ici, ou amender le §8 avant de coder autre chose.

> Libellés publics (septembre 2026, revus le 30 novembre : aucun logiciel externe nommé). ChiroTool prépare, envoie, suit, archive et produit une synthèse de campagne. La case utilisateur s’appelle « Interprétation _Vu » et relit un fichier _Vu. Le calcul interne (`compute_mnhn_synthesis`) ne change pas. Le bouton d’écoute d’un WAV s’appelle « Ouvrir le son ».

**Public** : développeurs / mainteneur. Le tutoriel utilisateur (`TUTORIEL.md`) ne reprend les parcours qu’**après** livraison de chaque vague.

### 0.1 Issue #4 vs v0.8 (ne pas relire le 1er message comme backlog)

Le body du 17 août 2026 est **périmé**. Statut à la **v0.8** (plus le correctif TE×10 du 2026-09-09) :

| # | Demande | v0.8 |
|---|---------|------|
| 1 | Titley Swift / Ranger, rename + découpe 5 s | **Livré** 0.7.0 (noms). **Corrigé** 2026-09-09 : tout le son, pas seulement 5 s (Rust + `Data_k` tronqué). |
| 2 | Plusieurs exe en parallèle | **Non.** Mode Batch (une instance). D14. |
| 3 | Valider : tri colonnes | **Livré** 0.7.0 |
| 4 | Valider : filtre taxon observateur | **Livré** 0.7.0 |
| 5 | Nettoyer à droite de Valider | **Livré** 0.7.0 (`gui_app`, issue #4.5) |
| 6 | Vue session : bilan validés | **Livré** 0.7.0 (`X / Y`) |
| 7 | Doc : saucissonnage 5 s | **Livré** (tutoriel §6 / §12) |
| 8 | Graphes dans le logiciel externe en bout de chaîne | **Livré** 0.7 : 🌊 CSV nuits (optionnel) + 📊 Synthèse. Issue #7 : CSV + relecture du `_Vu` dans Synthèse et Activité. |
| 9 | Filtre chiros (Activité, etc.) | **Livré** 0.7.0 |
| 10 | Taxons observateur dans Activité | **Livré** 0.7.0 |

Interprétation _Vu : **Synthèse et Activité** (P8, D13). Même règle de relecture. ChiroTool prépare, envoie, suit, archive et fait une synthèse de campagne. La procédure de validation Vigie-Chiro se fait dans le logiciel externe optionnel. L’onglet Activité n’est pas l’évaluation d’activité du logiciel externe.

### 0.2 Issue #7 vs v0.8 (ne pas relire le 1er message comme backlog)

Le body du 31 août 2026 (plantage du logiciel externe + `_Vu` hors ChiroTool) est **périmé**.
La règle de relecture du `_Vu` est décrite dans les commentaires (2 sept, précisée 4 sept,
graphe Nyclei). Statut à la **v0.8** (rebuild 2026-09-09) :

| # | Demande | v0.8 |
|---|---------|------|
| 1 | « Ouvrir le CSV » plante à l’ouverture du CSV de nuit | **Livré** 0.7.1 : CSV copié à côté des WAV (`Data_k/`) |
| 2 | `_Vu` produit hors ChiroTool non reconnu | **Livré** 0.7.1 : `Nuit1_`, `Nuit_1_`, `Nuit_1-` ; harvest `Data_k/` → `chirosurf/` |
| 3 | Barre d'actions : Synthèse / CSV nuits hors cadre | **Livré** 0.7.2 : une ligne + glissement |
| 4 | Case « Interprétation _Vu » dans la Synthèse | **Livré** 0.8.0 (P8). Distinct de « Identifications validées seulement » |
| 5 | Bandes = confiance Tadarida, pas le temps | **Livré** 0.8.0 (D13 / P8, graphe Nyclei) |
| 6 | Même règle de relecture du `_Vu` dans l'onglet Activité | **Livré** 0.8.0 rebuild 2026-09-09 |

« Identifications validées seulement » = lignes écoutées. Ce n'est pas la
relecture du `_Vu`.

### 0.3 Issue #8 vs 0.8.1 (participation Titley)

Le body du 10 septembre 2026 (série / type / micro / horaires / T° du log
Titley absents de la participation Vigie-Chiro) est **livré ici**, pas
comme un reliquat du 1er message #4.

| # | Demande | 0.8.1 |
|---|---------|-----------|
| 1 | N° de série, type, micro dans la participation | **Livré** : `detecteur_enregistreur_serie` toujours envoyé ; type / micro depuis Mes matériels ; type lu dans le log si le parc est vide. Pas de micro inventé. `Anabat Ranger` dans la liste. |
| 2 | Heure début / fin d'enregistrement | **Livré** : `Recording start` / `Recording stop` du `log_*.csv` (sinon Summary / WAV). |
| 3 | T° du log Titley | **Livré** (fenêtre d'enregistrement, pas les 38 °C de journée). T° saisies à la main, si différentes, ne sont plus écrasées. POST à la création, PATCH si la participation existe déjà. |
| 4 | Nuits déjà analysées | **Livré** : Vérifier / Réparer compare et PATCHe les champs manquants (série, type, micro, horaires Titley, T°). Pas de `trigger_compute`. |

Le CSV log doit être **dans le dossier de session** (ou `Data/`), comme un Summary SM4.

### 0.4 Issues #9 et #10 vs 0.8.1 (16 septembre 2026)

| # | Demande | 0.8.1 |
|---|---------|-----------|
| #9 | Upload unitaire : wizard vide, participation non créée (batch OK) | **Livré** : formulaire dessiné d'abord, prefill en thread. Log Titley présent : pas de listing Data_k avant le wizard ni pour les dates. |
| #10 | Activité lente (rescan xlsx à chaque case), filtres morts, relecture du `_Vu` limitée aux taxons écoutés, un seul carré | **Livré** : cache RAM ; cases = recalcul mémoire ; `_Vu` racine de session et `Data_k/` ; listes de filtres depuis l'univers (les autres carrés restent) ; 1er scan sans descendre dans les WAV. |
| (annoncé #7) | Rouvrir le suivi d'upload après fermeture de la fenêtre | **Livré** : fermer = arrière-plan ; recliquer Upload rouvre. Détail #11 : §0.5. |

Release GitHub de cette version : [v0.8.1](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.1). Latest actuelle : [v0.8.5](https://github.com/kevin-guille/ChiroTool/releases/tag/v0.8.5).

### 0.5 Issue #11 vs 0.8.1 (suivi d'upload)

Le body du 16 septembre 2026 (Benjamin) : réouvrir le suivi, comportement
si on ferme ChiroTool, historique en direct, moins de Vérifier / Réparer.

| # | Demande | 0.8.1 |
|---|---------|-----------|
| 1 | Réouvrir la fenêtre de suivi | **0.8.1** : fermer = arrière-plan. **0.8.2** : `grab_release` avant de cacher (sinon l'interface ne reçoit plus les clics) ; le batch est enregistré et se rouvre. |
| 2 | Fermer ChiroTool pendant l'upload | **0.8.2** : confirmation. L'envoi local s'arrête. Tadarida déjà lancée côté serveur continue. |
| 3 | Historique en temps réel | **0.8.2** : tant que l'onglet Historique est ouvert et qu'un traitement tourne, rafraîchissement toutes les 4 s. |
| 4 | Éviter Vérifier / Réparer | Recliquer Upload reprend si l'app est restée ouverte. Après fermeture : Upload (reprise). Si la nuit est déjà analysée, Vérifier / Réparer ne reliste plus les WAV : il récupère le tableur. |

Rester **ouverte**. Pas un reliquat de #9.

### 0.6 Batch Préparer : dernières nuits « OK » sans renommage

**Interne.** Pas d'issue GitHub. Cible exe **0.8.2**.

Retour collègue (2026-09-19) : ~15 nuits en **batch ▶ Préparer**. Les 10–12
premières passent. Les dernières **ne sont pas renommées** mais le bilan
affiche **OK**.

Correctifs 1 et 2 : dans l'exe **0.8.2** (ils étaient sur `main`, pas dans l'exe 0.8.1).

| # | Cause | 0.8.2 |
|---|-------|-------|
| 1 | Bilan `n_ok` : une ligne `skipped` (meta incomplète, pas de wizard en batch) compte comme succès | **Corrigé** : `classify_batch_row` → OK / ignorée / erreur |
| 2 | Batch listait tous les WAV (`inspect_summary_vs_wav`) même avec un log Titley, × N nuits | **Corrigé** : log Titley → pas de listing Data_k |
| 3 | `try_auto_meta` liste encore les WAV + ouvre le Suivi Excel à chaque nuit | **Corrigé** : log Titley → pas de listing. Suivi parsé une fois (cache). L'horaire du log n'est pas remplacé par une ligne Suivi. |
| 4 | `rename` déjà marqué fait : warning, pas d'erreur, TE×10 continue | **Corrigé** : renommage et expansion déjà faits → nuit non retraitée, comptée OK. Renommage seul → expansion seulement. |
| 5 | WAV déjà nommés `Pass2`, méta à 1 : le lot réécrivait les noms | **Garde** : aucun fichier touché. La nuit est une erreur. Les suivantes continuent. |
| 6 | `Data_k` vide compté « déjà sur le serveur », Tadarida lancée | **Garde** : erreur avant de créer une participation. Pas un succès. |
| 7 | Jeton expiré au milieu du lot | **Garde** : les nuits suivantes ne partent pas. Upload reprend celles déjà commencées. |
| 8 | Fenêtre de lot modale : les nuits déjà faites sont inaccessibles | **Garde** : le suivi ne prend pas les clics (D14, une seule instance). Une nuit du lot en cours ne se relance pas. |

Les lignes 5 à 8 sont dans l'exe **0.8.5**. Les 0.8.3 et 0.8.4 ne sont
pas publiées. Elles ne sont pas dans l'exe publié 0.8.2.

Le batch n'ouvre **pas** l'assistant meta (thread). Une nuit sans carré /
point / passage / Suivi est **ignorée**, ce n'est pas un succès. Le journal
nomme chaque nuit ignorée (dossier et raison). Une préparation qui laisse
`Data_k` sans WAV est une erreur : pas de succès, drapeau d'expansion non
posé, Suivi non marqué pré-traitement OK. Une nuit déjà marquée préparée
n'est pas retraitée. Le journal et cette garde de préparation sont dans
l'exe 0.8.5.

Une nuit sans carré / point reste ignorée (pas de succès). Les erreurs
de lecture du manifest ou du Suivi sont écrites dans `chirotool.log`.
L'horaire lu dans un log Titley reste celui du log : une ligne Suivi
d'un autre jour ne donne pas son carré, et une ligne du même jour ne
remplace pas l'heure.

### 0.7 Pré-release 0.8.2 (24 septembre 2026)

Issues de Benjamin. Le calcul de relecture d'un `_Vu` ne change pas.
Pas de `trigger_compute` si l'état est PLANIFIE, EN_COURS, TERMINE ou FINI.

| Sujet | 0.8.2 |
|---|---|
| #13 Choix sur la carte | Le wizard remonte jusqu'à la fenêtre qui a `map_panel`. Plus de « Onglet Carte indisponible » alors que l'onglet existe. |
| #11 Gel après fermeture du suivi batch | `grab_release` avant de cacher la fenêtre. Le dialogue batch est enregistré : recliquer Upload le rouvre. |
| #14 Diagnostic long | Si le portail dit la nuit déjà analysée, pas de listing des WAV : téléchargement du tableur s'il manque. Sinon le statut affiche la page. « à reprendre » = tableur absent. Le miroir TE retenu est le dossier le plus fourni. |
| #12 Graphe Activité vide | Si les taxons cochés ne sont pas dans la vue, les plus présents de cette vue sont cochés (Top 5 compris). Case « Interprétation _Vu ». Même libellé « Identifications validées seulement » qu'en Synthèse. |
| Libellés | Plus de case « Méthode MNHN ». Le message sans WAV ne nomme plus le logiciel externe. |
| Dossiers déjà en cours | Pas de migration. Manifest, registre (schéma 3), Suivi Excel, WAV et participations restent. Un `Data_k` déjà présent ne ressort pas « incomplet » s'il manque des tranches de 5 s. Nuit déjà renommée et expansée : non refaite. État TERMINE ou FINI : pas de listing WAV, pas de `trigger_compute`. |

### 0.8 Build 0.8.4, livré avec la 0.8.5 (préparé le 18 octobre 2026)

Les gardes du §0.6 (lignes 5 à 8) et le tableau ci-dessous sont dans
l'exe **0.8.5**. Les 0.8.3 et 0.8.4 ne sont pas publiées. Ils ne sont
pas dans l'exe publié 0.8.2.

| Sujet | 0.8.5 |
|---|---|
| #15 Heures et météo avant l'envoi groupé | Le formulaire de métadonnées porte l'heure de début, l'heure de fin, les deux températures, le vent et la couverture. Re-deviner relit le log ou le Summary pour les heures et les températures, et laisse le vent et la couverture saisis. L'envoi groupé reprend ces valeurs. Il n'ouvre pas de formulaire et ne liste pas les WAV. Une heure vide n'est pas remplacée par 20:00 dans ce qui est enregistré. Deux nuits déjà renseignées restent distinctes : le lot et le correctif portail reprennent le carré, le point et les conditions de chaque nuit. Le dernier point créé ne remplit une nuit que si le carré ou le point manque encore, et seulement à l'ouverture du formulaire. |
| #19 Carrés d'autres observateurs | La carte affiche aussi les carrés où j'ai déjà une participation, et ceux déjà mémorisés. En choix de point, ces points restent cliquables dans les 5 km. Les miens sont verts, les autres violets. |

### 0.9 Build 0.8.4, livré avec la 0.8.5 (22 octobre 2026)

Ces trois correctifs sont dans l'exe **0.8.5**. Les 0.8.3 et 0.8.4
ne sont pas publiées. Ne pas les retirer du tutoriel ni de la note 0.8.5.

| Sujet | Règle |
|---|---|
| Sync API | Le fil qui télécharge n'appelle pas l'interface. Le compteur est lu sur le fil de l'interface, toutes les 200 ms, par paquets de 10. Pages de 99. Fermer la fenêtre annule sans écrire le registre. Appliquer enregistre le diff déjà calculé (`apply_sync_result`), sans second téléchargement. Une participation seulement présente sur le portail garde `vigiechiro_participation_id` et `api_etat`. |
| Tableur de validation | Un enregistrement réécrit `participation-<id>-observations_<initiales>.xlsx`. Les initiales déjà collées après `-observations` sont retirées, puis les initiales courantes sont remises. Une chaîne à deux suffixes ou plus (`_AB_AC`) est retirée à cet enregistrement s'il existe un tableur plus simple. Le téléchargement (`-observations.xlsx`) et une copie à un seul suffixe restent. Vérifier / Réparer écrit le nom canonique et n'ajoute pas de fichier si un tableur est déjà là. Ne pas rétablir l'empilement. |
| Export vers un autre compte | L'export copie `_session_manifest.json` tel quel. À l'envoi, si `vigiechiro_participation_id` n'est pas éditable par le jeton courant (403, 404, ou un autre observateur), il est écarté et une participation est créée sur le compte qui envoie. Un trou de réseau ou un jeton expiré garde l'identifiant. Sans identifiant dans le manifeste, ce contrôle ne change rien. Ne pas retirer l'identifiant au moment de l'export. |

### 0.10 Release stable 0.8.5 (26 octobre 2026)

Ces deux ajouts sont dans l'exe **0.8.5**. Une seule instance (D14).

| Sujet | Règle |
|---|---|
| #12 Confiance min. (Activité) | Menu « Confiance min. » : aucune, 50 %, 60 %, 70 %, 75 %, 80 %, 90 %. Une ligne sans `validateur_taxon` ni `observateur_taxon` est ignorée si `tadarida_probabilite` est absente ou inférieure au seuil. Une ligne déjà identifiée reste. Le menu est inutilisé si « Identifications validées seulement » ou « Interprétation _Vu » est coché. `use_mnhn` et `iter_mnhn_contacts` ne changent pas. La Synthèse garde son propre champ. Ce n'est pas l'évaluation d'activité du logiciel externe. |
| #14 Envoi groupé | Si `participation_status` vaut TERMINE ou FINI, `run_phase_upload` n'appelle pas `list_participation_files` et n'envoie pas les WAV. Tableur local absent : la phase 2 télécharge sans `run_phase_wait`. Tableur présent : la nuit est marquée envoyée. Une exception de lecture d'état, autre qu'un jeton expiré, ne saute pas le listing. Un jeton expiré renvoie `stop_batch`. Une nuit terminée sur le portail n'est pas revérifiée fichier par fichier. |
| Carte OSM | Les tuiles partent avec le User-Agent ChiroTool vers `https://tile.openstreetmap.org`. Une réponse avec l'en-tête `x-blocked` n'est pas affichée, même en HTTP 200. Le User-Agent `TkinterMapView` est refusé par le serveur (image « Access blocked »). Le test de la suite couvre ce refus. L'exe publié le 2026-10-27 (`331c7f6`) l'inclut. Le tag reste sur `fc44307`. |

### 0.11 Lot 1 : la méta suit les fichiers (non publié, 25 novembre 2026)

Test terrain du 23 novembre : dossier et WAV en Z5, méta en Z4 après un
passage dans le formulaire (dernier point créé). Préparer répondait
« déjà préparée », l'Upload aurait créé la participation en Z4. Issue #21 :
carré « 4 » complété en 000004.

| Sujet | Règle |
|---|---|
| Préparer | `rename_session` refuse un carré ou un point déjà écrits dans les noms et différents de la méta (`identity_conflict`), comme le passage. `force` (CLI) reste la seule sortie. Une nuit déjà préparée n'ouvre plus la fenêtre de traitement et sa méta n'est pas réécrite. |
| Upload | `run_phase_upload` compare la méta, avec le point de `participation_payload`, au nom d'un WAV de `Data_k` (`files_identity_conflict`), avant tout appel au portail. Écart : erreur, pas de participation, le lot continue. Noms bruts : pas de contrôle. |
| Écart dans la fenêtre | Préparer, Upload : proposition de reprendre carré, point et passage des fichiers (`align_manifest_on_files`). Aucun fichier renommé. GPS, commune et identifiant de carré d'un autre point retirés. Métadonnées : enregistrer un écart demande confirmation. |
| Formulaire | Le champ saisi gagne : un point retenu n'est fusionné que s'il a le même carré et le même point (`selection_matches_fields`). Le menu des points récents suit les champs. |
| N° de carré | `normalize_site_input` : 6 chiffres, ou 5 (département 01 à 09). « 4 » est refusé. `validate_meta` refuse un carré en 00. |

Pas de migration. Une nuit déjà incohérente est refusée à l'Upload, avec
la correction proposée. Une nuit cohérente ne voit aucune différence.

Relecture indépendante (25 novembre 2026) : la méta ET le point de
`participation_payload` sont comparés aux fichiers. L'alignement écrit la
méta complète avant `align_manifest_on_files`. Carré changé : la
participation de l'ancien carré est écartée et signalée. Point seul :
l'Upload repousse le point de la participation existante. Registre : une
ligne archivée ne suit pas un dossier renommé. Vérifier / Réparer : la
sonde 409 n'a lieu que si le lancement de l'analyse est confirmé.

### 0.12 Lot 2 : erreurs, journal, arrière-plan (non publié, 25 novembre 2026)

| Sujet | Règle |
|---|---|
| Fenêtre de suivi | `RunDialog` : le fil de travail n'appelle jamais Tk. `log` et `update_progress` remplissent une file, `_pump` la relit toutes les 100 ms sur le fil de l'interface. La signature du worker est lue avant l'appel (`_accepts_progress`) : un `TypeError` interne ne relance pas le traitement. |
| Erreurs | `error_lines` : `error` et `errors` sont affichés en clair, sans doublon, avec le chemin du journal. Chaque fin de traitement est écrite dans `chirotool.log` (logger `chirotool.run`), avec le titre de la fenêtre. |
| Arrière-plan | `background_message(kind, label)` : local (Préparer, Nettoyer), envoi, lot, attente Tadarida. Seule l'attente parle des serveurs. `is_wait_label` : seulement « wait Tadarida ». Recliquer sur une nuit en arrière-plan rouvre sa fenêtre. |
| Lot | Une erreur d'attente ou de téléchargement en phase 2 est une erreur du bilan. Fin de lot : rafraîchissement. Une fenêtre de lot terminée n'est pas détruite par un clic sur une de ses nuits. |
| Sorties | `_StdoutRouter.bound()` / `pipeline._thread_stdout()` : les fils lancés par un traitement écrivent dans sa fenêtre. La progression `\r` du téléchargement n'est écrite qu'en console. |
| Fermeture | Fermer pendant un traitement nomme les traitements, puis arrête le processus (`os._exit`) après la libération du verrou. Les erreurs Tk (`report_callback_exception`) vont au journal. |
| Exceptions | Une lambda lancée après un `except … as e` ne lit plus `e` (effacé en fin de bloc). Un test parcourt le code. |

### 0.13 Lot 3 : Vérifier / Réparer (non publié, 25 novembre 2026)

| Sujet | Règle |
|---|---|
| Nuit seulement préparée | `participation_id_for_session` (manifest, sinon nom du tableur). Sans identifiant : la fenêtre explique « pas encore envoyée, ☁ Upload », sans diagnostic réseau. `diagnose_and_repair_session` rend `not_uploaded`, sans lire les WAV ni appeler le portail. |
| Diagnostic | `apply=False` n'écrit ni disque, ni registre, ni portail. La sonde 409 (POST puis DELETE d'une fiche) est reportée (`probe_deferred`) : lancer l'analyse est proposé sous condition, la sonde tourne à l'application, et `trigger_compute` reste interdit si elle ne confirme pas. |
| Nuit TERMINE / FINI | Rapport : serveur « non listé », couverture « non comparée ». Le drapeau « uploadé » proposé ne se présente pas comme une couverture vérifiée. |
| Drapeau analysé | `record_action("fetch_observations", ok)` pose `flags.analyzed`. Le rapport compte un tableur présent comme nuit analysée. |
| Registre | Une lecture d'état en échec n'écrit ni `api_etat` vide ni `last_api_sync_at`. |

### 0.14 Lot 4 : registre (non publié, 25 novembre 2026)

Schéma inchangé (version 3), pas de migration.

| Sujet | Règle |
|---|---|
| Scan | `feed_from_scan` : nouvelle ligne = insertion complète. Ligne connue = `_scan_updates` seulement (chemin, campagne, WAV, renommé, expansé, nettoyé, identité et participation du manifest si renseignées). « Envoyé » et « analysé » ne redescendent pas. Commentaires, colonnes personnalisées, archivage, météo, CP restent. |
| Dossier renommé | `_find_moved_row_locked` : une ligne dont le dossier n'existe plus, pas un fantôme, même participation ou même carré, point, passage et jour, change d'identifiant. Plusieurs candidates : rien n'est deviné. |
| Import Suivi | Nuit connue : `_import_updates` complète les champs vides, drapeaux vers « fait » seulement, commentaire si absent. |
| Fusion | `load_custom_fields` décode un JSON encodé deux fois. `source`, `ident_pushed`, `ident_total` sont repris. |
| Doublons | La simulation compte les fusions. Plusieurs participations différentes : signalées dans `conflicts`, pas fusionnées. Orpheline retirée seulement si vide (`_orphan_is_disposable`). Colonnes personnalisées des doublons reprises par la gagnante. |
| Commentaire | Clic droit et double-clic : même éditeur pré-rempli. |

### 0.15 Lot 5 : carte (non publié, 25 novembre 2026)

| Sujet | Règle |
|---|---|
| Tuiles | `tile_cache` : session HTTP par fil (`thread_session`), `host_slots` (OSM 2, autres 4). User-Agent ChiroTool et refus `x-blocked` inchangés (`fetch_map_tile`). Écriture dans `map_cache.db`, table `tiles` de tkintermapview, date dans `chirotool_tile_fetch`. Fraîche moins de 7 jours, ancienne resservie hors réseau, refusée jamais écrite. Plafond 20 000 au démarrage (`prune`). |
| Sites | `map_sites_cache.json`, lié à l'empreinte du jeton (le jeton n'est pas écrit), 30 jours. Affichage immédiat, actualisation en fond (`_on_sites_refreshed`, sans recentrer). Carrés étrangers : 4 appels à la fois. Jeton expiré : message, points en cache gardés. Point créé : `add_point_to_sites`, puis actualisation. |
| Choix de point | `_pick_center` : le filtre 5 km survit aux redessins. Commune lue seulement si déjà en cache (pas d'appel Nominatim sur le fil de l'interface). |
| Zoom | Une seule boucle `_check_zoom` (`_zoom_watch_on`). |
| Focus session | `focus_on_session` : si `_resolve_focus_from_session` échoue, `_fetch_focus_site_async` (site par `vigiechiro_site_id`, sinon `find_site_by_numero`), une nuit, au clic. `_on_focus_site_fetched` : réponse d'une autre nuit ignorée, carré ajouté à `_sites_cache` et retenu (`_remember_external_site_id`), sinon centre `grille_stoc.centre` (`[lon, lat]`, alors que les localités sont `[lat, lon]`) au zoom 13. `_show_focus` attend une largeur de carte > 1. |
| Fiche point | `_show_point_popup` : hauteur = `frame.winfo_reqheight()` divisée par `_get_window_scaling()` (geometry() de CTk remultiplie), plafonnée à la carte. Liste : `CTkFrame(height=1)` jusqu'à 10 nuits, `CTkScrollableFrame` au-delà. `_build_session_row` : une ligne (date, passage, matériel, météo). |
| Commune | `commune_search` : geo.api.gouv.fr (`nom` ou `codePostal`, `boost=population`), secours `nominatim_search`. `reverse_commune` : même ordre. Même format de résultat, clé `short` en plus. |
| Pages | `VigieChiroClient.fetch_all_pages` : page 1, puis pages 2 à N par 4 fils, ordre gardé, une page en échec lève. `_fetch_sites` : `/moi/participations` et les carrés étrangers mémorisés partent avec `/moi/sites` ; `on_own_sites` dessine les carrés du compte quand rien n'est affiché (`_on_own_sites_early`, jamais écrit dans le cache, pas de second recentrage). Pas de préchargement de tuiles : la politique OSM l'interdit. |

2e relecture (25 novembre 2026) : erreur HTTP ou contenu illisible, la
tuile ancienne du disque est servie ; 429 et 5xx ne sont pas mémorisés.
`use_database_only` sert toute tuile en base. Chargements de sites
numérotés (`_sites_load_seq`) : un résultat dépassé est ignoré et n'est
pas écrit dans le cache. Alignement : `align_manifest_on_files` passe
avant le complément de méta, une participation n'est écartée que si le
manifest portait un autre carré, un point changé pose
`participation_point_pending`, envoyé une fois seul par l'Upload.

### 0.16 Lot 6 : API du portail et robustesse (non publié, 25 novembre 2026)

Vérifié dans le code source du backend (`Scille/vigiechiro-api`).
Contrainte de Kevin : 400 à 1 500 nuits par historique, aucune requête
par nuit dans les parcours courants (ouverture, scan, Sync).

| Sujet | Règle |
|---|---|
| Points | `point_accepted_by_portal` : A1 à H2, ou Z suivi d'un nombre à partir de 1. `validate_meta` refuse les autres avant tout renommage. |
| Créations | `retry_ambiguous=False` sur `POST /sites`, `POST …/participations`, `POST …/compute` : pas de relance après un délai de lecture dépassé ou un 5xx (relance si connexion impossible ou 429). |
| Participation | Création sans réponse : `_find_existing_participation` relue, participation reprise si elle existe, sinon erreur claire. Recherche par `iter_site_participations` (carré seul, observateur du jeton), repli sur tout le compte. |
| Tadarida | Lancement sans réponse : état relu, PLANIFIE / EN_COURS / RETRY valent succès. RETRY n'est jamais relancé. Cause d'un ERREUR (`treatment_error_summary`, dernière ligne de `traitement.message`) dans l'attente et dans Vérifier / Réparer. |
| Reprise d'upload | `GET /participations/<id>/pieces_jointes?wav=true`, fichiers `disponible` seulement ; ne jamais passer `wav=false`. Repli sur l'ancienne chaîne si la route manque. |
| Profil | `me()` : `/moi` puis `/utilisateurs/moi`. Jamais le premier élément d'une liste. |
| Jeton | Valable 14 jours (tutoriel corrigé). |
| Non-régression | `align_manifest_on_files` : participation écartée, drapeaux `uploaded` et `analyzed` remis à faux. `_send_pending_point` aussi pour une nuit déjà envoyée. Vérifier / Réparer : liste vide = rien sur le serveur, sonde seulement si la liste échoue. `_run_upload` : pas de contrôle méta / fichiers si `is_done("upload")`. Doublon : réponse du carré sans `observateur`, parcours du compte. |
| Relecture | `_request_never_sent` : ConnectTimeout, connexion refusée, DNS relancés même pour une création. `pieces_jointes` : seuls 404 et 405 basculent sur l'ancienne chaîne. Création sans réponse : recherche `strict=True` avec le point du formulaire ; recherche en échec, message « regarde le portail avant de relancer ». `rename_session` : idempotence avant validation. Upload : point hors règle refusé avant tout appel. Carte : `_suggest_next_point_name` et `_on_validate` suivent `point_accepted_by_portal`. Registre : `_same_night_after_rename` (même parent, carré, jour, participation). |
| Dates | Envoyées en heure locale étiquetée GMT, relues telles quelles : les jours comparés sont cohérents, ne pas convertir en UTC d'un seul côté. |

### 0.19 Point actif (non publié, 30 novembre 2026)

| Sujet | Règle |
|---|---|
| Préremplissage | `should_prefill_from_active` : seulement si carré **et** point sont vides. Jamais de mélange avec un carré ou un point déjà connu. |
| Oubli | `SessionMetaWizard._forget_active_point_if_other` à la validation : point actif différent du carré + point validés → `clear_active_point()`. Bouton « Oublier le dernier point » (`_on_forget_active_point`) : efface, et vide les champs s'ils venaient du point actif (`_prefilled_from_active`). |
| Comparaison | `active_point_matches` : carré zéro-paddé à 6 chiffres, point sans casse. |

### 0.18 Confort et suivi (non publié, 25 novembre 2026)

| Sujet | Règle |
|---|---|
| Jeton | `_check_token_async` 2,5 s après l'ouverture et à la fermeture des Préférences (`_recheck_token_when_closed`) : `me()`, `TokenExpiredError` donne le bandeau `token`. Pas de jeton ou réseau en doute : rien. |
| Bandeaux | `_set_notice(key, …)` / `_clear_notice(key)` dans `_notice_box` (toolbar, ligne 1), cachée si vide. |
| Analyses | `_poll_pending_analyses` : 1 min puis 10 min. `flag_pending_fetch` et pas `flag_analyzed`, nuit sans fenêtre ouverte, 30 au plus, `check_pending_analyses` (une requête par nuit, arrêt au jeton expiré). `_analysis_seen` évite les répétitions. Rien si le bandeau jeton est affiché. |
| Sync | `sync_from_api` passe par `fetch_all_pages(on_progress, cancel)` ; `FetchCancelled` donne « synchronisation annulée ». |
| Activité | `_COPY_SUFFIX_RE` (« (1) », « - Copie », « - Copy ») avant le regroupement par participation. |
| Scan | `_files_with_suffixes` (os.scandir, nom filtré avant `is_file`) pour `find_summary_file` et `_collect_annexes` ; `_find_data_k_subdir`, `_find_raw_wav_subdir`, `_has_session_markers`, `_dir_has_wavs` testent le nom avant `is_dir`/`is_file` : aucun appel disque par WAV (17 ms par nuit mesurés). Règle pour toute boucle sur un dossier de nuit : nom d'abord, disque ensuite. |
| Tuiles | `tile_cache` : `PRAGMA synchronous=NORMAL` (WAL), pas de fsync par tuile. |
| Tableurs | `ObservationTableCache(disk=TableDiskCache(config_dir()/"observation_tables.db"))` : clé chemin + `st_mtime_ns` + taille + `TABLE_CACHE_FORMAT` (à augmenter si `load_observation_table` change). JSON compressé, dates typées (`_encode_cell`), jamais de pickle. Erreur de cache : on relit le fichier. Plafond 5 000 tableurs (`prune`, moins récemment utilisés). |
| Caches | `gui_config.cache_dir()` (`%LOCALAPPDATA%\ChiroTool`, portable : `config_dir()`) et `cache_file(nom)` (déplacement unique depuis `config_dir()`, `-wal`/`-shm` compris) pour `map_cache.db` et `observation_tables.db`. Tableurs : `TABLE_CACHE_FORMAT = 2`, colonne `fp` (`table_fingerprint` : taille + 4 Ko de début + 64 Ko de fin) ; `sqlite3.DatabaseError`, `_quarantine` renomme en `.corrompu-<date>` une fois par session. `fetch_all_pages` : seconde tentative par page (pas pour jeton, 403, 404), pages lues au-delà du total initial si la dernière est pleine. |
| `_Vu` | `harvest_vu_sidecars` : `os.scandir`, seuls les `.csv` ; `chirosurf/` créé seulement pour y copier. L'onglet Activité ne refait le parcours que si un `_Vu` a été copié. |
| Doublons | `deduplicate` : orpheline locale sans participation, dossier disparu, `_renamed_twin_locked` (même parent, dossier présent, même `n_wav` > 0, unique), `_carry_notes_locked` (ajout, jamais écrasement), puis `archived=1`. |

### 0.17 Lot 7 : onglet Activité (non publié, 25 novembre 2026)

| Sujet | Règle |
|---|---|
| Sources | `discover_activity_sources` garde un seul tableur par participation (`_one_table_per_participation`, clé `observations_base_stem`), choisi par `pick_observations_xlsx` : copie à initiales, la plus récente. Les `_Vu` gardent leur règle (priment sur la nuit). |
| Seuil | `_threshold_applies` : sans effet avec validées seulement, taxons observateur ou interprétation _Vu ; le menu est alors grisé et le sous-titre ne cite pas le seuil. |

---

## 0. Décisions actées

| # | Décision |
|---|----------|
| D1 | **PointSelection** = contrat unique (récents / pick carte / saisie manuelle → meta). |
| D2 | **Pas de double carte** : le module carte existant a deux *intentions* (browse vs pick), un seul code. |
| D3 | **CSV par nuit lazy** : dossier `chirosurf/` créé à la demande, 1 CSV / nuit biologique. |
| D4 | **1 dossier session = 1 participation** (souvent multi-nuits). On ne scinde pas le FS en N sessions-nuits. |
| D5 | **Export en 3 modes** : Léger / Travail / Complet (pas une usine à cases). |
| D6 | **Libellés humains d’abord** ; n° de carré / Zx en secondaire (toujours visibles). |
| D7 | **« 📍 Carte » (vue session)** : **on garde le bouton**, on le **répare** — pas de France vide. Voir §2. |
| D8 | Coordonnées GPS **persistées** dans le manifest de session dès qu’un point est choisi/créé/réutilisé (sinon « Voir sur la carte » reste fragile). |
| D9 | Validation contact par contact **optionnelle et conservée** dans ChiroTool. Elle est distincte de la procédure de validation Vigie-Chiro, réalisée dans le logiciel externe optionnel (CSV par nuit, D3). |
| D10 | Rayon de chargement mode **PICK** = **5 km** (constante unique, ajustable plus tard si retour terrain). |
| D11 | Naming CSV nuit : **préfixe** `Nuit{n}_` + stem d’origine (voir §1.2.1) : aligné usage Benjamin + contrainte du logiciel externe `_Vu`. |
| D12 | **Nuit biologique = coupure à midi, jamais à minuit.** Une pose soir + matin = **une** nuit. Le sélecteur Synthèse n'apparaît que s'il y a **plusieurs soirs**. Voir §1.2.2 — **non négociable**. |
| D13 | **Interprétation _Vu** = relecture d’un fichier `_Vu` déjà produit dans le logiciel externe, avec un seuil couvrant 75 % du pool et des bandes de **confiance Tadarida** (pas des paquets chronologiques). Case « identifications validées seulement » = contacts **écoutés** (inchangée). Case distincte « Interprétation _Vu ». Voir P8. **Livré Synthèse + Activité.** |
| D14 | **Pas plusieurs exe.** Une instance, le mode **Batch** enchaîne les nuits (issue #4 point 2). Thomas : déjà résolu par la case Batch. Ne pas rouvrir. |

---

## 1. Contrats de données (cibles)

### 1.1 PointSelection (mémoire de travail + dernier choix)

```
PointSelection {
  label_humain   # "Vif · Z1 · carré 381009" (+ "autre obs." si besoin)
  site_numero    # 6 chiffres Tadarida / STOC
  point_code     # Z1, A2…
  lat, lon       # obligatoires dès qu’on sort du pick/create/reuse
  site_id        # id API Vigie-Chiro (si connu)
  provenance     # mine | other | created
  commune        # optionnel, reverse geocode ou Nominatim
}
```

- **Retour de valeur** vers le wizard meta (contrat principal).
- **active_point.json** = cache du dernier PointSelection (reprise, badge ★) — **bonus**, pas pilier.
- À la validation meta / prepare : **écrire lat/lon (+ site_id, point, numero)** dans le **manifest session**.

### 1.2 Fichiers session (vérité + dérivés)

```
<session>/
  _session_manifest.json          # vérité méta (+ lat/lon point une fois connus)
  participation-…-observations.xlsx
  Data_k/   Data/                 # audio
  chirosurf/                      # ABSENT par défaut ; créé au 1er export de CSV
    Nuit1_<stem>-observations.csv
    Nuit1_<stem>-observations_Vu.csv   # produit par le logiciel externe (même dossier)
    Nuit2_<stem>-observations.csv
    …
```

- Nuit = **nuit biologique** (coupure à midi, **D12**) — validé sur les CSV Benjamin (8000 + 7839 = multi).
- Ordre `Nuit1`, `Nuit2`… = ordre chronologique des nuits bio dans la participation.
- UI : toujours afficher aussi la **date** (`28/07 · Nuit 1 · ~8000 contacts`).
- Régénérer les CSV **bruts** = OK (écraser). **Ne jamais écraser un `_Vu`** sans confirmation.
- Parcours dans le logiciel externe (forum Yann T.) : on ouvre le CSV **sans** `_Vu` ; le `_Vu` est mis à jour dans le **même dossier** ; pour reprendre, rouvrir le brut.

#### 1.2.1 Naming CSV — décision (D11) + sources

**Contrainte du logiciel externe** (forum, fil téléchargement du logiciel externe) : le fichier validé est le même stem avec suffixe **`_Vu` juste avant `.csv`**. Tant que le `_Vu` reste à côté du brut, on peut poursuivre en rouvrant le CSV *sans* `_Vu`.

**Demande Benjamin (issue #3)** : scinder « en gardant son **nom d’origine à la fin** » pour que le logiciel externe le lise encore.

**Fichiers qu’il a fournis** (usage réel + round-trip `_Vu` prouvé) :

```
Nuit_1_<id>-participation-<id>-observations.csv
Nuit_1_<id>-participation-<id>-observations_Vu.csv
Nuit_2_…  (idem)
```

→ marqueur de nuit en **préfixe**, stem portail **à la fin**, `_Vu` inséré avant `.csv`.

#### 1.2.2 Règle de la nuit biologique (D12) — ne plus recasser

**Une nuit d'enregistrement = midi → midi suivant.** Pas minuit. Pas la date
du dossier session. Pas deux dates calendaires.

| Situation | Nuits | Sélecteur Synthèse |
|-----------|-------|--------------------|
| Pose 21 h le 16 → 6 h le 17 | **1** (nuit du 16) | **absent** |
| Deux soirs (16 au soir **et** 17 au soir, ≥ midi le 17) | **2** | Nuit 1 / Nuit 2 / toute la participation |
| Découpage 16 / 17 à **minuit** | **interdit** | — |

**Anti-patterns (déjà vu en 0.7.1, corrigé 0.7.2) :**

- Fallback `YYYYMMDD` **sans heure** quand le parse du nom échoue → le matin
  du 17 devient une Nuit 2. **Interdit.** Si l'horodatage est illisible, la
  ligne se rattache à la nuit connue (ou une seule slice), elle n'en crée pas.
- Ancre `$` trop stricte sur le timestamp (espace, pas d'extension, suffixe
  Tadarida) → même chute dans le fallback calendaire. Parser **tolérant**.
- Afficher le menu Nuit dès qu'il y a deux **dates calendaires**. Le menu ne
  s'ouvre que si `split_rows_by_biological_night` rend **plus d'une slice
  après coupure midi**.
- Barre d'actions session trop longue pour l'écran : **ne pas** passer à deux
  rangées. Une ligne + **glissement horizontal** (curseur / molette). Boutons
  CSV nuits **sous** le libellé, à gauche.

Code : `activity_graph.parse_filename_time` + `_night_date_iso` (cutoff 12 h) ;
`chirosurf_nights.biological_night_key` / `split_rows_by_biological_night`.
Tests : `TestChiroSurfNights.test_overnight_spanning_midnight_is_one_night`
(+ trailing junk, Titley, unknown sans Nuit 2). Fixtures Benjamin = **vrai**
multi-nuits (2 soirs), pas le cas overnight.

**Forum [t483 — plusieurs nuits consécutives](https://vigie-chiro.forumactif.com/t483-chiro-surf-analyser-plusieurs-nuits-consecutives)** (Yann T. / Yves Bas / LouSauvajon) :

| Point | Implication pour nous |
|-------|------------------------|
| Unité référentiels = **nuit unique complète** | Split par nuit bio = bon chemin (pas un caprice) |
| Le logiciel externe « oblige pour l’instant à scinder **avant** » pour une validation optimisée propre | Notre split lazy est aligné Team Chiro / usage terrain |
| Alternative v4.1+ : valider un multi-nuits d’un coup avec **biais** (moyenne, favorise « modéré », ≤ ~5 nuits) | On ne s’y appuie pas comme défaut ; on reste sur 1 CSV / nuit |
| Idéal protocolaire (Yann) : 1 nuit → 1 participation → 1 CSV → 1 `_Vu` | ChiroTool ne force pas à re-découper les participations VC ; on scinde **en local** pour le logiciel externe |
| Pas de **convention de nom officielle** pour les scissions | On s’aligne sur l’exemple Benjamin (seul round-trip `_Vu` multi-nuits en notre possession) |

**Variante « `_Nuit1` en fin de nom »** (`…-observations_Nuit1.csv`) : probablement OK pour le logiciel externe (`…_Nuit1_Vu.csv`), mais :

- contredit la formulation issue #3 (« nom d’origine **à la fin** ») ;
- s’éloigne des fichiers que Benjamin a déjà produits et validés ;
- un peu plus pénible à reconnaître dans l’explorateur (tout se ressemble jusqu’au bout).

**Convention retenue (D11)** :

```
Nuit{n}_{stem_origine}.csv
Nuit{n}_{stem_origine}_Vu.csv     # écrit par le logiciel externe
```

Ex. :

```
chirosurf/Nuit1_444976…-participation-…-observations.csv
chirosurf/Nuit1_444976…-participation-…-observations_Vu.csv
```

- `{n}` = 1, 2, 3… (chrono).
- Date de nuit = **métadonnée UI** (+ éventuellement fichier index JSON interne si besoin) ; pas obligatoire dans le nom si le stem d’origine + NuitN suffisent. Si un jour on veut le tri purement alphabétique par date : `Nuit{n}_{YYYYMMDD}_{stem}` — **non requis en v1**.
- Constante rayon pick : **`PICK_RADIUS_KM = 5`**.

### 1.3 Export (3 modes)

| Mode | Contenu | Usage |
|------|---------|--------|
| **Léger** | manifest + xlsx + `chirosurf/` + sidecars / stats | synthèse, relecture, collègue |
| **Travail** | Léger + **Data_k** | validation acoustique hors poste |
| **Complet** | Travail + **Data** | archive / reprocess |

Les CSV par nuit sont cheap (≈ 0,5-2 Mo/nuit) : toujours emportés s’ils existent dans le mode Léger+.

---

## 2. « 📍 Carte » depuis la vue session (aparté intégré)

### 2.1 Constat (bug actuel)

- Bouton **📍 Carte** → onglet Carte + `load_sites_async()` + `focus_on_session` après **300 ms**.
- `focus_on_session` ne regarde que `_sites_cache` (points **API user** déjà chargés).
- Si le cache n’est pas prêt, ou point d’un **autre obs.**, ou pas de match site/point → message « non géolocalisé » et **vue France** : inutilisable.
- Charger **toute** l’API user **uniquement** pour recentrer un point est disproportionné (Benjamin : beaucoup de points).

### 2.2 Décision : garder le bouton, changer la stratégie

**Ne pas retirer** le bouton : le besoin (« où est cette nuit ? ») est légitime.  
**Ne pas** dépendre d’un full-fetch API pour ce geste.

#### Comportement cible — mode **FOCUS session** (browse, pas pick)

1. Bascule onglet **Carte**.
2. Résout les coordonnées du point de la nuit, **dans cet ordre** :
   1. `lat`/`lon` dans le **manifest** de la session (D8) ;
   2. sinon PointSelection / active_point frais **même site+point** ;
   3. sinon entrée déjà en cache carte (sites chargés) ;
   4. sinon : message clair *« Coordonnées inconnues — utilisez une fois “Choisir sur la carte” ou le pick pour les mémoriser »* + **pas** de zoom France trompeur (rester vue courante ou France seulement si 1ʳᵉ ouverture carte sans focus).
3. **Centre + zoom** (~15) sur ce point.
4. Marqueurs affichés pour ce focus (sans attendre le bulk API) :
   - **Tous les points du même projet/dossier (campagne)** pour lesquels on a déjà des coords (manifests des sessions du contrat / parent) — marqueurs discrets ;
   - **Point de la nuit cliquée** mis en avant (couleur / taille / popup auto ou status « 📍 Vif · Z1 · cette nuit »).
5. Chargement API user **non bloquant** et **non requis** pour ce focus. S’il arrive plus tard et enrichit le cache, tant mieux ; il ne doit pas retarder ni casser le recentrage.

#### Ce qu’on refuse ici

- Timeout magique 300 ms + espoir.
- Full download de tous les sites VC pour un seul focus.
- Bouton zombie qui ouvre la France.

#### Lien avec le mode pick

| Intention | Entrée | Charge | But |
|-----------|--------|--------|-----|
| **FOCUS** | 📍 Carte (vue session) | Local (manifests campagne) + highlight | « Où est *cette* nuit ? » |
| **PICK** | Wizard meta → « Choisir sur la carte… » | Commune + mes points ~5–10 km ; au create : points du **carré** (moi + autres) | Choisir / créer / réutiliser un point → retour PointSelection |
| **BROWSE** | Onglet Carte libre | Cache sites user (existant) | Exploration / historique saison |

---

## 3. Parcours utilisateurs figés

Légende fichiers : `+` créé · `~` modifié · `=` inchangé · `→` lecture seule.

---

### P1 — Préparer une nuit, point déjà connu (happy path rapide)

**Acteur** : observateur qui refait un point habituel.

1. Sélectionne la nuit dans la liste → vue session.
2. **▶ Préparer** → meta devinée OK **ou** wizard avec **⭐ Récents** (libellé humain).
3. Choisit le récent → champs site/point (et lat/lon si connus) remplis.
4. Complète date / passage / enregistreur si besoin → **Valider**.
5. Rename + TE10 comme aujourd’hui.

**Fichiers** : `~` manifest (meta + lat/lon si absents) · `+`/`~` Data_k.

**Hors scope P1** : pas de `chirosurf/`.

---

### P2 — Préparer : choisir / créer le point sur la carte (pick)

**Acteur** : nouveau lieu, ou point d’un collègue, ou refus des numéros de carré en premier.

1. **▶ Préparer** (ou **✎ Métadonnées**) → wizard.
2. Clic **🗺️ Choisir sur la carte…** → carte en **mode PICK** (focus UI, pas un clone de module).
3. Recherche **commune / lieu** (Nominatim existant) → zoom.
4. Charge **mes points dans 5 km** (`PICK_RADIUS_KM = 5`, D10). Les points d'un carré d'un autre observateur, là où j'ai déjà une participation, entrent dans ce rayon et restent cliquables.
5a. **Clic marqueur existant (mien)** → confirmer → **PointSelection** → retour wizard, champs remplis.  
5b. **Clic vide / Créer ici** → résolution carré STOC (API) →
    - aperçu **tous les points du carré** (vert = moi, orange = autres) ;
    - si proche d’un existant → proposer **réutiliser Zx** (distance, logique actuelle) ;
    - sinon → **créer** mon point ;
    - confirm API → PointSelection → retour wizard.
6. Valide meta → prepare.

**Fichiers** : `~` active_point (cache) · `~` sites externes si other · `~` manifest session (lat/lon + ids).

**Échecs acceptables** : pas de token → message + lien préférences ; hors grille STOC → stop avec explication (déjà en place).

---

### P3 — « 📍 Carte » depuis une nuit déjà préparée (focus)

**Acteur** : « Je veux voir où est cette session dans mon dossier. »

1. Vue session → **📍 Carte**.
2. Comportement §2.2 (coords manifest prioritaires, marqueurs **campagne**, highlight nuit).
3. Optionnel : depuis le popup du point, **Utiliser pour la prochaine préparation** (déjà là) → alimente active_point / récents.

**Fichiers** : `=` aucun écrit obligatoire.

**Si coords inconnues** : pas de mensonge France ; message d’action (refaire un pick une fois).

---

### P4 : Participation multi-nuits et validation dans le logiciel externe

**Acteur** : Benjamin / LPO. Procédure de validation Vigie-Chiro dans le logiciel externe optionnel, nuit par nuit.

1. Session avec xlsx observations (1 participation, N nuits bio).
2. Zone **Validation** : conserver **Valider** (contact par contact, optionnel) **et** entrée **CSV nuits**.
3. Premier usage → crée `chirosurf/` + 1 CSV brut / nuit bio (lazy, depuis xlsx), naming **D11** (`Nuit{n}_{stem}.csv`).
4. UI liste : `28/07 · Nuit 1 · ~8000 contacts · [Ouvrir dossier] [Importer _Vu]` (etc.).
5. Utilisateur ouvre le CSV **sans** `_Vu` avec « Ouvrir le CSV » (CSV copié à côté des WAV dans `Data_k/`) → produit `Nuit{n}_{stem}_Vu.csv`.
6. **Importer _Vu** → synthèse (et éventuellement fusion vers copie de travail locale ; pas d’upload forcé).
7. La validation contact par contact reste optionnelle sur l’xlsx et distincte de la procédure du logiciel externe (D9). Pour écouter un WAV, le bouton s’appelle « Ouvrir le son ».

**Fichiers** :
- `+` `chirosurf/Nuit{n}_{stem}-observations.csv` (N nuits)
- `+` `chirosurf/Nuit{n}_{stem}-observations_Vu.csv` (par le logiciel externe)
- `=` pas de multi-CSV permanent en plus du split

**Non-objectifs** : piloter l’UI interne du logiciel externe ; auto-split à chaque fetch ; valider multi-nuits d’un bloc avec biais (piste de la version 4.1 du logiciel externe, pas notre défaut).

---

### P5 — Synthèse avec _Vu + filtre proba

1. Ouvre **📊 Synthèse**.
2. Source : xlsx **ou** `_Vu` de la nuit choisie si multi et importé.
3. Option **identifications validées seulement** (existant) : lignes
   `observateur_taxon` renseigné uniquement. Option distincte
   **Interprétation _Vu** (P8). Les deux s'excluent.
4. **Nouveau** : seuil **proba Tadarida minimale** (synthèse non validée).
5. Référentiels d’activité : national / région (déjà via n° site) / milieu (existant) — **exposer**, ne pas réécrire.
6. Plus tard (hors v0.7) : export compilé multi-nuits (espèces × nuits) en action explicite.
7. **v0.7** : sélecteur de nuit **dans** 📊 Synthèse **seulement s'il y a
   plusieurs soirs** (D12). Le logiciel externe n’est pas requis. Cumul « toute la
   participation » sans classes d’activité. Une pose qui passe minuit = 1 nuit.

---

### P6 — Export USB / partage

1. Registre → Exporter → Sessions.
2. Choisit sessions + **mode** Léger / Travail / Complet.
3. Estimation taille → copie paquet horodaté.

**Fichiers produit** : arbre relatif rejouable (déjà `export_sessions.py`) ; inclure `chirosurf/` s’il existe.

---

### P7 — Repair (déjà codé, à shipper)

1. Pastille ⏳ ou **🔧 Vérifier / Réparer**.
2. Diagnostic local ↔ serveur → actions confirmées (download xlsx, flags, relance Tadarida…).
3. **Upload coupé** : `GET /fichiers` 403 ou listing vide, titres Data_k en
   HTTP 409 (`upload is already done`) → proposer **trigger Tadarida**, pas un
   re-upload bloqué. Si Tadarida sort 0 contact : audio absent sur S3,
   nouvelle participation + renvoyer Data_k. L'upload traite le 409 comme
   « déjà enregistré » (skip + compute).

Indépendant de P2–P5 ; livrable Vague A.

---

### P8 : Synthèse avec « Interprétation _Vu »

**Statut** : **validé** Benjamin 2026-09-04 (issue [#7](https://github.com/kevin-guille/ChiroTool/issues/7),
graphe du logiciel externe). Logique dans `synthesis.compute_mnhn_synthesis`.
v1 = Synthèse ; onglet Activité : **même case** (`iter_mnhn_contacts`).

**Constat** : le `_Vu` produit dans le logiciel externe contient les annotations des
contacts écoutés. ChiroTool en fait une relecture à partir de
`tadarida_taxon` + `tadarida_probabilite` + `observateur_taxon` pour la synthèse.
Cette règle de calcul ne réalise pas la procédure de validation Vigie-Chiro.
`validated_only=True` (16 écoutés / 8000 sur Nuit_1) reste un autre mode.

Quoi :

- Espèce retenue = au moins 1 contact écouté et validé. Les taxons jamais
  regardés sortent (orthoptères, noise, chiros non échantillonnés compris).
- Pool = propositions `tadarida_taxon` de ce code, dans la nuit. Les
  validations **filtrent** ce pool, elles ne le remplacent pas
  (`retained_taxon` interdit ici).
- Espèce ajoutée par l'observateur, absente de Tadarida : lignes écoutées
  seulement, pas d'extrapolation.
- Correction (Pippip devient Nyclas) : retirer du pool Pippip. Nyclas n'est
  extrapolé que s'il a des propositions Tadarida **et** au moins une
  validation concordante. Le contact corrigé est ajouté de force au nombre
  extrapolé. La proba source ne valide aucune bande de la destination.
  `tadarida_taxon_autre` ignoré. SUR et PROBABLE comptent tous deux.

Comment (graphe du logiciel externe, mode cumulé) :

- 10 bandes exclusives de confiance : `[0.0,0.1)`, …, `[0.9,1.0]`
  (`p >= 1` → bande 0.9). Pas 10 % de la durée, pas 10 paquets chronologiques.
- Cumul depuis le haut : `>= 0.90`, `>= 0.80`, … Graphe Nyclei : 102 contacts,
  71 à `>= 0.90` (sous 75 %), 78 à `>= 0.80` (au-dessus) → F75 = 0.8.
- F75 = plus haut seuil `k/10` tel que `4 * cumul(p >= k/10) >= 3 * n_pool`.
- **Atteint 75 %** : une validation **concordante** (observateur = Tadarida)
  dans **la bande F75**. Alors tous les contacts du pool.
- Sinon : union des bandes exclusives qui contiennent une validation
  concordante. Une bande sautée n'est pas comptée (70+10+20, valides en 0.9
  et 0.7, F75=0.8 → 90, pas 100).
- Proba absente / invalide : hors pool extrapolable. Ligne validée sans
  proba : +1 direct, sans bande.
- Classes d'activité recalculées sur ces effectifs. Cumul multi-nuits :
  relecture du `_Vu` **par nuit** puis somme ; pas de classe d'activité sur le cumul.
- `min_tadarida_proba` ignoré (et désactivé) en mode « Interprétation _Vu ».

**Piège** : « 1 validation manuelle → tous les Tadarida de l'espèce » raterait
un test en validation partielle (capture #7 : 3 écoutés, Pipkuh 316 / Nyclei
147 / Barbar 12).

**Fichiers** : `synthesis.py` (logique + `iter_mnhn_contacts`) ·
`gui_synthesis.py` · `gui_activity.py` / `activity_graph.py` (même case).
Un `_Vu` remplace l'xlsx **nuit par nuit** (`aggregate_multi_xlsx`), pas
toute la participation.

---

## 4. Attentes vs faisabilité

| Attente | Faisable ? | Commentaire |
|---------|------------|-------------|
| PointSelection + retour wizard | **Oui** | Refacto flux meta ; s’appuie sur active_point / AddPointWizard |
| Pick : commune + rayon **5 km** (D10) | **Oui** | Nominatim + filtre distance sur cache ; API ciblée si besoin |
| Naming `Nuit{n}_` + stem (D11) | **Oui** | Prouvé par fichiers Benjamin + règle `_Vu` forum |
| Create/reuse carré + distance | **Oui** | Déjà en place (`resolve_carre`, wizard site) |
| Persister lat/lon manifest | **Oui** | Extension meta ; rétrocompat lecture |
| FOCUS sans full API | **Oui** | Priorité coords locales ; marqueurs campagne via manifests |
| Marqueurs « tout le projet/dossier » | **Oui** | Sessions du même parent/contrat + meta GPS ; pas besoin VC |
| Highlight nuit courante | **Oui** | Style marker + status/popup |
| Split lazy nuit bio | **Oui** | Logique pure (même coupure midi que `activity_graph`) ; fixtures Benjamin |
| Import `_Vu` → synthèse | **Oui** | Même 11 colonnes ; proba obs SUR/PROBABLE |
| Ouvrir le logiciel externe « magiquement » sur le bon CSV | **Oui (v0.7.1)** | Copie du CSV à côté des WAV (`Data_k/`) puis lancement exe. Le logiciel externe (version 4.x) glob `*.{wav,mp3}` dans le dossier du tableur (issue #7). Refus si plus aucun WAV. |
| Filtre proba min synthèse | **Oui** | Petit delta `synthesis` + GUI |
| Référentiels régionaux | **Déjà** | Brancher l’UI si pas assez visible |
| Export 3 modes | **Quasi** | Wizard export existe ; formaliser libellés modes |
| Ne plus jamais charger l’API carte | **Non** | Browse / pick create ont encore besoin de l’API ; FOCUS non |
| Carte 100 % offline pour create point | **Non** | `resolve_carre` + create site = API |
| Auto-organisation multi-contrats / sites d’étude dans un contrat | **Plus tard** | Demandé par Benjamin en exploration — hors v0.6 cœur |
| Interprétation _Vu dans Synthèse et Activité | **Oui** | Issue #7 / P8. Bandes de confiance Tadarida (Benjamin 2026-09-04). |

---

## 5. Ce qu’on ne fait pas (anti-scope)

- Auto-génération CSV par nuit à chaque fetch.
- N dossiers session = N nuits biologiques.
- Deux widgets carte (wizard embarqué + onglet).
- 15 options d’export.
- Rayon 5 km qui **cache** les points des autres **dans le carré** en création (doublons).
- Remplacer la validation contact-par-contact.
- Promettre un pilotage complet du logiciel externe.
- Scinder une pose overnight à **minuit** (D12).
- Recréer un fallback date calendaire sans heure dans `biological_night_key`.
- Compter tous les Tadarida d'une espèce dès 1 ligne écoutée (trop naïf
  pour une validation partielle).
- Reprendre P8 chronologique (10 paquets temporels) : contredit le graphe
  du logiciel externe (bandes de confiance).

---

## 6. Ordre de livraison proposé

| Vague | Contenu | État |
|-------|---------|------|
| **A — Ship** | Repair + export USB + fix reuse/create → active_point | **Livré v0.6** |
| **B — Point** | D8 lat/lon manifest · PointSelection · wizard 3 entrées · FOCUS carte · mode PICK | **Livré v0.6** |
| **C : CSV nuits** | Split lazy · UI nuits · import `_Vu` · synthèse proba min | **Livré v0.6** ; v0.7 : Synthèse autonome (sélecteur de nuit, sans passer par le logiciel externe) |
| **D — Polish** | Export multi-nuits compilé · fusion `_Vu` → xlsx · captures tuto | **Plus tard** (pas un oubli) |
| **E : Synthèse avec relecture du `_Vu`** | Interprétation statistique du `_Vu` (P8) | **Livré v0.8.0** (Synthèse + Activité). |

---

## 7. Impacts doc produit (quand on code)

| Doc | Quand | Quoi |
|-----|-------|------|
| `CHANGELOG.md` | Chaque vague | Entrées user-facing |
| `docs/TUTORIEL.md` | Ship B/C | Parcours pick, focus carte, CSV nuits |
| `README.md` | Ship | 1–2 lignes features |
| Issue #3 | A + C | Réponse + capture d’écran si possible |
| **Ce fichier** | Amendements conception | Historique en §8 |

Le tutoriel **ne décrit pas** les features non livrées comme déjà disponibles.

---

## 8. Amendements

| Date | Auteur | Change |
|------|--------|--------|
| 2026-08-04 | conception | Version initiale figée (parcours + FOCUS carte + CSV par nuit à la demande) |
| 2026-08-04 | conception | D10 rayon pick **5 km** ; D11 naming `Nuit{n}_`+stem (forum t483 + pièces Benjamin) ; rejet suffixe `_Nuit1` comme défaut |
| 2026-08-04 | doc | Statut **Validé** ; relais README / CHANGELOG / TUTORIEL §14 / samples README / CONTRIBUTING |
| 2026-08-04 | doc | Tutoriel : pick intégré §6, CSV nuits §8 B, synthèse proba, FAQ ; README features |
| 2026-08-04 | beta | FOCUS carte survit au load sites ; Recharger = tous sites ; repair token 401 + max_results 99 ; popup bouton bas ; pin unique multi-nuits |
| 2026-08-30 | v0.7 | Synthèse ≠ CSV nuits (sélecteur de nuit dans Synthèse) ; Titley ; Valider tri/filtres ; scan auto retiré (#5) ; WAC non natif, conversion documentée (#6). Vague D toujours plus tard. |
| 2026-08-31 | v0.7.1 | Issue #7 : CSV nuit copié à côté des WAV (`Data_k/`) avant lancement du logiciel externe (version 4.x) ; lecture `_Vu` `Nuit_1_` / `Nuit_1-` + harvest depuis Data_k. |
| 2026-09-01 | v0.7.2 | **D12** : nuit bio = midi, jamais minuit ; parse horodatage tolérant ; pas de fallback calendaire ; sélecteur Synthèse seulement si ≥ 2 soirs. Barre d'actions **une ligne + glissement horizontal** ; boutons CSV nuits sous le libellé. |
| 2026-09-03 | issue #7 | **D13** + **P8** : proposition chronologique soumise à Benjamin (ne pas coder telle quelle). |
| 2026-09-06 | issue #7 | P8 **corrigé** : 10 % = bandes de confiance Tadarida (graphe du logiciel externe). `compute_mnhn_synthesis`. Case distincte. D04 : bande F75 doit contenir une validation concordante. |
| 2026-09-06 | audit | Activité : `_Vu` ne masque plus les autres nuits de l'xlsx. Synthèse avec relecture du `_Vu` : source par nuit, export diagnostics, garde clic, avertissement hors `_Vu`. |
| 2026-09-08 | v0.8.0 | Upload HTTP 409 = déjà enregistré (skip + Tadarida). Repair : sonde les titres si listing 403. Win+D : `gui_windowing` restaure les modales (icône barre des tâches, grab). |
| 2026-09-09 | issue #4 | TE×10 Rust : timestamp en fin de stem. WAV > 5 s découpé en entier. `Data_k` tronqué : plus d'upload. **D14** : pas plusieurs exe (Batch). §0.1 : bilan #4 vs v0.8 (ne plus relire le 1er message). |
| 2026-09-09 | P8 Activité | Case « Interprétation _Vu » dans l'onglet Activité (`iter_mnhn_contacts`, même règle que la Synthèse). |
| 2026-09-09 | issue #7 | §0.2 : bilan #7 vs v0.8 (ne plus relire le 1er message). Relecture du `_Vu` dans Synthèse + Activité. |
| 2026-09-09 | v0.8.0 | Pre-release GitHub publiée (tag v0.8.0, SHA exe vérifié). Latest GitHub reste 0.7.2 tant que la case pre-release est cochée. |
| 2026-09-10 | v0.8.1 | Scan : `Data_k/` n'est plus une session (export USB Data_k-only, xlsx/manifest au parent). Repair remonte au parent et relit l'ID depuis le nom du xlsx. Après cleanup, le contrôle Titley ne recule plus TE×10. |
| 2026-09-16 | v0.8.1 | §0.4 : issue #9 wizard upload (paint d'abord, Titley sans listing WAV) ; issue #10 Activité cache + `_Vu` racine/Data_k + filtres de relecture du `_Vu` stables. Suivi upload rouvert. |
| 2026-09-19 | v0.8.1 | Tag GitHub Latest `v0.8.1` (SHA exe vérifié). Fixture Titley `tests/fixtures/titley_log_overnight.csv` pour la CI. §0.5 : issue #11 partielle. |
| 2026-09-19 | batch | §0.6 interne (pas d'issue GitHub) : ~15 Préparer, dernières nuits sans rename mais OK. Bilan skipped ≠ succès ; pas de listing WAV Titley en batch. Reste : `try_auto_meta` / Suivi. |
| 2026-09-24 | v0.8.2 | §0.5 : fermeture de l'exe et historique live. §0.6 : cache Suivi, horaire Titley conservé, nuit déjà préparée non retraitée, erreurs de lecture dans `chirotool.log`. §0.7 : #12, #13, #14. |
| 2026-10-18 | v0.8.3 | §0.6 gardes 5 à 8 : PassN déjà écrit, Data_k vide, jeton expiré, fenêtre de lot non bloquante. Le journal nomme les nuits ignorées. Une préparation sans WAV dans Data_k est une erreur. §0.8 : #15 heures et météo par nuit, #19 points d'un autre carré. |
| 2026-10-22 | v0.8.4 | Build local, non publié. §0.8 et §0.9 : lot, métadonnées, carte, sync API, un seul tableur de validation, export qui garde l'identifiant et ne l'écarte qu'à l'envoi s'il n'est pas éditable. |
| 2026-10-26 | v0.8.5 | Latest GitHub. Tag `v0.8.5` sur `fc44307`. Les 0.8.3 et 0.8.4 ne sont pas publiées. §0.10 : seuil « Confiance min. » sur l'onglet Activité, raccourci TERMINE / FINI dans l'envoi groupé. Une seule instance. |
| 2026-10-27 | v0.8.5 | Asset GitHub remplacé, même numéro. Tag inchangé sur `fc44307`. L'exe publié correspond à `331c7f6` : tuiles OSM avec le User-Agent ChiroTool. 37474903 octets, SHA-256 `8759593FA5C0A6FA95CEE4A67C0FC68D84B93E6570673264A73C198079EC9502`. |
| 2026-10-26 | issues | Réponses postées sur #12 à #19. Fermées : #12, #14, #15, #16, #17, #18, #19. #13 reste ouverte. #16 fermée sans relancer la nuit du 12 août 2026 (carré 430827, Z1, passage 2). |
| 2026-11-25 | lot 1 | §0.11 : la méta suit les fichiers (Préparer, Upload, formulaire), carré « 4 » refusé (issue #21). Non publié. |
| 2026-11-25 | lot 2 | §0.12 : erreurs affichées et journalisées, arrière-plan selon la phase, bilan du lot, fermeture réelle. Non publié. |
| 2026-11-25 | lot 3 | §0.13 : Vérifier / Réparer sur une nuit préparée, diagnostic sans écriture (sonde reportée), rapport d'une nuit analysée, drapeau analysé, état portail conservé. Non publié. |
| 2026-11-25 | lot 4 | §0.14 : registre, scan partiel, dossier renommé suivi, import et fusion sans perte, doublons protégés. Non publié. |
| 2026-11-25 | lot 5 | §0.15 : carte, tuiles en session et sur disque, sites en cache liés au jeton, filtre 5 km, une boucle de zoom. Non publié. |

---

## 9. Références

- Issue #3 : validation dans le logiciel externe, multi-nuits, pièces CSV Benjamin.
- Issue [#4](https://github.com/kevin-guille/ChiroTool/issues/4) : retours Thomas / Mickaël. Bilan v0.8 en §0.1. Ne pas traiter le 1er message comme une todo.
- Issue [#7](https://github.com/kevin-guille/ChiroTool/issues/7) : liaison avec le logiciel externe (v0.7.1 / 0.7.2) ; relecture du `_Vu` produit dans le logiciel externe pour Synthèse et Activité (P8). Bilan v0.8 en §0.2. Ne pas traiter le 1er message comme une todo.
- Issue [#8](https://github.com/kevin-guille/ChiroTool/issues/8) : participation Titley. Bilan 0.8.1 en §0.3.
- Issues [#9](https://github.com/kevin-guille/ChiroTool/issues/9) / [#10](https://github.com/kevin-guille/ChiroTool/issues/10) : wizard upload et Activité. Bilan 0.8.1 en §0.4.
- Batch Préparer (~15 nuits, dernières sans rename, bilan OK) : **interne**, §0.6. Pas d'issue GitHub.
- Échantillons : `samples/issue3_benjamin/` (multi + Nuit_1/2 + `_Vu`), locaux, non publiés depuis le 2026-12-18. Log Titley de test : `tests/fixtures/titley_log_overnight.csv` (le log terrain `samples/issue4_mickael/` reste gitignoré).
- Forum Vigie-Chiro :
  - [t483 — analyser plusieurs nuits consécutives](https://vigie-chiro.forumactif.com/t483-chiro-surf-analyser-plusieurs-nuits-consecutives) (Yann T., Yves Bas, LouSauvajon)
  - [t108 : logiciel externe téléchargement / `_Vu` même dossier](https://vigie-chiro.forumactif.com/t108-chirosurf-4-5-telechargement-audible-ultrasons-basses-frequences-09-07-26)
  - [t407 : webinaire validation dans le logiciel externe](https://vigie-chiro.forumactif.com/t407-webinaire-comment-valider-ses-donnees-avec-chirosurf)
- Code actuel utile : `gui_map.py` (focus_on_session, add point, active_point), `gui_wizard.py`, `gui_app._view_on_map`, `export_sessions.py`, `activity_graph._night_date_iso`, `synthesis.py`, `activity_reference.py`.
