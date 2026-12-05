"""Public guidance: only public datasets and a small set of checked statutory texts."""
import os
import re
from urllib.parse import urlparse
import logging

from groq import Groq
from functools import lru_cache
import json
import time
from law_lookup import exact_rows, parse_query
from translation.translator import translate_to_english, translate_from_english, TranslationUnavailable


LANGUAGES = {"en":"English", "hi":"Hindi", "kn":"Kannada", "ta":"Tamil", "te":"Telugu", "ml":"Malayalam"}
GREETINGS = {
    "en": "Hello. Ask a question about Indian law, such as Article 21.",
    "hi": "नमस्ते। भारतीय कानून के बारे में अपना प्रश्न पूछें, जैसे अनुच्छेद 21।",
    "kn": "ನಮಸ್ಕಾರ. ಭಾರತೀಯ ಕಾನೂನಿನ ಬಗ್ಗೆ ನಿಮ್ಮ ಪ್ರಶ್ನೆಯನ್ನು ಕೇಳಿ, ಉದಾಹರಣೆಗೆ ಅನುಚ್ಛೇದ 21.",
    "ta": "வணக்கம். இந்தியச் சட்டம் குறித்த உங்கள் கேள்வியைக் கேளுங்கள்; எடுத்துக்காட்டாக, சட்டப்பிரிவு 21.",
    "te": "నమస్కారం. భారతీయ చట్టం గురించి మీ ప్రశ్న అడగండి, ఉదాహరణకు ఆర్టికల్ 21.",
    "ml": "നമസ്കാരം. ഇന്ത്യൻ നിയമത്തെക്കുറിച്ചുള്ള ചോദ്യം ചോദിക്കൂ, ഉദാഹരണത്തിന് അനുച്ഛേദം 21.",
    "mr": "नमस्कार. भारतीय कायद्याबद्दल तुमचा प्रश्न विचारा, उदाहरणार्थ अनुच्छेद २१.",
    "bn": "নমস্কার। ভারতীয় আইন সম্পর্কে আপনার প্রশ্ন করুন, যেমন অনুচ্ছেদ ২১।",
    "gu": "નમસ્તે. ભારતીય કાયદા વિશે તમારો પ્રશ્ન પૂછો, જેમ કે અનુચ્છેદ ૨૧.",
    "pa": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ। ਭਾਰਤੀ ਕਾਨੂੰਨ ਬਾਰੇ ਆਪਣਾ ਸਵਾਲ ਪੁੱਛੋ, ਜਿਵੇਂ ਅਨੁਛੇਦ 21।",
    "or": "ନମସ୍କାର। ଭାରତୀୟ ଆଇନ ବିଷୟରେ ଆପଣଙ୍କ ପ୍ରଶ୍ନ ପଚାରନ୍ତୁ, ଯେପରିକି ଅନୁଚ୍ଛେଦ ୨୧।",
    "ur": "سلام۔ بھارتی قانون کے بارے میں اپنا سوال پوچھیں، مثلاً آرٹیکل ۲۱۔",
}
GREETING_INPUTS = {
    "hi", "hello", "hey", "namaste", "thanks", "thank you", "how are you",
    "ನಮಸ್ಕಾರ", "ನಮಸ್ತೆ", "ನಮಸ್ಕಾರಗಳು", "नमस्कार", "नमस्ते", "आप कैसे हो", "आप कैसे हैं",
    "வணக்கம்", "நன்றி", "నమస్కారం", "నమస్తే", "നമസ്കാരം", "नमस्ते", "নমস্কার",
    "નમસ્તે", "ਸਤ ਸ੍ਰੀ ਅਕਾਲ", "ନମସ୍କାର", "سلام", "السلام علیکم",
}
SCRIPT_RANGES = {"hi": (0x0900, 0x097F), "mr": (0x0900, 0x097F), "kn": (0x0C80, 0x0CFF), "ta": (0x0B80, 0x0BFF), "te": (0x0C00, 0x0C7F), "ml": (0x0D00, 0x0D7F), "bn": (0x0980, 0x09FF), "gu": (0x0A80, 0x0AFF), "pa": (0x0A00, 0x0A7F), "or": (0x0B00, 0x0B7F), "ur": (0x0600, 0x06FF)}
MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
ERROR_MESSAGES = {
    "en": "Online search is unavailable right now. Please try again shortly.",
    "hi": "अभी ऑनलाइन खोज उपलब्ध नहीं है। कृपया थोड़ी देर बाद फिर कोशिश करें।",
    "kn": "ಈಗ ಆನ್‌ಲೈನ್ ಹುಡುಕಾಟ ಲಭ್ಯವಿಲ್ಲ. ದಯವಿಟ್ಟು ಸ್ವಲ್ಪ ಸಮಯದ ನಂತರ ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
    "ta": "இப்போது இணையத் தேடல் கிடைக்கவில்லை. சிறிது நேரம் கழித்து மீண்டும் முயலுங்கள்.",
    "te": "ప్రస్తుతం ఆన్‌లైన్ శోధన అందుబాటులో లేదు. దయచేసి కొద్దిసేపటి తర్వాత మళ్లీ ప్రయత్నించండి.",
    "ml": "ഇപ്പോൾ ഓൺലൈൻ തിരയൽ ലഭ്യമല്ല. കുറച്ച് കഴിഞ്ഞ് വീണ്ടും ശ്രമിക്കുക.",
    "mr": "सध्या ऑनलाइन शोध उपलब्ध नाही. कृपया थोड्या वेळाने पुन्हा प्रयत्न करा.",
    "bn": "এখন অনলাইন অনুসন্ধান উপলব্ধ নয়। কিছুক্ষণ পরে আবার চেষ্টা করুন।",
    "gu": "હાલમાં ઑનલાઇન શોધ ઉપલબ્ધ નથી. કૃપા કરીને થોડા સમય પછી ફરી પ્રયાસ કરો.",
    "pa": "ਇਸ ਵੇਲੇ ਔਨਲਾਈਨ ਖੋਜ ਉਪਲਬਧ ਨਹੀਂ ਹੈ। ਕਿਰਪਾ ਕਰਕੇ ਕੁਝ ਦੇਰ ਬਾਅਦ ਮੁੜ ਕੋਸ਼ਿਸ਼ ਕਰੋ।",
    "or": "ଏବେ ଅନଲାଇନ୍ ସନ୍ଧାନ ଉପଲବ୍ଧ ନାହିଁ। ଦୟାକରି କିଛି ସମୟ ପରେ ପୁଣି ଚେଷ୍ଟା କରନ୍ତୁ।",
    "ur": "ابھی آن لائن تلاش دستیاب نہیں ہے۔ براہ کرم کچھ دیر بعد دوبارہ کوشش کریں۔",
}
OFFICIAL = (
    {"topic": "muslim marriage personal law", "name": "Muslim Personal Law (Shariat) Application Act, 1937", "summary": "Section 2 lists marriage and dissolution of marriage among the matters to which Muslim personal law applies, subject to its terms.", "url": "https://www.indiacode.nic.in/bitstream/123456789/2303/1/A1937-26.pdf"},
    {"topic": "muslim marriage divorce dissolution", "name": "Dissolution of Muslim Marriages Act, 1939", "summary": "This Act addresses suits for dissolution of marriage by women married under Muslim law.", "url": "https://www.indiacode.nic.in/bitstream/123456789/2404/1/193908.pdf"},
    {"topic": "muslim marriage divorce instant talaq", "name": "Muslim Women (Protection of Rights on Marriage) Act, 2019", "summary": "This Act addresses the pronouncement of talaq by a Muslim husband and related rights.", "url": "https://www.indiacode.nic.in/bitstream/123456789/11564/1/a2019-20.pdf"},
)
IPC_45 = {"name": "Indian Penal Code, 1860, Section 45", "url": "https://www.indiacode.nic.in/bitstream/123456789/4219/1/THE-INDIAN-PENAL-CODE-1860.pdf", "origin": "India Code", "excerpt": "Section 45 defines 'life' as the life of a human being unless the context indicates otherwise. It is a definition, not a punishment provision."}


