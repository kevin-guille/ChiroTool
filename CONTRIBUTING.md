# Contribuer à ChiroTool

Merci de l'intérêt que vous portez au projet ! ChiroTool est développé sur du
temps personnel et maintenu à temps partiel. Les retours de terrain sont
précieux et toute aide est bienvenue.

## Formulation

ChiroTool prépare, envoie, suit, archive et produit une synthèse de campagne.
Ne nommer aucun logiciel externe d'écoute ou de validation. Dire : logiciel externe, fichier _Vu, CSV par nuit, Interprétation _Vu.
Libellés : case « Interprétation _Vu », barre « CSV nuits », bouton CSV « Ouvrir le CSV », écoute « Ouvrir le son ».
Ne pas présenter la méthode du MNHN comme une fonction, ni ajouter de formule d'interdiction ou de publicité. Ne pas réintroduire Acer.
Conserver le dossier chirosurf/ (compatibilité des nuits) et les noms de code, la logique Python, les assertions et les scénarios de test. Écrire en français, sans tiret cadratin, demi-cadratin ni double tiret.

## Signaler un bug ou proposer une idée

Ouvrez une [issue](https://github.com/kevin-guille/ChiroTool/issues) en
décrivant :

- ce que vous faisiez et ce qui s'est passé (vs. attendu) ;
- votre version de ChiroTool (visible dans la page **À propos**) et de Windows ;
- si possible, le fichier de log : `%APPDATA%\ChiroTool\chirotool.log`
  (mode portable : `ChiroTool_data\chirotool.log`, à côté de l'exe).

## ⚠️ Confidentialité : à lire avant de poster

- **Ne partagez jamais votre token Vigie-Chiro** (ni dans une issue, ni dans un
  log, ni dans une capture). C'est l'équivalent d'un mot de passe de votre compte.
- **Anonymisez les données clients** : masquez les noms de contrats, numéros de
  sites précis et coordonnées GPS de points d'écoute avant de joindre une capture
  ou un fichier d'exemple.

## Documents

| Document | Rôle |
|----------|------|
| [`CHANGELOG.md`](CHANGELOG.md) | Ce qui change à chaque version. Les notes de chaque version sont sur la [page Releases](https://github.com/kevin-guille/ChiroTool/releases). |
| [`docs/RELEASE_v0.9.0.md`](docs/RELEASE_v0.9.0.md) | Note de la version 0.9.0. |
| [`docs/RELEASE_v0.8.6.md`](docs/RELEASE_v0.8.6.md) | Note de la version 0.8.6. |
| [`docs/TUTORIEL.md`](docs/TUTORIEL.md) | Guide utilisateur. |
| [`docs/ChiroTool-Tutoriel.pdf`](docs/ChiroTool-Tutoriel.pdf) | PDF du guide, généré par `python docs/build_pdf.py`. À régénérer après toute modification de `TUTORIEL.md`. |
| [`docs/sitemap.xml`](docs/sitemap.xml) | Dates (`lastmod`) de la page et du PDF publiés. À avancer quand l'un des deux change. |
| [`tests/fixtures/titley_log_overnight.csv`](tests/fixtures/titley_log_overnight.csv) | Log Titley de test (CI). |

Les échantillons fournis par des utilisateurs (`samples/`) restent sur le poste
du mainteneur et ne sont jamais publiés ; les tests qui les lisent se sautent
sans eux.

## Proposer du code

1. *Forkez* le dépôt et créez une branche (`git checkout -b fix/mon-correctif`).
2. Gardez les changements ciblés et commentés (le code est en français).
3. Vérifiez que les tests passent : `python -m pytest`.
4. Ouvrez une *pull request* en expliquant le pourquoi du changement.

### Style

- Python 3.11+, lignes ~88-100 colonnes, docstrings en français.
- La **logique pure** (parsing, nommage, règles) ne doit pas dépendre de l'UI,
  pour rester testable seule.
- Pas de données réelles (WAV, xlsx, registre, token) dans les commits : voir
  le `.gitignore`.

## Environnement de développement

```bash
python -m pip install -r requirements.txt
python -m pytest          # tests
python gui_app.py         # lancer la GUI
```

L'extension Rust est **optionnelle** (voir `rust_ext/README.md`) ; sans elle,
tout fonctionne en Python pur.

Construire l'exe : `.\build_exe.ps1`. Le script refuse un arbre avec des
modifications non committées, écrit le commit dans les propriétés de l'exe
(Commentaires) et un `SHA256SUMS.txt` à côté de l'exe, dans
`dist\<version>\`. Il construit dans `.venv-build` (ignoré par git) avec
les versions figées de `requirements-build.txt`, jamais avec les paquets du
poste. Il recompile l'extension Rust depuis `rust_ext/src/lib.rs` sans
chemin du poste (`--remap-path-prefix`) ; il faut donc `cargo`, ou
`CHIROTOOL_BUILD_NO_RUST=1` pour construire sans elle. Après le build,
l'exe est relu entièrement : un chemin `C:\Users\<nom>` trouvé, il est
supprimé. Un exe publié n'est jamais remplacé sous le même numéro : une
correction donne une nouvelle version.

---

Encore merci 🦇 : chaque retour aide à fiabiliser l'outil pour toute la
communauté chiro.
