# Tests de performance (JMeter)

Auteure : Hafsa (interface Streamlit, intégration frontend/backend, tests de performance)

Application de la **partie 5 du TP intégrateur** (« Validation des performances ») au Smart University Assistant.

## Ce qu'on teste

L'interface Streamlit ne fait aucun calcul : elle envoie des requêtes HTTP à l'API FastAPI (`frontend/api_client.py`).
JMeter simule donc **plusieurs étudiants qui envoient les mêmes requêtes que l'interface** :

| Étape de l'interface | Requête simulée |
|---|---|
| Connexion (`app.py`) | `POST /auth/login`, puis extraction du token JWT (`$.access_token`) |
| Vérification de la session | `GET /auth/me` avec `Authorization: Bearer <token>` |
| Barre latérale « Mes conversations » (`1_Chat.py`) | `GET /conversations` |
| Poser une question (`1_Chat.py`) | `POST /chat` |
| État du serveur | `GET /health/db` |

Chaque utilisateur virtuel se connecte **une fois**, puis répète le parcours (`Loop Count`).

## Pourquoi une question « hors corpus » pour la charge

Le LLM (Groq) a un quota gratuit de **100 requêtes par jour**. 20 utilisateurs × 10 boucles = 200 questions : le quota serait épuisé et l'API renverrait des 503.

Une question hors corpus (« Quel est le menu de la cafétéria demain ? ») est refusée par le **seuil de similarité (0,80) sans appel au LLM**. On teste quand même tout le chemin coûteux côté serveur : le calcul de l'embedding, la recherche pgvector et l'enregistrement en base.
Une assertion JSON vérifie `answered = false`. Si elle échoue, la question a été acceptée : il faut la changer, sinon on consomme le quota.

La vraie latence du LLM est mesurée à part, avec peu d'utilisateurs (groupe « vraie question », 0 utilisateur par défaut).

## Plan JMeter (`test_plan.jmx`)

