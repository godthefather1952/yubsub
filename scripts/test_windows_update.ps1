# Real update on a real Windows machine: install this build, make it believe it
# is v0.8.0, open it, and wait for it to replace itself with the live release.
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\Programs\YUBSUB"
$versionFile = "$app\_internal\windows-app\VERSION"
$setup = (Get-ChildItem release/YUBSUB-Setup-v*.exe | Select-Object -First 1).FullName
$built = (Get-Content windows-app/VERSION -Raw).Trim()
New-Item -ItemType Directory -Force -Path update-test | Out-Null

function Save-Screen($name) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $image = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $graphics = [System.Drawing.Graphics]::FromImage($image)
  $graphics.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $image.Save("$PWD\update-test\$name.png")
}
function Wait-Until($seconds, $what, $test) {
  $end = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $end) { if (& $test) { Write-Host "OK: $what"; return }; Start-Sleep 1 }
  Save-Screen "windows-failed"
  throw "Timed out: $what"
}

# 1. The arguments the updater uses must install without questions and reopen.
$p = Start-Process $setup -PassThru -ArgumentList "/SILENT","/SP-","/NOCANCEL","/NORESTART","/CLOSEAPPLICATIONS","/FORCECLOSEAPPLICATIONS","/NORESTARTAPPLICATIONS","/RELAUNCH=1"
$null = $p.Handle
if (-not $p.WaitForExit(300000)) { Save-Screen "windows-failed"; throw "Silent Setup did not finish" }
if ($p.ExitCode -ne 0) { throw "Silent Setup failed: $($p.ExitCode)" }
if ((Get-Content $versionFile -Raw).Trim() -ne $built) { throw "Wrong version installed" }
if (-not (Test-Path "$app\unins000.exe")) { throw "Uninstaller missing; the app would look portable" }
Wait-Until 60 "Setup reopened YUBSUB" { Get-Process YUBSUB -ErrorAction SilentlyContinue }
Start-Sleep 8
Get-Process YUBSUB | Stop-Process -Force
Start-Sleep 3

# 2. An outdated copy must notice, download, verify, close and replace itself.
Set-Content $versionFile "0.8.0" -NoNewline
Start-Process "$app\YUBSUB.exe"
Start-Sleep 7
Save-Screen "windows-outdated"
Wait-Until 420 "outdated YUBSUB replaced itself" {
  (Test-Path $versionFile) -and ((Get-Content $versionFile -Raw -ErrorAction SilentlyContinue) + "").Trim() -notin @("", "0.8.0") }
Write-Host "Now installed: $((Get-Content $versionFile -Raw).Trim())"
Start-Sleep 5
Get-Process YUBSUB -ErrorAction SilentlyContinue | Stop-Process -Force
