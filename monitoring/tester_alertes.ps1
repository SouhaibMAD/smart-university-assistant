# Teste les 3 alertes Grafana de bout en bout, dans l'ordre demandé par le TP.
# Lancer depuis la racine du dépôt, Docker Desktop démarré :
#   powershell -ExecutionPolicy Bypass -File .\monitoring\tester_alertes.ps1
#
# Étapes (chacune peut être sautée : le script demande avant de la lancer) :
#   1. Pile locale : API (db + backend) + Prometheus/Grafana branchés sur l'API locale
#   2. Alerte « P95 de /chat > 3 s » : redémarrage du backend puis quelques questions
#   3. Alerte « Erreurs /chat > 5 % » : GROQ_API_KEY volontairement fausse pendant 3 min
#      (le .env est sauvegardé puis TOUJOURS restauré, même en cas d'erreur)
#   4. Prometheus branché sur Azure : cible UP, questions hors corpus sur Azure
#   5. Alerte « API indisponible » sur Azure : arrêt puis redémarrage de l'App Service
#      (prévenir l'équipe avant : pas de déploiement pendant le test)
param(
  [string]$GrafanaUser = "admin",
  [string]$GrafanaPassword = "admin",
  [string]$AzureUrl = "https://sua-api-zdlse.azurewebsites.net",
  [string]$ResourceGroup = "rg-sua-mlops",
  [string]$WebApp = "sua-api-zdlse"
)
$ErrorActionPreference = "Continue"
$Root = Split-Path $PSScriptRoot -Parent
$Mon = $PSScriptRoot
$Project = "smart-university-assistant"   # réutilise la base locale déjà ingérée
$Ask = Join-Path $Mon "envoyer_questions.ps1"

function Step($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Pause-For($t) { Write-Host $t -ForegroundColor Yellow; Read-Host "Entrée pour continuer" | Out-Null }
function Want($t) { (Read-Host "$t ? (o/n)") -eq "o" }

function Wait-Url($url, $minutes) {
  $end = (Get-Date).AddMinutes($minutes)
  while ((Get-Date) -lt $end) {
    try { if ((Invoke-RestMethod $url -TimeoutSec 20).status -eq "ok") { Write-Host " OK"; return $true } } catch {}
    Write-Host -NoNewline "."; Start-Sleep 10
  }
  Write-Host " pas de réponse"; return $false
}

# État d'une alerte Grafana (inactive / pending / firing), via l'API de Grafana.
function Get-AlertState($title) {
  $pair = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${GrafanaUser}:${GrafanaPassword}"))
  try {
    $r = Invoke-RestMethod "http://localhost:3000/api/prometheus/grafana/api/v1/rules" -Headers @{ Authorization = "Basic $pair" } -TimeoutSec 10
    foreach ($g in $r.data.groups) { foreach ($rule in $g.rules) { if ($rule.name -eq $title) { return $rule.state } } }
    return "introuvable"
  } catch { return "inconnu (Grafana injoignable ou mot de passe changé : relancer avec -GrafanaPassword)" }
}

function Wait-Alert($title, $minutes) {
  Write-Host "Attente de l'alerte « $title » (jusqu'à $minutes min)..."
  $end = (Get-Date).AddMinutes($minutes); $state = ""
  while ((Get-Date) -lt $end) {
    $state = Get-AlertState $title
    Write-Host ("  {0}  {1}" -f (Get-Date -Format "HH:mm:ss"), $state)
    if ($state -eq "firing") { Write-Host "Alerte déclenchée." -ForegroundColor Green; return $true }
    if ($state -like "inconnu*") { break }
    Start-Sleep 20
  }
  Write-Host "Alerte non déclenchée (dernier état : $state). Vérifier dans Grafana > Alerting." -ForegroundColor Red
  return $false
}

function Monitoring-Up([switch]$Local) {
  Push-Location $Mon
  if ($Local) { docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --force-recreate prometheus grafana }
  else { docker compose up -d --force-recreate prometheus grafana }
  Pop-Location
}

docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker Desktop n'est pas démarré." -ForegroundColor Red; exit 1 }
if (-not (Test-Path (Join-Path $Root ".env"))) {
  Write-Host "Pas de .env à la racine : copier celui du dépôt principal (il n'est pas versionné)." -ForegroundColor Red; exit 1
}
Write-Host "Captures à enregistrer dans monitoring\captures\ (Win + Maj + S pour capturer)."

# ---------------------------------------------------------------- 1. Pile locale
if (Want "1. Lancer l'API locale et le monitoring branché dessus") {
  Step "1. Pile locale"
  Push-Location $Root; docker compose -p $Project up -d --build db backend; Pop-Location
  Write-Host -NoNewline "API locale"; Wait-Url "http://localhost:8000/health" 5 | Out-Null
  Monitoring-Up -Local
  Pause-For "Vérifier http://localhost:9090/targets : sua-api doit être UP (http://localhost:3000, admin/admin)."
}

# ---------------------------------------------------------------- 2. P95
if (Want "2. Tester l'alerte P95 de /chat > 3 s (appelle Groq ~5 fois)") {
  Step "2. Alerte P95"
  Push-Location $Root; docker compose -p $Project restart backend; Pop-Location
  Write-Host -NoNewline "Redémarrage du backend"; Wait-Url "http://localhost:8000/health" 5 | Out-Null
  # Les séries de /chat n'existent qu'après la 1re requête, et rate() ignore ce qui est déjà compté
  # au premier relevé. On crée donc la série avec une requête rapide (refusée : pas de jeton),
  # on laisse Prometheus la relever deux fois, puis on envoie la question lente.
  try { Invoke-WebRequest "http://localhost:8000/chat" -Method Post -UseBasicParsing -TimeoutSec 10 | Out-Null } catch {}
  Write-Host "Série /chat créée, attente de deux relevés Prometheus (35 s)..."; Start-Sleep 35
  & $Ask -Url "http://localhost:8000" -N 5     # la 1re question charge le modèle : très lente
  Wait-Alert "P95 de /chat > 3 s" 6 | Out-Null
  Pause-For "Capture : Grafana > Alerting > Alert rules, alerte P95 en Firing -> captures\alerte-p95.png"
}

# ---------------------------------------------------------------- 3. 5xx
if (Want "3. Tester l'alerte Erreurs /chat > 5 % (fausse clé Groq pendant 3 min)") {
  Step "3. Alerte 5xx"
  $envFile = Join-Path $Root ".env"; $backup = "$envFile.bak-test"
  Copy-Item $envFile $backup -Force
  try {
    $lines = (Get-Content $envFile -Encoding UTF8) -replace '^GROQ_API_KEY=.*$', 'GROQ_API_KEY=cle-volontairement-fausse'
    [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))   # UTF-8 sans BOM
    Push-Location $Root; docker compose -p $Project up -d backend; Pop-Location
    Write-Host -NoNewline "Backend avec la fausse clé"; Wait-Url "http://localhost:8000/health" 5 | Out-Null
    & $Ask -Url "http://localhost:8000" -DureeSecondes 180   # questions du corpus -> 503
    Wait-Alert "Erreurs /chat > 5 %" 4 | Out-Null
    Pause-For "Capture : alerte Erreurs /chat en Firing -> captures\alerte-5xx.png (et le panneau Taux d'erreur du tableau de bord)"
  } finally {
    Copy-Item $backup $envFile -Force; Remove-Item $backup -Force
    Push-Location $Root; docker compose -p $Project up -d backend; Pop-Location
    Write-Host "Bonne clé Groq remise, backend recréé." -ForegroundColor Green
  }
}

