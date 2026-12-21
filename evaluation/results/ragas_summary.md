### RAGAS : qualité du contexte retrouvé (sans LLM juge)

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
