# Évaluation du RAG

Tous les chiffres de ce document proviennent des fichiers de `evaluation/results/`. Le nom du
fichier est indiqué à chaque fois ; `python -m evaluation.run_eval --report` régénère les tableaux
et les graphiques à partir des résultats bruts, sans réseau.

> **État au 17/12/2026 : évaluation partielle.** Le palier gratuit de l'API Groq est limité à
> **100 requêtes par jour** pour `qwen/qwen3.8-27b`, et le quota a été atteint pendant la 3e
> configuration. Le **retrieval** et le **filtre du seuil** sont mesurés pour les 9 exécutions,
> car ils n'appellent pas le LLM. La **génération** est complète pour `cs500_k3_ms0.80`, partielle
> pour `cs500_k5_ms0.80` (40/50) et non faite pour les autres. Les configurations concernées sont
> marquées `complète = NON` dans `summary.md`. Pour les compléter quand le quota est revenu :
> `python -m evaluation.run_eval --all --retry-errors`. Les conversations à deux tours et
> l'annotation manuelle de 20 réponses n'ont pas été faites (voir §6 et §8).

## 1. Objectif et périmètre

L'évaluation mesure trois choses :
1. **Le retrieval** : le système trouve-t-il le bon passage ?
2. **Les refus** : répond-il quand il le doit, refuse-t-il quand il le doit ?
3. **La latence** : combien de temps prend une réponse ?

Elle compare la taille des chunks, `top_k` et le seuil. Elle ne mesure pas la qualité
rédactionnelle des réponses (l'annotation humaine prévue n'a pas été faite) et ne modifie jamais
le pipeline.

## 2. Corpus et jeu de questions

- **Corpus** (`data/raw/`) : 10 documents, soit la brochure de l'école (PDF, 40 pages) et
  9 fiches TXT (6 filières, cursus, frais et financement, témoignages).
  Selon la taille des chunks, l'ingestion produit 404 chunks (500 caractères), 186 (1000) ou
  123 (1500) (`meta_*.json`).
