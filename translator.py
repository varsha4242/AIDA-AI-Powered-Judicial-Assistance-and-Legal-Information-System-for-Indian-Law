"""Server-side translation. Heavy models load once, on first use."""
import os
import re
import threading
from functools import lru_cache

CODES = {'hi':'hin_Deva','bn':'ben_Beng','mr':'mar_Deva','ta':'tam_Taml',
         'te':'tel_Telu','ml':'mal_Mlym','pa':'pan_Guru','gu':'guj_Guj','or':'ory_Orya',
         'kn':'kan_Knda','ur':'urd_Arab'}
LEGAL_LANGUAGES = set(CODES) - {'kn','ur'}
RANGES = {'hi':(0x900,0x97f),'mr':(0x900,0x97f),'bn':(0x980,0x9ff),
          'ta':(0xb80,0xbff),'te':(0xc00,0xc7f),'ml':(0xd00,0xd7f),
          'pa':(0xa00,0xa7f),'gu':(0xa80,0xaff),'or':(0xb00,0xb7f),
          'kn':(0xc80,0xcff),'ur':(0x600,0x6ff)}
_LOCK = threading.RLock()
_MODELS = {}

def _online_translator(source,target):
    # Scope the timeout adapter to the provider module; do not alter requests globally.
    import requests
    import deep_translator.google as google_module
    from deep_translator import GoogleTranslator
    class TimedRequests:
        @staticmethod
        def get(*args,**kwargs):
            kwargs.setdefault('timeout',(4,12))
            return requests.get(*args,**kwargs)
    google_module.requests=TimedRequests
    return GoogleTranslator(source=source,target=target)

class TranslationUnavailable(RuntimeError):
    pass

def _has_script(text, language):
    lo, hi = RANGES[language]
    return any(lo <= ord(c) <= hi for c in text)

def _load(legal):
    name = 'law-ai/InLegalTrans-En2Indic-1B' if legal else 'ai4bharat/indictrans2-en-indic-1B'
    if name not in _MODELS:
        try:
            import torch
            from transformers import AutoTokenizer, AutoModelForSeq2SeqLM
            from IndicTransToolkit import IndicProcessor
            token = os.getenv('HF_TOKEN') or None
            device = 'cuda' if torch.cuda.is_available() else 'cpu'
            tokenizer = AutoTokenizer.from_pretrained('ai4bharat/indictrans2-en-indic-1B', trust_remote_code=True, token=token)
            model = AutoModelForSeq2SeqLM.from_pretrained(name, trust_remote_code=True,
                attn_implementation='eager', low_cpu_mem_usage=True, token=token).to(device).eval()
            _MODELS[name] = (torch, tokenizer, model, IndicProcessor(inference=True), device)
        except Exception as exc:
            raise TranslationUnavailable('Translation model could not load. Run setup_translation.cmd; check Hugging Face access, downloads and available memory.') from exc
    return _MODELS[name]

def _sentences(text):
    # Preserve paragraphs and never silently truncate an oversized sentence.
    return [s.strip() for s in re.split(r'(?<=[.!?।])\s+|\n+', text) if s.strip()]

@lru_cache(maxsize=128)
def _translate_uncached(text, language):
    if language == 'en' or not text:
        return text
    if language not in CODES:
        raise TranslationUnavailable('Unsupported translation language.')
    if os.getenv('TRANSLATION_BACKEND','groq').lower() == 'groq':
        return _groq_translate(text, language)
    if os.getenv('TRANSLATION_BACKEND','inlegaltrans').lower() == 'google':
        try:
            from deep_translator import GoogleTranslator
            output=_online_translator('en',language).translate(text)
            if not output or not _has_script(output,language):raise ValueError('Wrong language output')
            return output
        except Exception as exc:
            raise TranslationUnavailable('Online translation could not produce the selected language.') from exc
    with _LOCK:
        torch, tokenizer, model, processor, device = _load(language in LEGAL_LANGUAGES)
        target = CODES[language]
        sentences = _sentences(text)
        batch = processor.preprocess_batch(sentences, src_lang='eng_Latn', tgt_lang=target)
        encoded = tokenizer(batch, truncation=False, padding=True, return_tensors='pt', return_attention_mask=True)
        if encoded['input_ids'].shape[-1] > 256:
            raise TranslationUnavailable('An answer sentence is too long to translate safely.')
        with torch.inference_mode():
            generated = model.generate(**encoded.to(device), max_new_tokens=256, do_sample=False, num_beams=1, use_cache=False)
        if any(len(row) >= 256 and int(row[-1]) not in {tokenizer.eos_token_id, tokenizer.pad_token_id} for row in generated):
            raise TranslationUnavailable('Translation exceeded its output limit.')
        with tokenizer.as_target_tokenizer():
            decoded = tokenizer.batch_decode(generated.detach().cpu().tolist(), skip_special_tokens=True, clean_up_tokenization_spaces=True)
        result = processor.postprocess_batch(decoded, lang=target)
        if len(result) != len(sentences) or any(not output.strip() or not _has_script(output, language) for output in result):
            raise TranslationUnavailable('The translation did not produce the selected language.')
        return '\n'.join(result)


