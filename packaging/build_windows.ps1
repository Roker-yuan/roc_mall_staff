# packaging/build_windows.ps1
param(
  [switch]$Portable,
  [switch]$ShopSyncEdition,
  [string]$ElectronDist
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
if (-not $env:VERSION) { $env:VERSION = "0.1.0" }

function Test-SigningConfigured {
  return [bool]($env:WINDOWS_CERT_THUMBPRINT -or $env:WINDOWS_PFX_PATH)
}

function Assert-NativeCommandSucceeded {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Step
  )

  if ($LASTEXITCODE -ne 0) {
    throw "$Step failed with exit code $LASTEXITCODE."
  }
}

function ConvertTo-WindowsVersionInfoVersion {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Version
  )

  $match = [regex]::Match($Version, '^[vV]?([0-9]+(?:\.[0-9]+){0,3})')
  if (-not $match.Success) {
    throw "VERSION must start with a numeric version for Windows VersionInfoVersion. Current value: $Version"
  }

  $parts = @($match.Groups[1].Value.Split('.') | ForEach-Object { [int]$_ })
  foreach ($part in $parts) {
    if ($part -lt 0 -or $part -gt 65535) {
      throw "Windows version component out of range 0..65535 in VERSION: $Version"
    }
  }
  while ($parts.Count -lt 4) {
    $parts += 0
  }
  return ($parts[0..3] -join ".")
}

$env:WINDOWS_VERSION_INFO_VERSION = ConvertTo-WindowsVersionInfoVersion $env:VERSION
Write-Host "Windows VersionInfoVersion: $env:WINDOWS_VERSION_INFO_VERSION"

# A py.exe launcher can exist without an installed Python runtime. Probe each
# candidate instead of only checking whether the launcher is on PATH.
function Get-PythonCommand {
  $candidates = @(
    [pscustomobject]@{ Command = $env:PYTHON; PrefixArgs = @() },
    [pscustomobject]@{ Command = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"; PrefixArgs = @() },
    [pscustomobject]@{ Command = "python"; PrefixArgs = @() },
    [pscustomobject]@{ Command = "py"; PrefixArgs = @("-3.11") },
    [pscustomobject]@{ Command = "py"; PrefixArgs = @("-3") }
  )

  foreach ($candidate in $candidates) {
    if (-not $candidate.Command) { continue }
    if (-not (Get-Command $candidate.Command -ErrorAction SilentlyContinue)) { continue }
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $candidate.Command @($candidate.PrefixArgs) -c "import sys; assert sys.version_info >= (3, 11)" 2>$null
    $probeExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    if ($probeExitCode -eq 0) { return $candidate }
  }

  throw "Python 3.11 or newer is required. Install it and rerun this script."
}

$PY = Get-PythonCommand
Write-Host "Using Python: $($PY.Command) $($PY.PrefixArgs -join ' ')"

Write-Host "==> [1/6] Build frontend"
if (-not (Test-Path frontend-enterprise\node_modules)) {
  npm ci --prefix frontend-enterprise --no-audit --no-fund
  Assert-NativeCommandSucceeded "npm ci"
}
npm --prefix frontend-enterprise run build
Assert-NativeCommandSucceeded "Frontend build"

Write-Host "==> [2/6] Create backend venv and install packaging dependencies"
$buildVenv = Join-Path $Repo "packaging\build\windows-venv"
$buildPython = Join-Path $buildVenv "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $buildPython)) {
  & $PY.Command @($PY.PrefixArgs) -m venv $buildVenv
  Assert-NativeCommandSucceeded "Backend virtual environment creation"
}
& $buildPython -m pip install -U pip
Assert-NativeCommandSucceeded "pip upgrade"
# Extract runtime dependencies from pyproject without installing the project itself.
Push-Location backend
$deps = & $buildPython -c "import tomllib,pathlib; print('\n'.join(tomllib.loads(pathlib.Path('pyproject.toml').read_text())['project']['dependencies']))"
Assert-NativeCommandSucceeded "Runtime dependency extraction"
$deps | Out-File -Encoding utf8 ..\packaging\_win_reqs.txt
Pop-Location
& $buildPython -m pip install -r packaging\_win_reqs.txt
Assert-NativeCommandSucceeded "Backend dependency installation"
& $buildPython -m pip install -r shop-sync-electron\requirements.txt
Assert-NativeCommandSucceeded "Shop collection dependency installation"
& $buildPython -m pip install "pyinstaller>=6.6.0" "certifi>=2024.2.2"
Assert-NativeCommandSucceeded "Packaging dependency installation"

Write-Host "==> [3/6] Build PyInstaller application"
$env:STAFFDECK_BUILD_EDITION = if ($Portable) { 'windows-portable' } elseif ($ShopSyncEdition) { 'windows-shop-sync' } else { 'windows' }
Push-Location backend
& $buildPython -m PyInstaller ..\packaging\ultrarag.spec --noconfirm --distpath ..\packaging\out --workpath ..\packaging\build
Assert-NativeCommandSucceeded "PyInstaller build"
Pop-Location

