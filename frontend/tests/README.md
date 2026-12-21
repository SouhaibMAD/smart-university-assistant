# Vérifications du frontend et de son intégration avec l'API

Auteure : Hafsa (interface Streamlit, intégration frontend/backend, tests de performance)

Ces deux scripts vérifient l'interface Streamlit et la façon dont elle dialogue avec l'API FastAPI, **sans navigateur et sans serveur** : les réponses de l'API sont simulées. Ils complètent les tests de performance (`performance/`), qui utilisent la vraie API.

| Script | Ce qu'il vérifie | Vérifications |
|---|---|---|
| `verif_api_client.py` | `api_client.py`, le seul fichier qui fait du HTTP : en-tête `Authorization: Bearer <token>`, délais (60 s, 180 s pour l'import), et conversion de **chaque erreur** (réseau coupé, délai dépassé, 401, 409, 422, 500, 502, 503, réponse illisible) en une `ApiError` avec un message clair | 16 |
| `verif_ui_apptest.py` | Les pages Streamlit avec `streamlit.testing.v1.AppTest` : accès protégé (pas de token, étudiant sur la page Admin), affichage des refus et des sources, validation de la question (3 à 1 000 caractères), erreurs 503, 401 et serveur injoignable avec le bouton « Réessayer », conversations (réouverture, suppression en deux temps), page Admin (tableau, suppression confirmée), inscription et déconnexion | 37 |

## Lancer les vérifications

Depuis la racine du dépôt, avec les dépendances du frontend installées (`pip install -r frontend/requirements.txt`) :

```bash
python frontend/tests/verif_api_client.py
python frontend/tests/verif_ui_apptest.py
```

Résultat attendu : `16/16 vérifications réussies.` puis `37/37 vérifications réussies.` Chaque script renvoie le code de sortie 0 si tout passe, 1 sinon.

Les messages `missing ScriptRunContext` affichés par `verif_ui_apptest.py` sont des avertissements normaux de Streamlit en mode test : ils peuvent être ignorés.

## Pourquoi des réponses simulées ?

- Les tests tournent en quelques secondes, sans base de données ni modèle d'embeddings.
- On peut provoquer des cas difficiles à obtenir avec un vrai serveur (réseau coupé, 503 du LLM, réponse illisible) et vérifier que l'interface réagit correctement.
- Le comportement de l'API réelle sous charge est vérifié à part, avec JMeter (`performance/README.md`).
