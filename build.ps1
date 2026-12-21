param(
    [string]$Python = ".venv\Scripts\python.exe",
    [string]$Compiler = "",
    [string]$PublisherSha256 = "",
    [string]$SignedPortable = "",
    [switch]$PortableOnly
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$version = & $Python -B -c "from updater import VERSION; print(VERSION)"
if ($LASTEXITCODE -ne 0) { throw "Version Relevé illisible." }
$root = (Get-Location).Path
$out = Join-Path $root 'dist'
New-Item -ItemType Directory -Force $out | Out-Null
$portable = Join-Path $out 'Releve-Portable.exe'
$licenses = Join-Path $out 'Licences'
$native = Join-Path $root 'build/asr/transcribe-native-windows-x86_64-cpu-vulkan'

function Get-Verified($Url, $Path, $Hash) {
    if (-not (Test-Path -LiteralPath $Path) -or (Get-FileHash -LiteralPath $Path).Hash -ne $Hash) {
        Invoke-WebRequest -Uri $Url -OutFile $Path
    }
    if ((Get-FileHash -LiteralPath $Path).Hash -ne $Hash) { throw "Empreinte invalide : $Path" }
}

if ($SignedPortable) {
    $signed = Get-AuthenticodeSignature -LiteralPath $SignedPortable
    if ($signed.Status -ne 'Valid' -or
        [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($signed.SignerCertificate.RawData)) -ne $PublisherSha256) {
        throw "Signature de l’exécutable portable non reconnue."
    }
    if ((Get-Item -LiteralPath $SignedPortable).VersionInfo.FileVersion -ne "$version.0") { throw 'Version signée inattendue.' }
    Copy-Item -LiteralPath $SignedPortable -Destination $portable -Force
} else {
    $download = Join-Path $root 'build/asr'
    New-Item -ItemType Directory -Force $download | Out-Null
    $base = 'https://github.com/handy-computer/transcribe.cpp/releases/download/v0.6.0'
    $archive = Join-Path $download 'native.tar.gz'
    $wheel = Join-Path $download 'transcribe_cpp-0.6.0-py3-none-any.whl'
    Get-Verified "$base/transcribe-native-0.6.0-windows-x86_64-cpu-vulkan.tar.gz" $archive 'D30604227513B5B6545544940806379B5D4E2349EFD47265D4DB6611CDAB453F'
    Get-Verified "$base/transcribe_cpp-0.6.0-py3-none-any.whl" $wheel 'FF3D52A1AE704163A5340FF19C92842B8A9906CA44E1D87E4C5C2178B596D85F'
    tar.exe -xzf $archive -C $download
    if ($LASTEXITCODE) { throw 'Extraction du moteur impossible.' }
    & $Python -m pip install --no-deps $wheel
    if ($LASTEXITCODE) { throw "Installation de la liaison Python impossible." }
    $voiceHash = '98DAF9BCF1C8ABF3DB374FEC4C27A5EDA7C58705BB3F180D057B085A72A88BB5'
    if ((Get-FileHash -LiteralPath 'voix.onnx').Hash -ne $voiceHash) { throw 'Modèle voix.onnx inattendu.' }
    if ($PublisherSha256 -and $PublisherSha256 -notmatch '^[a-f0-9]{64}$') { throw 'Empreinte éditeur invalide.' }
    $pinPath = Join-Path $root 'build/publisher.sha256'
    Set-Content -LiteralPath $pinPath -Encoding ascii -Value $PublisherSha256.ToLowerInvariant()
    $verPath = Join-Path $root 'build/version.txt'
    $parts = $version.Replace('.', ', ')
    @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($parts, 0), prodvers=($parts, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040C04B0', [StringStruct('FileVersion', '$version.0'), StringStruct('ProductVersion', '$version.0'), StringStruct('ProductName', 'Releve'), StringStruct('FileDescription', 'Releve')])]), VarFileInfo([VarStruct('Translation', [1036, 1200])])]
)
"@ | Set-Content -LiteralPath $verPath -Encoding utf8

    New-Item -ItemType Directory -Force $licenses | Out-Null
    $asrLicenses = Join-Path $licenses 'transcribe-cpp'
    New-Item -ItemType Directory -Force $asrLicenses | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $native 'licenses') | Copy-Item -Destination $asrLicenses -Recurse -Force
    Copy-Item -LiteralPath 'LICENSE-APACHE-2.0.txt','MODELE-VOIX.md' -Destination $licenses -Force
    Copy-Item -LiteralPath 'LICENSE' -Destination (Join-Path $licenses 'Releve-MIT.txt') -Force
    $packageFiles = & $Python -c "import importlib.metadata as m, json, pathlib, sys; packages=('numpy','pyaudiowpatch','pypdf','sherpa-onnx','sherpa-onnx-core','certifi'); print(json.dumps([(p,str(f),str(f.locate())) for p in packages for f in (m.files(p) or ()) if '.dist-info/licenses/' in f.as_posix()] + [('python','LICENSE.txt',str(pathlib.Path(sys.base_prefix)/'LICENSE.txt'))]))"
    if ($LASTEXITCODE) { throw 'Licences des dépendances introuvables.' }
    foreach ($file in (ConvertFrom-Json -InputObject ($packageFiles -join '') -NoEnumerate)) {
        $relative = $file[1] -replace '^.*?\.dist-info/licenses/', ''
        $target = Join-Path (Join-Path $licenses $file[0]) $relative
        New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
        Copy-Item -LiteralPath $file[2] -Destination $target
    }
    $voicePath = (Resolve-Path -LiteralPath 'voix.onnx').Path
    $bundleArgs = @(
        '--noconfirm', '--onefile', '--windowed', '--name', 'Releve-Portable', '--noupx',
        '--workpath', 'build\pyinstaller', '--specpath', 'build', '--version-file', $verPath,
        '--add-data', "${voicePath}:.", '--add-data', "${pinPath}:.",
        '--add-data', "${licenses}:Licences", '--collect-binaries', 'sherpa_onnx'
    )
    foreach ($dll in (Get-ChildItem -LiteralPath $native -Filter '*.dll' | Where-Object Name -ne 'ggml-vulkan.dll')) {
        $bundleArgs += @('--add-binary', "$($dll.FullName):asr")
    }
    $vsRoots = @("$env:ProgramFiles\Microsoft Visual Studio", "${env:ProgramFiles(x86)}\Microsoft Visual Studio")
    $redistGlobs = $vsRoots | ForEach-Object { Join-Path $_ '*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT' }
    $crt = (Get-Item -Path $redistGlobs -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Parent.Parent.Name } -Descending | Select-Object -First 1).FullName
    if (-not $crt) {
        if ($PublisherSha256) { throw "Le build signé doit utiliser les fichiers REDIST de Visual Studio." }
        $crt = Join-Path $env:SystemRoot 'System32'
    }
    foreach ($name in 'msvcp140.dll','vcruntime140.dll','vcruntime140_1.dll') {
        $dependency = Join-Path $crt $name
        $signature = Get-AuthenticodeSignature -LiteralPath $dependency
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Microsoft') {
            throw "Bibliothèque Microsoft non vérifiée : $name"
        }
        $bundleArgs += @('--add-binary', "${dependency}:.", '--add-binary', "${dependency}:asr")
    }
    & $Python -m PyInstaller @bundleArgs app.py
    if ($LASTEXITCODE) { throw "La création de Releve-Portable.exe a échoué." }
}
if ($PortableOnly) { return }
if (-not $Compiler) {
    $known = @(".venv\installer-tools\Inno\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe",
               "$env:ProgramFiles\Inno Setup 7\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe")
    $Compiler = $known | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $Compiler) { throw 'ISCC.exe introuvable. Indique son chemin avec -Compiler.' }
& $Compiler '/Qp' "/DVersion=$version" "/DBundle=$out" "/O$out" 'Releve.iss'
if ($LASTEXITCODE) { throw "La création de Releve-Setup.exe a échoué." }
Compress-Archive -LiteralPath $portable,$licenses,(Join-Path $root 'LISEZ-MOI.md') -DestinationPath (Join-Path $out 'Releve.zip') -Force
