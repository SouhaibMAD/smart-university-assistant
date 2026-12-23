# Envoie des questions à l'API pour faire bouger les métriques et tester les alertes Grafana.
#
# Exemples (depuis la racine du dépôt) :
#   # API locale, 5 questions du corpus (test P95, appelle Groq)
#   powershell -ExecutionPolicy Bypass -File .\monitoring\envoyer_questions.ps1 -N 5
#   # Test 5xx : questions du corpus pendant 3 minutes (avec une GROQ_API_KEY volontairement fausse)
#   powershell -ExecutionPolicy Bypass -File .\monitoring\envoyer_questions.ps1 -DureeSecondes 180
#   # Azure, questions hors corpus (refusées par le seuil, aucun appel à Groq)
#   powershell -ExecutionPolicy Bypass -File .\monitoring\envoyer_questions.ps1 -Url https://sua-api-zdlse.azurewebsites.net -HorsCorpus -N 10
#
# Le script crée un compte étudiant jetable (l'inscription est publique), se connecte,
# puis envoie les questions et affiche le code HTTP et la durée de chaque réponse.
param(
  [string]$Url = "http://localhost:8000",
  [int]$N = 5,                 # nombre de questions (ignoré si -DureeSecondes est donné)
  [int]$DureeSecondes = 0,     # envoyer en boucle pendant cette durée
  [switch]$HorsCorpus          # questions sans rapport avec les documents : pas d'appel au LLM
)
$ErrorActionPreference = "Stop"
$Url = $Url.TrimEnd("/")

$listeCorpus = @(
  "Depuis quand l'école est-elle implantée à Marrakech ?",
  "Quand la filière Génie Financier a-t-elle démarré ?",
  "Qui est le directeur général de l'EMSI ?",
  "Combien de pays couvre le réseau Honoris United Universities ?",
  "Quelle proportion des lauréats trouve un emploi dans les 6 mois ?"
)
$listeHorsCorpus = @(
  "Quelle est la recette du tajine aux olives ?",
  "Qui a gagné la coupe du monde 1998 ?",
  "Comment changer une roue de voiture ?",
  "Quelle est la capitale de l'Australie ?",
  "Combien de pattes a une araignée ?"
)
$questions = if ($HorsCorpus) { $listeHorsCorpus } else { $listeCorpus }

function Post-Json($path, $obj, $headers = @{}) {
  $bytes = [Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress))
  Invoke-WebRequest "$Url$path" -Method Post -Body $bytes -Headers $headers `
    -ContentType "application/json; charset=utf-8" -UseBasicParsing -TimeoutSec 120
}

# Compte jetable
$user = "monitoring-" + (Get-Date -Format "yyyyMMddHHmmss")
$pass = [guid]::NewGuid().ToString("N")
Post-Json "/auth/register" @{ username = $user; password = $pass } | Out-Null
$token = ((Post-Json "/auth/login" @{ username = $user; password = $pass }).Content | ConvertFrom-Json).access_token
$auth = @{ Authorization = "Bearer $token" }
Write-Host "Compte jetable : $user  |  API : $Url"

$fin = (Get-Date).AddSeconds($DureeSecondes)
$i = 0; $stats = @{}
while ($true) {
  if ($DureeSecondes -gt 0) { if ((Get-Date) -ge $fin) { break } } elseif ($i -ge $N) { break }
  $q = $questions[$i % $questions.Count]; $i++
  $t = [Diagnostics.Stopwatch]::StartNew()
  try {
    $r = Post-Json "/chat" @{ question = $q } $auth
    $code = [int]$r.StatusCode
    $answered = ($r.Content | ConvertFrom-Json).answered
  } catch {
    $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
    $answered = "-"
  }
  $t.Stop()
  $stats[$code] = 1 + [int]$stats[$code]
  "{0,3}. HTTP {1}  {2,6:N1} s  répondue={3}  {4}" -f $i, $code, $t.Elapsed.TotalSeconds, $answered, $q
}
Write-Host "`nRésumé : $i questions envoyées, codes HTTP :" ($stats.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