# ---------------------------------------------------------------- 4. Azure
if (Want "4. Brancher Prometheus sur Azure") {
  Step "4. Prometheus -> Azure"
  Monitoring-Up
  Write-Host -NoNewline "API Azure"; Wait-Url "$AzureUrl/health" 3 | Out-Null
  & $Ask -Url $AzureUrl -HorsCorpus -N 10      # refusées par le seuil : aucun appel à Groq
  Pause-For "Captures : http://localhost:9090/targets (sua-api UP, https://$($AzureUrl -replace 'https://','')) -> captures\cibles-azure.png ; tableau de bord Grafana -> captures\dashboard-azure.png"
}

# ---------------------------------------------------------------- 5. Indisponibilité
if (Want "5. Tester « API indisponible » sur Azure (arrêt de l'App Service)") {
  Step "5. Alerte API indisponible"
  Pause-For "Prévenir Souhaib AVANT d'arrêter l'app (pas de déploiement pendant le test)."
  $stop = Get-Date -Format "HH:mm:ss"
  az webapp stop -g $ResourceGroup -n $WebApp
  Write-Host "App Service arrêté à $stop"
  try {
    Wait-Alert "API indisponible" 5 | Out-Null
    Pause-For "Captures : cible sua-api DOWN (localhost:9090/targets) et alerte API indisponible en Firing -> captures\azure-down.png, captures\alerte-azure-down.png"
  } finally {
    $start = Get-Date -Format "HH:mm:ss"
    az webapp start -g $ResourceGroup -n $WebApp
    Write-Host "App Service redémarré à $start"
  }
  Write-Host -NoNewline "Retour de l'API Azure"; Wait-Url "$AzureUrl/health" 10 | Out-Null
  Write-Host "API de nouveau UP à $(Get-Date -Format 'HH:mm:ss'). Prévenir Souhaib." -ForegroundColor Green
  Pause-For "Capture : cible sua-api de nouveau UP -> captures\azure-up.png (attendre un scrape, ~15 s)"
}
Write-Host "`nTerminé. Envoyer les heures affichées et les captures pour le README." -ForegroundColor Green