$signingConfigured = Test-SigningConfigured
if ($signingConfigured) {
  Write-Host "Signing zheron.exe"
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\sign_windows.ps1 `
    -FilePath packaging\out\zheron\zheron.exe
  Assert-NativeCommandSucceeded "zheron.exe signing"
  $env:WINDOWS_SIGN_ENABLED = "1"
} else {
  $env:WINDOWS_SIGN_ENABLED = "0"
  Write-Warning "Code signing is not configured; Windows artifacts will be UNSIGNED."
}

Write-Host "==> [4/6] Bundle the Python skill runtime and shop collection browser"
& $buildPython packaging\fetch_runtime_python.py packaging\runtime_dl --expect-arch x86_64
Assert-NativeCommandSucceeded "Python skill runtime download"
Copy-Item -Recurse -Force packaging\runtime_dl\python packaging\out\zheron\runtime
if (-not $ElectronDist) {
  $electronProject = Join-Path $Repo 'shop-sync-electron'
  Push-Location $electronProject
  try {
    npm install --no-package-lock --no-audit --no-fund
    Assert-NativeCommandSucceeded "Electron installation"
  } finally {
    Pop-Location
  }
  $electronPackage = Join-Path $electronProject 'node_modules\electron'
  node (Join-Path $electronPackage 'install.js')
  Assert-NativeCommandSucceeded "Electron binary download"
  $electronExecutable = (Get-Content (Join-Path $electronPackage 'path.txt') -Raw).Trim()
  $ElectronDist = Split-Path -Parent (Join-Path (Join-Path $electronPackage 'dist') $electronExecutable)
}
if (-not (Test-Path -LiteralPath (Join-Path $ElectronDist 'electron.exe') -PathType Leaf)) {
  throw "Electron for Windows is missing from $ElectronDist."
}
Copy-Item -Recurse -LiteralPath $ElectronDist -Destination packaging\out\zheron\shop-electron
$env:STAFFDECK_SHOP_SYNC_EDITION = "0"
if ($ShopSyncEdition) {
  $env:STAFFDECK_SHOP_SYNC_EDITION = "1"
  Set-Content -LiteralPath packaging\out\zheron\zheron-profile.txt -Value 'ZHERONShopSync' -Encoding ascii
}

if (-not $ShopSyncEdition) {
  Write-Host "==> Bundle built-in video workspace"
  Push-Location video-engine
  try {
    $env:NEXT_TELEMETRY_DISABLED = "1"
    if (-not (Test-Path node_modules\next)) {
      npx.cmd --yes pnpm@10.33.0 install --frozen-lockfile
      Assert-NativeCommandSucceeded "Video engine dependency installation"
    }
    npm run build
    Assert-NativeCommandSucceeded "Video engine build"
    node bundle.cjs ..\packaging\out\zheron\video-engine
    Assert-NativeCommandSucceeded "Video engine staging"
    $check = Start-Process -FilePath "$Repo\packaging\out\zheron\zheron.exe" -ArgumentList '--check-video-engine' -WindowStyle Hidden -PassThru -Wait
    if ($check.ExitCode -ne 0) { throw "Packaged video engine failed its startup check." }
  } finally {
    Pop-Location
  }
}

if ($Portable) {
  Write-Host "==> [5/6] Build the portable ZIP"
  $archive = "packaging\out\ZHERON-windows-x64-portable.zip"
  tar.exe -a -cf $archive -C packaging\out zheron
  Assert-NativeCommandSucceeded "Portable ZIP build"
  Write-Host "==> [6/6] Portable artifact"
  Get-Item -LiteralPath $archive
  return
}

Write-Host "==> [5/6] Build the Inno Setup installer"
$isccCandidates = @(
  $env:ISCC,
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ }
$iscc = $isccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
  throw "Inno Setup 6 was not found. Install it or set ISCC to the full path of ISCC.exe."
}
Write-Host "Using Inno Setup: $iscc"
$unsignedInstaller = "packaging\out\ZHERON-setup.exe"
if (Test-Path $unsignedInstaller) {
  Remove-Item -Force $unsignedInstaller
}
if ($signingConfigured) {
  $signScript = (Resolve-Path packaging\sign_windows.ps1).Path
  $signCommand = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$signScript`" -FilePath `$f"
  & "$iscc" "/Szheron=$signCommand" packaging\installer\ultrarag.iss
} else {
  & "$iscc" packaging\installer\ultrarag.iss
}
Assert-NativeCommandSucceeded "Inno Setup build"
if (-not (Test-Path $unsignedInstaller)) {
  throw "Inno Setup completed without producing $unsignedInstaller."
}

Write-Host "==> [6/6] Name the release artifact"
$out = if ($ShopSyncEdition) { "packaging\out\ZHERON-ShopSync-windows-x64-setup.exe" }
       else { "packaging\out\ZHERON-windows-x64-setup.exe" }
if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Force }
Move-Item -LiteralPath $unsignedInstaller -Destination $out
if ($signingConfigured) {
  $signature = Get-AuthenticodeSignature $out
  if ($signature.Status -ne "Valid") {
    throw "Final installer signature is not valid: $($signature.StatusMessage)"
  }
  Write-Host "Authenticode signature valid: $($signature.SignerCertificate.Subject)"
}
Write-Host "built $out"
Get-Item -LiteralPath $out
