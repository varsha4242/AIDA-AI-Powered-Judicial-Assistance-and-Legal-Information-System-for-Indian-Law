"""Optional supported Azure REST speech; keys remain on the server."""
from functools import lru_cache
import os,re
from html import escape
import requests
LOCALES={x:x+'-IN' for x in ('en','hi','kn','ta','te','ml','mr','bn','gu','pa','or','ur')}
def azure_synthesize(text, language):
    key=os.getenv('AZURE_SPEECH_KEY','').strip();region=os.getenv('AZURE_SPEECH_REGION','').strip()
    if not key or not region: raise ValueError('Server speech is not configured. A matching browser voice is required, or configure Azure Speech on the server.')
    if not re.fullmatch(r'[a-z0-9-]+',region): raise ValueError('Invalid speech region.')
    locale=LOCALES.get(language)
    if not locale: raise ValueError('Unsupported speech language.')
    base=f'https://{region}.tts.speech.microsoft.com'
    headers={'Ocp-Apim-Subscription-Key':key}
    r=requests.get(base+'/cognitiveservices/voices/list',headers=headers,timeout=(4,10));r.raise_for_status()
    voices=[v for v in r.json() if v.get('Locale')==locale and v.get('VoiceType')=='Neural']
    if not voices: raise ValueError('This speech region has no matching voice for the selected language.')
    voice=voices[0]['ShortName']
    body=f'<speak version="1.0" xml:lang="{locale}"><voice name="{escape(voice,quote=True)}">{escape(text)}</voice></speak>'
    r=requests.post(base+'/cognitiveservices/v1',headers={**headers,'Content-Type':'application/ssml+xml','X-Microsoft-OutputFormat':'audio-24khz-48kbitrate-mono-mp3'},data=body.encode('utf-8'),timeout=(4,15));r.raise_for_status()
    return r.content


@lru_cache(maxsize=64)
def synthesize(text,language):
    backend=os.getenv('SPEECH_BACKEND','auto').lower()
    if backend=='azure' or (backend=='auto' and os.getenv('AZURE_SPEECH_KEY') and os.getenv('AZURE_SPEECH_REGION')):
        return azure_synthesize(text,language)
    from gtts import gTTS
    from gtts.lang import tts_langs
    from io import BytesIO
    if language not in tts_langs():
        raise ValueError('Free server speech does not support this language. Configure Azure Speech or use a matching browser voice.')
    stream=BytesIO()
    try:
        gTTS(text,lang=language,timeout=(4,8)).write_to_fp(stream)
    except Exception:
        stream=BytesIO()
        gTTS(text,lang=language,tld='co.in',timeout=(4,8)).write_to_fp(stream)
    return stream.getvalue()

# Reuse successful audio across restarts instead of repeatedly contacting TTS.
_generate_audio = synthesize

def synthesize(text, language):
    import hashlib
    from pathlib import Path
    backend=os.getenv('SPEECH_BACKEND','auto').lower()
    key=hashlib.sha256((backend+'\0'+language+'\0'+text).encode()).hexdigest()
    folder=Path(__file__).resolve().parent/'data'/'speech_cache'
    path=folder/(key+'.mp3')
    try:
        audio=path.read_bytes()
        if audio:return audio
    except OSError:
        pass
    audio=_generate_audio(text,language)
    if not audio:raise ValueError('Speech service returned empty audio.')
    try:
        folder.mkdir(parents=True,exist_ok=True)
        path.write_bytes(audio)
    except OSError:
        pass
    return audio
