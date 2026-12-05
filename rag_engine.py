def build_legal_context(
    law_results=None,
    case_results=None,
    knowledge_results=None,
    document_text=None
):
    """
    Combine retrieved information into a controlled context
    for the Gemini model.
    """

    sections = []

    # -----------------------------
    # INDIAN LAW
    # -----------------------------

    if law_results:
        law_text = []

        for law in law_results:
            law_text.append(
                f"""
Act: {law.get('act', 'Not available')}
Section: {law.get('section', 'Not available')}
Description: {law.get('description', 'Not available')}
Punishment: {law.get('punishment', 'Not available')}
Bailable: {law.get('bailable', 'Not available')}
Cognizable: {law.get('cognizable', 'Not available')}
"""
            )

        sections.append(
            "=== INDIAN LAW DATABASE ===\n"
            + "\n".join(law_text)
        )

    # -----------------------------
    # CASES
    # -----------------------------

    if case_results:
        case_text = []

        for case in case_results:
            case_text.append(
                f"""
Case: {case.get('case_name', 'Not available')}
Similarity: {case.get('similarity', 'Not available')}
Facts: {case.get('facts', 'Not available')}
Judgment/Outcome: {case.get('outcome', 'Not available')}
"""
            )

        sections.append(
            "=== CASE DATABASE ===\n"
            + "\n".join(case_text)
        )

    # -----------------------------
    # LAWYER KNOWLEDGE BASE
    # -----------------------------

    if knowledge_results:
        knowledge_text = []

        for item in knowledge_results:
            knowledge_text.append(
                f"""
Question/Topic:
{item.get('question', 'Not available')}

Answer:
{item.get('answer', 'Not available')}
"""
            )

        sections.append(
            "=== LEGAL KNOWLEDGE BASE ===\n"
            + "\n".join(knowledge_text)
        )

    # -----------------------------
    # UPLOADED DOCUMENT
    # -----------------------------

    if document_text:
        sections.append(
            "=== UPLOADED DOCUMENT ===\n"
            + document_text
        )

    if not sections:
        return "NO RETRIEVED EVIDENCE AVAILABLE."

    return "\n\n".join(sections)