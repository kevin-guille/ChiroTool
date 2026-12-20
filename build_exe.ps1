# build_exe.ps1 - compile ChiroTool.exe depuis ce dossier.
#
# Prerequis :
#   - Python 3.13 (python dans le PATH)
#   - pour l'extension Rust (acceleration x2 sur NVMe local) : rustup + cargo
#     (scoop install rustup puis rustup default stable)
#   - reseau au premier build (remplissage de .venv-build)
#
# Le build se fait dans .venv-build, a cote de ce script, avec les versions
# figees de requirements-build.txt : l'exe ne depend pas des paquets
# installes sur le poste. L'extension Rust est recompilee depuis
# rust_ext/src/lib.rs, sans chemin personnel du poste (--remap-path-prefix),
# puis installee dans .venv-build. CHIROTOOL_BUILD_NO_RUST=1 : build sans Rust.
#
# Usage  : .\build_exe.ps1
# Sortie : dist\<version>\ChiroTool.exe (~36 MB), version lue dans version.py,
#          et dist\<version>\SHA256SUMS.txt (empreinte de l'exe et commit).
#          Les builds des autres versions dans dist\ ne sont pas touches.
#
# Le build est refuse si un fichier suivi par git est modifie : l'exe doit
# correspondre exactement a un commit. Le commit est ecrit dans la ressource
# de version de l'exe (Proprietes, Details, Commentaires).
# ChiroTool.spec refuse aussi une extension Rust qui ne vient pas du
# rust_ext/src/lib.rs actuel, ou qui contient un chemin personnel.
# Apres le build, l'exe est relu entierement (build_checks.py --scan-exe) :
# un chemin personnel (C:\Users\<nom>) trouve, l'exe est supprime.
#
# Note : ce script est un raccourci de confort. La commande de reference reste
#        .venv-build\Scripts\python.exe -m PyInstaller ChiroTool.spec --noconfirm --distpath dist\<version>
# Journal du build : .\build_exe.ps1 *>&1 | Tee-Object build.log (fonctionne,
# voir Invoke-Tool).
# Encodage ASCII pur volontaire : Windows PowerShell 5.1 lit les .ps1 sans BOM
# en ANSI ; rester en ASCII evite tout probleme de parsing.

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

Write-Host "=== ChiroTool build ===" -ForegroundColor Cyan
Write-Host "  cwd : $here"

function Fail($msg) {
    Write-Host "[ECHEC] $msg" -ForegroundColor Red
    exit 1
}

# Outil externe (python, pip, maturin, PyInstaller). Ils ecrivent leur
# progression sur stderr : sous Windows PowerShell 5.1, des que la sortie du
# script est redirigee (fichier, Tee-Object, ISE), chaque ligne devient une
# erreur et "Stop" arreterait le build a la premiere. Le code de sortie
# ($LASTEXITCODE) decide seul ; les lignes sont affichees telles quelles.
function Invoke-Tool([scriptblock]$cmd) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $cmd 2>&1 | ForEach-Object { Write-Host "$_" }
    } finally {
        $ErrorActionPreference = $prev
    }
}

if (-not (Get-Command python -ErrorAction SilentlyContinue)) { Fail "python introuvable" }

# Environnement de build : .venv-build, versions figees
$venv = Join-Path $here ".venv-build"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "`nCreation de .venv-build..." -ForegroundColor Yellow
    Invoke-Tool { python -m venv $venv }
    if ($LASTEXITCODE -ne 0) { Fail "creation de .venv-build" }
}
Write-Host "`nPaquets figes (requirements-build.txt)..." -ForegroundColor Yellow
Invoke-Tool { & $py -m pip install --disable-pip-version-check -q -r requirements-build.txt }
if ($LASTEXITCODE -ne 0) { Fail "installation de requirements-build.txt dans .venv-build" }

# Version cible, lue dans version.py
$ver = (& $py -c "from version import __version__; print(__version__)" | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $ver) {
    Write-Host "[ECHEC] version.py illisible" -ForegroundColor Red
    exit 1
}
$out = Join-Path "dist" $ver
Write-Host "  version : $ver -> $out"

# Lien verifiable exe / commit : arbre propre (fichiers suivis), commit lu
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "[ECHEC] git introuvable : l'exe ne pourrait pas etre relie a un commit" -ForegroundColor Red
    exit 1
}
$commit = (git rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $commit) {
    Write-Host "[ECHEC] commit illisible (git rev-parse HEAD)" -ForegroundColor Red
    exit 1
}
$dirty = (git status --porcelain --untracked-files=no | Out-String).Trim()
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ECHEC] git status a echoue" -ForegroundColor Red
    exit 1
}
if ($dirty) {
    Write-Host "[ECHEC] Fichiers suivis modifies : committer ou annuler les changements avant le build." -ForegroundColor Red
    Write-Host $dirty
    exit 1
}
Write-Host "  commit  : $commit"

