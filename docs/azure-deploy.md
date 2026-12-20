# Déploiement Azure (partie 6 du TP)

Tout se fait avec Azure CLI (`az`), compte **Azure for Students** (100 $). Ne jamais mettre de secret
dans le dépôt : mots de passe et clés vont dans les *paramètres de l'application* ou les *secrets GitHub*.

**Règle : avant chaque création, vérifier le prix dans le portail (Cost Management → Cost analysis, ou
la page de prix de la ressource), et noter le coût dans le tableau en bas.**

Variables utilisées ci-dessous (à adapter, sans les committer) :

```bash
RG=rg-sua-mlops
LOC=francecentral          # si indisponible pour l'abonnement Étudiant : westeurope / swedencentral
PG=sua-pg-<suffixe-unique>
APP=sua-api-<suffixe-unique>
PLAN=plan-sua
GH_OWNER=SouhaibMAD GH_REPO=smart-university-assistant
```

## 0. Compte et OIDC en premier (peut bloquer)

1. Activer Azure for Students avec l'adresse institutionnelle, puis `az login`.
2. Tester **tout de suite** que le compte peut créer une identité : `az ad app create --display-name test-oidc`
   puis la supprimer. Si ça échoue (compte étudiant sans droit sur Entra ID), utiliser une **identité managée
   assignée par l'utilisateur** avec identifiants fédérés (étape 5, variante B), qui ne demande pas ce droit.

## 1. Groupe de ressources (gratuit)

```bash
az group create -n $RG -l $LOC
```

## 2. PostgreSQL Flexible Server + pgvector (≈ 13–15 $/mois en B1ms, à vérifier)

```bash
az postgres flexible-server create -g $RG -n $PG -l $LOC \
  --tier Burstable --sku-name Standard_B1ms --storage-size 32 --version 16 \
  --admin-user suaadmin --admin-password '<mot-de-passe-fort>' \
  --public-access 0.0.0.0           # autorise les services Azure (l'App Service) ; pas d'accès Internet ouvert
az postgres flexible-server db create -g $RG -s $PG -d sua
az postgres flexible-server parameter set -g $RG -s $PG --name azure.extensions --value VECTOR
```

Initialiser l'extension (une fois, depuis ta machine : `az postgres flexible-server firewall-rule create`
pour ton IP, puis supprimer la règle après) :

```bash
psql "host=$PG.postgres.database.azure.com dbname=sua user=suaadmin sslmode=require" -f scripts/init_db.sql
```

Les tables sont créées par l'application au démarrage (`init_db()`). Azure impose SSL : le pilote
`psycopg` utilise `sslmode=prefer` par défaut, donc la connexion est chiffrée. Si besoin, ajouter `?sslmode=require`
dans `database_url`.

## 3. App Service Linux en conteneur (B1 ≈ 13 $/mois, **B2 ≈ 26 $/mois conseillé**, à vérifier)

Le plan F1 (1 Go de RAM, 60 min de CPU/jour) est insuffisant pour torch + e5-base.

```bash
az appservice plan create -g $RG -n $PLAN --is-linux --sku B2
az webapp create -g $RG -p $PLAN -n $APP \
  --container-image-name ghcr.io/souhaibmad/sua-backend:latest
az webapp config set -g $RG -n $APP \
  --startup-file "python -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
az webapp config set -g $RG -n $APP --always-on true --generic-configurations '{"healthCheckPath": "/health"}'
```

Image GHCR : la rendre **publique** (Paramètres du paquet → visibilité) pour éviter de stocker un jeton,
sinon ajouter `DOCKER_REGISTRY_SERVER_URL/USERNAME/PASSWORD` (un PAT `read:packages`) aux paramètres.

## 4. Paramètres de l'application (secrets : jamais dans le dépôt)

```bash
az webapp config appsettings set -g $RG -n $APP --settings \
  WEBSITES_PORT=8000 \
  POSTGRES_HOST=$PG.postgres.database.azure.com POSTGRES_PORT=5432 \
  POSTGRES_DB=sua POSTGRES_USER=suaadmin POSTGRES_PASSWORD='<mot-de-passe-fort>' \
  JWT_SECRET="$(openssl rand -hex 32)" GROQ_API_KEY='<clé-groq>' \
  MIN_SCORE=0.80 WEBSITES_CONTAINER_START_TIME_LIMIT=600
```

`WEBSITES_CONTAINER_START_TIME_LIMIT=600` : le premier démarrage télécharge le modèle d'embeddings.
Ingestion des documents (une fois), depuis ta machine, avec `POSTGRES_HOST` pointant vers Azure et ton IP
autorisée dans le pare-feu PostgreSQL : `python scripts/ingest_folder.py data/...`.

## 5. Connexion GitHub → Azure en OIDC (aucun secret stocké)

**Variante A : application Entra ID**

```bash
APP_ID=$(az ad app create --display-name sua-github-deploy --query appId -o tsv)
az ad sp create --id $APP_ID
SUB=$(az account show --query id -o tsv)
az role assignment create --assignee $APP_ID --role Contributor \
  --scope /subscriptions/$SUB/resourceGroups/$RG
az ad app federated-credential create --id $APP_ID --parameters '{
  "name": "github-main",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:'$GH_OWNER'/'$GH_REPO':environment:production",
  "audiences": ["api://AzureADTokenExchange"]}'
```

**Variante B (si A est refusée) : identité managée**

```bash
az identity create -g $RG -n id-sua-github
az identity federated-credential create -g $RG --identity-name id-sua-github -n github-main \
  --issuer https://token.actions.githubusercontent.com \
  --subject repo:$GH_OWNER/$GH_REPO:environment:production --audiences api://AzureADTokenExchange
# AZURE_CLIENT_ID = clientId de l'identité ; même rôle Contributor sur le groupe de ressources
```

Le `subject` vise l'**environnement GitHub `production`** (déjà utilisé par `deploy.yml`) : seul un job de cet
environnement peut se connecter. Dans GitHub → Settings :

- Secrets (Actions) : `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` (identifiants, pas des mots de passe).
- Variables (Actions) : `AZURE_WEBAPP_NAME` = `$APP`, `AZURE_WEBAPP_URL` = `https://$APP.azurewebsites.net` (**sans `/` final**).
- Créer l'environnement `production` (optionnel : relecteur obligatoire).

Si Azure propose de générer un workflow automatique (Deployment Center), **refuser/supprimer** : il déploierait sans validation.

## 6. Vérification

```bash
curl https://$APP.azurewebsites.net/health && curl https://$APP.azurewebsites.net/health/db
```

Arrêt pour économiser le crédit : `az webapp stop`, `az postgres flexible-server stop` (reprend seul après 7 jours).
Tout supprimer à la fin : `az group delete -n $RG`.

## Suivi des coûts (à remplir)

| Date | Ressource | Prix vérifié | Crédit restant |
|---|---|---|---|
| | | | |
