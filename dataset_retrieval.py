"""Dataset-first retrieval for AIDA.

The module deliberately searches local AIDA datasets before any LLM call.
It returns evidence with provenance and a configurable relevance threshold.
"""
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from law_lookup import exact_rows, parse_query


DEFAULT_THRESHOLD = float(os.getenv("DATASET_THRESHOLD", "0.30"))


@dataclass
class Evidence:
    dataset_name: str
    score: float
    title: str
    answer: str
    metadata: Dict[str, Any]


def _text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value)


def _tokens(text: str):
    return set(re.findall(r"[a-z0-9]{3,}", text.lower()))


class DatasetFirstRetriever:
    """Builds one TF-IDF index per local dataset and searches all of them."""

    def __init__(
        self,
        laws: pd.DataFrame,
        knowledge: pd.DataFrame,
        disposed: pd.DataFrame,
        ongoing: pd.DataFrame,
        threshold: Optional[float] = None,
    ):
        self.laws = laws if laws is not None else pd.DataFrame()
        self.knowledge = knowledge if knowledge is not None else pd.DataFrame()
        self.disposed = disposed if disposed is not None else pd.DataFrame()
        self.ongoing = ongoing if ongoing is not None else pd.DataFrame()
        self.threshold = threshold if threshold is not None else DEFAULT_THRESHOLD
        self._indexes = {}
        self._build_indexes()

    def _build_indexes(self):
        datasets = {
            "Indian_Laws.xlsx": self.laws,
            "lawyer_knowledge_base.csv": self.knowledge,
            "New_Disposed_Cases.csv": self.disposed,
            "New_Ongoing_Cases_5700.csv": self.ongoing,
        }
        for name, df in datasets.items():
            if df.empty:
                continue
            texts = [self._row_text(name, row) for _, row in df.iterrows()]
            vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=50000)
            try:
                vectors = vectorizer.fit_transform(texts)
            except ValueError:
                continue
            self._indexes[name] = (df.reset_index(drop=False), vectorizer, vectors)

    def _row_text(self, dataset_name, row) -> str:
        if dataset_name == "Indian_Laws.xlsx":
            return " ".join(
                _text(row.get(c, ""))
                for c in (
                    "Law Name / Act Name",
                    "Section / Article Number",
                    "Title / Description of Law",
                    "Detailed Explanation (Simple Language)",
                    "Keywords",
                    "Punishment / Penalty",
                    "Bailable / Non-Bailable",
                    "Cognizable / Non-Cognizable",
                )
            )
        if dataset_name == "lawyer_knowledge_base.csv":
            return " ".join(
                _text(row.get(c, ""))
                for c in ("Question", "Answer", "Keywords", "Category", "Reference_Section")
            )
        return " ".join(
            _text(row.get(c, ""))
            for c in (
                "Court_Name", "District", "State", "Case_Type",
                "Sub_Type_Nature", "Police_Station", "Sections_Applied",
                "Max_Punishment_Law", "Age_Group", "Duration_Category",
                "Outcome_Verdict", "Sentence_Relief", "Status", "Pending_Reason",
                "case_text",
            )
        )

    def _exact_law(self, question: str) -> List[Evidence]:
        try:
            parsed = parse_query(question)
            if not parsed or not parsed[0]:
                return []
            rows = exact_rows(question, self.laws)
            result = []
            for _, row in rows.head(5).iterrows():
                result.append(self._law_evidence(row, 1.0))
            return result
        except Exception:
            return []

    def _law_evidence(self, row, score):
        act = _text(row.get("Law Name / Act Name", "Indian law"))
        section = _text(row.get("Section / Article Number", ""))
        description = _text(row.get("Title / Description of Law", ""))
        explanation = _text(row.get("Detailed Explanation (Simple Language)", ""))
        penalty = _text(row.get("Punishment / Penalty", ""))
        answer = ". ".join(x for x in [description, explanation, f"Penalty: {penalty}" if penalty else ""] if x)
        return Evidence(
            "Indian_Laws.xlsx", score, f"{act}, {section}".strip(", "),
            answer[:1800],
            {"act": act, "section": section, "verification_status": _text(row.get("verification_status", ""))}
        )

    def _kb_evidence(self, row, score):
        q = _text(row.get("Question", "Legal knowledge"))
        answer = _text(row.get("Answer", ""))
        return Evidence(
            "lawyer_knowledge_base.csv", score, q, answer[:1800],
            {"category": _text(row.get("Category", "")), "reference_section": _text(row.get("Reference_Section", ""))}
        )

    def _case_evidence(self, dataset_name, row, score):
        identifier = _text(row.get("Case_Number", "")) or _text(row.get("Case_Name", "")) or "Case record"
        details = []
        for c in (
            "Court_Name", "District", "State", "Case_Type", "Sub_Type_Nature",
            "Sections_Applied", "Outcome_Verdict", "Sentence_Relief",
            "Status", "Pending_Reason",
        ):
            value = _text(row.get(c, ""))
            if value:
                details.append(f"{c.replace('_', ' ')}: {value}")
        return Evidence(dataset_name, score, identifier, "\n".join(details)[:2000], {})

    def search(self, question: str, top_k: int = 8) -> List[Evidence]:
        question = re.sub(r"\s+", " ", str(question or "")).strip()
        if not question:
            return []

        evidence: List[Evidence] = []
        evidence.extend(self._exact_law(question))

        q_tokens = _tokens(question)
        for name, (df, vectorizer, vectors) in self._indexes.items():
            try:
                score_array = cosine_similarity(vectorizer.transform([question]), vectors).ravel()
            except Exception:
                continue

            # Small lexical boost rewards exact terms without allowing a weak row
            # to cross the threshold merely because it shares common words.
            for pos in score_array.argsort()[::-1][:top_k]:
                cosine = float(score_array[pos])
                row = df.iloc[int(pos)]
                row_text = self._row_text(name, row)
                lexical = len(q_tokens & _tokens(row_text)) / max(1, len(q_tokens))
                combined = min(1.0, cosine * 0.75 + lexical * 0.25)

                if name == "Indian_Laws.xlsx":
                    item = self._law_evidence(row, combined)
                elif name == "lawyer_knowledge_base.csv":
                    item = self._kb_evidence(row, combined)
                else:
                    item = self._case_evidence(name, row, combined)
                evidence.append(item)

        # Exact matches first; then score. Remove duplicates by dataset/title.
        dedup = {}
        for item in evidence:
            key = (item.dataset_name, item.title)
            if key not in dedup or item.score > dedup[key].score:
                dedup[key] = item
        return sorted(dedup.values(), key=lambda e: e.score, reverse=True)[:top_k]

    def sufficiently_relevant(self, evidence: List[Evidence]) -> bool:
        return bool(evidence and evidence[0].score >= self.threshold)

    def answer_from_dataset(self, question: str, evidence: List[Evidence]) -> Optional[Dict[str, Any]]:
        if not self.sufficiently_relevant(evidence):
            return None
        best = evidence[0]
        # Keep a second result only when it comes from a different dataset.
        supporting = [e for e in evidence[1:] if e.dataset_name != best.dataset_name][:2]
        lines = [f"Answer:\n{best.answer.strip() or 'Relevant information was found in the AIDA dataset.'}"]
        lines.append(f"\nSource:\n{best.dataset_name}")
        if best.metadata.get("verification_status"):
            lines.append(f"Verification status: {best.metadata['verification_status']}")
        lines.append(f"Confidence/Match: {best.score:.2f}")
        if supporting:
            lines.append("\nRelated AIDA dataset evidence:")
            for item in supporting:
                lines.append(f"- {item.title} ({item.dataset_name}, match {item.score:.2f})")
        lines.append(
            "\nNote: AIDA provides evidence and reference information; final judicial determination "
            "remains with the authorized judge."
        )
        return {
            "response": "\n".join(lines),
            "source_type": "dataset",
            "dataset_used": best.dataset_name,
            "confidence": round(best.score, 4),
            "evidence": [
                {
                    "dataset_name": e.dataset_name,
                    "title": e.title,
                    "score": round(e.score, 4),
                }
                for e in evidence[:5]
            ],
        }


def search_all_datasets(retriever, question):
    return retriever.search(question)
