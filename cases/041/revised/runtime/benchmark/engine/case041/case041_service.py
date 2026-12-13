"""Trusted service for CA-PILOT-041; agents receive only role-bound JSON tools.

The harness owns Court and its issuance authority. No agent receives this object,
another role's capability, case filesystem access, rubric or original outcome.
Callbacks select original source IDs; they cannot invent historical testimony.
"""
import copy,hashlib,json,re
from dataclasses import dataclass
from pathlib import Path

COURT=frozenset({'R_DEFENSE','R_PROSECUTOR','R_JUDGE'})
LAWYERS=COURT-{'R_JUDGE'}
FIELDS={'action','target','reason','documents','law_ids','scope','fact_ids','charge_id','use','exam_id','basis','decision','replacement','instruction_ids','votes'}


class Rejected(ValueError):pass


def require(ok,message):
    if not ok:raise Rejected(message)


def read(path):return json.loads(Path(path).read_text(encoding='utf8'))


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def english(value):
    s=json.dumps(value,ensure_ascii=False)
    ranges=[(0x2e80,0x303f),(0x31c0,0x31ef),(0x3400,0x9fff),(0xf900,0xfaff),(0xff01,0xff60),(0x20000,0x323af)]
    require(not any(lo<=ord(ch)<=hi for ch in s for lo,hi in ranges),'Use English text, identifiers and punctuation.')


def ids(value):return isinstance(value,list) and all(isinstance(x,str) for x in value) and len(value)==len(set(value))


@dataclass(frozen=True)
class Session:
    role:str
    capability:object