| Élément | Rôle |
|---|---|
| setUp Thread Group | Crée le compte `perf_user` (accepte 200 ou 409 s'il existe déjà) |
| Thread Group « Étudiants » | 20 utilisateurs, ramp-up 5 s, 10 boucles (comme le TP) |
| HTTP Request Defaults | Serveur `localhost`, port `8000` |
| HTTP Header Manager | `Content-Type: application/json` et `Authorization: Bearer ${token}` |
| Once Only Controller | Connexion une seule fois par utilisateur |
| JSON Extractor | Récupère le token JWT dans la réponse du login |
| Response Assertion | Code HTTP 200 |
| JSON Assertion | `answered = false` sur la question hors corpus |
| Summary Report, Aggregate Report | Résultats dans l'interface graphique |

Paramètres modifiables sans ouvrir JMeter : `-Jhost`, `-Jport`, `-Jusers`, `-Jrampup`, `-Jloops`, `-Jllm_users`, `-Jperf_user`, `-Jperf_pass`.

## Lancer les tests

Prérequis : l'application tourne (`docker compose up --build`, compte admin créé, documents ingérés), Java 17 et Apache JMeter 5.6.3.

```bash
# 1. Test de charge (sans LLM)
jmeter -n -t performance/test_plan.jmx -l results.jtl -e -o jmeter-report

# 2. Validation automatique
python performance/check_results.py results.jtl

# 3. (une fois) latence du LLM avec 3 utilisateurs
jmeter -n -t performance/test_plan.jmx -Jusers=0 -Jllm_users=3 -l results_llm.jtl
python performance/check_results.py results_llm.jtl
```

Sous Windows, remplacer `jmeter` par le chemin complet de `jmeter.bat` (par exemple `C:\apache-jmeter-5.6.3\bin\jmeter.bat`) si JMeter n'est pas dans le PATH.

Le rapport HTML est dans `jmeter-report/index.html`.
Pour supprimer les anciens résultats avant de relancer : `rm -rf results.jtl jmeter-report` (JMeter refuse d'écrire dans un dossier de rapport non vide).

## Critères de validation

| Indicateur | Seuil | Justification |
|---|---|---|
| Taux d'erreur | ≤ 1 % | Même critère que le TP |
| P95 `GET /auth/me`, `/conversations`, `/health/db` | ≤ 500 ms | Lecture simple en base, même critère que le TP |
| P95 `POST /auth/login` | ≤ 1 500 ms | bcrypt est volontairement lent pour protéger les mots de passe |
| P95 `POST /chat` (hors corpus) | ≤ 3 000 ms | Calcul d'embedding (modèle e5-base sur CPU) + recherche vectorielle |
| P95 `POST /chat` (LLM) | ≤ 15 000 ms | Appel au LLM distant (latence médiane mesurée par l'équipe : 6,8 s) |

Le script `check_results.py` lit `results.jtl`, calcule le taux d'erreur et le P95 **par route**, et renvoie un code d'erreur si un seuil est dépassé : il peut donc bloquer un pipeline CI/CD avant le déploiement, comme dans le TP.

## Automatisation dans GitHub Actions (partie 7 du TP)

Les tests de performance sont le job `performance` du pipeline principal `.github/workflows/ci-cd.yml` (« CI-CD MLOps ») :

```
quality ──┐
          ├──► evaluation (RAGAS) ──► performance ──► deploy
tests ────┘
```

Le job a `needs: evaluation` : il ne démarre que si la validation RAGAS a réussi. S'il échoue, le déploiement (branché après lui) ne démarre pas.

Étapes du job :

1. Démarre PostgreSQL et l'API avec Docker Compose (sans clé Groq : la charge n'appelle pas le LLM).
2. Attend que `/health/db` réponde, puis ingère les documents de `data/raw`.
3. Préchauffe l'API avec une question, pour charger le modèle d'embeddings avant la mesure.
4. Installe JMeter, lance `test_plan.jmx`, puis `check_results.py`.
5. Sauvegarde `results.jtl`, le rapport HTML et les journaux de l'API dans l'artefact `performance-reports`.

Il tourne à chaque Pull Request vers `develop` ou `main`, à chaque push sur `main`, et à la main dans l'onglet **Actions → CI-CD MLOps → Run workflow**, avec trois paramètres :

| Paramètre | Défaut | Rôle |
|---|---|---|
| `users` | 20 | Nombre d'utilisateurs virtuels |
| `loops` | 10 | Nombre de boucles par utilisateur |
| `p95_override_ms` | vide | Seuil P95 forcé pour toutes les routes (partie 11), vide = seuils normaux |

Si `check_results.py` échoue, le job échoue : la Pull Request est marquée en rouge et la version n'est pas validée.

L'ancien workflow séparé `performance.yml` a été supprimé, pour que chaque Pull Request ne lance pas Docker et JMeter deux fois.

Les temps mesurés dans GitHub Actions sont proches de ceux du codespace (P95 de `/chat` : 1 035 ms contre 1 178 ms) : les résultats sont reproductibles d'une machine à l'autre. Si le job échoue un jour sur une machine plus lente, on peut baisser la charge (par exemple `users = 10`) avec Run workflow.

## Expérimentations (partie 11 du TP)

| # | Modification | Résultat attendu | Résultat observé |
|---|---|---|---|
| 1 | Seuil impossible : `PERF_P95_OVERRIDE_MS=10` | ÉCHEC, code de sortie 1 | ÉCHEC sur les 5 routes, code de sortie 1 ✅ |
| 2 | Retour aux seuils normaux | OK, code de sortie 0 | OK sur les 5 routes, code de sortie 0 ✅ |
| 3 | API arrêtée (`docker compose stop backend`), 5 utilisateurs × 2 boucles | Taux d'erreur > 1 %, ÉCHEC | 45/45 requêtes en erreur (100 %), ÉCHEC, code de sortie 1 ✅ |
| 4 | Charge augmentée à 50 utilisateurs × 10 boucles | P95 en hausse, éventuel ÉCHEC | 2 050 requêtes, 0 % d'erreur, débit plafonné à environ 45 req/s. P95 entre 1,7 et 2,5 s : 4 routes au-dessus de leur seuil, ÉCHEC, code de sortie 1 ✅ |
| 5 | Pipeline GitHub Actions (Pull Request dans le fork, ancien `performance.yml`) | Job « Performance » vert | Job réussi en 4 min 48 s, 820 requêtes, 0 % d'erreur, P95 `/chat` = 1 035 ms ✅ |

**Conclusion de l'expérimentation 4 :** sur 4 cœurs, l'application tient 20 utilisateurs simultanés dans les seuils. À 50 utilisateurs, elle reste stable (aucune erreur), mais le serveur est saturé : le débit plafonne à environ 45 req/s et les requêtes attendent derrière les calculs d'embeddings de `/chat`. Pour monter en charge, il faudrait plus de processeurs ou plusieurs instances du backend.

En local, le même test se fait avec une variable d'environnement :

```bash
PERF_P95_OVERRIDE_MS=10 python performance/check_results.py results.jtl   # ÉCHEC attendu
python performance/check_results.py results.jtl                           # OK
```

Sous Windows (PowerShell) :

```powershell
$env:PERF_P95_OVERRIDE_MS = "10"; python performance/check_results.py results.jtl   # ÉCHEC attendu
Remove-Item Env:PERF_P95_OVERRIDE_MS; python performance/check_results.py results.jtl  # OK
```

Pour chaque expérimentation : faire la modification, observer le job (ou la sortie du script), noter le résultat, puis revenir à l'état normal.

## Capacité maximale

**Résultat : 25 utilisateurs simultanés en respectant tous les seuils.** À 30, au moins une route dépasse son seuil dans chacune des 3 exécutions.

Méthode : même plan JMeter (ramp-up 5 s, 10 boucles, question hors corpus), 6 niveaux de charge, 3 exécutions par niveau, chacune sur une machine GitHub Actions neuve (4 cœurs). Date : 22/12/2026. Un niveau est accepté si les 3 exécutions respectent les seuils. Les P95 et le débit ci-dessous sont les médianes des 3 exécutions ([exécution GitHub Actions](https://github.com/SouhaibMAD/smart-university-assistant/actions/runs/51175746600)).

| Utilisateurs | Exécutions réussies | Erreurs | Débit | P95 `/auth/me` | P95 `/conversations` | P95 `/health/db` | P95 `/chat` | P95 `/auth/login` |
|---|---|---|---|---|---|---|---|---|
| 20 | 3/3 ✅ | 0 % | 56 req/s | 169 ms | 173 ms | 148 ms | 1 022 ms | 508 ms |
| **25** | **3/3 ✅** | **0 %** | **60 req/s** | **351 ms** | **368 ms** | **350 ms** | **1 265 ms** | **807 ms** |
| 30 | 0/3 ❌ | 0 % | 60 req/s | 562 ms | 524 ms | 531 ms | 1 350 ms | 681 ms |
| 35 | 0/3 ❌ | 0 % | 62 req/s | 694 ms | 812 ms | 654 ms | 1 444 ms | 976 ms |
| 40 | 0/3 ❌ | 0 % | 65 req/s | 889 ms | 891 ms | 884 ms | 1 658 ms | 1 083 ms |
| 45 | 0/3 ❌ | 0 % | 60 req/s | 1 114 ms | 1 197 ms | 1 173 ms | 1 908 ms | 1 373 ms |
| *Seuil* | | *≤ 1 %* | | *500 ms* | *500 ms* | *500 ms* | *3 000 ms* | *1 500 ms* |

**Analyse**
- Le débit n'augmente presque plus après 25 utilisateurs (environ 60 req/s) : le serveur est saturé, les requêtes supplémentaires attendent.
- Les premières routes à dépasser leur seuil sont les lectures simples (500 ms), pas `/chat`. Explication probable : elles attendent le processeur, occupé par les calculs d'embeddings de `/chat`.
- Aucune erreur jusqu'à 45 utilisateurs : l'application ralentit, mais ne tombe pas.

**Limites de la mesure**
- Machine de 4 cœurs. La capacité sur Azure (plan B2, 2 cœurs) n'a pas été mesurée ; elle est probablement plus faible.
- Le LLM n'est pas appelé. Avec de vraies réponses, le quota Groq (100 requêtes par jour) limite l'usage bien avant le serveur.
- Les utilisateurs virtuels enchaînent les requêtes sans pause. De vrais étudiants lisent les réponses : le serveur pourrait en accepter davantage.

## Résultats

Environnement : GitHub Codespaces (4 cœurs, 16 Go de RAM), API + PostgreSQL dans Docker Compose, 10 documents ingérés (186 chunks). Date : 20/12/2026.
Charge : 20 utilisateurs virtuels, ramp-up 5 s, 10 boucles. Au total, 821 requêtes en 16 s, soit environ 50 requêtes/s.

| Route | Requêtes | Erreurs | Moyenne | Médiane | P95 | Seuil P95 | Statut |
|---|---|---|---|---|---|---|---|
| POST /auth/login | 20 | 0 % | 454 ms | 474 ms | 589 ms | 1 500 ms | OK |
| GET /auth/me | 200 | 0 % | 79 ms | 64 ms | 187 ms | 500 ms | OK |
| GET /conversations | 200 | 0 % | 86 ms | 79 ms | 196 ms | 500 ms | OK |
| POST /chat (hors corpus) | 200 | 0 % | 877 ms | 964 ms | 1 183 ms | 3 000 ms | OK |
| GET /health/db | 200 | 0 % | 77 ms | 62 ms | 215 ms | 500 ms | OK |
| **Total** | **821** | **0 %** | **284 ms** | **94 ms** | **1 049 ms** | — | **OK** |

Valeurs du rapport HTML de JMeter. `check_results.py` calcule le P95 par rang exact, d'où de légers écarts (par exemple 1 178 ms au lieu de 1 183 ms pour `/chat`).

**Analyse**
- Aucune erreur sur 821 requêtes : l'API tient la charge de 20 utilisateurs simultanés.
- Les lectures simples (`/auth/me`, `/conversations`, `/health/db`) restent sous 220 ms au P95.
- `/chat` est la route la plus lente (P95 environ 1,2 s), car elle calcule un embedding sur le processeur et fait une recherche vectorielle. Elle reste bien sous son seuil.
- APDEX global : 0,887. Celui de `/chat` vaut 0,550, car la plupart de ses réponses sont entre 0,5 et 1,5 s (« tolérées »), mais aucune ne dépasse 1,5 s.
- La latence avec le LLM n'a pas été mesurée, faute de clé Groq dans l'environnement de test.

![Rapport JMeter : APDEX et résumé](captures/jmeter-dashboard.png)
![Rapport JMeter : statistiques par route](captures/jmeter-statistics.png)