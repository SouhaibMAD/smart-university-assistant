"""Graphiques de l'évaluation (fichiers PNG dans evaluation/results/).

matplotlib n'est importé QU'À L'INTÉRIEUR des fonctions : la CI n'a pas matplotlib et importe
quand même le reste du paquet evaluation.

Tous les chiffres tracés viennent des lignes de synthèse (summary), elles-mêmes calculées à
partir des results_<config>.csv : relancer --report redonne les mêmes images.
"""

from pathlib import Path

# Palette de référence (créneaux 1 à 3, validés par paires pour la vision des couleurs)
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
TEXT, TEXT_SECONDARY, GRID = "#191919", "#666666", "#e5e5e5"
MAIN_CONFIGS = [
    "cs500_k3_ms0.80",
    "cs500_k5_ms0.80",
    "cs1000_k3_ms0.80",
    "cs1000_k5_ms0.80",
    "cs1500_k3_ms0.80",
    "cs1500_k5_ms0.80",
]
THRESHOLD_CONFIGS = ["cs1000_k5_ms0.77", "cs1000_k5_ms0.80", "cs1000_k5_ms0.83"]
# Pas de version de logiciel dans le PNG : les images sont identiques d'une génération à l'autre
PNG_METADATA = {"Software": None}


def _style(ax) -> None:
    """Axes discrets : grille horizontale claire, pas de cadre haut/droit."""
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(TEXT_SECONDARY)
    ax.tick_params(colors=TEXT_SECONDARY, labelcolor=TEXT)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _bars(ax, labels, series, ylabel, fmt, ymax):
    """Barres groupées fines avec la valeur écrite au-dessus de chaque barre."""
    width = 0.8 / len(series)
    for i, (name, values, color) in enumerate(series):
        xs = [x + (i - (len(series) - 1) / 2) * width for x in range(len(labels))]
        heights = [v if v is not None else 0 for v in values]
        bars = ax.bar(xs, heights, width * 0.9, color=color, label=name)
        for bar, value in zip(bars, values, strict=True):
            text = "—" if value is None else fmt(value)
            ax.annotate(
                text,
                (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=7.5,
                color=TEXT,
            )
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel(ylabel, color=TEXT)
    ax.set_ylim(0, ymax)
    _style(ax)
    ax.legend(
        frameon=False,
        fontsize=8,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.16),
        ncols=len(series),
    )


def plot_retrieval(summary: list[dict], out: Path) -> Path | None:
    """Graphique 1 : Hit@5 (strict, assoupli) et MRR (strict, assoupli) par configuration."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = [s for s in summary if s["config_id"] in MAIN_CONFIGS]
    rows.sort(key=lambda s: MAIN_CONFIGS.index(s["config_id"]))
    if not rows:
        return None
    labels = [f"chunk {s['chunk_size']}\ntop_k {s['top_k']}" for s in rows]
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.6))
    strict = [None if s["hit5_strict"] is None else 100 * s["hit5_strict"] for s in rows]
    loose = [None if s["hit5_doc"] is None else 100 * s["hit5_doc"] for s in rows]
    _bars(
        left,
        labels,
        [
            ("Hit@5 strict (bonne page)", strict, BLUE),
            ("Hit@5 assoupli (bon document)", loose, ORANGE),
        ],
        "Questions avec réponse (%)",
        lambda v: f"{v:.1f}",
        115,
    )
    left.set_title("Hit@5 : bon passage dans les 5 premiers", color=TEXT, fontsize=10)
    _bars(
        right,
        labels,
        [
            ("MRR strict", [s["mrr_strict"] for s in rows], BLUE),
            ("MRR assoupli", [s["mrr_doc"] for s in rows], ORANGE),
        ],
        "MRR (0 à 1)",
        lambda v: f"{v:.3f}",
        1.15,
    )
    right.set_title("MRR : 1 / rang du premier bon passage", color=TEXT, fontsize=10)
    n = rows[0]["n_answerable"]
    fig.suptitle(
        f"Retrieval par configuration (seuil 0.80, 10 premiers passages sans seuil, "
        f"{n} questions avec réponse)",
        color=TEXT,
        fontsize=11,
    )
    fig.tight_layout()
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    return out


def plot_thresholds(summary: list[dict], out: Path) -> Path | None:
    """Graphique 2 : taux de refus correct et taux de faux refus selon le seuil (référence)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = [s for s in summary if s["config_id"] in THRESHOLD_CONFIGS]
    rows.sort(key=lambda s: s["min_score"])
    if not rows:
        return None
    xs = [s["min_score"] for s in rows]
    fig, ax = plt.subplots(figsize=(7.5, 4.6))
    # Traits pleins : filtre du seuil seul (sans LLM, toujours mesuré).
    # Pointillés : taux finaux (seuil + LLM), tracés seulement quand la génération existe.
    series = [
        ("Refus par le seuil seul (sans réponse)", "gate_correct_refusal_rate", BLUE, "-", 10),
        (
            "Faux refus par le seuil seul (avec réponse)",
            "gate_false_refusal_rate",
            ORANGE,
            "-",
            -14,
        ),
        ("Refus correct final, seuil + LLM", "correct_refusal_rate", BLUE, "--", 10),
        ("Faux refus final, seuil + LLM", "false_refusal_rate", ORANGE, "--", -14),
    ]
    for name, key, color, style, offset in series:
        ys = [100 * s[key] if s.get(key) is not None else None for s in rows]
        if all(y is None for y in ys):
            continue
        ax.plot(
            xs, ys, color=color, linewidth=2, linestyle=style, marker="o", markersize=8, label=name
        )
        for x, y in zip(xs, ys, strict=True):
            if y is not None:
                ax.annotate(
                    f"{y:.1f} %",
                    (x, y),
                    xytext=(0, offset),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8.5,
                    color=TEXT,
                )
    ax.set_xticks(xs)
    ax.set_xticklabels([f"{x:.2f}" for x in xs])
    ax.set_xlabel("Seuil de similarité MIN_SCORE", color=TEXT)
    ax.set_ylabel("Taux (%)", color=TEXT)
    ax.set_ylim(-8, 112)
    _style(ax)
    ax.legend(frameon=False, fontsize=8.5, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncols=2)
    ax.set_title("Refus selon le seuil (chunk 1000, top_k 5)", color=TEXT, fontsize=10)
    fig.tight_layout()
    fig.savefig(out, dpi=150, metadata=PNG_METADATA)
    plt.close(fig)
    return out


def make_all(summary: list[dict], results_dir: Path) -> list[Path]:
    """Produit tous les graphiques disponibles ; renvoie les chemins écrits."""
    outputs = [
        plot_retrieval(summary, results_dir / "plot_retrieval_par_configuration.png"),
        plot_thresholds(summary, results_dir / "plot_refus_selon_seuil.png"),
    ]
    return [p for p in outputs if p is not None]
