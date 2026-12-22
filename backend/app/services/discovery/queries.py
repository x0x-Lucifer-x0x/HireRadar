"""Search query generation. Combines titles x experience terms x cities x recruitment phrasing."""
from __future__ import annotations

import itertools

from .. import taxonomy

RECRUIT_PHRASES = ["we are hiring", "we're hiring", "looking for", "opening for", "hiring"]
EXPERIENCE_TERMS = ["freshers", "fresher", "0-1 years", "0-2 years", "entry level", "2026 graduates",
                    "2027 graduates", "graduate hiring", "intern", "trainee"]
LINKEDIN_SITE = 'site:linkedin.com/posts'
X_SITE = "site:x.com"
REDDIT_SITES = ["site:reddit.com/r/developersIndia", "site:reddit.com/r/forhire", "site:reddit.com/r/startups_india"]

PRIORITY_TITLES = ["AI Engineer", "Machine Learning Engineer", "Computer Vision Engineer", "Python Developer",
                   "Software Engineer", "Generative AI Engineer", "Backend Developer", "Full Stack Developer",
                   "LLM Engineer", "Data Scientist", "AI Intern", "ML Intern"]


def all_titles(extra_keywords: list[str] | None = None, extra_categories: dict | None = None) -> list[str]:
    titles: list[str] = []
    for ts in {**taxonomy.JOB_CATEGORIES, **(extra_categories or {})}.values():
        titles.extend(ts)
    titles.extend(extra_keywords or [])
    seen, out = set(), []
    for t in PRIORITY_TITLES + titles:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def generate_queries(site: str, *, titles: list[str], cities: list[str], limit: int, offset: int = 0) -> list[str]:
    """Deterministic rotating slice of the combinatorial space (so successive runs cover new ground)."""
    combos = []
    for title, exp, city in itertools.product(titles, EXPERIENCE_TERMS[:6], [None, *cities]):
        phrase = RECRUIT_PHRASES[len(combos) % len(RECRUIT_PHRASES)]
        parts = [site, f'"{phrase}"', f'"{title}"', f'"{exp}"']
        if city:
            parts.append(f'"{city}"')
        else:
            parts.append('"India"')
        combos.append(" ".join(parts))
    if not combos:
        return []
    start = (offset * limit) % len(combos)
    rotated = combos[start:] + combos[:start]
    return rotated[:limit]
