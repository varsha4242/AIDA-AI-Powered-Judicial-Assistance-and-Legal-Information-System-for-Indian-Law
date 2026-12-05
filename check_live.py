"""Run with the project's Python; report actual provider results without secrets."""
import os,time,json
from pathlib import Path
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parent
load_dotenv(ROOT/'.env')
os.environ['PRELOAD_TRANSLATION']='0';os.environ['TRANSLATION_BACKEND']='groq'
from translation.translator import translate_from_english
from public_service import _web_answer
from speech_service import synthesize
results=[]
for code in ['en','hi','kn','ta','te','ml']:
 t=time.perf_counter()
 try:
  answer=translate_from_english('Section 420 has a maximum penalty of 7 years and a fine.',code)
  entry={'language':code,'translation':'generated; native review required','text':answer,'translation_seconds':round(time.perf_counter()-t,2)}
 except Exception as e:
  entry={'language':code,'translation':'failed','error':type(e).__name__+': '+str(e),'translation_seconds':round(time.perf_counter()-t,2)}
 results.append(entry);print(json.dumps(entry,ensure_ascii=False),flush=True)
try:
 t=time.perf_counter();a,r=_web_answer('What is the procedure to adopt a child in India?','en',[])
 entry={'search':'generated; claims require verification','seconds':round(time.perf_counter()-t,2),'answer':a,'sources':r}
except Exception as e:
 entry={'search':'failed','error':type(e).__name__,'status':getattr(e,'status_code',None)}
results.append(entry);print(json.dumps(entry,ensure_ascii=False),flush=True)
(ROOT/'live_checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print('Audio playback still needs testing using Listen in the browser.')
