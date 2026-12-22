"""Expérimentation partie 11 : code volontairement sans test (ne pas fusionner)."""


def question_stats(questions: list[str]) -> dict:
    stats = {"total": 0, "empty": 0, "short": 0, "long": 0, "with_mark": 0}
    words = 0
    longest = ""
    for question in questions:
        text = question.strip()
        stats["total"] += 1
        if not text:
            stats["empty"] += 1
            continue
        count = len(text.split())
        words += count
        if count < 4:
            stats["short"] += 1
        if count > 20:
            stats["long"] += 1
        if text.endswith("?"):
            stats["with_mark"] += 1
        if len(text) > len(longest):
            longest = text
    filled = stats["total"] - stats["empty"]
    stats["longest"] = longest
    stats["average_words"] = 0.0
    if filled:
        stats["average_words"] = round(words / filled, 2)
    stats["mark_rate"] = 0.0
    if filled:
        stats["mark_rate"] = round(stats["with_mark"] / filled, 2)
    return stats
