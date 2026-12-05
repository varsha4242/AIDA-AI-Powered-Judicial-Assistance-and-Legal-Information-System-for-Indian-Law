"""Run locally; reports configuration without exposing keys or passwords."""
from pathlib import Path
import argparse
from dotenv import load_dotenv
import os
import time
load_dotenv(Path(__file__).resolve().parent / '.env')
parser=argparse.ArgumentParser();parser.add_argument('--translation',action='store_true');parser.add_argument('--groq',action='store_true');args=parser.parse_args()
print('Groq key configured:', bool(os.getenv('GROQ_API_KEY','').strip()))
print('Translation model: InLegalTrans (nine languages); IndicTrans2 (Kannada/Urdu).')
if args.translation:
    from translation.translator import translate_from_english
    failures=[]
    for code in ['hi','bn','mr','ta','te','ml','pa','gu','or','kn','ur']:
        started=time.perf_counter()
        try:
            answer=translate_from_english('This law protects children.',code)
            print(code, 'seconds=',round(time.perf_counter()-started,2),'OK:', answer)
        except Exception as error:
            print(code, 'FAILED:', str(error));failures.append(code)
    if failures: raise SystemExit(1)
if args.groq:
    from public_service import _web_answer
    from public_service import provider_error
    try:
        answer,sources=_web_answer('What does Article 21 of the Constitution of India protect?', 'en', [])
        print(answer)
        print('Source URLs returned:',len(sources))
    except Exception as error:
        print('Groq check failed:', type(error).__name__, 'status=',getattr(error,'status_code',None))
        print(provider_error(error))
        raise SystemExit(1)
