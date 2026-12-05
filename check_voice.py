"""Live server-audio checks; does not claim pronunciation or browser playback quality."""
import json,time
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent/'.env')
from speech_service import synthesize
samples={'en':'Hello.','hi':'नमस्ते।','kn':'ನಮಸ್ಕಾರ.','ta':'வணக்கம்.','te':'నమస్కారం.','ml':'നമസ്കാരം.','mr':'नमस्कार.','bn':'নমস্কার।','gu':'નમસ્તે.','pa':'ਸਤ ਸ੍ਰੀ ਅਕਾਲ।','or':'ନମସ୍କାର।','ur':'سلام۔'}
results=[]
for language,text in samples.items():
 started=time.perf_counter()
 try:
  audio=synthesize(text,language);status='Audio generated' if len(audio)>100 else 'Empty audio'
 except Exception as error:status='FAILED: '+type(error).__name__
 result={'language':language,'seconds':round(time.perf_counter()-started,2),'status':status};results.append(result);print(result,flush=True)
Path('voice_check_results.json').write_text(json.dumps(results,indent=2))