- **Jeu de test** (`data/eval/questions.jsonl`) : **50 questions** nouvelles, sans recouvrement
  avec les 30 questions qui ont servi à calibrer le seuil (le test le vérifie).
  - **40 questions avec réponse** : brochure 18, frais et financement 7, cursus 4, et 1 ou 2
    questions par fiche filière. Catégories : école 11, filière 11, frais 7, cursus 6,
    vie étudiante 5. Styles : normal 24, paraphrase 10, avec fautes 6.
  - **10 questions sans réponse** : 5 hors sujet (tour Eiffel, rhume…) et 5 pièges plausibles
    (résidence, horaires de la bibliothèque, alternance, concours d'entrée, navette). Les
    mots-clés de chaque piège ont été cherchés dans tout le corpus : 0 occurrence.
  - Champ ajouté : `style` (`normal`, `faute`, `paraphrase`), pour vérifier les quotas
    automatiquement.
- **Vérification automatique** (`backend/tests/test_eval_questions.py`) : pour chaque question, la
  réponse attendue est retrouvée mot pour mot dans le document, **sur la page indiquée** pour le
  PDF (texte extrait avec PyMuPDF, normalisation des espaces, césures et apostrophes).
- **Questions évitées** : les témoignages (présents dans la brochure et dans un TXT), et les
  pages filière de la brochure, qui reprennent les TXT.

## 3. Méthodologie

**Retrieval.** Pour chaque question, `retrieve(db, question, top_k=10, min_score=-1.0)` renvoie
les 10 premiers passages, sans seuil. On note le rang du premier bon passage (plafonné à 10).
- *Strict* : bon document **et** bonne page. Pour un TXT, qui n'a pas de page, le strict se
  réduit au bon document.
- *Assoupli* : bon document, quelle que soit la page.
- **Hit@k** = part des 40 questions dont un bon passage est dans les k premiers.
  **MRR** = moyenne de 1/rang (0 si aucun bon passage dans les 10).
  *Exemple* : rangs 1, 4 et « aucun » → Hit@1 = 1/3, Hit@5 = 2/3,
  MRR = (1 + 0,25 + 0) / 3 = 0,417.
- Conséquence : la mesure ne dépend pas de `top_k`. `chunk_size` agit sur le retrieval ;
  `top_k` agit seulement sur le contexte donné au LLM (refus, réponses, latence).
- Une erreur du fournisseur n'affecte que la génération : le retrieval est mesuré avant l'appel
  au LLM et compte donc pour toutes les questions.

**Refus.** `rag.answer_question(db, question, [])` est appelé avec la configuration testée.
- *Refus correct* = part des questions sans réponse refusées.
  *Faux refus* = part des questions avec réponse refusées.
- Les lignes en erreur sont exclues de ces taux.
- Cause d'un refus : **seuil** si `retrieve(top_k, min_score)` ne renvoie aucun passage (le LLM
  n'est pas appelé) ; sinon **LLM** (`[[NO_ANSWER]]`).

**Filtre du seuil seul.** Le pipeline refuse sans appeler le LLM exactement quand le meilleur
passage est sous le seuil. On peut donc mesurer, sans LLM et de façon déterministe, la part de
questions arrêtées par le seuil (`top1_score < min_score`) pour 0,77, 0,80 et 0,83.

**Latence.** Durée de `answer_question` en millisecondes, de bout en bout. On rapporte la
médiane et le p95 (rang le plus proche), puis la médiane limitée aux questions où le LLM a été
appelé. Un appel d'échauffement non mesuré précède chaque exécution.

**Erreurs du fournisseur.** Jamais comptées comme des refus. Chaque appel est tenté 3 fois
(attentes de 10 s puis 30 s). Si l'échec persiste, la ligne passe en `status = error` et la
configuration est marquée incomplète.

**Environnement et protocole** (`summary.json`, bloc `meta`) :
- Base dédiée `sua_eval` (le script refuse la base `sua`), ré-ingestion du corpus pour chaque
  taille de chunk, chevauchement 150 inchangé.
- Embeddings `intfloat/multilingual-e5-base` ; LLM `qwen/qwen3.8-27b` (température 0,1) ;
  Python 3.11.18.
- Graine 42 pour le tirage des 20 réponses à annoter.

**Reproductibilité.** Sont exactement reproductibles : les métriques de retrieval, le filtre du
seuil, le tirage des 20 questions et tous les fichiers dérivés (`summary.*`, graphiques, test
octet par octet). Les réponses du LLM ne le sont pas : le modèle n'est pas déterministe.

## 4. Résultats

### Retrieval (`summary.md`)

| Taille des chunks | chunks | Hit@1 strict | Hit@3 strict | Hit@5 strict | Hit@5 doc | MRR strict | MRR doc |
|---|---|---|---|---|---|---|---|
| 500 | 404 | 75,0 % | 92,5 % | 92,5 % | 100,0 % | 0,840 | 0,904 |
| **1000 (référence)** | 186 | 75,0 % | 85,0 % | **90,0 %** | 97,5 % | **0,817** | 0,909 |
| 1500 | 123 | 75,0 % | 87,5 % | 90,0 % | 97,5 % | 0,824 | 0,909 |

Les valeurs sont identiques pour `top_k` 3 et 5, ainsi qu'aux seuils 0,77 et 0,83 et pour la
2e exécution (même liste de 10 passages). Hit@5 strict de la référence : 36/40, intervalle de
Wilson à 95 % de [76,9 % ; 96,0 %] (`summary.json`, `wilson_reference`).

![Retrieval](../evaluation/results/plot_retrieval_par_configuration.png)

### Filtre du seuil seul (chunk 1000, `summary.md`)

| Seuil | questions sans réponse arrêtées par le seuil | questions avec réponse arrêtées à tort |
|---|---|---|
| 0,77 | 0/10 (0 %) | 0/40 (0 %) |
| **0,80** | **2/10 (20 %)** | **0/40 (0 %)** |
| 0,83 | 7/10 (70 %) | 8/40 (20 %) |

Score du meilleur passage (référence, `results_cs1000_k5_ms0.80.csv`) : de 0,8135 à 0,9011 pour les
questions avec réponse, de 0,7789 à 0,8468 pour les questions sans réponse. **Les deux plages se
chevauchent** : aucun seuil ne sépare tout.

![Seuils](../evaluation/results/plot_refus_selon_seuil.png)

### Génération, refus et latence (seule configuration complète : `cs500_k3_ms0.80`)

| Indicateur | Valeur |
|---|---|
| Refus correct | **10/10 (100 %)** : 3 par le seuil, 7 par le LLM |
| Faux refus | **10/40 (25 %)**, tous causés par le LLM |
| Latence médiane / p95 | 6 794 ms / 10 153 ms |
| Latence médiane quand le LLM est appelé | 6 831 ms |

`cs500_k5_ms0.80` (40 lignes sans erreur, `results_cs500_k5_ms0.80.csv`) : 8 faux refus sur 37
questions avec réponse, 3 refus corrects (par le seuil) sur 3 questions sans réponse mesurées.
Entre `top_k` 3 et 5, deux questions changent d'issue (q006 et q034, refusées avec 3 passages,
répondues avec 5). C'est **trop peu pour conclure** : le LLM n'est pas déterministe.

