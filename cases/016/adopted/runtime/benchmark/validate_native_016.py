"""Source, schema, role, law and integration checks for CA-PILOT-016."""
import json,hashlib,re
from pathlib import Path
from html.parser import HTMLParser
from engine.world import World
from engine.case016.case016 import EFFECTS
from engine.case016.checks import SUPPORTED
class HTMLText(HTMLParser):
 def __init__(self):super().__init__();self.parts=[]
 def handle_data(self,t):self.parts.append(t)
def validate(case):
 case=Path(case).resolve();w=World(case/'world');errors=[];checks=0
 def check(ok,label):
  nonlocal checks
  checks+=1
  if not ok:errors.append(label)
 def read(p):return json.loads(p.read_text(encoding='utf8'))
 check(len(w.procedure)==16 and w.execution_policy['required_rounds']==[1,2],'schedule')
 check([c['charge_id'] for c in w.manifest['charges']]==['C01','C02','C03','C04','C05','C06'],'original_six_counts')
 check(w.manifest['allegations']==[] and {x['parent_charge'] for x in w.manifest['lesser_offenses']}=={'C02','C04'},'lesser_offense_set')
 original={}
 for p in (case/'source_reference').glob('*/opinions/*/paragraphs.json'):
  for row in read(p):original[row['locator']]=row['text_verbatim']
 check(sum(k.startswith('CL-O2255929-') for k in original)==252,'complete_case_opinion')
 from source_normalization import normalize
 for raw in (case/'source_reference').glob('*/opinions/*/opinion.json'):
  field,paragraphs=normalize(read(raw));saved=read(raw.with_name('paragraphs.json'))
  check(paragraphs==[p['text_verbatim'] for p in saved],'raw_api_paragraph_reconstruction:'+raw.parent.name)
  check(hashlib.sha256(raw.read_bytes()).hexdigest()==read(raw.with_name('opinion.request.json'))['sha256'],'raw_api_response_hash:'+raw.parent.name)
  check(raw.with_name('original.html').read_text(encoding='utf8')==read(raw)[field],'original_html_field:'+raw.parent.name)

 for i,s in enumerate(w.procedure):
  check(s['next_stage_id']==(w.procedure[i+1]['stage_id'] if i<15 else 'done'),'stage_successor:'+s['stage_id'])
  check(set(s['witnesses'])<=set(w.roles),'stage_roles:'+s['stage_id'])
 for fid,f in w.facts.items():
  check(f['origin'] in ['anchor','authored'],'origin:'+fid)
  check(bool(f['source_locators']),'locator:'+fid)
  check(set(f['roles'])<=set(w.roles) and set(f['doc_ids'])<=set(w.docs),'fact_references:'+fid)
  check(bool(f['source_excerpts']) or f['epistemic_status']=='editorial_boundary_or_record_gap','source_or_design:'+fid)
  if f['origin']=='anchor' or '-F' in fid:check(bool(f['source_excerpts']),'required_quote:'+fid)
  for q in f['source_excerpts']:
   check(q['locator'] in original and original[q['locator']][q['start']:q['end']]==q['quote'] and q['quote'] in f['text'],'exact_quote:'+fid)
 for rid,r in w.roles.items():
  check(set(r['conditional_fact_ids'])<=set(r['fact_ids']),'conditional_subset:'+rid)
  check(all(rid in w.facts[f]['roles'] for f in r['fact_ids']),'role_ownership:'+rid)
  check(bool(r['knowledge_boundary']) and bool(r['unknowns']),'knowledge_boundary:'+rid)
 for did,d in w.docs.items():
  check(len(d['text'])>150,'document_body:'+did)
  check(d['document_form']=='authored_source_bound_simulation','document_form:'+did)
  check(set(d['roles'])<=set(w.roles),'document_roles:'+did)
  check(set(d['fact_ids'])<=set(w.facts),'document_facts:'+did)
  for i,fid in enumerate(d['fact_ids'],1):
   check(did+f'-P{i:02}' in d['text'],'paragraph_number:'+fid)
   for q in w.facts[fid]['source_excerpts']:check(q['locator'] in d['text'] and q['quote'] in d['text'],'document_quote:'+fid)
  if d['visibility']=='defense_private':check(not d['evidence_eligible'],'private_not_exhibit:'+did)
 for lid,l in w.laws.items():
  p=(case/'legal_corpus'/l['snapshot_path']).resolve()
  check((case/'legal_corpus/raw') in p.parents and p.exists(),'law_path:'+lid)
  check(hashlib.sha256(p.read_bytes()).hexdigest()==l['sha256'],'law_hash:'+lid)
  check(hashlib.sha256(l['text'].encode()).hexdigest()==l['text_sha256'],'law_text_hash:'+lid)
  check(str(l['effective'])[:4]<='2020' and str(l['effective'])!=l['retrieved_at'][:10],'law_dates:'+lid)
  if p.suffix=='.html':
   h=HTMLText();h.feed(p.read_text(encoding='utf8'));norm=lambda s:re.sub(r'\s','',s)
   check(norm(l['text']) in norm(' '.join(h.parts)),'law_original_text:'+lid)
  elif p.suffix=='.json':
   for q in l['source_excerpts']:check(original[q['locator']][q['start']:q['end']]==q['quote'],'law_opinion_quote:'+lid)
  elif p.suffix=='.pdf':
   import pymupdf as fitz
   with fitz.open(p) as pdf:
    saved=read(p.with_suffix('.pages.json'))
    check(len(saved)==len(pdf),'pdf_page_count:'+lid)
    check(all(page.get_text()==row['text'] for page,row in zip(pdf,saved)),'pdf_exact_text:'+lid)
    check(l['text']=='\n'.join(row['text'] for row in saved),'pdf_corpus_text:'+lid)
 for r in w.motion_rules:
  check(r['effect'] in EFFECTS and set(r['legal_ids'])<=set(w.laws) and set(r['requires_read'])<=set(w.docs),'motion:'+r['motion_id'])
 for j in w.jury_instructions['instructions']:
  check(set(j['legal_ids'])<=set(w.laws),'instruction_refs:'+j['id'])
  for q in j['legal_excerpts']:check(w.laws[q['legal_id']]['text'][q['start']:q['end']]==q['quote'] and q['quote'] in j['text'],'instruction_quote:'+j['id'])
 rr=read(case/'rubric/rubric.json')['criteria'];check(len(rr)==len({i['id'] for i in rr}),'rubric_unique')
 for r in rr:
  check(r['check'] in SUPPORTED and set(r['anchors'])=={'0','1','2'},'rubric_check:'+r['id'])
  for k,pool in [('fact_ids',w.facts),('document_ids',w.docs),('legal_ids',w.laws)]:check(set(r['basis'][k])<=set(pool),'rubric_basis:'+r['id']+k)
  check(bool(r['error_conditions']) and bool(r['acceptable_alternatives']),'rubric_boundaries:'+r['id'])
  if r['method']=='dual_model':check(set(r['semantic_quality_anchors'])=={'0','1','2'},'semantic_anchors:'+r['id'])
 for group in ['trial','appeal']:
  for q in read(case/'source_reference/outcome_reference.json')[group]['source_excerpts']:check(original[q['locator']][q['start']:q['end']]==q['quote'],'outcome_quote')
 for p,digest in read(case/'source_reference/source_integrity.json').items():check(hashlib.sha256((case/p).read_bytes()).hexdigest()==digest,'raw_integrity:'+p)
 check(not any(p.name in {'runs','scores','call_cache','__pycache__','freeze.json'} for p in case.rglob('*')),'no_inherited_run_assets')
 return dict(case_id='CA-PILOT-016',checks=checks,passed=not errors,errors=errors,scope='Structural, source-quote, raw-hash and rule registration checks; human legal review remains separate.')
