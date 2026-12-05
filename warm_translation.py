from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent/'.env')
from translation.translator import _load
for legal in (True,False):
    _load(legal)
print('Models downloaded. The app will reload them into memory when it starts.')