## 5. Analyse

- **Le retrieval est bon et stable** : le bon document est dans les 5 premiers passages pour 97,5 à
  100 % des questions. L'écart entre tailles de chunks (Hit@5 strict de 92,5 % contre 90,0 %) vaut
  **une question sur 40** : il est inférieur au bruit d'un jeu de cette taille. On ne conclut pas
  qu'une taille est meilleure.
- **Les paraphrases et les fautes ne gênent pas le retrieval** : à la référence, Hit@5 strict =
  10/10 pour les paraphrases et 6/6 pour les fautes. Les 4 échecs sont des questions « normales »
  (voir §7).
- **Le seuil 0,80 est prudent** : il n'arrête aucune question avec réponse, mais seulement 2 des
  10 questions sans réponse. À 0,83, il en arrête 7, mais refuse aussi 8 bonnes questions sur 40.
  Ce résultat, mesuré sur un jeu indépendant du calibrage, confirme 0,80.
- **Le point faible est la génération** (`cs500_k3_ms0.80`) : 10 faux refus sur 40, tous décidés
  par le LLM, dont 5 avec le bon passage au rang 1. Le LLM refuse donc des extraits qui
  contiennent la réponse. En contrepartie, il n'a inventé aucune réponse aux 10 questions sans
  réponse.
- **Piste** (non implémentée, à décider par le tech lead) : assouplir la consigne du garde-fou 2,
  ou donner au LLM des passages plus longs, puis re-mesurer les faux refus et les refus corrects.

## 6. Conversations à deux tours

`evaluation/followups.jsonl` contient 4 conversations : options de la filière IIR → « Quels métiers
peut-on exercer après cette filière ? », frais de la prépa → « Et pour le cycle ingénieur ? »,
Avenir Plus → garanties, laboratoire LAMIGEP → ville. **Elles n'ont pas été exécutées** : le quota
du fournisseur était épuisé. Commande : `python -m evaluation.run_eval --followups`.

## 7. Trois erreurs analysées

1. **q009 — « Avec quelle école d'ingénieurs tunisienne l'EMSI collabore-t-elle ? »**
   Attendu : brochure, page 35 (ESPRIT). Résultat à la référence : les 3 premiers passages
   viennent de la brochure, pages 5, 5 et 24. Bon document au rang 1, **bonne page absente des
   10**. Cause probable : les pages générales (présentation, réseau) partagent le vocabulaire
   « EMSI, école, ingénieurs, partenaires » et dominent la page qui contient la réponse.
2. **q016 — « Quelles matières de culture de l'entreprise sont au programme des années
   préparatoires ? »** Attendu : `cursus-des-etudes.txt`. Résultat : les 3 premiers passages
   viennent des fiches génie industriel, génie civil et génie électrique ; le bon passage est
   au **rang 7**. Cause probable : les fiches filière parlent elles aussi d'« entreprise » et de
   « programme ». Préfixer chaque chunk par le nom de son document est une piste.
3. **q015 — « Quelle langue est enseignée pour le monde professionnel en prépa finance et
   audit ? »** (`cs500_k3_ms0.80`) Le bon passage est au **rang 1** (score 0,854) et contient
   « Langues et communication : français, …, arabe des affaires ». **Le LLM a pourtant refusé.**
   Cause probable : la question est une paraphrase (« pour le monde professionnel » n'est pas
   dans le texte), et la consigne stricte pousse le modèle à refuser plutôt qu'à faire le lien.
   C'est un **échec de génération, pas de retrieval**.

## 8. Limites

- **Taille du jeu** : une question vaut 2 points sur 50, 2,5 points sur les 40 questions avec
  réponse et **10 points** sur les 10 sans réponse.
- **Génération mesurée sur une seule configuration complète.** La variabilité du LLM
  (2e exécution de la référence) et l'effet du seuil sur les refus finaux ne sont pas mesurés.
  Les questions sans réponse de `cs500_k5_ms0.80` se limitent à 3.
- **Annotation non réalisée** : aucun chiffre de fidélité ni d'exactitude. Le fichier à remplir
  est produit à la fin d'une exécution complète de la référence (20 questions, graine 42).
- **Évaluateur = équipe de développement** : les questions ont été écrites et relues en interne.
- **Seuil calibré sur un autre jeu** (voulu) ; il n'est pas neutre quand la taille des chunks
  change. À 0,80, le seuil arrête 3 questions sans réponse sur 10 avec des chunks de 500,
  2 avec 1000 et 5 avec 1500.
- **Pages génériques de la brochure** qui remontent sur beaucoup de questions ; doublon de contenu
  entre les pages filière de la brochure et les fiches TXT.
