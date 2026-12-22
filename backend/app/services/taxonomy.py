"""Configurable job taxonomy, city normalization and skill vocabulary."""
from __future__ import annotations

import re
from typing import Iterable

JOB_CATEGORIES: dict[str, list[str]] = {
    "Artificial Intelligence": [
        "AI Engineer", "Applied AI Engineer", "Generative AI Engineer", "AI/LLM Engineer",
        "AI Agent Engineer", "AI Automation Engineer", "AI Solutions Engineer",
        "AI Product Engineer", "NLP Engineer", "Research Engineer", "RAG Engineer",
        "Forward Deployed Engineer",
    ],
    "Machine Learning": [
        "Machine Learning Engineer", "ML Engineer", "Deep Learning Engineer", "MLOps Engineer",
        "Data Scientist", "ML Research Engineer",
    ],
    "Computer Vision": [
        "Computer Vision Engineer", "CV Engineer", "Image Processing Engineer",
        "Video Analytics Engineer", "Perception Engineer", "Vision AI Engineer",
    ],
    "Software Development": [
        "Software Developer", "Software Engineer", "Associate Software Developer",
        "Python Developer", "Backend Developer", "Full Stack Developer",
        "AI Application Developer", "Product Engineer",
    ],
    "AI-Native / Emerging": [
        "Agentic AI Engineer", "AI Systems Engineer", "AI Infrastructure Engineer",
        "AI Platform Engineer", "LLM Application Developer", "AI Workflow Engineer",
        "Voice AI Engineer", "Multimodal AI Engineer",
    ],
}

# Roles that are excluded unless explicitly enabled in Settings.
NONTECHNICAL_TERMS = [
    "sales", "customer support", "customer service", "it support", "helpdesk", "help desk",
    "telecaller", "tele caller", "bpo", "business development", "marketing executive",
    "hr executive", "accountant", "content writer",
]

TARGET_CITIES = ["Pune", "Hyderabad", "Noida", "Bengaluru", "Gurugram", "Delhi NCR",
                 "Ahmedabad", "Mumbai"]

CITY_ALIASES: dict[str, str] = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "bengalooru": "Bengaluru", "blr": "Bengaluru",
    "gurgaon": "Gurugram", "gurugram": "Gurugram",
    "noida": "Noida", "greater noida": "Noida",
    "delhi": "Delhi", "new delhi": "Delhi", "ncr": "Delhi NCR", "delhi ncr": "Delhi NCR",
    "delhi/ncr": "Delhi NCR", "faridabad": "Faridabad", "ghaziabad": "Ghaziabad",
    "pune": "Pune", "hyderabad": "Hyderabad", "hyd": "Hyderabad", "secunderabad": "Hyderabad",
    "ahmedabad": "Ahmedabad", "mumbai": "Mumbai", "bombay": "Mumbai", "navi mumbai": "Mumbai",
    "thane": "Mumbai",
}

# Other Indian cities: recognised only so that posts located there are correctly seen as outside the target hubs.
OTHER_CITIES = {
    "chennai": "Chennai", "kolkata": "Kolkata", "jaipur": "Jaipur", "kochi": "Kochi", "cochin": "Kochi",
    "indore": "Indore", "chandigarh": "Chandigarh", "mohali": "Chandigarh", "coimbatore": "Coimbatore",
    "nagpur": "Nagpur", "lucknow": "Lucknow", "bhubaneswar": "Bhubaneswar", "thiruvananthapuram": "Thiruvananthapuram",
    "trivandrum": "Thiruvananthapuram", "mysuru": "Mysuru", "mysore": "Mysuru", "vadodara": "Vadodara",
    "surat": "Surat", "bhopal": "Bhopal", "visakhapatnam": "Visakhapatnam", "vizag": "Visakhapatnam",
    "nashik": "Nashik", "kanpur": "Kanpur", "patna": "Patna", "ranchi": "Ranchi", "dehradun": "Dehradun",
}
CITY_ALIASES.update(OTHER_CITIES)

# Delhi NCR includes Delhi, Noida and Gurugram while the actual city is kept separately.
NCR_MEMBERS = {"Delhi", "Noida", "Gurugram", "Delhi NCR", "Faridabad", "Ghaziabad"}

WORK_MODES = {
    "remote": "Remote", "work from home": "Remote", "wfh": "Remote", "work from anywhere": "Remote",
    "hybrid": "Hybrid", "onsite": "Onsite", "on-site": "Onsite", "work from office": "Onsite", "wfo": "Onsite",
}


def normalize_city(raw: str | None) -> str | None:
    if not raw:
        return None
    key = re.sub(r"[^a-z/ ]", " ", raw.lower()).strip()
    if key in CITY_ALIASES:
        return CITY_ALIASES[key]
    for alias, canon in sorted(CITY_ALIASES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(alias)}\b", key):
            return canon
    return None


def find_cities(text: str) -> list[str]:
    """All normalized cities mentioned in free text, in order of first appearance."""
    low = text.lower()
    hits: list[tuple[int, str]] = []
    for alias, canon in CITY_ALIASES.items():
        if alias == "hyd" or alias == "blr" or alias == "ncr":
            pat = rf"\b{alias}\b"
        else:
            pat = rf"\b{re.escape(alias)}\b"
        m = re.search(pat, low)
        if m:
            hits.append((m.start(), canon))
    seen: list[str] = []
    for _, c in sorted(hits):
        if c not in seen:
            seen.append(c)
    return seen


