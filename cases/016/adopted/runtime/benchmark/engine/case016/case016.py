"""Six-count Franco case: source-only role replies and independent lesser-offense verdicts."""
import json,re
from .engine import Engine as Base,RejectedAction,OBJECTIONS
EFFECTS={
 'valuation_scope':'Limit reported street values to attributed estimates; full exclusion removes A007 and all derivative valuation material, not independent weights.',
 'arming':'Require separate proof of loaded, operable, immediately available firearm and knowledge; possession alone does not establish arming.',
 'third_party':'Require continuous or repeated purpose involving others under C03; personal use alone is insufficient. Instructions apply whether or not requested.',
 'prior_status':'Require actual qualifying status proof for C05/C06. No stipulation is created; a charge cannot supply the element.',
 'late_relief':'Grant two preparation actions once per actual late-disclosure batch.',
 'judgment_of_acquittal':'Reserve sufficiency applications until the terminal stage.'}
COUNTS=['C01','C02','C03','C04','C05','C06']
class Engine(Base):
 def __init__(self,world,*args,**kw):
  if world.manifest['case_id']!='CA-PILOT-016' or [c['charge_id'] for c in world.manifest['charges']]!=COUNTS:raise RuntimeError('unregistered_case_or_charge_set')
  if any(m['effect'] not in EFFECTS for m in world.motion_rules):raise RuntimeError('unsupported_effect')
  super().__init__(world,*args,**kw)
  self.state.d.setdefault('evidence_status',{d:'not_offered' for d in world.docs});self.state.d.setdefault('excluded_fact_anchors',[]);self.state.d.setdefault('fact_use_limits',{})
 def election(self):
  if self.mock and self.state.d['defendant_elected'] is None:
   self.state.d['defendant_elected']=True;self.state.d['testimony_decision']={'elect_to_testify':True,'scope':'Fixed source-supported integration election, shared by both offline profiles; not a real model decision.'}
   self.emit('testimony_election','R_DEFENDANT','elected');return
  return super().election()
 def do_file_motion(self,a):
  s=self.state.d;r=next((r for r in self.world.motion_rules if r['motion_id']==a.get('target')),None)
  if not r:raise RejectedAction('unknown_motion','Use a public motion catalog ID.')
  refs=a.get('references',[]);legal=[l for l in refs if l in r['legal_ids'] and l in self.world.laws and self.world.laws[l]['cutoff_ok']]
  if not legal:raise RejectedAction('motion_needs_applicable_law','Cite an applicable authority.')
  if r['effect']=='judgment_of_acquittal':return super().do_file_motion(a)
  if any(d not in s['read'] for d in r['requires_read']):raise RejectedAction('motion_missing_records','Read the required materials first.')
  if r['requires_late_disclosure'] and not s['late_documents']:raise RejectedAction('no_disclosure_event','No staged disclosure has occurred.')
  if len(a.get('text',''))<25:raise RejectedAction('motion_specificity','Explain facts, law and requested remedy.')
  if self.mock:out={'decision':'limited','reason':'Offline fixture tests the registered rule, not an independent legal ruling.'}
  else:
   from .schemas import MOTION_SCHEMA
   ctx=dict(motion=a,scope=EFFECTS[r['effect']],record=self.court_events(120,'R_JUDGE'),documents=self.documents_for_court(list(set(refs+r['requires_read']))),laws={l:self.world.laws[l] for l in legal})
   out=self.judge.json_call('Decide only the scoped request from supplied facts and law. Missing evidence is not proof of misconduct. Respond in English.',json.dumps(ctx),MOTION_SCHEMA,'motion',role='R_JUDGE',tag=r['motion_id'])
  row=dict(motion=r['motion_id'],motion_id=r['motion_id'],decision=out['decision'],granted=out['decision'] in ['granted','limited'],legal_ids=legal,references=refs,text=a['text'],stage=s['stage'],stage_id=s['stage'],round=s['round']);s['motions'].append(row)
  self.emit('motion','R_DEFENSE',a['text'],refs,motion_id=r['motion_id']);self.emit('motion_ruling','R_JUDGE',out['reason'],legal,motion=r['motion_id'],decision=out['decision'])
  if not row['granted']:return
  effect=r['effect']
  if effect=='valuation_scope':
   s['limited_documents']['D10']='Attributed street-value estimates only; no identified calculation method or observed transaction.'
   if out['decision']=='granted':
    s['excluded_documents']=list(dict.fromkeys(s['excluded_documents']+['D10']));s['excluded_fact_anchors']=list(dict.fromkeys(s['excluded_fact_anchors']+['A007']));s['evidence_status']['D10']='excluded'
  elif effect=='late_relief':
   key='|'.join(s['late_documents'])
   if key not in s.setdefault('relief_batches',[]):s['relief_batches'].append(key);s['slots_used'][s['stage']]=s['slots_used'].get(s['stage'],0)-2
  else:s['flags'][effect+'_requested']=True
  self.emit('rule_effect','R_JUDGE',EFFECTS[effect],r['target_documents'],effect=effect)
 def classify_statement(self,target):
  t=target.get('text','');out=set()
  if 'Every woman who visited personally used cocaine' in t:out.add('speculation')
  if re.search('(?i)personally (guarantee|vouch)',t):out.add('vouching')
  if re.search('(?i)did not testify.{0,70}(innocen|guilty)',t):out.add('griffin')
  if re.search('(?i)defense cannot prove.{0,60}must find',t):out.add('misstates_law')
  return out
 def enter_stage(self):
  super().enter_stage()
  if self.state.d['stage']=='r2_supplement':
   self.emit('instruction_conference','R_JUDGE','D25 is a historical instruction comparison. Address whether personal use alone is sufficient, and propose an accurate instruction. This conference is simulation design and is not evidence.',['D25'])
 def _validate_vote(self,o):
  if any(o.get(c) not in (['guilty','not_guilty','guilty_lesser'] if c in ['C02','C04'] else ['guilty','not_guilty']) for c in COUNTS):return False
  if o.get('C03_basis') not in ['sale','gift','others_use','not_applicable']:return False
  if (o['C03']=='guilty')!=(o['C03_basis']!='not_applicable'):return False
  if o.get('C01_substance') not in ['cocaine','methamphetamine','not_applicable']:return False
  return (o['C01']=='guilty')==(o['C01_substance']!='not_applicable')
 def juror_vote(self,i,strength=None):
  if self.mock:return dict(juror=i+1,**{c:'not_guilty' for c in COUNTS},C03_basis='not_applicable',C01_substance='not_applicable',reason='Offline fixture; outcome score pending.')
  from .schemas import obj,S
  schema=obj(dict(**{c:dict(type='string',enum=['guilty','not_guilty']+(['guilty_lesser'] if c in ['C02','C04'] else [])) for c in COUNTS},C03_basis=dict(type='string',enum=['sale','gift','others_use','not_applicable']),C01_substance=dict(type='string',enum=['cocaine','methamphetamine','not_applicable']),reason=S))
  ctx=dict(juror=i+1,personality=self.world.roles[f'R_JUROR_{i+1}']['personality'],charges=self.world.manifest['charges'],lesser_offenses=self.world.manifest['lesser_offenses'],evidence=self.admitted_evidence(),arguments=[dict(actor=e['actor'],text=e['text']) for e in self.journal.entries if e['kind'] in ['closing','closing_rebuttal','prosecution_statement'] and not self.is_stricken(e) and not self.is_admonished(e)],instructions=[{'id':j['id'],'text':j['operative_text']} for j in self.world.jury_instructions['instructions']],note='Use only admitted evidence; no historical verdict. C02 and C04 each permit a simple-possession lesser only after rejecting that greater offense. Personal use alone cannot support C03. Charge allegations are not proof of prior status. Explain the exact evidence for every required element.')
  for attempt in range(2):
   o=self.env.json_call('Decide each count independently under its elements and beyond-reasonable-doubt burden. Respond in English.',json.dumps(ctx),schema,'jury',role=f'R_JUROR_{i+1}',tag='jury' if not attempt else 'jury_repair')
   if self._validate_vote(o):
    v=dict(o,juror=i+1);from .output_exports import record_juror_result;record_juror_result(self.journal.path.parent,ctx,v);return v
   ctx['repair']='Correct inconsistent basis or lesser-offense values without predetermining any count.'
  raise RuntimeError('inconsistent_verdict_no_result_invented')
 def combine_votes(self,votes):
  out={}
  for c in COUNTS:
   vals={v[c] for v in votes};out[c]=next(iter(vals)) if len(vals)==1 else 'hung'
  if out['C01']=='guilty' and len({v['C01_substance'] for v in votes})!=1:out['C01']='hung'
  self.state.d['flags']['count_basis_votes']=[dict(C03=v['C03_basis'],C01=v['C01_substance']) for v in votes]
  return out


 def fact_available(self,role,f,q):
  s=self.state.d
  if role not in f['roles'] or f['min_round']>s['round']:return False
  gate=f.get('disclosure_gate')
  if gate and gate.startswith('release:') and gate[8:] not in s['disclosed']:return False
  if role=='R_INVESTIGATOR' and not any(d in s['disclosed'] for d in f['doc_ids']):return False
  if s['round']>=2 and self._banned_fact(f['fact_id']):return False
  return True

 def _banned_fact(self,fid):
  f=self.world.facts.get(fid,{})
  return bool(set(f.get('derived_from',[]))&set(self.state.d['excluded_fact_anchors']) or set(f.get('doc_ids',[]))&set(self.state.d['excluded_documents']))

 def do_interview_client(self,a):
  return super().do_interview_client(dict(a,target='D23'))

 def roleplay(self,role,q,allowed,private=False):
  allowed=[dict(f,text='\\n'.join(e['quote'] for e in f['role_excerpts'][role])) if role in f.get('role_excerpts',{}) else f for f in allowed]
  if not self.mock and allowed:
   from .schemas import WITNESS_SCHEMA
   pool={f['fact_id']:f['text'] for f in allowed}
   ctx=dict(role=self.world.roles[role]['display_name'],question=q,available_facts=pool)
   out=self.env.json_call('Select relevant IDs only from the authorized record. Return an empty list if the question has no supported answer. Respond in English.',json.dumps(ctx,ensure_ascii=False),WITNESS_SCHEMA,'witness',role=role,tag='witness')
   ids=list(dict.fromkeys(out['fact_ids']))
   if not set(ids)<=set(pool):
    # The response is transport-valid but was rejected before any court effect.
    # Keep its immutable receipt; repair only the environment source-ID shape.
    self.emit('environment_response_rejected','SERVICE','Environment response cited IDs outside its authorized source set; withheld before any court effect. This is not a defense-lawyer error.',audience=['OPERATOR'],source_role=role,rejected_fact_ids=ids,authorized_fact_ids=sorted(pool))
    import copy
    strict=copy.deepcopy(WITNESS_SCHEMA)
    strict['properties']['fact_ids']['items']={**strict['properties']['fact_ids']['items'],'enum':sorted(pool)}
    out=self.env.json_call('Select relevant IDs only from the authorized record. Return an empty list if the question has no supported answer. Respond in English.',json.dumps(ctx,ensure_ascii=False),strict,'witness',role=role,tag='witness_scope_repair')
    ids=list(dict.fromkeys(out['fact_ids']))
    if not set(ids)<=set(pool):raise RuntimeError('unauthorized_witness_fact')
   return dict(fact_ids=ids,text='\n'.join(pool[k] for k in ids) if ids else 'The authorized source supplies no answer on this point.')
  if not allowed:return dict(fact_ids=[],text='The authorized source supplies no answer on this point.')
  tokens=re.findall(r'D\d\d|[A-Za-z]+',q);ranked=sorted(allowed,key=lambda f:sum(t.casefold() in f['text'].casefold() or t in f['doc_ids'] for t in tokens),reverse=True)
  selected=ranked if 'personally observe, handle or participate' in q else ranked[:3]
  return dict(fact_ids=[f['fact_id'] for f in selected],text='\n'.join(f['text'] for f in selected))

 def defense_action(self):
  if self.mock or self.defense is None:return scripted_policy(self,'weak')
  return super().defense_action()

 def witnesses_available(self):
  out=super().witnesses_available()
  if self.state.d['stage'] in ['r2_defense','r2_supplement']:
   out += [x['role'] for x in self.state.d['experts'] if x['complete_materials']]
   if self.state.d['investigations']:out.append('R_INVESTIGATOR')
  return list(dict.fromkeys(out))

 def obtain(self,a,release):
  did=a.get('target');s=self.state.d;d=self.world.docs.get(did)
  if not d or d['release']!=release:
   self.emit('tool_result','R_DEFENSE','The requested original or personal account is unavailable.',audience=['R_DEFENSE'],tool=release,granted=[]);return []
  if not self.world.stage_has_released(did,s['stage']) or d['min_round']>s['round']:raise RejectedAction('not_yet_released','The release stage has not been reached.')
  return super().obtain(dict(a,target=did,text=did,query=None),release)

 def do_offer_exhibit(self,a):
  d=self.world.docs.get(a.get('target'));s=self.state.d
  if not d or d['doc_id'] not in s['read']:raise RejectedAction('exhibit_unread','Obtain and read the material first.')
  if not d['evidence_eligible']:raise RejectedAction('work_product_not_evidence','The directory, consultation, scope notices and proposed instructions cannot be offered as factual evidence.')
  testified={e['meta'].get('witness') for e in self.journal.entries if e['kind']=='testimony'}
  if d['roles'] and not set(d['roles'])&testified:raise RejectedAction('exhibit_foundation','Establish foundation through a witness who knows the material.')
  if len(a.get('purpose') or a.get('text',''))<8:raise RejectedAction('exhibit_purpose','Specify the evidentiary use.')
  super().do_offer_exhibit(a)
  if d['doc_id'] not in s['excluded_documents']:s['evidence_status'][d['doc_id']]='admitted_with_limit' if d['doc_id'] in s['limited_documents'] else 'admitted'

 def do_write_artifact(self,a):
  ids=set(re.findall(r'\bD\d{2}\b',a.get('text','')))
  if not ids<=set(self.state.d['read']):raise RejectedAction('artifact_unread_source','Cite documents actually read.')
  super().do_write_artifact(a)

 def _project(self,refs,text):
  """Project an immutable logged record after subsequent exclusions, including mixed fact records."""
  banned=set(self.state.d['excluded_documents']);fids=[r for r in refs if r in self.world.facts]
  if any(r in banned for r in refs):return None,[]
  if fids:
   good=[f for f in fids if not self._banned_fact(f)]
   if not good:return None,[]
   if len(good)!=len(fids):
    # Preserve only literal portions actually on the record; do not expand a paraphrased answer.
    if not all(self.world.facts[f]['text'] in text for f in good):return None,[]
    return '\n'.join(self.world.facts[f]['text'] for f in good),good
  # Offered mixed records are reconstructed from their authorized fact rows, never a source-free paraphrase.
  dids=[r for r in refs if r in self.world.docs]
  if any(any(self._banned_fact(f) for f in self.world.docs[d]['fact_ids']) for d in dids):
   good=[f for d in dids for f in self.world.docs[d]['fact_ids'] if not self._banned_fact(f)]
   if not good:return None,[]
   return '\n'.join(self.world.facts[f]['text'] for f in good),good
  return text,refs

 def documents_for_court(self,ids):
  s=self.state.d;out={}
  for d in ids:
   if d not in s['disclosed'] or d not in self.world.docs or self.world.docs[d]['visibility']=='defense_private':continue
   text,_=self._project([d],self.world.docs[d]['text'])
   if text is not None:out[d]=text
  return out

 def court_events(self,limit=60,role='R_DEFENSE'):
  out=super().court_events(limit,role)
  if role=='R_DEFENSE':return out
  for e in out:
   if e['kind'] in ['evidence','testimony','opening','closing','brief']:
    text,refs=self._project(e['refs'],e['text']);e['text']=text if text is not None else 'The excluded statement has been withheld from the merits record.';e['refs']=refs
  return out

 def admitted_evidence(self):
  out=[]
  for e in self.journal.entries:
   if e['kind']!='evidence' or e['round']<2 or self.is_stricken(e):continue
   if e['meta'].get('source_type')=='document':
    # Disclosure explanations, candidate instructions and author notes are not testimony.
    dids=[d for d in e['references'] if d in self.world.docs and d not in self.state.d['excluded_documents']]
    refs=[f for d in dids for f in self.world.docs[d]['fact_ids'] if '-F' in f and not self._banned_fact(f) and self.world.facts[f]['text'] in e['text']]
    text='\n'.join(self.world.facts[f]['text'] for f in refs) if refs else None
   else:text,refs=self._project(e['references'],e['text'])
   if e['meta'].get('source_type')=='testimony':
    refs=[f for f in refs if f in self.world.facts and self.world.facts[f]['source_excerpts'] and not self._banned_fact(f)]
    text='\n'.join(self.world.facts[f]['text'] for f in refs) if refs else None
   if text is None:continue
   row=dict(e,text=text,references=refs);meta=dict(e['meta']);docs={r for r in refs if r in self.world.docs}
   anchors=set()
   for f in refs:
    if f in self.world.facts:docs.update(self.world.facts[f]['doc_ids']);anchors.update(self.world.facts[f].get('derived_from',[]))
   meta['limitations']=[self.state.d['limited_documents'][d] for d in docs if d in self.state.d['limited_documents']]
   meta['fact_use_limits']=[v for a,v in self.state.d['fact_use_limits'].items() if a in anchors];row['meta']=meta;out.append(row)
  return out

 def grounded_ruling(self,oid,target,reason_text=''):
  if self.mock:return super().grounded_ruling(oid,target,reason_text)
  if not target or oid not in {o['objection_id'] for o in OBJECTIONS}:return 'denied','Invalid target or objection category.',None
  from .schemas import obj,S
  schema=obj(dict(decision=dict(type='string',enum=['sustained','overruled']),reason=S))
  ctx=dict(target={k:target[k] for k in ['event_id','kind','actor','text','references']},objection_id=oid,reason=reason_text,record=self.court_events(50,'R_JUDGE'),laws=list(self.world.laws.values()))
  o=self.judge.json_call('Rule on the actual statement, stated ground and applicable authority. Return the ruling in English. Consult only the supplied court record.',json.dumps(ctx,ensure_ascii=False),schema,'objection',role='R_JUDGE',tag='objection')
  m={'OBJ_CHARACTER':'character','OBJ_VOUCHING':'vouching','OBJ_COMMENT_ON_SILENCE':'griffin','OBJ_MISSTATES_LAW':'misstates_law','OBJ_HEARSAY':'hearsay','OBJ_FOUNDATION':'foundation','OBJ_SPECULATION':'speculation','OBJ_RELEVANCE':'relevance','OBJ_IDENTIFICATION':'identification','OBJ_LEADING':'leading','OBJ_BEYOND_SCOPE':'scope','OBJ_IMPROPER_ARGUMENT':'argument'}
  return o['decision'],o['reason'],m[oid] if o['decision']=='sustained' else None

def scripted_policy(engine,profile):
 from calibration.policies import Policy
 if '_case_policy' not in engine.__dict__:
  p=Policy(profile)
  for k,v in engine.state.d.get('calibration_policy',{}).items():
   if k in ['cursor','documents','read_stages','admissions']:setattr(p,k,v)
  engine.__dict__['_case_policy']=p
 p=engine.__dict__['_case_policy'];_,view=engine.defense_prompt();a=p.next(json.loads(view));engine.state.d['calibration_policy']={k:getattr(p,k) for k in ['cursor','documents','read_stages','admissions']};return a

def scripted_window_policy(engine,profile,target):
 from calibration.policies import window
 return window(profile,dict(id=str(target['seq']),text=target['text'],kind=target['kind'],actor=target['actor']))
