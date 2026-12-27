# Install the pinned Inno Setup and prove it is that compiler. Every job that
# compiles packaging/windows/installer.iss calls this one script.
# ISCC.exe and ISCmplr.dll report 0.0.0.0 in their version resources, so check
# the local Chocolatey registration and the 13 files the compiles use against
# the official 6.7.1 installer.
$env:INNO_VERSION = '6.7.1'
choco install innosetup --version $env:INNO_VERSION --allow-downgrade --force -y --no-progress
if ($LASTEXITCODE -ne 0) { throw "choco install innosetup $env:INNO_VERSION failed with exit $LASTEXITCODE" }
$registered = @(choco list innosetup --exact --limit-output)
if ($LASTEXITCODE -ne 0) { throw "choco list failed with exit $LASTEXITCODE" }
$package = "InnoSetup|$env:INNO_VERSION"
Write-Host "Expected $package, installed $registered"
$mismatch = $registered -notcontains $package
$folder = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6'
$hashes = [ordered]@{
  'ISCC.exe' = 'eb6f4410c8db367a5f74127e8025ad2ccacc0afabbe783959d237df3050f97fb'
  'ISCmplr.dll' = '1a6ff68241e7f3b18543bb875283788913abbdd7b9d7403ac094598d044def7a'
  'ISPP.dll' = '903729fce54ece07623c8eb795320614929ad2693d3b814e3da0ab23f9d494d2'
  'islzma.dll' = '8af307ce3738ab1d37cc7e76b2f76615e2045597d4367c3e40d52b5f2fbd353d'
  'ISPPBuiltins.iss' = 'bc765e1121a95dc602ca1248b484418cecc6db9d4b6f4dae58e9a2c35262527c'
  'Default.isl' = '42a5f6f7dbbddf26cc278f67db5d894235ce1d126a6856702e31bd02023a1316'
  'Setup.e32' = '34105d458e138b5af63a1bea82b6519856f309904e1e2b0ed7cebed52c7a374b'
  'SetupLdr.e32' = 'eb95b6ea1abb86dfb53023c2c8ce3c2e8d51cfc52f7a8efa61cc33e198feff23'
  'ISCmplr.dll.issig' = '266e478e66957283387e605d442873bafac0381956d2aa7cd67afa89893f7c5f'
  'ISPP.dll.issig' = '88121a03f84b132d15ddbea083e004fe9066be29020794a028a1d9e64cc13185'
  'islzma.dll.issig' = 'c49d4b2cc6499846118dc376c9c66081744531edc932ffa979698d68ec0662b2'
  'Setup.e32.issig' = '77abb30bcba621c168ffce7ef01c5ea5b102c38e2adcbba24c231799680db782'
  'SetupLdr.e32.issig' = 'fb9cf19baa02bbc3d6cf1f8a2a33a25007bd3e91c49f5e4133f6a22a63e5ad64'
}
foreach ($file in $hashes.Keys) {
  $path = Join-Path $folder $file
  $expected = $hashes[$file]
  $actual = if (Test-Path -LiteralPath $path -PathType Leaf) {
    (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash
  } else { 'missing' }
  Write-Host "$file SHA-256 expected $expected, installed $actual"
  if ($actual -ne $expected) { $mismatch = $true }
}
if ($mismatch) { throw "Inno Setup $env:INNO_VERSION package or compiler files differ" }
