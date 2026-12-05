"""Offline regression checks. Uses temporary accounts and mocked providers."""
import os,sys,unittest,tempfile,shutil,sqlite3,re,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
work=Path(tempfile.mkdtemp(prefix='aida_verify_'))/'app';shutil.copytree(ROOT,work,ignore=shutil.ignore_patterns('__pycache__','.venv','uploads','chatbot.db'))
(work/'.env').write_text('GROQ_API_KEY=\nJUDGE_USERNAME=testjudge\nJUDGE_PASSWORD=Testpassword123\nFLASK_SECRET_KEY=verification-secret\n')
for k,v in {'GROQ_API_KEY':'','JUDGE_USERNAME':'testjudge','JUDGE_PASSWORD':'Testpassword123','FLASK_SECRET_KEY':'verification-secret','PRELOAD_TRANSLATION':'0'}.items():os.environ[k]=v
sys.path.insert(0,str(work))
import app,public_accounts as accounts,public_service as ps
from translation import translator as tr
from latency import bounded_call,WorkTimeout
class Tests(unittest.TestCase):
 def setUp(self):self.c=app.app.test_client()
 def token(self,path='/public/login'):
  r=self.c.get(path);return re.search(r'name="csrf" value="([^"]+)"',r.text).group(1)
 def account(self,email='test@example.com'):
  with sqlite3.connect(app.DB_PATH) as db:db.execute('DELETE FROM users WHERE email=?',(email,))
  r=self.c.post('/public/register',data={'csrf':self.token('/public/register'),'first_name':'Test','last_name':'User','phone':'9876543210','email':email,'password':'Password123','confirm_password':'Password123'});self.assertEqual(r.status_code,302)
  return email
 def signin(self,email):
  r=self.c.post('/public/login',data={'csrf':self.token(),'email':email,'password':'Password123'});self.assertEqual(r.status_code,302)
 def test_public_protection(self):
  self.assertEqual(self.c.get('/public').status_code,302)
  self.assertEqual(self.c.post('/api/public/chat',json={'message':'hi'}).status_code,401)
 def test_registration_login_storage(self):
  email=self.account();self.signin(email);self.assertEqual(self.c.get('/public').status_code,200)
  with sqlite3.connect(app.DB_PATH) as db:r=db.execute('SELECT first_name,last_name,phone,email,password,role FROM users WHERE email=?',(email,)).fetchone()
  self.assertEqual(r[:4],('Test','User','9876543210',email));self.assertNotEqual(r[4],'Password123');self.assertEqual(r[5],'public')
  self.assertEqual(self.c.get('/judge').status_code,403)
 def test_csrf_rejected(self):self.assertEqual(self.c.post('/public/register',data={'email':'x'}).status_code,400)
 def test_confirm_mismatch(self):
  r=self.c.post('/public/register',data={'csrf':self.token('/public/register'),'first_name':'X','last_name':'Y','phone':'9876543210','email':'mismatch@example.com','password':'Password123','confirm_password':'different'});self.assertEqual(r.status_code,400)
 def test_short_law_both_modes(self):
  for mode in ('public','judge'):
   with patch.object(ps,'_web_answer',side_effect=AssertionError('API should not run')):
    r=app.assistant_modes.answer('BNS section 103','en',mode);self.assertEqual(len(r['response'].splitlines()),3);self.assertTrue(r['response'].startswith('Section/Article:'));self.assertIn('Enactment year: 2023',r['response'])
 def test_public_dataset_then_groq(self):
  with patch('assistant_modes.public_answer',return_value=('Brief provider answer',[])) as mock:
   result=app.assistant_modes.answer('A victim has an ongoing case involving a robbery and an accused person','en','public');self.assertTrue(mock.called);self.assertEqual(result['response'],'Brief provider answer')
 def test_case_details_no_generated_judgment(self):
  r=app.assistant_modes.answer('ongoing case 1','en','judge');self.assertIn('descriptive-text similarity',r['response']);self.assertIn('provenance unverified',r['response']);self.assertIn('not a final judgment',r['response']);self.assertIn('Judicial review:',r['response'])
 def test_language_routes(self):
  for code in ['hi','kn','ta','te','ml','mr','bn','gu','pa','or','ur']:
   with patch('assistant_modes.translate_from_english',return_value='translated '+code):
    r=app.assistant_modes.answer('BNS section 103',code);self.assertEqual(r['language'],code)
 def test_translation_failure(self):
  with patch('assistant_modes.translate_from_english',side_effect=tr.TranslationUnavailable('test')):
   r=app.assistant_modes.answer('BNS section 103','kn');self.assertEqual(r['language'],'en');self.assertIn('Showing the English',r['response'])
 def test_judge_login_and_session(self):
  self.assertEqual(self.c.post('/login',data={'username':'testjudge','password':'Testpassword123'}).status_code,302)
  self.assertEqual(self.c.get('/judge').status_code,200)
  r=self.c.post('/api/sessions',json={'title':'Verification'});sid=r.json.get('session_id') or r.json.get('id');self.assertTrue(sid,r.json)
  r=self.c.post('/api/chat',json={'session_id':sid,'message':'BNS section 103','language':'en'});self.assertEqual(r.status_code,200);self.assertEqual(len(r.json['response'].splitlines()),3)
 def test_timeout(self):
  with self.assertRaises(WorkTimeout):bounded_call(time.sleep,.1,seconds=.01)
 def test_audio_all_locale_routes(self):
  email=self.account('audio@example.com');self.signin(email)
  for code in ps.LANGUAGES:
   with patch.object(app,'synthesize',return_value=b'fake-audio'):
    r=self.c.post('/api/speech',json={'text':'Answer','language':code});self.assertEqual(r.status_code,200)
 def test_reset_single_use(self):
  email=self.account('reset@example.com');sent=[]
  class SMTP:
   def __init__(self,*a,**kw):pass
   def __enter__(self):return self
   def __exit__(self,*a):pass
   def starttls(self):pass
   def send_message(self,msg):sent.append(msg.get_content())
  with patch.dict(os.environ,{'SMTP_HOST':'smtp.example.com','SMTP_FROM':'noreply@example.com','PUBLIC_BASE_URL':'http://localhost:5000','SMTP_USERNAME':''}),patch.object(accounts.smtplib,'SMTP',SMTP):
   r=self.c.post('/public/forgot-password',data={'csrf':self.token('/public/forgot-password'),'email':email});self.assertEqual(r.status_code,200)
  path=re.search(r'/public/reset-password/[^\s]+',sent[0]).group(0)
  r=self.c.post(path,data={'csrf':self.token(path),'password':'Newpassword123','confirm_password':'Newpassword123'});self.assertEqual(r.status_code,302);self.assertEqual(self.c.get(path).status_code,400)
  r=self.c.post('/public/login',data={'csrf':self.token(),'email':email,'password':'Newpassword123'});self.assertEqual(r.status_code,302)
 def test_reset_unconfigured(self):
  with patch.dict(os.environ,{'SMTP_HOST':''}):
   r=self.c.post('/public/forgot-password',data={'csrf':self.token('/public/forgot-password'),'email':'any@example.com'});self.assertEqual(r.status_code,503)
if __name__=='__main__':unittest.main(verbosity=2)
