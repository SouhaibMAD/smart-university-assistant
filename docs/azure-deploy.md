# Déploiement Azure (partie 6 du TP)

Guide **testé** le 20/12/2026 sur un abonnement **Azure for Students** (100 $), avec Azure CLI 2.94 sous
Windows (PowerShell). Ne jamais mettre de secret dans le dépôt : mots de passe et clés vont dans les
*paramètres de l'application* Azure ou les *secrets GitHub*.

**Règle : vérifier le prix de chaque ressource avant de la créer**
([calculatrice Azure](https://azure.microsoft.com/pricing/calculator/)) et noter le coût dans le tableau en bas.

## Ressources en place

| Ressource | Nom | Région | Taille |
|---|---|---|---|
| Groupe de ressources | `rg-sua-mlops` | northeurope (métadonnées seulement) | gratuit |
| PostgreSQL Flexible Server + pgvector | `sua-pg-vmnxa-denm` | **denmarkeast** | Burstable B1ms, 32 Go |
| Plan App Service Linux | `plan-sua` | denmarkeast | **B2** (3,5 Go de RAM) |
| App Service (conteneur) | `sua-api-zdlse` | denmarkeast | URL : `https://sua-api-zdlse.azurewebsites.net` |
| Application Entra ID (OIDC) | `sua-github-deploy` | — | rôle Contributor sur `rg-sua-mlops` |

## Pièges rencontrés (à lire avant de recommencer)

1. **Régions imposées.** L'abonnement étudiant a une stratégie *Allowed resource deployment regions* :
   seules `spaincentral`, `denmarkeast`, `austriaeast`, `belgiumcentral` et `northcentralus` sont acceptées
   (francecentral, westeurope, northeurope sont refusées avec `RequestDisallowedByAzure`). Pour voir la liste :
   `az policy assignment list --disable-scope-strict-match --query "[].parameters"`.
2. **Capacité.** B1ms était indisponible en `spaincentral` et `belgiumcentral` (`RegionalAllocationFailed`)
   et non proposé en `austriaeast` (`SkuNotAvailable`). `denmarkeast` a fonctionné. Après un échec, le nom du
   serveur reste réservé quelques minutes : réessayer avec un autre nom.
3. **Syntaxe de la CLI 2.9x.** Les sous-commandes PostgreSQL ont changé :
   `db create -s <serveur> -n <base>` (et non `-d`), `firewall-rule create -s <serveur> -n <règle>`
   (et non `-n <serveur> --rule-name`).
4. **Nouveau format du subject OIDC.** GitHub envoie `repo:<owner>@<id>/<repo>@<id>:environment:production` :
   l'identifiant fédéré doit avoir ce format (voir l'étape 6), sinon erreur `AADSTS700213`.
5. **Le plan F1 gratuit ne suffit pas** (1 Go de RAM, 60 min de CPU/jour) pour torch + e5-base.

## 0. Compte et connexion

1. Activer Azure for Students (https://azure.microsoft.com/free/students) avec l'adresse institutionnelle.
2. `az login`, choisir l'abonnement **Azure for Students**.
3. Enregistrer les services (gratuit) :
   ```powershell
   az provider register -n Microsoft.DBforPostgreSQL
   az provider register -n Microsoft.Web
   ```
4. Tester tout de suite la création d'identité (elle peut être interdite sur un compte institutionnel) :
   `az ad app create --display-name test-oidc`, puis `az ad app delete --id <appId>`.
   Si c'est refusé, prendre la variante B de l'étape 5.

## 1. Groupe de ressources (gratuit)

```powershell
$RG = "rg-sua-mlops"; $LOC = "denmarkeast"
az group create -n $RG -l $LOC
```

## 2. PostgreSQL Flexible Server + pgvector (≈ 13–16 $/mois, à vérifier)

```powershell
$PG = "sua-pg-<suffixe>"
az postgres flexible-server create -g $RG -n $PG -l $LOC --tier Burstable --sku-name Standard_B1ms `
  --storage-size 32 --version 16 --admin-user suaadmin --admin-password "<mot-de-passe-fort>" `
  --public-access 0.0.0.0 --yes          # 0.0.0.0 = services Azure seulement, pas Internet
az postgres flexible-server db create -g $RG -s $PG -n sua
az postgres flexible-server parameter set -g $RG -s $PG --name azure.extensions --value VECTOR
```

L'extension et les tables sont créées par l'application (`init_db()` exécute
`CREATE EXTENSION IF NOT EXISTS vector`), il n'est pas nécessaire de lancer `scripts/init_db.sql` à la main.
Azure impose SSL ; `psycopg` négocie SSL par défaut (`sslmode=prefer`).

## 3. App Service Linux en conteneur (B2 ≈ 26 $/mois, à vérifier)

```powershell
$APP = "sua-api-<suffixe>"
az appservice plan create -g $RG -n plan-sua -l $LOC --is-linux --sku B2
az webapp create -g $RG -p plan-sua -n $APP `
  --deployment-container-image-name mcr.microsoft.com/appsvc/staticsite:latest   # image provisoire
az webapp config set -g $RG -n $APP --always-on true `
  --startup-file "python -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
```

L'image provisoire est remplacée par l'image du backend (GHCR) au premier passage du job `deploy`.
L'image GHCR doit être **publique** (paquet → Package settings → Change visibility), sinon il faut
ajouter des identifiants de registre aux paramètres de l'application.

## 4. Paramètres de l'application

```powershell
az webapp config appsettings set -g $RG -n $APP --settings `
  WEBSITES_PORT=8000 WEBSITES_CONTAINER_START_TIME_LIMIT=1800 `
  POSTGRES_HOST="$PG.postgres.database.azure.com" POSTGRES_PORT=5432 POSTGRES_DB=sua `
  POSTGRES_USER=suaadmin POSTGRES_PASSWORD="<mot-de-passe-fort>" `
  JWT_SECRET="<64 caractères aléatoires>" GROQ_API_KEY="<clé-groq>" MIN_SCORE=0.80
```

`WEBSITES_CONTAINER_START_TIME_LIMIT=1800` : le premier démarrage télécharge le modèle d'embeddings.

## 5. Ingestion des documents (une fois)

Depuis la racine du dépôt, Docker Desktop démarré. On ouvre le pare-feu PostgreSQL pour sa propre IP
le temps de l'ingestion, puis on le referme :

```powershell
$IP = Invoke-RestMethod https://api.ipify.org
az postgres flexible-server firewall-rule create -g $RG -s $PG -n ingestion-temp --start-ip-address $IP --end-ip-address $IP
docker compose run --rm --no-deps `
  -e POSTGRES_HOST="$PG.postgres.database.azure.com" -e POSTGRES_USER=suaadmin `
  -e POSTGRES_PASSWORD="<mot-de-passe-fort>" -e POSTGRES_DB=sua `
  backend sh -c "python -c 'from app.db.session import init_db; init_db()' && python /scripts/ingest_folder.py /data/raw"
az postgres flexible-server firewall-rule delete -g $RG -s $PG -n ingestion-temp --yes
```

Résultat obtenu : 10 fichiers, 186 chunks, 0 erreur.

## 6. Connexion GitHub → Azure en OIDC (aucun mot de passe stocké)

**Variante A : application Entra ID** (utilisée ici)

```powershell
$GH = "SouhaibMAD/smart-university-assistant"
$APPID = az ad app create --display-name sua-github-deploy --query appId -o tsv
az ad sp create --id $APPID
$SUB = az account show --query id -o tsv
az role assignment create --assignee $APPID --role Contributor --scope "/subscriptions/$SUB/resourceGroups/$RG"
# fc.json : {"name":"github-production","issuer":"https://token.actions.githubusercontent.com",
#            "subject":"repo:SouhaibMAD/smart-university-assistant:environment:production",
#            "audiences":["api://AzureADTokenExchange"]}
az ad app federated-credential create --id $APPID --parameters "@fc.json"
# Second identifiant fédéré, au nouveau format (identifiants numériques du propriétaire et du dépôt) :
# fc2.json : {"name":"github-production-immutable","issuer":"https://token.actions.githubusercontent.com",
#             "subject":"repo:SouhaibMAD@205559982/smart-university-assistant@1450567092:environment:production",
#             "audiences":["api://AzureADTokenExchange"]}
az ad app federated-credential create --id $APPID --parameters "@fc2.json"
az ad app federated-credential list --id $APPID --query "[].subject" -o tsv   # doit lister les deux formats
```

**Variante B (si la variante A est refusée) : identité managée**

```powershell
az identity create -g $RG -n id-sua-github
az identity federated-credential create -g $RG --identity-name id-sua-github -n github-production `
  --issuer https://token.actions.githubusercontent.com `
  --subject repo:SouhaibMAD/smart-university-assistant:environment:production --audiences api://AzureADTokenExchange
# Second identifiant fédéré, au nouveau format :
az identity federated-credential create -g $RG --identity-name id-sua-github -n github-production-immutable `
  --issuer https://token.actions.githubusercontent.com `
  --subject "repo:SouhaibMAD@205559982/smart-university-assistant@1450567092:environment:production" `
  --audiences api://AzureADTokenExchange
# AZURE_CLIENT_ID = clientId de l'identité ; même rôle Contributor sur le groupe de ressources
```

Le `subject` vise l'**environnement GitHub `production`** (utilisé par `deploy.yml`). GitHub l'envoie désormais
avec les identifiants numériques du propriétaire et du dépôt :

```
repo:SouhaibMAD@205559982/smart-university-assistant@1450567092:environment:production
```

Avec seulement l'ancien format (`repo:SouhaibMAD/smart-university-assistant:environment:production`), la connexion
échoue avec `AADSTS700213: No matching federated identity record`. Les deux identifiants fédérés sont donc
enregistrés : le nouveau pour GitHub aujourd'hui, l'ancien par sécurité. Le message d'erreur
`AADSTS700213` affiche le subject exact reçu : c'est celui-là qu'il faut enregistrer.

Dans GitHub → Settings :

- **Environments** : créer `production` et y autoriser la branche `main` (sans branche autorisée, tout déploiement est bloqué).
- **Secrets (Actions)** : `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` (identifiants, pas des mots de passe).
- **Variables (Actions)** : `AZURE_WEBAPP_NAME` = `sua-api-zdlse`,
  `AZURE_WEBAPP_URL` = `https://sua-api-zdlse.azurewebsites.net` (**sans `/` final**).

Si Azure propose de générer un workflow (Deployment Center), refuser : il déploierait sans validation.

## 7. Vérification

```powershell
curl.exe https://sua-api-zdlse.azurewebsites.net/health
curl.exe https://sua-api-zdlse.azurewebsites.net/health/db
curl.exe https://sua-api-zdlse.azurewebsites.net/metrics
az webapp log tail -g $RG -n sua-api-zdlse      # en cas de problème
```

## 8. Économiser le crédit

```powershell
az webapp stop -g rg-sua-mlops -n sua-api-zdlse
az postgres flexible-server stop -g rg-sua-mlops -n sua-pg-vmnxa-denm   # redémarre seul après 7 jours
# et "start" à la place de "stop" pour relancer
```

**Attention :** `az webapp stop` arrête l'application, **pas la facturation**. Le plan App Service (`plan-sua`, B2)
est facturé tant qu'il existe, même si l'application est arrêtée. Pour ne plus payer, il faut supprimer le plan
(`az appservice plan delete -g rg-sua-mlops -n plan-sua`) ou tout le groupe. À l'inverse, `az postgres flexible-server stop`
arrête bien la facturation du calcul de la base (le stockage reste facturé).

En fin de projet, tout supprimer : `az group delete -n rg-sua-mlops`.

## Suivi des coûts

Relevé du 22/12/2026 (portail Azure : Cost Management → Analyse des coûts, et Education → Vue d'ensemble).
Azure publie les coûts avec 24 à 48 h de retard.

| Ressource | Coût réel (20 au 22/12/2026) | Coût mensuel attendu |
|---|---|---|
| App Service B2 Linux (`plan-sua`, denmarkeast) | 1,40 $ | ≈ 26 $ (≈ 0,85 $/jour observé en pleine journée) |
| PostgreSQL Flexible Server B1ms, 32 Go (`sua-pg-vmnxa-denm`) | 0,00 $ | 0 $ tant que l'offre gratuite s'applique (750 h/mois de B1ms incluses), sinon ≈ 13–16 $ |
| Bande passante | 0,00 $ | négligeable |
| Autres coûts non ventilés par le portail (hors groupe `rg-sua-mlops`) | 0,08 $ | négligeable |
| **Total** | **1,48 $** | **≈ 26 $** |

**Crédit Azure for Students : 99 $ sur 100 $ disponibles**, expiration le 20/12/2027.
Le plan App Service est facturé tant qu'il existe, même arrêté (`az webapp stop`) : pour arrêter la facturation, il
faut supprimer le plan, ou tout le groupe en fin de projet (`az group delete -n rg-sua-mlops`).
