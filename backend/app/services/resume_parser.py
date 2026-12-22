"""Text extraction from PDF / DOCX / TXT / Markdown / LaTeX. Never modifies the source file."""
from __future__ import annotations

import re
from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".txt", ".md", ".markdown", ".tex"}


class ResumeParseError(Exception):
    pass


def _read_text_file(path: Path) -> str:
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ResumeParseError("Cannot decode text file")


def _pdf(path: Path) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ResumeParseError("PDF is encrypted")
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
    except ResumeParseError:
        raise
    except Exception as exc:
        raise ResumeParseError(f"Unreadable PDF: {exc}") from exc
    if len(text.strip()) < 40:
        raise ResumeParseError("PDF contains no extractable text (scanned image?)")
    return text


def _docx(path: Path) -> str:
    import docx

    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise ResumeParseError(f"Unreadable DOCX: {exc}") from exc
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts)


_TEX_CMDS = [
    (re.compile(r"%.*$", re.M), ""),
    (re.compile(r"\\(?:section|subsection|subsubsection)\*?\{([^}]*)\}"), r"\n\n\1\n"),
    (re.compile(r"\\(?:textbf|textit|emph|underline|href\{[^}]*\})\{([^}]*)\}"), r"\1"),
    (re.compile(r"\\item\s*"), "\n- "),
    (re.compile(r"\\\\"), "\n"),
    (re.compile(r"\\(?:begin|end)\{[^}]*\}(?:\[[^\]]*\])?"), "\n"),
    (re.compile(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?"), " "),
    (re.compile(r"[{}$]"), ""),
    (re.compile(r"\\&"), "&"),
]


def _tex(path: Path) -> str:
    text = _read_text_file(path)
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", text, re.S)
    text = m.group(1) if m else text
    for pat, rep in _TEX_CMDS:
        text = pat.sub(rep, text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise ResumeParseError(f"Unsupported type {ext}")
    if not path.exists():
        raise ResumeParseError("File missing")
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path)
    if ext == ".tex":
        return _tex(path)
    return _read_text_file(path)