- **La page attendue est celle où commence la réponse** ; un passage à cheval sur deux pages compte
  pour une seule.
- **Latence** : les appels au LLM durent souvent environ 7 s, d'autres moins de 0,5 s. Les quotas
  par minute du fournisseur peuvent jouer ; ce n'est **pas vérifié**.

## 9. Reproduire

```bash
docker compose exec backend python -m evaluation.run_eval --all                 # plan complet
docker compose exec backend python -m evaluation.run_eval --all --retrieval-only  # sans LLM
docker compose exec backend python -m evaluation.run_eval --all --retry-errors  # compléter
docker compose exec backend python -m evaluation.run_eval --followups
docker compose exec backend python -m evaluation.run_eval --report              # sans réseau
docker compose exec backend pytest -q -m "not slow" tests/test_eval_*.py
```

## 10. RAGAS et porte de validation du pipeline (TP MLOps)

Le TP intégrateur demande un « entraînement continu » : à chaque modification, le modèle est
ré-entraîné, validé par un seuil, et le déploiement est bloqué s'il ne passe pas. Sans modèle
entraîné, on applique la même logique à la **configuration du retrieval**, évaluée avec
**RAGAS** (`evaluation/ragas_eval.py`) :

- `IDBasedContextRecall` : part des pages de référence présentes parmi les passages donnés au LLM ;
- `IDBasedContextPrecision` : part des pages retrouvées (distinctes) qui sont des références.

Ces deux métriques **n'appellent pas de LLM juge** : elles sont déterministes et ne consomment pas
le quota Groq, donc elles tournent dans la CI. Un passage est identifié par `document#p<page>` (PDF)
ou `document` (TXT) ; les passages retenus sont ceux de l'application (top_k premiers, score ≥
seuil). Le rappel RAGAS est égal au Hit@top_k strict du §4, ce qui recoupe les deux mesures. Avec
une seule page de référence par question, la précision est plafonnée : elle sert à comparer.

Porte de validation : rappel >= 0.85, précision >= 0.25, faux refus par le seuil <= 0.0.

| Configuration | Rappel du contexte | Précision du contexte | Faux refus (seuil) | Refus hors corpus (seuil) | Porte |
|---|---|---|---|---|---|
| `cs500_k3_ms0.80` | 0.925 | 0.504 | 0.0 % | 30.0 % | OK |
| `cs500_k5_ms0.80` | 0.925 | 0.355 | 0.0 % | 30.0 % | OK |
| `cs1000_k3_ms0.80` | 0.850 | 0.404 | 0.0 % | 20.0 % | OK |
| `cs1000_k5_ms0.80` | 0.900 | 0.304 | 0.0 % | 20.0 % | OK |
| `cs1500_k3_ms0.80` | 0.875 | 0.354 | 0.0 % | 50.0 % | OK |
| `cs1500_k5_ms0.80` | 0.900 | 0.265 | 0.0 % | 50.0 % | OK |
| `cs1000_k5_ms0.77` | 0.900 | 0.267 | 0.0 % | 0.0 % | OK |
| `cs1000_k5_ms0.83` | 0.725 | 0.385 | 20.0 % | 70.0 % | ÉCHEC |
| `cs1000_k5_ms0.80_run2` | 0.900 | 0.304 | 0.0 % | 20.0 % | OK |

Configuration retenue : `cs500_k3_ms0.80`.

RAGAS classe `cs500_k3` devant la configuration de production `cs1000_k5`, mais l'écart de
rappel vaut une question sur 40, sous le bruit du jeu (§5) : la production n'est pas modifiée.

**Dans le pipeline** (`.github/workflows/ci-cd.yml`, job `evaluation`) : la configuration de
`.env.example` est ré-évaluée sur une base neuve (`run_eval --retrieval-only`), puis
`ragas_eval` applique la porte (rappel ≥ 0,85, précision ≥ 0,25, aucun faux refus par le seuil).
En cas d'échec, le job échoue et bloque la suite ; sinon `rag_config.json` (configuration validée
et scores) est publié comme artefact, l'équivalent de `model.joblib` dans le TP.

Les métriques RAGAS avec LLM juge (`Faithfulness`, `ResponseRelevancy`) ne sont pas dans la CI :
elles demandent plusieurs appels au LLM par question, incompatibles avec le quota gratuit.

```bash
python -m evaluation.ragas_eval                                   # toutes les configurations
python -m evaluation.ragas_eval --config cs1000_k5_ms0.80 --output rag_config.json
RAGAS_MIN_RECALL=1.01 python -m evaluation.ragas_eval             # partie 11 : échec attendu
```
