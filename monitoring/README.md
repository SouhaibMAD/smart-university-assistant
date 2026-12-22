# Monitoring SUA (Prometheus + Grafana)

## Lancer

```bash
cd monitoring
docker compose up -d
docker compose ps
```

* Prometheus : http://localhost:9090 (cibles : Status > Targets)
* Grafana : http://localhost:3000 (`admin` / `admin`, à changer à la première connexion)

La source de données, le tableau de bord « SUA – Production Monitoring » (dossier SUA)
et les 3 alertes sont chargés automatiquement depuis `grafana/`.

La cible `sua-api` reste DOWN (et l'alerte « API indisponible » se déclenche) tant que
l'API ne tourne pas avec l'endpoint `/metrics`.

## Alertes

| Alerte | Condition | Durée | Testée |
|---|---|---|---|
| API indisponible | up = 0 | 1 min | oui |
| P95 de /chat | > 3 s | 2 min | non |
| Erreurs /chat (5xx) | > 5 % | 2 min | non |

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

## Passage à Azure

Dans `prometheus.yml`, job `sua-api` : ajouter `scheme: https`, remplacer la cible par le nom
d'hôte Azure, puis `docker compose restart prometheus`.

## Limites

* Les compteurs repartent à zéro au redémarrage de l'API.
* Sans trafic, les temps de réponse et le taux d'erreur n'affichent pas de valeur.
* La métrique mémoire n'existe que si l'API tourne sous Linux (Docker, Azure).

## Captures

![Cibles Prometheus](captures/cibles.png)
![Tableau de bord, haut](captures/dashboard.png)
![Tableau de bord, bas](captures/dashboard-bas.png)
![Alerte API indisponible](captures/alerte.png)
