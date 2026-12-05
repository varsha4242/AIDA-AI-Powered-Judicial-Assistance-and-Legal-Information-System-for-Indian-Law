"""Unified AIDA dataset-first assistant pipeline."""
import re
import time

from dataset_retrieval import DatasetFirstRetriever
from llm_service import generate_legal_response
from translation.translator import translate_to_english, translate_from_english, TranslationUnavailable

REFERENCE = (
    "This analysis is for reference and judicial assistance only. "
    "It is not a final judgment. The decision rests with the authorized judge "
    "after reviewing the evidence and applicable law."
)


class AssistantModes:
    def __init__(self, laws, guidance, disposed, ongoing):
        self.retriever = DatasetFirstRetriever(laws, guidance, disposed, ongoing)

    def _dataset_context(self, evidence):
        if not evidence:
            return "NO SUFFICIENTLY RELEVANT LOCAL DATASET EVIDENCE WAS FOUND."
        chunks = []
        for item in evidence[:5]:
            chunks.append(
                f"DATASET: {item.dataset_name}\n"
                f"MATCH: {item.score:.3f}\n"
                f"TITLE: {item.title}\n"
                f"EVIDENCE:\n{item.answer}"
            )
        return "\n\n---\n\n".join(chunks)

    def _document_context_relevant(self, question, document_context):
        if not document_context:
            return False
        q = set(re.findall(r"[a-z0-9]{3,}", question.lower()))
        d = set(re.findall(r"[a-z0-9]{3,}", document_context.lower()))
        return len(q & d) / max(1, len(q)) >= 0.15

    def _groq_fallback(self, question, evidence, document_context="", mode="public"):
        context = self._dataset_context(evidence)
        if document_context:
            context += "\n\n=== AUTHENTICATED USER DOCUMENT CONTEXT ===\n" + document_context[:12000]
        task = (
    "Public legal information. "
    "The AIDA local datasets were searched first and no sufficiently relevant "
    "dataset answer was found. "
    "Now provide a useful general legal explanation using your trained knowledge. "
    "Do not pretend the answer came from the AIDA dataset. "
    "Do not invent laws, sections, cases or citations. "
    "If a specific provision is uncertain, clearly say it must be verified. "
    "This is AI-generated legal information and not a final judicial decision."
    if mode == "public"
    else
    "Judicial support. "
    "The AIDA local datasets were searched first and no sufficiently relevant "
    "dataset answer was found. "
    "Provide useful general legal analysis using your trained knowledge while "
    "clearly distinguishing it from dataset evidence. "
    "Do not invent laws, sections, cases, citations or facts. "
    "Do not determine guilt, innocence or the final outcome. "
    "Clearly identify uncertainty and information requiring verification."
)
        answer = generate_legal_response(question, context, task_type=task)
        return {
            "response": (
                "Answer:\n" + answer.strip()
                + "\n\nSource:\nAI-generated response using Groq"
                + "\nDataset status:\nNo sufficiently relevant information was found in the AIDA knowledge base."
                + "\n\n" + REFERENCE
            ),
            "source_type": "groq",
            "dataset_used": None,
            "confidence": 0.0,
            "evidence": [
                {"dataset_name": e.dataset_name, "title": e.title, "score": round(e.score, 4)}
                for e in evidence[:5]
            ],
        }

    def answer(self, message, language="en", mode="public", document_context=""):
        started = time.perf_counter()
        original = str(message or "").strip()

        # First search the local datasets using the user's original text. This is
        # deliberately before any translation/LLM call.
        original_evidence = self.retriever.search(original, top_k=8)
        dataset_answer = self.retriever.answer_from_dataset(original, original_evidence)

        if dataset_answer:
            english = original
            evidence = original_evidence
        else:
            # Translation is allowed only after the required local dataset search.
            english = translate_to_english(original, language)
            evidence = self.retriever.search(english, top_k=8)
            dataset_answer = self.retriever.answer_from_dataset(english, evidence)

        # Dataset evidence always wins over Groq. Authenticated user documents are
        # considered only after the required global AIDA dataset search.
        if dataset_answer:
            answer = dataset_answer
        elif document_context and self._document_context_relevant(english, document_context):
            doc_answer = generate_legal_response(
                english,
                "=== AUTHENTICATED USER DOCUMENT ===\n" + document_context[:12000],
                task_type=(
                    "Answer only from the authenticated uploaded document. "
                    "This is document evidence, not a final judicial decision."
                ),
            )
            answer = {
                "response": (
                    "Answer:\n" + doc_answer
                    + "\n\nSource:\nAuthenticated uploaded document"
                    + "\nDataset status:\nNo sufficiently relevant information was found in the AIDA knowledge base."
                    + "\n\n" + REFERENCE
                ),
                "source_type": "document",
                "dataset_used": None,
                "confidence": 0.0,
                "evidence": [],
            }
        else:
            answer = self._groq_fallback(english, evidence, "", mode)

        try:
            translated = translate_from_english(answer["response"], language)
            actual_language = language
        except TranslationUnavailable as error:
            translated = answer["response"] + "\n\n" + str(error) + " Showing the English answer."
            actual_language = "en"

        return {
            "response": translated,
            "sources": [
                {
                    "name": e["title"],
                    "url": "",
                    "origin": e["dataset_name"],
                }
                for e in answer.get("evidence", [])[:5]
            ],
            "language": actual_language,
            "category": (
                "Dataset-grounded legal information"
                if answer["source_type"] == "dataset"
                else "AI-generated legal information"
                if answer["source_type"] == "groq"
                else "Document-grounded judicial analysis"
            ),
            "urgent": False,
            "source_type": answer["source_type"],
            "dataset_used": answer.get("dataset_used"),
            "confidence": answer.get("confidence", 0.0),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }
