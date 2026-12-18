# build_exe.ps1 - compile ChiroTool.exe depuis ce dossier.
#
# Prerequis (deja installes si tu peux lancer gui_app.py) :
#   - Python 3.13+
#   - pip install pyinstaller customtkinter tkintermapview openpyxl requests keyring Pillow
#   - (optionnel, acceleration x2 sur NVMe local) :
#       - rustup + cargo (scoop install rustup puis rustup default stable)
#       - pip install maturin
#       - cd rust_ext ; maturin build --release
#       - pip install --user --force-reinstall (Get-ChildItem target/wheels/*.whl).FullName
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
# rust_ext/src/lib.rs actuel (CHIROTOOL_BUILD_NO_RUST=1 : build sans Rust).
#
# Note : ce script est un raccourci de confort. La commande de reference reste
#        python -m PyInstaller ChiroTool.spec --noconfirm --distpath dist\<version>
# Encodage ASCII pur volontaire : Windows PowerShell 5.1 lit les .ps1 sans BOM
# en ANSI ; rester en ASCII evite tout probleme de parsing.

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

Write-Host "=== ChiroTool build ===" -ForegroundColor Cyan
Write-Host "  cwd : $here"

# Verifs : python present, et PyInstaller lancable via python -m
$missing = @()
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { $missing += "python" }
$hasPyi = $true
try {
    python -m PyInstaller --version | Out-Null
    if ($LASTEXITCODE -ne 0) { $hasPyi = $false }
} catch { $hasPyi = $false }
if (-not $hasPyi) { $missing += "pyinstaller" }
if ($missing.Count -gt 0) {
    Write-Host "Manquant : $($missing -join ', ')" -ForegroundColor Red
    Write-Host "Installe avec : python -m pip install --user pyinstaller"
    exit 1
}

# Version cible, lue dans version.py
$ver = (python -c "from version import __version__; print(__version__)" | Out-String).Trim()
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

# Nettoyage : dossier de travail et sortie de CETTE version seulement
Write-Host "`nNettoyage..." -ForegroundColor Yellow
Remove-Item -Recurse -Force build, $out -ErrorAction SilentlyContinue | Out-Null

# Build (la reference : PyInstaller direct)
Write-Host "`nCompilation (2-3 min)..." -ForegroundColor Yellow
python -m PyInstaller --clean --noconfirm --distpath $out --workpath build ChiroTool.spec
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n[ECHEC] Compilation echouee (code $LASTEXITCODE)" -ForegroundColor Red
    exit $LASTEXITCODE
}

# Recap : taille, FileVersion et empreinte a reporter dans les notes de release
$exe = Join-Path $out "ChiroTool.exe"
if (Test-Path $exe) {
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
