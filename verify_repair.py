import os,tempfile,unittest,sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
from translation import translator as tr
import speech_service as ss
class Checks(unittest.TestCase):
 def test_all_five_scripts_and_numbers(self):
  scripts={'hi':'धारा','kn':'ವಿಭಾಗ','ta':'பிரிவு','te':'సెక్షన్','ml':'വകുപ്പ്'}
  for code,word in scripts.items():
   with self.subTest(language=code),patch.dict(os.environ,{'GROQ_API_KEY':'test'}),patch('groq.Groq') as client:
    client.return_value.chat.completions.create.return_value=NS(choices=[NS(message=NS(content=word+' ZXNUM0XZ / ZXNUM1XZ'),finish_reason='stop')])
    self.assertEqual(tr._groq_translate('Section 420 / 1860',code),word+' 420 / 1860')
 def test_corruption_rejected(self):
  with patch.dict(os.environ,{'GROQ_API_KEY':'test'}),patch('groq.Groq') as client:
   client.return_value.chat.completions.create.return_value=NS(choices=[NS(message=NS(content='धारा 40'),finish_reason='stop')])
   with self.assertRaises(tr.TranslationUnavailable):tr._groq_translate('Section 420','hi')
 def test_persisted_speech(self):
  with tempfile.TemporaryDirectory() as d,patch.object(ss,'__file__',str(Path(d)/'speech_service.py')),patch.object(ss,'_generate_audio',return_value=b'mp3') as generate:
   self.assertEqual(ss.synthesize('नमस्ते','hi'),b'mp3');self.assertEqual(ss.synthesize('नमस्ते','hi'),b'mp3');self.assertEqual(generate.call_count,1)
 def test_launcher_retains_environment(self):
  text=(Path(__file__).parent/'run_fast.cmd').read_text()
  self.assertIn('.venv\\Scripts\\python.exe app.py',text);self.assertIn('TRANSLATION_BACKEND=groq',text);self.assertNotIn('pip install',text)
unittest.main()