@lru_cache(maxsize=128)
def translate_to_english(text, language):
    if not text:
        return text

    # English input does not need translation.
    if text.isascii() and language == 'en':
        return text

    try:
        from deep_translator import GoogleTranslator
        from langdetect import detect

        detected = detect(text)

        if detected == 'en':
            return text

        source = detected if detected in CODES else 'auto'

        if os.getenv('TRANSLATION_BACKEND', 'groq').lower() == 'groq':
            answer = _groq_translate(text, 'en')
        else:
            answer = _online_translator(source, 'en').translate(text)

        if not answer:
            raise ValueError('Empty translation')

        return answer

    except Exception as exc:
        raise TranslationUnavailable(
            'The question could not be translated for law retrieval. '
            'Retry or type it in English.'
        ) from exc


# Persist successful translations across app restarts. Keys include backend and text.
def translate_from_english(text, language):
    if language == 'en' or not text:
        return text
    import hashlib, json
    from pathlib import Path
    backend = os.getenv('TRANSLATION_BACKEND', 'groq').lower()
    key = hashlib.sha256((backend + '\0' + language + '\0' + text).encode()).hexdigest()
    cache_path = Path(__file__).resolve().parent.parent / 'data' / 'translation_cache.json'
    with _LOCK:
        try:
            cache = json.loads(cache_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            cache = {}
        if key in cache:
            return cache[key]
        try:
            prepared = json.loads(cache_path.with_name('prepared_translations.json').read_text(encoding='utf-8'))
            if key in prepared:
                return prepared[key]
        except (OSError, ValueError):
            pass
    output = _translate_uncached(text, language)
    import unicodedata
    def numbers(value):
        normalized = ''.join(str(unicodedata.digit(c)) if c.isdigit() else c for c in value)
        return re.findall(r'\d+(?:[./]\d+)*', normalized)
    if numbers(text) != numbers(output):
        raise TranslationUnavailable('Translation changed a number. Showing the original answer instead.')
    with _LOCK:
        try:
            cache = json.loads(cache_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            cache = {}
        cache[key] = output
        cache = dict(list(cache.items())[-3000:])
        try:
            cache_path.parent.mkdir(exist_ok=True)
            temp = cache_path.with_suffix('.tmp')
            temp.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
            temp.replace(cache_path)
        except OSError:
            pass
    return output


def _groq_translate(text, language):
    from groq import Groq
    names = {
    'en': 'English',
    'hi': 'Hindi',
    'kn': 'Kannada',
    'ta': 'Tamil',
    'te': 'Telugu',
    'ml': 'Malayalam',
    'mr': 'Marathi',
    'bn': 'Bengali',
    'gu': 'Gujarati',
    'pa': 'Punjabi',
    'or': 'Odia',
    'ur': 'Urdu'
}
    key=os.getenv('GROQ_API_KEY','').strip()
    if not key:
        raise TranslationUnavailable('Groq translation: API key is missing.')
    # Shield section/year/penalty numbers from generation.
    numbers=[]
    def shield(match):
        numbers.append(match.group())
        return 'ZXNUM'+str(len(numbers)-1)+'XZ'
    protected=re.sub(r'\d+(?:[./]\d+)*',shield,text)
    try:
        result=Groq(api_key=key,timeout=12,max_retries=0).chat.completions.create(
            model=os.getenv('GROQ_TRANSLATION_MODEL','openai/gpt-oss-20b'),
            messages=[{'role':'system','content':'Translate only into '+names[language]+'. Preserve meaning and all ZXNUM placeholders exactly. Do not answer the question, add facts, summarise, or omit sentences. Output only the translation.'},
                      {'role':'user','content':protected}],
            reasoning_effort='low',temperature=0,max_completion_tokens=1200)
        output=(result.choices[0].message.content or '').strip()
        if getattr(result.choices[0],'finish_reason','stop')=='length':
            raise TranslationUnavailable('Groq translation was incomplete.')
        for i,number in enumerate(numbers):
            marker='ZXNUM'+str(i)+'XZ'
            if output.count(marker)!=1:
                raise TranslationUnavailable('Translation did not preserve a legal number.')
            output=output.replace(marker,number)
        if not output or (language!='en' and not _has_script(output,language)):
            raise TranslationUnavailable('Groq translation returned the wrong language.')
        return output
    except TranslationUnavailable:
        raise
    except Exception as exc:
        status=getattr(exc,'status_code',None)
        reason='usage limit reached' if status==429 else 'connection timed out' if type(exc).__name__=='APITimeoutError' else 'provider request failed'
        raise TranslationUnavailable('Groq translation: '+reason+'.') from exc