def _complete(messages, max_tokens=750):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Groq key not configured")
    return (Groq(api_key=key, timeout=15.0).chat.completions.create(
        model=MODEL, messages=messages, temperature=0.1, max_completion_tokens=max_tokens
    ).choices[0].message.content or "").strip()


def _field(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _short_plain_answer(value):
    """Keep the public answer readable even when a search model returns a long report."""
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"【[^】]*】|〖[^〗]*〗|\[\d+\]", "", value)
    value = re.sub(r"(?m)^\s*\|.*(?:\||$)", "", value)
    value = re.sub(r"(?m)^\s*[-#*>]+\s*", "", value)
    value = re.sub(r"[*_`\\]+", "", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n\s*\n+", "\n", value).strip()
    # Search responses occasionally repeat the same sentence dozens of times.
    sentences = re.split(r"(?<=[.!?।])\s+", value)
    seen_sentences = set()
    unique = []
    for sentence in sentences:
        normalized = sentence.casefold().strip()
        if normalized and normalized not in seen_sentences:
            unique.append(sentence)
            seen_sentences.add(normalized)
    value = " ".join(unique)
    if len(value) > 650:
        cutoff = max(value.rfind(mark, 0, 650) for mark in (". ", "। ", "? ", "! ", "\n"))
        value = (value[:cutoff + 1] if cutoff > 180 else value[:650].rsplit(" ", 1)[0]).strip() + " …"
    return value


def _web_answer(question, language, local_sources, mode="public"):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Groq key not configured")
    context = "\n".join(
        f"{s['name']} ({s['origin']}): {s['excerpt']} {s['url']}"
        for s in local_sources
    ) or "No local match. Search the web for relevant sources."
    client = Groq(api_key=key, timeout=25.0, max_retries=0)
    provision = bool(re.search(r"\b(section|article|sec\.?)\s*\d",question,re.I))
    style = ("Return exactly three short lines: Section/Article and Act name; What it states; Enactment year. No extra analysis. If the enactment year is not established, say not verified. Do not confuse enactment with commencement." if provision else ("Give a concise answer of at most 120 words with relevant provisions and review considerations. Do not make a final judgment." if mode=="judge" else "Answer only what was asked in at most 60 words."))
    request_args = dict(
        model=MODEL,
        messages=[
            {"role": "system", "content": (
                "You must use browser_search before answering. Search with site:indiacode.nic.in or site:sci.gov.in or site:gov.in for Indian legal questions. "
                "Local summaries are unverified hints. Do not invent laws, punishments, facts or citations. "
                "Answer only the actual question in English, following the requested output style. Do not add case examples, news, unrelated provisions or alternative sentences. Distinguish informal grievance channels from filing a formal complaint before a court or commission. If the case is unspecified, ask which case. Distinguish uncertainty and do not predict guilt or a final judgment. "
                "Cite only URLs actually retrieved by browser_search. Put the final answer after FINAL_ANSWER: and list source URLs after SOURCE_URLS:. " + style
            )},
            {"role": "user", "content": f"Use browser_search now to retrieve official sources for this question: {question}\n\nOptional local context (unverified unless official URL is given):\n{context}"},
        ],
        tools=[{"type": "browser_search"}], tool_choice="required",
        reasoning_effort="low", temperature=1, max_completion_tokens=1536,
    )
    result = client.chat.completions.create(**request_args)
    response = result.choices[0].message
    answer = (_field(response, "content", "") or "").strip()
    refs = []
    seen = set()

    def add_ref(name, url):
        if not isinstance(url, str):
            return
        url = url.rstrip(".,;)]")
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc or url in seen:
            return
        seen.add(url)
        refs.append({"name": name or parsed.netloc, "url": url, "origin": "Groq browser search"})

    for tool in _field(response, "executed_tools", []) or []:
        search_results = _field(tool, "search_results", {}) or {}
        for item in _field(search_results, "results", []) or []:
            add_ref(_field(item, "title"), _field(item, "url"))
    for annotation in _field(response, "annotations", []) or []:
        citation = _field(annotation, "url_citation", annotation)
        add_ref(_field(citation, "title"), _field(citation, "url"))
    # Browser-search may embed retrieved-page URLs in content rather than metadata.
    # Confirm these pages are reachable; this checks provenance, not legal accuracy.
    import requests
    candidates = re.findall(r"https://[^\s<>\"\[\]]+", answer)
    for url in candidates[:8]:
        host = urlparse(url.rstrip('.,;)]')).hostname or ''
        if not (host.endswith('.gov.in') or host.endswith('.nic.in')):
            continue
        try:
            page = requests.get(url.rstrip('.,;)]'), timeout=(2, 3), stream=True)
            try:
                final_host = urlparse(page.url).hostname or ''
                if page.status_code == 200 and (final_host.endswith('.gov.in') or final_host.endswith('.nic.in')):
                    add_ref(final_host, page.url)
            finally:
                page.close()
        except requests.RequestException:
            pass
    if 'FINAL_ANSWER:' in answer:
        answer = answer.rsplit('FINAL_ANSWER:', 1)[1].split('SOURCE_URLS:', 1)[0].strip()
    # Browsing can surface unrelated similarly spelled brands (e.g. POXO for POCSO).
    question_text = question.casefold()
    if any(term in question_text for term in ("pocso", "ಪೋಕ್ಸೋ", "పోక్సో", "पोक्सो", "போக்சோ", "പോക്സോ")):
        refs = [ref for ref in refs if "pocso" in ref["name"].casefold() or "protection of children from sexual offences" in ref["name"].casefold()]
    refs = [ref for ref in refs if urlparse(ref['url']).hostname and (
        urlparse(ref['url']).hostname.endswith('.gov.in') or
        urlparse(ref['url']).hostname.endswith('.nic.in'))]
    if not refs:
        raise RuntimeError('Search did not retrieve an official Indian government or court source. Please specify the Act or case; this answer could not be verified.')
    if not answer:
        raise RuntimeError("Groq returned an empty answer")
    if _field(result.choices[0], "finish_reason", "stop") == "length" or answer.endswith(("…", "...")):
        raise RuntimeError("The generated answer was too long or incomplete; no reliable short answer was produced.")
    if not refs:
        raise RuntimeError("Search returned no usable source URLs; a sourced legal answer could not be established")
    # Do not cut a legal procedure mid-step to satisfy the display length.
    if len(answer.split()) > (130 if mode == 'judge' else 75) or len(answer) > 620:
        short = client.chat.completions.create(
            model=MODEL,
            messages=[{'role':'system','content':'Rewrite the supplied answer as a complete concise answer. Use at most '+('110' if mode=='judge' else '60')+' words. Preserve the main procedure and do not invent facts. Omit detailed deadlines rather than guessing. Return only the answer; no URLs, search snippets, or commentary.'},
                      {'role':'user','content':answer}],
            reasoning_effort='low', temperature=0, max_completion_tokens=512)
        answer=(_field(short.choices[0].message,'content','') or '').strip()
        if _field(short.choices[0],'finish_reason','stop')=='length' or not answer or len(answer)>650 or answer.endswith(('…','...')):
            raise RuntimeError('The generated answer was too long or incomplete; no reliable short answer was produced.')
    return _short_plain_answer(answer), refs[:4]


def _english_question(question, language):
    if language == "en":
        return question
    translated = _complete([
        {"role": "system", "content": "Translate this question into concise English using Latin letters. Output only the translation. Do not answer it."},
        {"role": "user", "content": question},
    ], 320)
    if not translated or not re.search(r"[a-zA-Z]{3,}", translated):
        raise ValueError("No usable English translation was generated")
    return translated


def _public_sources(question, laws, guidance):
    q = question.lower()
    common = {"what", "which", "when", "where", "about", "there", "under", "does", "that", "with", "from", "legal", "indian", "india", "restriction", "restrictions", "law", "laws", "act", "acts", "section", "sections", "right", "rights", "penalty", "penalties", "punishment", "punishments", "should", "would", "could", "have", "someone", "apply", "applies", "process", "case", "cases", "cover", "are", "for", "the", "and", "you", "your", "can", "how", "who", "why", "our", "any", "get", "got", "their", "these", "those", "will", "had", "has", "was", "were", "its", "they", "all", "not", "out", "into", "such", "some", "than", "then"}
    def words(value):
        return {t[:-1] if len(t) > 4 and t.endswith("s") else t for t in re.findall(r"[a-z]{3,}", str(value).lower())} - common
    terms = words(q)
    sources = []
    if "muslim" in terms and (terms & {"marriage", "divorce", "talaq", "dissolution"}):
        for item in OFFICIAL:
            sources.append({"name": item["name"], "url": item["url"], "excerpt": item["summary"], "origin": "India Code"})
        return sources

    section = parse_query(q)
    bare_section = re.fullmatch(r"(?:(?:section|sec)\s*\.?\s*)?\d+[a-z]?", q.strip())
    if section:
        if not section[0]:
            return []
        if section == ('ipc', '45'):
            return [IPC_45]
        subset = exact_rows(q, laws)
    elif bare_section:
        return []
    else:
        subset = laws.iloc[0:0]
        if terms:
            rows = []
            for _, row in laws.iterrows():
                title = str(row.get("Law Name / Act Name", "")).lower()
                if "muslim" in terms and "hindu" in title or "hindu" in terms and "muslim" in title:
                    continue
                heading = " ".join(str(row.get(c, "")) for c in ("Law Name / Act Name", "Title / Description of Law", "Keywords"))
                hits = len(terms & words(heading))
                if hits >= 2 or (len(terms) == 1 and hits == 1):
                    rows.append((hits, row))
            rows.sort(key=lambda pair: pair[0], reverse=True)
            for _, row in rows[:2]:
                sources.append({"name": f"{row.get('Law Name / Act Name', '')}, {row.get('Section / Article Number', '')}", "url": "", "origin": "Local laws spreadsheet (not independently verified)", "excerpt": f"{row.get('Title / Description of Law', '')}. {row.get('Detailed Explanation (Simple Language)', '')}"[:850]})
    for _, row in subset.head(2).iterrows():
        sources.append({"name": f"{row.get('Law Name / Act Name', '')}, {row.get('Section / Article Number', '')}", "url": "", "origin": "Local laws spreadsheet (not independently verified)", "excerpt": f"{row.get('Title / Description of Law', '')}. {row.get('Detailed Explanation (Simple Language)', '')}. Penalty listed: {row.get('Punishment / Penalty', '')}"[:950]})
    if not section and not bare_section and guidance is not None and not guidance.empty and len(sources) < 3 and "muslim" not in terms:
        ranked = []
        for _, row in guidance.iterrows():
            heading = f"{row.get('Question', '')} {row.get('Keywords', '')}"
            hits = len(terms & words(heading))
            if hits == len(terms) and hits > 0 or (len(terms) == 1 and hits == 1):
                ranked.append((hits, row))
        for _, row in sorted(ranked, key=lambda pair: pair[0], reverse=True)[:max(0, 3 - len(sources))]:
            sources.append({"name": str(row.get("Question", "Public guidance")), "url": "", "origin": "Local guidance CSV (not independently verified)", "excerpt": str(row.get("Answer", ""))[:850]})
    return sources[:3]

def provider_error(error):
    code = getattr(error, "status_code", None)
    if isinstance(error, RuntimeError) and str(error) == 'Groq key not configured':
        return 'GROQ_API_KEY is missing. Add it to .env and restart the app.'
    if code == 401:
        return "Groq rejected the API key. Update GROQ_API_KEY in .env and restart the app."
    if code == 403:
        return "Groq denied access to this model or tool. Check model permissions in your Groq account."
    if code == 429:
        return "Groq usage limit reached. Please retry later; a new key does not necessarily reset account limits."
    if code == 400:
        body = getattr(error, 'body', {}) or {}
        detail = body.get('error', body) if isinstance(body, dict) else {}
        if detail.get('code') == 'tool_use_failed':
            return 'Groq did not complete the required web search. No sourced answer was produced. Retry the question; the server log identifies this as tool_use_failed.'
        return "Groq rejected the search request. Update the Groq package and check model/tool support."
    if isinstance(error, TranslationUnavailable):
        return str(error)
    if type(error).__name__ in {"APIConnectionError", "APITimeoutError"}:
        return "The Groq request could not connect or timed out. Check the server internet connection and retry."
    if isinstance(error, RuntimeError):
        messages = {
            'Search did not retrieve an official Indian government or court source. Please specify the Act or case; this answer could not be verified.': 'Online search returned no usable official source. Please retry or specify the Act. No verified answer is available.',
            'Groq returned an empty answer': 'Groq search returned no answer. Please retry.',
            'The generated answer was too long or incomplete; no reliable short answer was produced.': 'Groq stopped before completing its answer. Please retry.'}
        return messages.get(str(error), 'Online search could not complete. The server log records the failure reason.')
    return "A sourced answer could not be generated. Please retry; no verified answer is available for this request."

@lru_cache(maxsize=128)
def _cached_search(question, serialized_sources, time_bucket, mode="public"):
    # Cached only within this process; language changes reuse the English answer.
    return _web_answer(question, "en", json.loads(serialized_sources), mode)

def _local_answer(source):
    return source['name'] + ': ' + source['excerpt']

def public_answer(message, language, laws, guidance, mode="public"):
    if message.strip().lower().strip("!.?। ") in GREETING_INPUTS:
        return GREETINGS[language], []
    try:
        question = translate_to_english(message.strip(), language)
        if re.fullmatch(r"(?:please\s+)?(?:tell me about|explain|what is)\s+(?:the|a|this)?\s*(?:murder|criminal|civil)?\s*case[?.! ]*", question, re.I):
            return translate_from_english("Do you mean a particular court case, or a general explanation? For a particular case, share its name or case number.", language), []
        parsed = parse_query(question)
        if (parsed and not parsed[0]) or re.fullmatch(r"(?:(?:section|sec)\s*\.?\s*)?\d+[a-z]?", question.lower()):
            answer = "Please specify the Act with the section, for example IPC Section 420 or BNS Section 318(4)."
            return translate_from_english(answer, language), []
        sources = _public_sources(question, laws, guidance)
        exact = exact_rows(question, laws)
        if not exact.empty:
            row = exact.iloc[0]
            answer = 'Section/Article: ' + str(row['Section / Article Number']) + ' — ' + str(row['Law Name / Act Name'])
            answer += '\nWhat it states: ' + str(row['Detailed Explanation (Simple Language)'])
            if str(row.get('Punishment / Penalty','')).strip() not in ('','nan','Not Applicable') and '103' not in str(row['Section / Article Number']):
                answer += ' Penalty: ' + str(row['Punishment / Penalty'])
            answer += '\nEnactment year: ' + str(row['Year of Law'])
            checked = str(row.get('verification_status','')) == 'Official published text checked'
            if checked:
                refs = [{'name':'BNS official published text','url':'https://www.indiacode.nic.in/bitstream/123456789/20062/1/a2023-45.pdf','origin':'India Code'}]
            else:
                answer += '\nLocal summary; not independently verified against the current Act.'
                refs = [{'name':str(row['Law Name / Act Name']), 'url':'', 'origin':'Unverified local law summary'}]

        else:
            answer, refs = _cached_search(question, json.dumps(sources, sort_keys=True), int(time.time() // 1800), mode)
        try:
            return translate_from_english(answer, language), refs
        except TranslationUnavailable:
            return answer + "\n\nTranslation is unavailable. Showing the English answer; run setup_translation.cmd and check model access.", refs
    except Exception as error:
        logging.getLogger(__name__).warning("Public answer failed: %s status=%s reason=%s", type(error).__name__, getattr(error, 'status_code', None), str(error) if isinstance(error, RuntimeError) else "Provider request failed")
        return provider_error(error), []
