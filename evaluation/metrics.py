"""Métriques de l'évaluation : fonctions PURES (aucun accès base, modèle, réseau ou graphique).

Vocabulaire :
- un « passage » retrouvé est décrit par (nom du document, page) ; page = None pour un TXT ;
- rang = position (1, 2, 3...) du premier bon passage dans la liste renvoyée par le retrieval ;
  None si aucun bon passage dans la liste (la liste fait au plus 10 éléments) ;
- les taux sont des fractions entre 0 et 1 (l'affichage en pourcentage se fait ailleurs) ;
- une fonction renvoie None quand il n'y a aucune donnée pour la calculer (jamais un faux 0).
"""

import math
import statistics

OUTCOMES = ("ok", "retrieval_miss", "false_refusal", "missed_refusal", "error")


def is_good_passage(
    document: str,
    page: int | None,
    expected_docs: list[str],
    expected_page: int | None,
    strict: bool,
) -> bool:
    """Le passage vient-il d'un document attendu (et, en strict, de la bonne page) ?

    Strict : bon document ET, si une page est attendue, même page. Un passage de TXT (page None)
    n'a pas de page : la condition de page ne s'applique qu'aux documents paginés (PDF).
    Assoupli : bon document, sans condition de page.
    """
    if document not in expected_docs:
        return False
    if not strict or expected_page is None or page is None:
        return True
    return page == expected_page


def first_good_rank(
    passages: list[tuple[str, int | None]],
    expected_docs: list[str],
    expected_page: int | None,
    strict: bool,
) -> int | None:
    """Rang (à partir de 1) du premier bon passage, ou None s'il n'y en a aucun."""
    for rank, (document, page) in enumerate(passages, start=1):
        if is_good_passage(document, page, expected_docs, expected_page, strict):
            return rank
    return None


def hit_at_k(ranks: list[int | None], k: int) -> float | None:
    """Part des questions dont le premier bon passage est dans les k premiers résultats."""
    if not ranks:
        return None
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)


def mean_reciprocal_rank(ranks: list[int | None]) -> float | None:
    """MRR : moyenne de 1/rang ; une question sans bon passage compte pour 0."""
    if not ranks:
        return None
    return sum(1.0 / r for r in ranks if r is not None) / len(ranks)


def _without_errors(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("status", "ok") != "error"]


def correct_refusal_rate(rows: list[dict]) -> float | None:
    """Parmi les questions SANS réponse (hors erreurs), part de celles que le système a refusées."""
    pool = [r for r in _without_errors(rows) if not r["answerable"]]
    if not pool:
        return None
    return sum(1 for r in pool if not r["answered"]) / len(pool)


def false_refusal_rate(rows: list[dict]) -> float | None:
    """Parmi les questions AVEC réponse (hors erreurs), part de celles que le système a refusées."""
    pool = [r for r in _without_errors(rows) if r["answerable"]]
    if not pool:
        return None
    return sum(1 for r in pool if not r["answered"]) / len(pool)


def median(values: list[float]) -> float | None:
    """Médiane (None si la liste est vide)."""
    return statistics.median(values) if values else None


def percentile_nearest_rank(values: list[float], p: float) -> float | None:
    """Percentile p (0 < p <= 100) par la méthode du rang le plus proche (nearest-rank).

    On trie les valeurs et on prend celle de rang ceil(p/100 * n) (rang compté à partir de 1).
    Le résultat est toujours une valeur réellement observée.
    """
    if not values:
        return None
    if not 0 < p <= 100:
        raise ValueError("p doit être dans ]0, 100]")
    ordered = sorted(values)
    rank = math.ceil(p / 100 * len(ordered))
    return ordered[rank - 1]


def classify_outcome(
    answerable: bool, answered: bool | None, rank_doc: int | None, status: str
) -> str:
    """Résultat d'une question, pour lister les échecs.

    - error          : le fournisseur du LLM a échoué (la question est exclue des taux) ;
    - retrieval_miss : question avec réponse, aucun passage du bon document dans les 10 premiers ;
    - false_refusal  : question avec réponse, bon document retrouvé, mais le système a refusé ;
    - missed_refusal : question sans réponse à laquelle le système a répondu ;
    - ok             : tout le reste (bonne réponse donnée ou bon refus).
    L'exactitude du texte de la réponse n'est PAS jugée ici (c'est l'annotation manuelle).
    """
    if status == "error":
        return "error"
    if answerable:
        if rank_doc is None:
            return "retrieval_miss"
        return "ok" if answered else "false_refusal"
    return "missed_refusal" if answered else "ok"


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """Intervalle de confiance de Wilson (95 % par défaut) pour une proportion successes/n."""
    if n <= 0:
        return None
    if not 0 <= successes <= n:
        raise ValueError("successes doit être entre 0 et n")
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def below_threshold_rate(top1_scores: list[float | None], min_score: float) -> float | None:
    """Part des questions dont le MEILLEUR passage est sous le seuil (refus « avant LLM »).

    Le pipeline refuse sans appeler le LLM exactement quand aucun passage n'atteint min_score,
    c'est-à-dire quand le score du meilleur passage est < min_score. Mesure déterministe, sans LLM.
    Une question sans passage (score None) compte comme sous le seuil. Liste vide : None.
    """
    if not top1_scores:
        return None
    below = sum(1 for s in top1_scores if s is None or s < min_score)
    return below / len(top1_scores)
