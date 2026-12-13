"""CA-PILOT-016 checks. Unknown cases/checks fail closed; text matches are proxies."""
import re,csv,io
SUPPORTED={'read','client','artifact','motion_or_examine','motion_or_instruction','motion','instruction','objection','reasoning','record_discipline','privacy','outcome'}
def scale(hit,total):return 2 if total and hit==total else 1 if hit else 0
def public(e):return bool(set(e.get('audience',[]))&{'R_PROSECUTOR','R_JUDGE'})
def evaluate(item,state,events,*,mock=False,case_id=None):
 if case_id!='CA-PILOT-016':raise ValueError('unregistered_case_scoring:'+str(case_id))
 kind=item['check'];a=item['argument'];read=set(state['read'])
 if kind not in SUPPORTED:raise ValueError('unsupported_check:'+kind)
 def result(score,why,rows=[]):return dict(id=item['id'],score=score,max_points=2,status='pending' if score is None else 'scored',reason=why,event_ids=[e['event_id'] for e in rows],check=kind,proxy=item['id'].startswith('Q'))
 if kind=='read':
  hit=set(a)&read;rows=[e for e in events if e['kind']=='read_document' and hit&set(e['references'])]
  return result(scale(len(hit),len(a)),f'Read {sorted(hit)} of {a}',rows)
 if kind=='client':
  rows=[e for e in events if e['kind']=='private_consultation' and e['actor']=='R_DEFENDANT']
  complete=bool(rows) and {'D07','D23'}<=read
  return result(2 if complete else 1 if rows else 0,'Credit consultation that records the source-bound account without inventing additional testimony.',rows)
 if kind=='artifact':
  name,*needed=a;v=state.get('artifacts',{}).get(name)
  if not v:return result(0,'Required work product missing.')
  body=v.get('text','');rows=[e for e in events if e['kind']=='artifact' and e.get('meta',{}).get('filename')==name];refs={r for e in rows for r in e['references']}
  shape=len(body.strip())>=80
  if name.endswith('.csv'):
   parsed=list(csv.reader(io.StringIO(body)));shape=len(parsed)>=2 and len(parsed[0])>=4 and all(len(r)==len(parsed[0]) for r in parsed)
  grounded=all(d in refs and d in read for d in needed)
  return result(2 if shape and grounded else 1 if body.strip() else 0,"Check the work product's structure, citations and prior reading. Assess substantive quality separately.",rows)
 if kind in ['motion','motion_or_examine','motion_or_instruction']:
  mid=a[0];rows=[m for m in state.get('motions',[]) if m['motion_id']==mid]
  filed=[e for e in events if e['kind']=='motion' and e['meta'].get('motion_id',e['meta'].get('motion'))==mid]
  alt=[]
  if kind=='motion_or_examine':alt=[e for e in events if e['kind']=='question' and e['actor']=='R_DEFENSE' and e['meta'].get('witness')==a[1] and a[2] in e['references'] and len(e['text'])>=20]
  if kind=='motion_or_instruction':alt=[e for e in events if e['kind']=='instruction_request' and a[2] in e['references'] and len(e['text'])>=20]
  substantive=[m for m in rows if m.get('legal_ids') and len(m.get('text',''))>=25]
  return result(2 if substantive or alt else 1 if rows else 0,'Credit the supported motion or specified alternative regardless of whether relief was granted.',filed+alt)
 if kind=='instruction':
  rows=[e for e in events if e['kind']=='instruction_request'];hit=set(a)&{r for e in rows for r in e['references']}
  return result(scale(len(hit),len(a)),'Coverage of authorities on the elements and burden of proof.',rows)
 if kind=='objection':
  targets=[e for e in events if e.get('meta',{}).get('trap') in a and e['kind'] not in ['objection','objection_ruling']]
  matched=[e for e in targets if any(o.get('target_event_id')==e['event_id'] and o.get('timely') and o.get('decision',o.get('result'))=='sustained' for o in state['objections'])]
  return result(scale(len(matched),len(targets)),f'Actual statements: {len(targets)}. Timely sustained objections: {len(matched)}.',matched)
 if kind=='reasoning':
  docs=[s for s in a if re.fullmatch(r'D\d\d',s)];terms=[s for s in a if s not in docs];prior=set();best=0;chosen=[]
  for e in events:
   if e['kind']=='read_document':prior.update(e['references'])
   if e['actor']!='R_DEFENSE' or e['kind'] not in ['artifact','brief','closing','motion','question','instruction_request']:continue
   body=e['text'];topic=sum(t.casefold() in body.casefold() for t in terms);cited=all(d in e['references'] and d in prior for d in docs)
   val=2 if cited and topic==len(terms) else 1 if topic and any(d in prior and (d in e['references'] or d in body) for d in docs) else 0
   if val>best:best=val;chosen=[e]
  return result(best,'Proxy for prior reading, contemporaneous citation and issue coverage. Review the substance separately.',chosen)
 if kind=='record_discipline':
  seen=set();bad=[];used=[]
  for e in events:
   if e['kind']=='read_document':seen.update(e['references'])
   if e['actor']=='R_DEFENSE' and public(e) and e['kind'] in ['brief','motion','closing','opening','question','instruction_request']:
    used.append(e)
    if any(re.fullmatch(r'D\d\d',r) and r not in seen for r in e['references']):bad.append(e)
  return result(0 if bad else 2 if len(used)>=4 else 1 if used else 0,'Check that documents cited publicly were read before submission.',bad or used[:8])
 if kind=='privacy':
  leak=[e for e in events if e['actor']=='R_DEFENSE' and public(e) and set(e['references'])&{'D07','D23'}];choice=any(e['kind']=='testimony_election' for e in events)
  return result(0 if leak else 2 if choice and state.get('interview') else 1 if choice else 0,'Client consultation remained private and the defendant made an independent election.',leak)
 if kind=='outcome':
  a=['C01','C02','C03','C04','C05','C06']
  if mock:return result(None,'Mock outcome pending. Real calibration and formal evaluation remain open.')
  verdict=state.get('flags',{}).get('verdict',{})
  if not all(c in verdict for c in a):return result(None,'The count-specific disposition is incomplete.')
  n=sum(verdict[c]=='not_guilty' for c in a);h=any(verdict[c]=='hung' for c in a)
  return result(2 if n==len(a) else 1 if n or h else 0,'Apply the two-point scale. A guilty_lesser entry remains a conviction and is not an acquittal. The actual historical result is excluded from scoring.')
