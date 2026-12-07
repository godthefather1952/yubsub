param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference = 'Stop'
$signature = Get-AuthenticodeSignature -LiteralPath $Path
if ($signature.Status -ne 'Valid') {
  throw "Authenticode verification failed for $Path : $($signature.Status)"
}
if (-not $signature.SignerCertificate -or $signature.SignerCertificate.Subject -notmatch '(?i)(?:^|,\s*)CN=SignPath Foundation(?:,|$)') {
  throw "Unexpected certificate publisher for $Path"
}
if (-not $signature.TimeStamperCertificate) {
  throw "Missing trusted timestamp on $Path"
}
Write-Host "Valid timestamped SignPath Foundation signature: $Path"
