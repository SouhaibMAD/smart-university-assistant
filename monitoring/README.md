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

## Requêtes PromQL

### Disponibilité

```promql
up{job="sua-api"}
```

### Nombre de questions

```promql
sum(sua\_chat\_requests\_total) or vector(0)
```

### Questions par seconde

```promql
sum(rate(sua\_chat\_requests\_total\[5m])) or vector(0)
```

### Temps moyen /chat

```promql
sum(rate(http\_request\_duration\_seconds\_sum{job="sua-api",handler="/chat"}\[5m])) / sum(rate(http\_request\_duration\_seconds\_count{job="sua-api",handler="/chat"}\[5m]))
```

### P95 /chat

```promql
histogram\_quantile(0.95, sum by (le) (rate(http\_request\_duration\_seconds\_bucket{job="sua-api",handler="/chat"}\[5m])))
```

### Taux d'erreur (%)

```promql
100 \* (sum(rate(http\_requests\_total{job="sua-api",handler="/chat",status=\~"5.."}\[5m])) or vector(0)) / sum(rate(http\_requests\_total{job="sua-api",handler="/chat"}\[5m]))
```

### Répondues / refusées

```promql
sum by (answered) (sua\_chat\_requests\_total)
```

### Mémoire

```promql
process\_resident\_memory\_bytes{job="sua-api"}
```

## Passage à Azure

Dans `prometheus.yml`, job `sua-api` : ajouter `scheme: https`, remplacer la cible par le nom
d'hôte Azure, puis `docker compose restart prometheus`.

## Limites

* Les compteurs repartent à zéro au redémarrage de l'API.
* Sans trafic, les temps de réponse et le taux d'erreur n'affichent pas de valeur.
* La métrique mémoire n'existe que si l'API tourne sous Linux (Docker, Azure).

## Captures

À ajouter dans `captures/` : cibles Prometheus, tableau de bord, alertes.