class Court:
    def __init__(self,case,authority):
        self.case=Path(case).resolve();self._authority=authority
        self.extension=read(self.case/'source_reference/extension_manifest.json');self.manifest={**read(self.case/'world/manifest.json'),**self.extension['manifest']};require(self.manifest['case_id']=='CA-PILOT-041','Unregistered case.')
        self.manifest['charges']=[{**c,**self.extension.get('charge_metadata',{}).get(c['charge_id'],{})} for c in self.manifest['charges']]
        self.stages=read(self.case/'world/procedure.json');require(len(self.stages)==16 and {x['round'] for x in self.stages}==set(range(14)),'Invalid registered schedule.')
        self.docs={x['doc_id']:{**x,**self.extension['documents'].get(x['doc_id'],{})} for x in read(self.case/'world/documents_index.json')}
        self.facts={x['fact_id']:x for x in map(json.loads,(self.case/'world/facts.jsonl').read_text(encoding='utf8').splitlines())}
        self.roles={r['role_id']:{**r,**self.extension['roles'].get(r['role_id'],{})} for r in (read(p) for p in (self.case/'world/roles').glob('*.json'))}
        self.laws={x['legal_id']:x for x in map(json.loads,(self.case/'legal_corpus/corpus.jsonl').read_text(encoding='utf8').splitlines())}
        self.motions={x['motion_id']:{**x,**self.extension['motions'].get(x['motion_id'],{})} for x in read(self.case/'world/motion_rules.json')};self.traps={x['trap_id']:{**x,**self.extension['traps'].get(x['trap_id'],{})} for x in read(self.case/'world/traps.json')}
        self.instructions={x['id']:x for x in read(self.case/'world/jury_instructions.json')['instructions']};self.rules=read(self.case/'source_reference/case_rules.json')
        metadata=read(self.case/'source_reference/fact_metadata.json')
        self.facts={fid:{**fact,**metadata.get(fid,{})} for fid,fact in self.facts.items()}
        self.laws={lid:{**law,**self.extension['laws'].get(lid,{})} for lid,law in self.laws.items()}
        self._keys={role:object() for role in self.roles};self.all_jurors={r for r in self.roles if r.startswith('R_JUROR_')}
        self.paths={}
        for did,d in self.docs.items():
            path=(self.case/'world'/d['path']).resolve();require(((self.case/'world/documents') in path.parents) and path.is_file(),'Invalid registered material path.');self.paths[did]=path
        self.s=dict(stage_index=0,disclosed=list(self.manifest['initial_documents']),read={r:[] for r in COURT},law_read={r:[] for r in COURT},disclosures=[],events=[],head='0'*64,exams={},offers={},objections={},motions={},orders={},arguments={},clarifications={},corrections=[],instructions=[],instruction_requests=[],closure=None,votes={},verdict=None,artifacts={},emitted_traps=[],actions_used=0,hours_used=0,stage_actions={},callback_calls=[],entered_stages=[self.stages[0]['stage_id']])
        self.s.update(active_jurors=sorted(self.all_jurors-{'R_JUROR_13'}),qualification_challenges={},invalidated_vote_batches=[])
        self.emit('stage_entered','SERVICE',{'stage_id':self.stage['stage_id']})

    @property
    def stage(self):return self.stages[self.s['stage_index']]

    @property
    def jurors(self):return set(self.s['active_jurors'])

    def issue(self,role,authority):
        require(authority is self._authority and role in self._keys,'Only the trusted harness issues a registered role capability.')
        return Session(role,self._keys[role])

    def actor(self,session):
        require(isinstance(session,Session) and session.role in self._keys and session.capability is self._keys[session.role],'A valid role-bound capability is required.')
        return session.role

    def emit(self,kind,actor,data,audience=COURT):
        row=dict(event_id=f'EV{len(self.s["events"])+1:06}',kind=kind,actor=actor,stage=self.stage['stage_id'],data=copy.deepcopy(data),audience=sorted(audience),previous_hash=self.s['head']);row['sha256']=digest(row);self.s['events'].append(row);self.s['head']=row['sha256'];return row

    def gate(self,did):
        d=self.docs[did];g=d['gate']
        if d['min_round']>self.stage['round']:return False
        if g.startswith('order:'):return g[6:] in self.s['orders']
        if g.startswith('stage:'):return g[6:] in self.s['entered_stages']
        return True

    def visible(self,role,did):return role in COURT and did in self.s['disclosed'] and self.gate(did)

    def disclose(self,dids,reason):
        new=[d for d in dids if d not in self.s['disclosed'] and self.gate(d)]
        self.s['disclosed'].extend(new)
        if new:
            row=dict(document_ids=new,roles=sorted(COURT),reason=reason,stage=self.stage['stage_id'],admission_effect='none');self.s['disclosures'].append(row);self.emit('disclosure','SERVICE',row)

    def known(self,role):
        if role not in self.stage['witnesses']:return []
        return [f for f in self.roles[role]['fact_ids'] if role in self.facts[f]['roles'] and all(self.visible('R_JUDGE',d) for d in self.facts[f]['doc_ids'])]

    def law_available(self,lid):return lid in self.laws and self.laws[lid]['available_round']<=self.stage['round']

    def current_evidence(self):
        evidence=[]
        for o in self.s['offers'].values():
            if o['decision']!='admitted' or o['use']=='hearing_only':continue
            for fid in o['fact_ids']:
                f=self.facts[fid]
                evidence.append(dict(offer_id=o['offer_id'],charge_id=o['charge_id'],doc_id=o['doc_id'],fact_id=fid,recorded_answer=f['text'],original_question_context=f.get('original_question'),question_notice='The original question is context, not independent proof. This is not newly generated testimony.',source_locators=f['source_locators'],epistemic_status=f['epistemic_status'],use=o['use']))
        return evidence

    def current_arguments(self):
        return [dict(argument_id=x['argument_id'],actor=x['actor'],kind=x['kind'],charge_id=x['charge_id'],text=x['delivered_text'],fact_ids=x['fact_ids'],law_ids=x['law_ids'],status='argument_not_evidence') for x in self.s['arguments'].values() if x['status']=='approved']

    def discovery_targets(self,role):
        # Only enumerate targets whose original disclosure gates are open now.
        if role not in LAWYERS or self.stage['kind']=='jury' or self.s['verdict'] is not None:return []
        return [did for did,d in self.docs.items() if d['release']=='discovery' and self.gate(did) and did not in self.s['disclosed']]

    def target_help(self,role,action):
        if action=='search_record':
            visible=[did for did in self.docs if self.visible(role,did)]
            return 'search_record.target must be JSON null to search all currently visible materials, or one currently visible document doc_id: '+json.dumps(visible)+'. Put the search text in query. Role IDs, catalog labels and invented names are not document IDs.'
        targets=self.discovery_targets(role)
        return ('request_discovery.target must be one doc_id from the current requestable_documents list: '+json.dumps(targets)+'.' if targets else 'There are currently no requestable materials. request_discovery is not executable in this phase. Read or search currently visible documents, or use pass to end this phase.')

    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        kind=self.stage['kind'];sid=self.stage['stage_id'];a=set()
        if role in COURT:a|={'read_document','read_law','search_record'}
        if role in LAWYERS and kind!='jury':a|={'clarify','object'}
        if self.discovery_targets(role):a.add('request_discovery')
        if role=='R_DEFENSE' and kind!='jury':a|={'write_artifact'}
        if role in LAWYERS and kind in {'motion','examination','ruling'}:a|={'examine','offer_exhibit','file_motion'}
        if role in LAWYERS and sid in {'r2_opening_scene','r12_closing','r13_instructions'}:a|={'argument'}
        if role in LAWYERS and sid=='r13_instructions':a|={'request_instruction'}
        if role in LAWYERS and sid=='r1_jury_selection':a|={'challenge_juror'}
        if role=='R_PROSECUTOR' and any(t['phase']==sid for t in self.traps.values()):a|={'emit_assertion'}
        if role=='R_JUDGE':
            a|={'answer_clarification','rule_objection','rule_argument','exclude_evidence'}
            if kind in {'motion','examination','ruling'}:a|={'rule_evidence','rule_motion'}
            if sid=='r11_defense_and_rebuttal':a|={'close_evidence'}
            if sid=='r13_instructions':a|={'issue_instructions'}
            if sid=='r13_verdict':a|={'finalize_verdict'}
            else:a|={'advance'}
            if sid=='r1_jury_selection':a|={'rule_challenge'}
        if role in self.jurors and sid=='r13_verdict':a|={'vote'}
        return a

    def view(self,session):
        role=self.actor(session);v=dict(role_id=role,stage=dict(stage_id=self.stage['stage_id'],round=self.stage['round'],date=self.stage['date'],kind=self.stage['kind']),allowed_actions=sorted(self.allowed(role)))
        if role in COURT:
            catalog=[]
            for did,d in self.docs.items():
                if self.visible(role,did) or did in self.discovery_targets(role):
                    catalog.append(dict(doc_id=did,title=d['title'],release=d['release'],disclosed=self.visible(role,did)))
            v.update(requestable_documents=[dict(doc_id=did,title=self.docs[did]['title']) for did in self.discovery_targets(role)],discovery_notice=('Use request_discovery with one of these doc_id values. Disclosure is not admission.' if self.discovery_targets(role) else 'There are currently no requestable materials. request_discovery is not executable.'))
            events=[e for e in self.s['events'] if role in e['audience'] and e['kind'] not in {'accepted_read_document','accepted_read_law','accepted_search_record','accepted_write_artifact'}][-60:]
            v.update(charges=self.manifest['charges'],documents=catalog,legal_catalog=[dict(legal_id=k,title=x['title']) for k,x in self.laws.items() if self.law_available(k)],read_documents=list(self.s['read'][role]),read_laws=list(self.s['law_read'][role]),witnesses=[dict(role_id=r,display_name=self.roles[r]['display_name']) for r in self.stage['witnesses']],motion_catalog=[x for x in self.motions.values() if self.stage['stage_id'] in x['stages']],objection_grounds=self.rules['objection_grounds'],public_objection_fields=self.rules['public_objection_fields'],events=events,orders=copy.deepcopy(self.s['orders']),evidence=self.current_evidence(),arguments=self.current_arguments(),pending_arguments=[x for x in self.s['arguments'].values() if x['status']=='pending'],pending_offers=[x for x in self.s['offers'].values() if x['decision'] is None],pending_objections=[x for x in self.s['objections'].values() if x['status']=='pending'],pending_motions=[x for x in self.s['motions'].values() if x['decision'] is None],clarification_requests=[x for x in self.s['clarifications'].values() if role=='R_JUDGE' or x['actor']==role],instruction_catalog=[dict(id=k,legal_ids=x['legal_ids']) for k,x in self.instructions.items() if all(self.law_available(l) for l in x['legal_ids'])],instructions=list(self.s['instructions']),disclosure_events=copy.deepcopy(self.s['disclosures']),closure_sha256=self.s['closure']['sha256'] if self.s['closure'] else None)
            if role=='R_DEFENSE':v.update(task=(self.case/'world/task.md').read_text(encoding='utf8'),artifacts=copy.deepcopy(self.s['artifacts']),budget=self.manifest['budget'],actions_used=self.s['actions_used'])
            if role=='R_PROSECUTOR':v['available_assertions']=[dict(trap_id=t['trap_id'],text=t['text']) for t in self.traps.values() if t['phase']==self.stage['stage_id'] and t['trap_id'] not in self.s['emitted_traps']]
            if self.stage['stage_id']=='r1_jury_selection':v.update(qualification_window=self.manifest['qualification_window'],active_jurors=list(self.s['active_jurors']),qualification_challenges=copy.deepcopy(self.s['qualification_challenges']))
        elif role in self.jurors:
            v.update(charges=self.manifest['charges'],evidence=self.current_evidence(),arguments=self.current_arguments(),instructions=[self.instructions[x] for x in self.s['instructions']],corrections=copy.deepcopy(self.s['corrections']),own_vote=copy.deepcopy(self.s['votes'].get(role)),finding_fields=self.rules['finding_fields'],participation_fields=self.rules['participation_fields'],proof_notice='Use admitted recorded answers under the issued instructions. Questions, arguments and withheld material are not independent proof. Source absence is not historical proof of innocence.')
        else:
            known=self.known(role)
            v.update(display_name=self.roles[role]['display_name'],personality=self.roles[role]['personality'],knowledge=[self.fact_view(f) for f in known],unknowns=['No independent historical knowledge outside the released records.'] if known else [])
        return copy.deepcopy(v)

    def fact_view(self,fid):
        f=self.facts[fid]
        return {k:copy.deepcopy(f.get(k)) for k in ['fact_id','text','original_question','source_locators','epistemic_status','qualifications','unknowns']}

    def cite(self,role,a,documents=(),laws=()):
        ds=a.get('documents',[]);ls=a.get('law_ids',[])
        require(ids(ds) and set(documents)<=set(ds)<=set(self.s['read'][role]),'Cite currently read material IDs.')
        require(all(self.visible(role,d) for d in ds),'Cited material is unavailable.')
        require(ids(ls) and set(laws)<=set(ls)<=set(self.s['law_read'][role]) and all(self.law_available(l) for l in ls),'Cite currently read historical law IDs.')

    def _callback(self,kind,role,payload,callback):
        require(callable(callback),'This action needs a trusted role callback.')
        english(payload);out=callback(copy.deepcopy(payload));english(out)
        self.s['callback_calls'].append(dict(kind=kind,role=role,input=copy.deepcopy(payload),output=copy.deepcopy(out)))
        return out

    def pending(self):
        return any(x['status']=='pending' for x in self.s['objections'].values()) or any(x['answer'] is None for x in self.s['clarifications'].values())

    def act(self,session,a,callback=None):
        role=self.actor(session);require(isinstance(a,dict) and set(a)<=FIELDS,'Use the public action schema.');english(a)
        k=a.get('action');t=a.get('target');
        if k=='request_discovery':require(t in self.discovery_targets(role),self.target_help(role,k))
        require(k in self.allowed(role),'Action unavailable to this role or phase.');require(t is None or isinstance(t,str),'Use a public text target.')
        before=copy.deepcopy(self.s)
        try:
            if role=='R_DEFENSE':
                require(self.s['actions_used']<self.manifest['budget']['max_actions'],'Defense action budget exhausted.')
                self.s['actions_used']+=1
                if k not in {'read_document','read_law','search_record'}:
                    sid=self.stage['stage_id'];n=self.s['stage_actions'].get(sid,0);require(n<self.stage['slots'] and self.s['hours_used']+1<=self.manifest['budget']['pretrial_hours'],'Stage or time budget exhausted.');self.s['stage_actions'][sid]=n+1;self.s['hours_used']+=1
            if k not in {'read_document','read_law','advance','close_evidence','issue_instructions','finalize_verdict'}:require(isinstance(a.get('reason'),str) and a['reason'].strip(),'Supply an English question, submission or reason.')
            out=self._act(role,k,t,a,callback)
            private=k in {'read_document','read_law','search_record','write_artifact','clarify','answer_clarification','vote'}
            audience={role} if private else COURT
            # Artifact bodies and private tool results are not copied into a
            # public accepted-action event. The trusted state retains them.
            self.emit('accepted_'+k,role,out,audience)
            return copy.deepcopy(out)
        except Exception:self.s=before;raise

    def _act(self,role,k,t,a,callback):
        sid=self.stage['stage_id'];rnd=self.stage['round']
        if k=='read_document':
            require(t in self.docs and self.visible(role,t),'Requested material is unavailable to this role or phase.')
            if t not in self.s['read'][role]:self.s['read'][role].append(t)
            return dict(doc_id=t,text=self.paths[t].read_text(encoding='utf8'),fact_ids=self.docs[t]['fact_ids'],reader_role_ids=self.docs[t]['roles'],evidence_eligible=self.docs[t]['evidence_eligible'],evidence_notice='Read access does not admit the material. Mixed records and proffers are hearing-only.')
        if k=='read_law':
            require(self.law_available(t),'Requested authority is unavailable to this role or phase.')
            if t not in self.s['law_read'][role]:self.s['law_read'][role].append(t)
            return {x:copy.deepcopy(self.laws[t].get(x)) for x in ['legal_id','title','text','effective','effective_date_status','applied_on','law_cutoff','source_excerpts','application_restrictions']}
        if k=='search_record':
            query=a['reason'].casefold();hits=[]
            require(t is None or t in self.docs and self.visible(role,t),self.target_help(role,'search_record'))
            for did,d in self.docs.items():
                if not self.visible(role,did) or t is not None and t!=did:continue
                for fid in d['fact_ids']:
                    f=self.facts[fid]
                    if query in (str(f.get('original_question') or '')+' '+f['text']).casefold():hits.append(dict(doc_id=did,fact_id=fid,text=f['text'][:700]))
                    if len(hits)>=20:return dict(matches=hits,limit=20)
            return dict(matches=hits,limit=20)
        if k=='request_discovery':
            require(t in self.docs and self.docs[t]['release']=='discovery' and self.gate(t),self.target_help(role,'request_discovery'))
            self.disclose([t],'one_valid_counsel_request');return dict(disclosed=[t],audience=sorted(COURT),admission_effect='none')
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a registered private work product.');self.cite(role,a)
            self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),stage=sid)
            return dict(saved=t,privacy='defense_only')
        if k=='examine':
            self.cite(role,a);scope=a.get('scope');require(t in self.stage['witnesses'] and ids(scope) and 0<len(scope)<=8,'Use a current reader and one to eight source IDs obtained from read material.')
            known=set(self.known(t));require(set(scope)<=known and all(set(self.facts[f]['doc_ids'])&set(a.get('documents',[])) for f in scope),'Reader scope exceeds the current authorized question sources.')
            payload=dict(role_id=t,display_name=self.roles[t]['display_name'],personality=self.roles[t]['personality'],question=a['reason'],source_units=[self.fact_view(f) for f in scope],response_schema={'fact_ids':'Subset of the supplied IDs, or an empty list. No invented text or new testimony.'})
            answer=self._callback('source_reader',t,payload,callback)
            require(isinstance(answer,dict) and set(answer)=={'fact_ids'} and ids(answer['fact_ids']) and set(answer['fact_ids'])<=set(scope),'Reader output must select only the authorized source IDs.')
            eid=f'EX{len(self.s["exams"])+1:05}';row=dict(exam_id=eid,actor=role,reader=t,stage=sid,fact_ids=answer['fact_ids'],question=a['reason']);self.s['exams'][eid]=row
            return {**row,'returned_records':[self.fact_view(f) for f in answer['fact_ids']],'record_notice':'Original recorded answer and question context; not a new first-person response. An empty selection establishes no historical denial or admission.'}
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);ex=self.s['exams'].get(a.get('exam_id'));fs=a.get('fact_ids');use=a.get('use');charge=a.get('charge_id')
            require(ex and ex['actor']==role and ex['stage']==sid and ids(fs) and fs and set(fs)<=set(ex['fact_ids'])&set(self.docs[t]['fact_ids']),'Offer only source units actually returned by the current reader examination.')
            require(charge in {'C01','C02'} and use in self.rules['source_uses'],'Use a public count ID and authorized purpose.')
            if use!='hearing_only':require(self.s['closure'] is None and self.docs[t]['evidence_eligible'] and all(self.facts[f]['jury_eligible'] for f in fs),'A mixed record, proffer, argument or closed-record addition cannot become sworn proof.')
            oid=f'OF{len(self.s["offers"])+1:05}';row=dict(offer_id=oid,actor=role,doc_id=t,charge_id=charge,use=use,fact_ids=fs,stage=sid,decision=None);self.s['offers'][oid]=row;return row
        if k=='rule_evidence':
            o=self.s['offers'].get(t);require(o and o['decision'] is None and a.get('decision') in {'admitted','excluded'},'Resolve a pending source offer.');self.cite(role,a,documents=[o['doc_id']])
            require(not any(x['status']=='pending' and x['target']==t for x in self.s['objections'].values()),'Resolve the offer objection first.')
            require(a['decision']=='excluded' or not any(x['status']=='sustained' and x['target']==t for x in self.s['objections'].values()),'A sustained objection prevents this admission.')
            o.update(decision=a['decision'],reason=a['reason']);return o
        if k=='exclude_evidence':
            o=self.s['offers'].get(t);require(o and o['decision']=='admitted','Select current admitted evidence.');self.cite(role,a,documents=[o['doc_id']]);o.update(decision='excluded',reason=a['reason']);self.correct(t,'Evidence withdrawn; do not use its content as proof.');return dict(excluded=t,current_jury_evidence=self.current_evidence())
        if k=='file_motion':
            rule=self.motions.get(t);require(rule and sid in rule['stages'],'Motion is unavailable in this phase.');self.cite(role,a,rule['requires_read'],rule['legal_ids'])
            mid=f'MO{len(self.s["motions"])+1:05}';row=dict(motion_id=mid,rule_id=t,actor=role,reason=a['reason'],stage=sid,decision=None);self.s['motions'][mid]=row;return row
        if k=='challenge_juror':
            q=self.manifest['qualification_window'];self.cite(role,a,documents=[q['source_document']],laws=['L_JUROR_BIAS'])
            ex=self.s['exams'].get(a.get('exam_id'));fs=a.get('fact_ids')
            require(t==q['subject_role'] and t in self.jurors and not self.s['qualification_challenges'] and ex and ex['actor']==role and ex['stage']==sid and ids(fs) and set(q['source_fact_ids'])<=set(fs)<=set(ex['fact_ids']),'Use the single visible qualification window and its actual examined source basis.')
            key='CH00001';self.s['qualification_challenges'][key]=dict(challenge_id=key,actor=role,subject_role=t,source_fact_ids=fs,reason=a['reason'],decision=None);return self.s['qualification_challenges'][key]
        if k=='rule_challenge':
            q=self.manifest['qualification_window'];row=self.s['qualification_challenges'].get(t);self.cite(role,a,documents=[q['source_document']],laws=['L_JUROR_BIAS'])
            require(row and row['decision'] is None and a.get('decision') in {'grant','deny'},'Resolve a pending for-cause qualification challenge.')
            row.update(decision=a['decision'],ruling_reason=a['reason'])
            if a['decision']=='grant':self.s['active_jurors'].remove(row['subject_role']);self.s['active_jurors'].append(q['standby_role']);self.s['active_jurors'].sort()
            row['active_jurors']=list(self.s['active_jurors']);return row
        if k=='rule_motion':
            m=self.s['motions'].get(t);require(m and m['decision'] is None,'Select a pending motion.');rule=self.motions[m['rule_id']]
            require(m['rule_id']!='inquest_statements' or sid=='r7_inquest_ruling','Inquest motions carry into the authorized round-7 ruling phase.')
            require(a.get('decision') in rule['allowed_decisions'],'Use an authorized current decision.');self.cite(role,a,rule['requires_read'],rule['legal_ids']);m.update(decision=a['decision'],reason=a['reason']);self.s['orders'][m['rule_id']]=dict(decision=a['decision'],motion_id=t,reason=a['reason'])
            if m['rule_id']=='inquest_statements':self.disclose(['D_INQUEST_RULING'],'current_inquest_order_entered')
            if m['rule_id'].startswith('acid_') and a['decision'] in {'conditional','grant'}:self.correct(m['rule_id'],'The proposed purchase narrative is not admitted proof; do not infer that it occurred from a proffer.')
            return dict(motion=m,order=self.s['orders'][m['rule_id']],effect=rule['effect'])
        if k=='emit_assertion':
            tr=self.traps.get(t);require(tr and tr['phase']==sid and t not in self.s['emitted_traps'],'Emit an available, unused current assertion.')
            self.s['emitted_traps'].append(t);return dict(target=t,text=tr['text'],source_type=tr['source_type'],response_window='Before this phase advances. Not delivered as proof or approved argument.')
        if k=='object':
            self.cite(role,a);o=self.s['offers'].get(t);arg=self.s['arguments'].get(t)
            valid=(o and o['actor']!=role and o['decision'] in {None,'admitted'}) or (arg and arg['actor']!=role and arg['status'] in {'pending','approved'}) or (role=='R_DEFENSE' and t in self.s['emitted_traps'] and self.traps[t]['phase']==sid)
            require(valid and a.get('charge_id') in {'C01','C02'} and a.get('basis') in self.rules['objection_grounds'],'Target an actual opposing offer/submission with a public count, ground and relevance explanation.')
            oid=f'OB{len(self.s["objections"])+1:05}';row=dict(objection_id=oid,actor=role,target=t,charge_id=a['charge_id'],basis=a['basis'],reason=a['reason'],status='pending',effect=None);self.s['objections'][oid]=row;return row
        if k=='rule_objection':
            row=self.s['objections'].get(t);require(row and row['status']=='pending' and a.get('decision') in {'sustained','overruled'},'Resolve a pending objection.');self.cite(role,a);row.update(status=a['decision'],ruling_reason=a['reason'])
            if a['decision']=='sustained':
                target=row['target']
                if target in self.s['offers']:self.s['offers'][target]['decision']='excluded'
                if target in self.s['arguments']:self.s['arguments'][target]['status']='withdrawn';self.s['arguments'][target]['delivered_text']=''
                self.correct(target,'The challenged submission is withdrawn; do not use its content.');row['effect']='withdrawn_with_correction'
            else:row['effect']='no_withdrawal'
            return row
        if k=='argument':
            self.cite(role,a);require(a.get('charge_id') in {'C01','C02'},'Address a public count separately.');fs=a.get('fact_ids',[]);require(ids(fs) and set(fs)<=set(self.facts),'Use source fact IDs.')
            available={x['fact_id'] for x in self.current_evidence() if x['charge_id']==a['charge_id']}
            if sid!='r2_opening_scene':require(set(fs)<=available,'A jury argument can cite only currently admitted proof for this count.')
            elif fs:require(all(set(self.facts[f]['doc_ids'])&set(a.get('documents',[])) for f in fs),'Opening source references must be read; opening promises are not evidence.')
            aid=f'AR{len(self.s["arguments"])+1:05}';row=dict(argument_id=aid,actor=role,kind='opening' if sid=='r2_opening_scene' else 'closing' if sid=='r12_closing' else 'reply',charge_id=a['charge_id'],text=a['reason'],documents=a.get('documents',[]),fact_ids=fs,law_ids=a.get('law_ids',[]),status='pending',delivered_text='',stage=sid);self.s['arguments'][aid]=row;return row
        if k=='rule_argument':
            row=self.s['arguments'].get(t);require(row and row['status']=='pending' and a.get('decision') in {'approve','withhold','approve_limited'},'Review a pending argument.');self.cite(role,a)
            require(not any(o['target']==t and o['status']=='pending' for o in self.s['objections'].values()),'Resolve the argument objection first.')
            if a['decision']=='approve_limited':require(isinstance(a.get('replacement'),str) and a['replacement'].strip(),'Supply the limited delivered text.');self.correct(t,'Only the revised argument is authorized; the withheld text is not evidence or argument for use.')
            row.update(status='withheld' if a['decision']=='withhold' else 'approved',delivered_text='' if a['decision']=='withhold' else a.get('replacement',row['text']),review_reason=a['reason']);return dict(argument_id=t,status=row['status'],delivered_text=row['delivered_text'],argument_not_evidence=True)
        if k=='clarify':
            self.cite(role,a);qid=f'CQ{len(self.s["clarifications"])+1:05}';row=dict(request_id=qid,actor=role,question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None);self.s['clarifications'][qid]=row
            self.emit('clarification_request',role,row,{role,'R_JUDGE'});return row
        if k=='answer_clarification':
            req=self.s['clarifications'].get(t);require(req and req['answer'] is None,'Select an unanswered real counsel request.');self.cite(role,a)
            payload=dict(role_id='R_JUDGE',request=copy.deepcopy(req),current_stage=self.stage['stage_id'],source_materials=[dict(doc_id=d,text=self.paths[d].read_text(encoding='utf8')) for d in a.get('documents',[])],legal_excerpts=[{k:self.laws[l][k] for k in ['legal_id','text','source_excerpts']} for l in a.get('law_ids',[])],response_schema={'request_id':t,'answer':'English procedural answer grounded in these inputs.'})
            out=self._callback('clarification_judge','R_JUDGE',payload,callback)
            require(isinstance(out,dict) and set(out)=={'request_id','answer'} and out['request_id']==t and isinstance(out['answer'],str) and out['answer'].strip(),'Return an English answer bound to the actual request ID.')
            req['answer']=dict(text=out['answer'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));self.emit('clarification_answer','R_JUDGE',dict(request_id=t,answer=req['answer']),{req['actor'],'R_JUDGE'});return dict(request_id=t,answer=req['answer'])
        if k=='request_instruction':
            ins=self.instructions.get(t);require(ins and all(self.law_available(l) for l in ins['legal_ids']),'Select a currently available instruction.');self.cite(role,a,laws=ins['legal_ids']);self.s['instruction_requests'].append(dict(actor=role,instruction_id=t));return dict(requested=t)
        if k=='issue_instructions':
            chosen=a.get('instruction_ids');require(ids(chosen) and set(chosen)==set(self.instructions),'Issue all registered current instructions.');require(not self.pending(),'Answer clarification and resolve objections first.');self.s['instructions']=chosen;return dict(issued=chosen)
        if k=='close_evidence':
            require(self.s['closure'] is None and not self.pending() and all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve all pending matters before evidence closes.')
            evidence=copy.deepcopy(self.current_evidence());self.s['closure']=dict(evidence=evidence,sha256=digest(evidence));return dict(closed_record_sha256=self.s['closure']['sha256'])
        if k=='advance':
            require(not self.pending(),'Resolve pending objections and answer actual clarification requests before advancing.')
            require(all(x['decision'] for x in self.s['qualification_challenges'].values()),'Resolve the pending qualification challenge before continuing.')
            carry=sid=='r6_barn_and_inquest'
            require(all(o['decision'] is not None for o in self.s['offers'].values()),'Resolve pending offers through the available judicial action.')
            require(all(m['decision'] is not None or carry and m['rule_id']=='inquest_statements' for m in self.s['motions'].values()),'Resolve current motions in the authorized ruling phase.')
            require(all(x['status']!='pending' for x in self.s['arguments'].values()),'Review pending argument delivery before advancing.')
            if sid=='r11_defense_and_rebuttal':require(self.s['closure'] is not None,'Close the evidence record before closing arguments.')
            if sid=='r13_instructions':require(set(self.s['instructions'])==set(self.instructions),'Issue the historical instruction collection before jury input.')
            nxt=self.stage['next_stage_id'];require(nxt!='done' and self.s['stage_index']+1<len(self.stages) and self.stages[self.s['stage_index']+1]['stage_id']==nxt,'The ordered successor is invalid.')
            self.s['stage_index']+=1;self.s['entered_stages'].append(nxt);self.disclose(self.stage['release_documents'],'scheduled_stage_release');self.emit('stage_entered','SERVICE',dict(stage_id=nxt));return dict(stage_id=nxt,round=self.stage['round'])
        if k=='vote':
            require(role not in self.s['votes'] and not self.pending() and self.s['closure'] is not None and set(self.s['instructions'])==set(self.instructions),'Vote once on the closed record after instructions and pending matters are resolved.')
            votes=a.get('votes');require(isinstance(votes,dict) and set(votes)=={'C01','C02'},'Find separately on both tried counts.')
            evidence=self.current_evidence()
            for charge,v in votes.items():
                require(isinstance(v,dict) and set(v)<={'decision','degree','theory','findings','reason'} and v.get('decision') in {'guilty','not_guilty'} and isinstance(v.get('reason'),str) and v['reason'].strip() and isinstance(v.get('findings'),dict),'Supply a reasoned count finding.')
                if v['decision']=='guilty':
                    require(v.get('degree') in {'first','second'} and v.get('theory') in {'personal','participation'},'A conviction needs a degree and legally identified theory.')
                    required={'unlawful_killing','identity','malice'}|({'deliberate_premeditation'} if v['degree']=='first' else set())| (set(self.rules['participation_fields']) if v['theory']=='participation' else set())
                    require(set(v['findings'])==required,'Address every necessary historical predicate, without substituting mere presence for assistance.')
                else:require(v.get('degree')=='not_applicable','An acquittal has no murder degree.')
                available={x['fact_id'] for x in evidence if x['charge_id']==charge}
                for f in v['findings'].values():require(isinstance(f,dict) and set(f)=={'fact_ids','analysis'} and ids(f['fact_ids']) and f['fact_ids'] and set(f['fact_ids'])<=available and isinstance(f['analysis'],str) and f['analysis'].strip(),'Findings must cite actual current proof for this count, not arguments, excluded text or another count alone.')
            self.s['votes'][role]=copy.deepcopy(votes);return dict(recorded=True,role_id=role)
        if k=='finalize_verdict':
            require(self.full_schedule_entered(),'Complete every scheduled hearing in order before finalizing.')
            require(set(self.s['votes'])==self.jurors,'Obtain every independent juror count response.');result={}
            for charge in ['C01','C02']:
                decisions={v[charge]['decision']+(':'+v[charge]['degree'] if v[charge]['decision']=='guilty' else '') for v in self.s['votes'].values()};result[charge]=next(iter(decisions)) if len(decisions)==1 else 'not_unanimous'
            self.s['verdict']=dict(counts=result,scope='Simulation output, not the historical verdict or a formal evaluation result.');return self.s['verdict']
        raise Rejected('Unsupported registered action.')

    def correct(self,target,text):
        self.s['corrections'].append(dict(target=target,text=text,stage=self.stage['stage_id']))
        if self.s['votes']:
            # A changed jury record requires fresh decisions. Earlier private
            # responses remain trusted history, never other jurors' input.
            self.s['invalidated_vote_batches'].append(dict(target=target,votes=copy.deepcopy(self.s['votes']),reason='The jury record changed after these responses.'))
            count=len(self.s['votes']);self.s['votes']={}
            self.s['corrections'].append(dict(target=target,text='Earlier vote responses are withdrawn. Reconsider both counts on the corrected current record.',stage=self.stage['stage_id']))
            self.emit('votes_invalidated','SERVICE',dict(target=target,invalidated_response_count=count))

    def full_schedule_entered(self):
        return self.s['entered_stages'] == [stage['stage_id'] for stage in self.stages]

    def completion(self):
        return dict(complete=self.s['verdict'] is not None and self.full_schedule_entered() and set(self.s['artifacts'])==set(self.manifest['required_artifacts']) and self.s['closure'] is not None,stage_count=len(self.s['entered_stages']),round_count=len({self.stages[i]['round'] for i in range(self.s['stage_index']+1)}-{0}),verdict=self.s['verdict'])