# Extension Rust : recompilee sans chemin personnel, installee dans .venv-build
if ($env:CHIROTOOL_BUILD_NO_RUST -ne "1") {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Fail "cargo introuvable : installer rustup, ou CHIROTOOL_BUILD_NO_RUST=1 pour un build sans Rust"
    }
    Write-Host "`nExtension Rust (sans chemin personnel)..." -ForegroundColor Yellow
    $cargoHome = $env:CARGO_HOME
    if (-not $cargoHome) { $cargoHome = Join-Path $env:USERPROFILE ".cargo" }
    $rustDir = Join-Path $here "rust_ext"
    # Separateur 0x1f : un chemin avec espaces reste un seul argument.
    $flags = @(
        "--remap-path-prefix=$($env:USERPROFILE)=/home",
        "--remap-path-prefix=$cargoHome=/cargo",
        "--remap-path-prefix=$rustDir=/rust_ext"
    )
    $env:CARGO_ENCODED_RUSTFLAGS = ($flags -join [char]0x1f)
    $wheelDir = Join-Path $here "build\rust_wheel"
    Remove-Item -Recurse -Force $wheelDir -ErrorAction SilentlyContinue | Out-Null
    Push-Location $rustDir
    Invoke-Tool { & $py -m maturin build --release --interpreter $py --out $wheelDir }
    $code = $LASTEXITCODE
    Pop-Location
    Remove-Item Env:\CARGO_ENCODED_RUSTFLAGS -ErrorAction SilentlyContinue
    if ($code -ne 0) { Fail "compilation de l'extension Rust (code $code)" }
    $whl = Get-ChildItem (Join-Path $wheelDir "chirotool_fast-*.whl") | Select-Object -First 1
    if (-not $whl) { Fail "roue chirotool_fast introuvable dans build\rust_wheel" }
    Invoke-Tool { & $py -m pip install --disable-pip-version-check -q --force-reinstall --no-deps $whl.FullName }
    if ($LASTEXITCODE -ne 0) { Fail "installation de $($whl.Name) dans .venv-build" }
    Write-Host "  $($whl.Name)"
}

# Nettoyage : dossier de travail et sortie de CETTE version seulement
Write-Host "`nNettoyage..." -ForegroundColor Yellow
Remove-Item -Recurse -Force build, $out -ErrorAction SilentlyContinue | Out-Null

# Build (la reference : PyInstaller direct)
Write-Host "`nCompilation (2-3 min)..." -ForegroundColor Yellow
Invoke-Tool { & $py -m PyInstaller --clean --noconfirm --distpath $out --workpath build ChiroTool.spec }
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n[ECHEC] Compilation echouee (code $LASTEXITCODE)" -ForegroundColor Red
    exit $LASTEXITCODE
}

# Recap : taille, FileVersion et empreinte a reporter dans les notes de release
$exe = Join-Path $out "ChiroTool.exe"
if (Test-Path $exe) {
    # Aucun chemin personnel du poste dans l'exe (extension, modules, donnees)
    Write-Host "`nControle des chemins personnels..." -ForegroundColor Yellow
    Invoke-Tool { & $py build_checks.py --scan-exe $exe }
    if ($LASTEXITCODE -ne 0) {
        Remove-Item -Force $exe -ErrorAction SilentlyContinue
        Fail "chemin personnel trouve dans l'exe : exe supprime"
    }
    $item = Get-Item $exe
    Write-Host "`n[OK] Build reussi" -ForegroundColor Green
    Write-Host ("  {0,-30} {1,8:N1} MB" -f $exe, ($item.Length / 1MB))
    Write-Host ("  Taille      : {0} octets" -f $item.Length)
    $hash = (Get-FileHash $exe -Algorithm SHA256).Hash
    Write-Host ("  FileVersion : {0}" -f $item.VersionInfo.FileVersion)
    Write-Host ("  Commit      : {0}" -f $commit)
    Write-Host ("  SHA-256     : {0}" -f $hash)
    # SHA256SUMS.txt a cote de l'exe (format sha256sum, ASCII, fins LF).
    # Chemin absolu : .NET ne suit pas Set-Location.
    $sums = Join-Path (Join-Path $here $out) "SHA256SUMS.txt"
    $text = "# ChiroTool $ver, commit $commit`n" + $hash.ToLower() + "  ChiroTool.exe`n"
    [System.IO.File]::WriteAllText($sums, $text, [System.Text.Encoding]::ASCII)
    Write-Host ("  Empreintes  : {0}" -f $sums)
    Write-Host "`nPour distribuer :"
    Write-Host "  - Copie $exe sur le poste utilisateur"
    Write-Host "  - Mode portable : pose un fichier chirotool.cfg vide a cote"
    Write-Host "  - Mode installe : config dans %APPDATA%\ChiroTool\"
} else {
    Write-Host "`n[ECHEC] $exe introuvable" -ForegroundColor Red
    exit 1
}