def in_target_city(city: str | None, enabled: Iterable[str] | None = None) -> bool:
    enabled = set(enabled or TARGET_CITIES)
    if not city:
        return False
    if city in enabled:
        return True
    if "Delhi NCR" in enabled and city in NCR_MEMBERS:
        return True
    if city == "Delhi NCR" and enabled & NCR_MEMBERS:
        return True
    return False


def detect_work_mode(text: str) -> str | None:
    low = text.lower()
    for k, v in WORK_MODES.items():
        if re.search(rf"\b{re.escape(k)}\b", low):
            return v
    return None


def all_role_titles(extra: dict[str, list[str]] | None = None) -> dict[str, str]:
    """title(lower) -> category."""
    out: dict[str, str] = {}
    for cat, titles in {**JOB_CATEGORIES, **(extra or {})}.items():
        for t in titles:
            out[t.lower()] = cat
    return out


# ------- Skill vocabulary (used for both resume extraction and job requirement extraction) -------
SKILL_VOCAB: dict[str, list[str]] = {
    "language": ["python", "java", "javascript", "typescript", "c++", "c", "c#", "go", "rust", "sql",
                 "r", "kotlin", "swift", "bash", "matlab", "scala", "php", "dart"],
    "framework": ["fastapi", "flask", "django", "react", "next.js", "node.js", "express", "spring boot",
                  "pytorch", "tensorflow", "keras", "scikit-learn", "langchain", "langgraph", "llamaindex",
                  "hugging face", "transformers", "opencv", "yolo", "celery", "sqlalchemy", "pandas",
                  "numpy", "tailwind", "streamlit", "gradio", "onnx", "triton", "mlflow", "airflow"],
    "data": ["postgresql", "mysql", "mongodb", "redis", "sqlite", "pgvector", "faiss", "chroma",
             "pinecone", "qdrant", "elasticsearch", "kafka", "spark"],
    "devops": ["docker", "kubernetes", "aws", "gcp", "azure", "git", "github actions", "ci/cd",
               "linux", "terraform", "nginx"],
    "ai": ["machine learning", "deep learning", "nlp", "computer vision", "llm", "rag", "generative ai",
           "reinforcement learning", "prompt engineering", "fine-tuning", "lora", "embeddings",
           "vector database", "object detection", "image segmentation", "speech recognition",
           "transformers", "diffusion", "multimodal", "agents", "mlops", "data science",
           "vision-language models", "vlm"],
}

SKILL_ALIASES = {
    "nextjs": "next.js", "next js": "next.js", "nodejs": "node.js", "node js": "node.js",
    "sklearn": "scikit-learn", "scikit learn": "scikit-learn", "postgres": "postgresql",
    "k8s": "kubernetes", "huggingface": "hugging face", "gen ai": "generative ai",
    "genai": "generative ai", "large language model": "llm", "large language models": "llm",
    "llms": "llm", "ml": "machine learning", "dl": "deep learning", "cv": "computer vision",
    "natural language processing": "nlp", "retrieval augmented generation": "rag",
    "retrieval-augmented generation": "rag", "js": "javascript", "ts": "typescript",
    "golang": "go", "cicd": "ci/cd", "vision language models": "vision-language models",
}

_ALL_SKILLS: dict[str, str] = {}
for _cat, _skills in SKILL_VOCAB.items():
    for _s in _skills:
        _ALL_SKILLS[_s] = _cat


def extract_skills(text: str) -> list[str]:
    """Skills present in text, canonicalised, in vocabulary order (deterministic)."""
    low = " " + re.sub(r"[\s]+", " ", text.lower()) + " "
    found: list[str] = []

    short_in_lists: set[str] = set()
    for line in text.lower().splitlines():
        head, sep, rest = line.partition(":")
        if sep and re.search(r"languages?|skills?|programming|technolog", head):
            for item in re.split(r"[,;/|]", rest):
                short_in_lists.add(item.strip())

    def present(term: str) -> bool:
        if term in {"c", "r", "go"}:
            # single-letter / common-word skills only count inside an explicit "Languages: ..." list
            return term in short_in_lists
        return bool(re.search(rf"(?<![a-z0-9+#.]){re.escape(term)}(?![a-z0-9+#])", low))

    for alias, canon in SKILL_ALIASES.items():
        if canon not in found and re.search(rf"(?<![a-z0-9+#.]){re.escape(alias)}(?![a-z0-9+#])", low):
            found.append(canon)
    for term in _ALL_SKILLS:
        if term not in found and present(term):
            found.append(term)
    return found


def skill_category(skill: str) -> str:
    return _ALL_SKILLS.get(skill, "technical")


# ------- Resume tag rules: tag -> (skill/keyword evidence list) -------
TAG_RULES: dict[str, list[str]] = {
    "AI Engineer": ["llm", "generative ai", "rag", "agents", "langchain", "prompt engineering", "nlp",
                    "machine learning", "deep learning"],
    "ML Engineer": ["machine learning", "deep learning", "pytorch", "tensorflow", "scikit-learn", "mlops",
                    "mlflow", "data science"],
    "Computer Vision": ["computer vision", "opencv", "yolo", "object detection", "image segmentation",
                        "vision-language models", "vlm"],
    "Software Developer": ["java", "javascript", "typescript", "python", "git", "sql", "c++"],
    "Python Backend": ["fastapi", "flask", "django", "celery", "sqlalchemy", "postgresql", "redis", "python"],
    "LLM Engineer": ["llm", "rag", "langchain", "langgraph", "llamaindex", "fine-tuning", "lora",
                     "embeddings", "vector database", "prompt engineering"],
    "Full Stack": ["react", "next.js", "node.js", "typescript", "tailwind", "express"],
    "AI Application Developer": ["llm", "rag", "fastapi", "react", "next.js", "langchain", "streamlit", "gradio"],
}
