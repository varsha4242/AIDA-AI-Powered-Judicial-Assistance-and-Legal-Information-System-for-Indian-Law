"""Prepare translations sequentially and resume using saved successful results."""
import os,argparse,json,time
from pathlib import Path
from dotenv import load_dotenv
import pandas as pd
ROOT=Path(__file__).resolve().parent
load_dotenv(ROOT/'.env');os.environ['PRELOAD_TRANSLATION']='0';os.environ['TRANSLATION_BACKEND']='groq'
from translation.translator import translate_from_english,TranslationUnavailable
from public_service import public_answer
parser=argparse.ArgumentParser();parser.add_argument('--all',action='store_true');args=parser.parse_args()
laws=pd.read_excel(ROOT/'data/Indian_Laws.xlsx')
if args.all:
 rows=laws
else:
 rows=laws[laws['Section / Article Number'].astype(str).str.contains(r'^Section (?:420|103)$',regex=True)]
report=[]
for _,row in rows.iterrows():
 question=str(row['Law Name / Act Name'])+' '+str(row['Section / Article Number'])
 text,refs=public_answer(question,'en',laws,pd.DataFrame())
 if not refs:
  print('Skipped: no local answer for '+question,flush=True);continue
 for code in ['hi','kn','ta','te','ml']:
  t=time.perf_counter()
  try:
   answer=translate_from_english(text,code)
   report.append({'question':question,'language':code,'text':answer,'seconds':round(time.perf_counter()-t,2),'review_status':'Machine translation; requires native-language review'})
   (ROOT/'data'/'prepared_language_review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
   print(question+' '+code+' saved ('+str(round(time.perf_counter()-t,2))+'s)',flush=True)
  except TranslationUnavailable as e:
   print(str(e)+' Preparation stopped; saved translations remain available. Rerun later to resume.',flush=True)
   raise SystemExit(1)
print('Preparation finished. Review data/prepared_language_review.json before relying on these translations.')
