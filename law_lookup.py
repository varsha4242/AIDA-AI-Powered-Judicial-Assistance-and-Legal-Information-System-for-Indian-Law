"""Act-qualified lookup; never select another Act solely by section number."""
import re
FAMILIES = {
 'ipc':'indian penal code|\\bipc\\b', 'bns':'bharatiya nyaya sanhita|\\bbns\\b',
 'bnss':'bharatiya nagarik suraksha sanhita|\\bbnss\\b',
 'bsa':'bharatiya sakshya adhiniyam|\\bbsa\\b', 'crpc':'code of criminal procedure|\\bcrpc\\b',
 'article':'constitution', 'pocso':'protection of children from sexual offences|pocso',
 'ndps':'narcotic drugs|ndps', 'it':'information technology',
}
def parse_query(query):
 q=query.lower().strip()
 aliases={'indian penal code':'ipc','bharatiya nyaya sanhita':'bns',
 'bharatiya nagarik suraksha sanhita':'bnss','bharatiya sakshya adhiniyam':'bsa',
 'code of criminal procedure':'crpc','information technology act':'it'}
 for old,new in aliases.items():q=q.replace(old,new)
 family=next((f for f in FAMILIES if re.search(r'\b'+f+r'\b',q)),None)
 match=re.search(r'\b(?:section|sec\.?|article)\s*(\d+[a-z]?(?:\s*\(\s*(?:\d+[a-z]?|[a-z])\s*\))*)',q)
 if not match and family:match=re.search(r'\b'+family+r'\s*(?:act\s*)?(\d+[a-z]?(?:\s*\(\s*(?:\d+[a-z]?|[a-z])\s*\))*)',q)
 if not match:return None
 return family,re.sub(r'\s','',match.group(1))
def normalize_section(value):
 return re.sub(r'^(?:section|sec\.?|article)\s*','',str(value).strip().lower()).replace(' ','')
def exact_rows(query,laws):
 parsed=parse_query(query)
 if not parsed or not parsed[0]:return laws.iloc[0:0]
 family,number=parsed
 subset=laws[laws['Law Name / Act Name'].astype(str).str.contains(FAMILIES[family],case=False,regex=True,na=False)]
 return subset[subset['Section / Article Number'].map(normalize_section)==number]
