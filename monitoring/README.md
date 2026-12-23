# Monitoring SUA (Prometheus + Grafana)

## Lancer

Par défaut, Prometheus surveille l'API de **production sur Azure**
(`https://sua-api-zdlse.azurewebsites.net/metrics`) :

```bash
cd monitoring
docker compose up -d
docker compose ps
```

Pour surveiller l'**API locale** (lancée avec Docker Compose à la racine du dépôt, port 8000) :

```bash
cd monitoring
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --force-recreate prometheus
```

* Prometheus : http://localhost:9090 (cibles : Status > Targets)
* Grafana : http://localhost:3000 (`admin` / `admin`, à changer à la première connexion)

La source de données, le tableau de bord « SUA – Production Monitoring » (dossier SUA)
et les 3 alertes sont chargés automatiquement depuis `grafana/`. Les deux configurations
utilisent le même nom de job, `sua-api` : le tableau de bord et les alertes marchent sans changement.

Versions figées : Prometheus `v3.5.0`, Grafana `12.1.0` (`docker-compose.yml`).

| Fichier | Rôle |
|---|---|
| `prometheus.yml` | Cible Azure (`scheme: https`) |
| `prometheus.local.yml` + `docker-compose.local.yml` | Même job, cible locale `host.docker.internal:8000` |
| `envoyer_questions.ps1` | Crée un compte jetable et envoie des questions à `/chat` (local ou Azure) |
| `tester_alertes.ps1` | Enchaîne les tests des 3 alertes (voir plus bas) |

## Alertes

| Alerte | Condition | Durée | Testée |
|---|---|---|---|
| API indisponible | up = 0 | 1 min | oui, sur Azure (22/12/2026) |
| P95 de /chat | > 3 s | 2 min | oui, en local (22/12/2026) |
| Erreurs /chat (5xx) | > 5 % | 2 min | oui, en local (22/12/2026) |

## Requêtes PromQL

### Disponibilité

```promql
up{job="sua-api"}
```

### Nombre de questions

```promql
sum(sua_chat_requests_total) or vector(0)
```

### Questions par seconde

```promql
sum(rate(sua_chat_requests_total[5m])) or vector(0)
```

### Temps moyen /chat

```promql
sum(rate(http_request_duration_seconds_sum{job="sua-api",handler="/chat"}[5m])) / sum(rate(http_request_duration_seconds_count{job="sua-api",handler="/chat"}[5m]))
```

### P95 /chat

```promql
histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{job="sua-api",handler="/chat"}[5m])))
```

### Taux d'erreur (%)

```promql
100 * (sum(rate(http_requests_total{job="sua-api",handler="/chat",status=~"5.."}[5m])) or vector(0)) / sum(rate(http_requests_total{job="sua-api",handler="/chat"}[5m]))
```

### Répondues / refusées

```promql
sum by (answered) (sua_chat_requests_total)
```

### Mémoire

```promql
process_resident_memory_bytes{job="sua-api"}
```

## Envoyer des questions

```powershell
# API locale, 5 questions du corpus (appelle Groq)
powershell -ExecutionPolicy Bypass -File .\monitoring\envoyer_questions.ps1 -N 5
# Azure, 10 questions hors corpus : refusées par le seuil, aucun appel à Groq (quota préservé)
powershell -ExecutionPolicy Bypass -File .\monitoring\envoyer_questions.ps1 -Url https://sua-api-zdlse.azurewebsites.net -HorsCorpus -N 10
```

## Tester les alertes

`tester_alertes.ps1` (depuis la racine du dépôt, Docker Desktop démarré, `.env` présent) enchaîne :

1. API locale + monitoring branché dessus ;
2. **P95 de /chat > 3 s** : redémarrage du backend puis 5 questions. La première charge le modèle
   d'embeddings et prend plusieurs secondes, ce qui fait passer le P95 au-dessus de 3 s ;
3. **Erreurs /chat > 5 %** : `GROQ_API_KEY` volontairement fausse, questions du corpus pendant 3 min
   (chaque appel au LLM échoue : réponse 503). Le `.env` est sauvegardé puis toujours restauré ;
4. Prometheus branché sur Azure, questions hors corpus sur l'API de production ;
5. **API indisponible** sur Azure : `az webapp stop`, attente de l'alerte, puis `az webapp start`.

Le script suit l'état des alertes par l'API de Grafana et s'arrête pour les captures.
Prévenir l'équipe avant l'étape 5 (pas de déploiement pendant que l'application est arrêtée).

### Résultats du 22/12/2026

| Test | Provoqué par | Résultat |
|---|---|---|
| P95 (local) | 1re question à 18 s après redémarrage du backend | `Firing` |
| 5xx (local) | fausse `GROQ_API_KEY`, réponses 503 | `Firing` |
| API indisponible (Azure) | arrêt de l'App Service à 22:41:51 | `Firing` à 22:43:54, app relancée à 22:44:16, API revenue à 22:44:58 |

Pendant l'arrêt, Prometheus reçoit `403 Site Disabled` : c'est la réponse d'Azure pour une application arrêtée.

**Piège du test P95.** `rate()` ne compte que ce qui s'ajoute après le premier relevé d'une série. Or la
série de `/chat` n'existe qu'après la première requête : si la question lente est la toute première, elle est
déjà dans la valeur de départ et l'alerte ne se déclenche pas. Le script envoie donc d'abord une requête sans
jeton (refusée), attend deux relevés (35 s), puis pose la question lente.

**Panne trouvée grâce à ces tests.** Sur Azure, les questions qui passaient le seuil renvoyaient une erreur 500 :
la valeur de `GROQ_API_KEY` y était invalide. Le pipeline était vert, car les smoke tests n'appellent
volontairement pas Groq. La clé a été corrigée le jour même.

## Limites

* Les compteurs repartent à zéro au redémarrage de l'API.
* Sans trafic, les temps de réponse et le taux d'erreur n'affichent pas de valeur.
* La métrique mémoire n'existe que si l'API tourne sous Linux (Docker, Azure).
* Après un redémarrage de l'API, « Répondues / refusées » peut encore montrer une valeur d'avant le redémarrage,
  tant qu'elle reste dans la période affichée : réduire la période pour ne voir que la situation actuelle.
* Prometheus et Grafana ne redémarrent pas seuls avec Docker Desktop : relancer `docker compose up -d`.

## Captures

![Cibles Prometheus](captures/cibles.png)
![Tableau de bord, haut](captures/dashboard.png)
![Tableau de bord, bas](captures/dashboard-bas.png)
![Alerte API indisponible](captures/alerte.png)

### Alertes testées en local

![Alerte P95 en Firing](captures/alerte-p95.png)
![Alerte 5xx en Firing](captures/alerte-5xx.png)

### Surveillance d'Azure

![Cible Azure UP](captures/cibles-azure.png)
![Tableau de bord branché sur Azure, après le test d'arrêt](captures/dashboard-azure.png)
![Cible Azure DOWN pendant l'arrêt](captures/azure-down.png)
![Alerte API indisponible sur Azure](captures/alerte-azure-down.png)
![Cible Azure de nouveau UP après le redémarrage](captures/azure-up.png)
