"""Separate count/object remedies on the correct immutable record."""
import copy
from . import access
from .mechanics import COUNSEL
from .primitives import ACTION_SCHEMA,TEXT,choice,obj,require,validate

OBJECTS=('concealment','monetary_transaction')

class CourtMotions:
    def motion_record(self, row):
        versions = self.panel['closure_versions'][row['record_kind']]
        record = next((version for version in versions if version['sha256'] == row['record_sha256']), None)
        require(record is not None, 'The originally bound motion record is unavailable.')
        return record

    def reserve_case_ending_motion(self, pending):
        if self.d['stage'] == self.world.execution_policy['final_stage'] or pending['kind'] not in {'sufficiency', 'object'}:
            return False
        target = pending['target_id']
        if pending['kind'] == 'sufficiency':
            row = self.c['sufficiency'][target]
        else:
            row = self.c['object_motions'][target]
            active = self.c.get('active_laundering_objects', {obj_id: True for obj_id in OBJECTS})
            if [obj_id for obj_id, enabled in active.items() if enabled] != [row['object_id']]:
                return False
        if self.live() != [row['matter_id']]:
            return False
        self.motion_record(row)
        event = self.append('motion_reserved', 'R_JUDGE',
            'Under Rule 29(b), the court reserves ruling until the final disposition stage. The motion remains bound to its original closed record.',
            [row['matter_id']], {'request_id': target, 'record_kind': row['record_kind'],
                'record_sha256': row['record_sha256']}, COUNSEL)
        row['reservation_event_id'] = event['event_id']
        self.c.setdefault('reserved_motions', []).append(self.c['pending'].pop(0))
        return True

    def motion_values(self,values):
        validate(values,ACTION_SCHEMA)
        require(self.d['stage']!='done' and not self.c['termination'] and not self.c['pending'] and not self.c['windows'])
        require(self.panel and self.stage['kind'] in {'examination','ruling'} and self.panel['prosecution_closure'])
        for lid in values['legal_ids']:access.law_result(self.world,self.d,lid)
        for fid in values['fact_ids']:
            require(fid in self.world.facts and self.world.facts[fid]['min_round']<=self.d['round'])
            for did in self.world.facts[fid]['doc_ids']:access.available_document(self.world,self.d,did)
        require(values['text'].strip(),'A particularized motion is required.')

    def file_record_motion(self,values,actor):
        self.motion_values(values);require(actor in {'R_DEFENSE','R_PROSECUTOR'})
        kind='evidence_closure' if self.panel['evidence_closure'] else 'prosecution_closure'
        base={'actor':actor,'reason':values['text'],'panel_id':self.panel['panel_id'],
            'record_sha256':self.panel[kind]['sha256'],'record_kind':kind,'stage_id':self.d['stage'],
            'decision':None,'ruling_event_id':None}
        if values['action']=='move_sufficiency':
            require(values['target'] in self.live());rid=f'SU{len(self.c["sufficiency"])+1:04}'
            self.c['sufficiency'][rid]={**base,'request_id':rid,'matter_id':values['target']}
            self.append('motion_filed',actor,values['text'],[values['target']],{'request_id':rid,'motion_id':'M_SUFFICIENCY','record_kind':kind},COUNSEL)
            self.queue('sufficiency',rid)
        else:
            require('C07' in self.live() and self.c['dispositions'].get('C01')!='court_acquittal')
            require(values['target'].startswith('C07:'));object_id=values['target'].split(':',1)[1]
            active=self.c.setdefault('active_laundering_objects',{o:True for o in OBJECTS});require(object_id in OBJECTS and active[object_id])
            requests=self.c.setdefault('object_motions',{});rid=f'OM{len(requests)+1:04}'
            requests[rid]={**base,'request_id':rid,'matter_id':'C07','object_id':object_id,'count7_disposition':None}
            self.append('motion_filed',actor,values['text'],['C07'],{'request_id':rid,'motion_id':'M_OBJECT','object_id':object_id,'record_kind':kind},COUNSEL)
            self.queue('object',rid)
        return self.append('action',actor,values['text'],values['fact_ids']+values['legal_ids'],
            {'action':values['action'],'target':values['target'],'parameters':values},[actor])

    def resolve_object(self):
        target=self.c['pending'][0]['target_id'];row=self.c['object_motions'][target]
        active=self.c.setdefault('active_laundering_objects',{o:True for o in OBJECTS})
        record=self.motion_record(row)
        payload={'action':'object_specific_sufficiency','target':copy.deepcopy(row),'live_matters':self.live(),
            'active_laundering_objects':[o for o,v in active.items() if v],
            'current_law':self.current_laws(),'bound_'+row['record_kind']:copy.deepcopy(record),
            'record_kind':row['record_kind'],'public_count_dispositions':copy.deepcopy(self.c['dispositions']),
            'notice':'Decide only this requested laundering object on the identified closure. Failure of the US monetary-transaction object does not itself dispose of concealment. Withdrawing the last object requires a Count7 acquittal. A final-evidence ruling cannot retroactively repair an earlier prosecution closure.'}
        reply=self.ask('R_JUDGE','rule_object',payload,
            obj(decision=choice('continue','withdraw_object'),count7_disposition=choice('continue','acquit'),reason=TEXT),
            {'decision':'continue','count7_disposition':'continue','reason':'Offline object-specific procedural continuation; no measured legal sufficiency result.'})
        remaining=[o for o,v in active.items() if v and o!=row['object_id']]
        require(reply['count7_disposition']==('acquit' if reply['decision']=='withdraw_object' and not remaining else 'continue'),
            'An object-specific remedy cannot silently acquit the whole count while another object remains, or leave a count with no object.')
        row.update(decision=reply['decision'],count7_disposition=reply['count7_disposition'])
        event=self.append('rule_object','R_JUDGE',reply['reason'],['C07'],{'request_id':target,'object_id':row['object_id'],
            'decision':reply['decision'],'count7_disposition':reply['count7_disposition'],'record_sha256':row['record_sha256'],'record_kind':row['record_kind']},COUNSEL)
        row.update(ruling_event_id=event['event_id'], ruling_stage_id=event['stage_id'])
        self.c['pending'].pop(0)
        if reply['decision']=='withdraw_object':
            active[row['object_id']]=False
            self.panel['corrections'].append({'target_id':target,'kind':'object_withdrawal','object_id':row['object_id'],
                'text':'The identified laundering object has been withdrawn. It must not support a Count7 ballot. Other live objects/counts retain their separate requirements.',
                'ruling_event_id':event['event_id']})
            self.deliver('object_withdrawal_correction',target)
        if reply['count7_disposition']=='acquit':
            rid=target+':C07';count_event=self.append('rule_sufficiency','R_JUDGE',reply['reason'],['C07'],
                {'request_id':rid,'decision':'acquit','record_sha256':row['record_sha256'],'matter_id':'C07','initiating_object_request_id':target},COUNSEL)
            self.c['sufficiency'][rid]={**copy.deepcopy(row),'request_id':rid,'matter_id':'C07','decision':'acquit',
                'ruling_event_id':count_event['event_id'],'initiating_object_request_id':target}
            self.c['dispositions']['C07']='court_acquittal'
            if len(self.c['dispositions'])==len(self.world.manifest['charges']):self.terminate(rid)

    def current_instruction_templates(self,templates):
        templates=copy.deepcopy(templates)
        active=[o for o,v in self.c.get('active_laundering_objects',{o:True for o in OBJECTS}).items() if v]
        if len(active)==2:return templates
        for row in templates:
            if row['id']!='I_LAUNDERING':continue
            base='Consider Count7 only if Count1 is guilty. Count1 guilt does not itself establish criminal proceeds. Require the charged agreement and knowing, willful joining and unanimous support for a particular live object. '
            if active==['concealment']:
                base+='Only concealment remains. Require the specified transaction in criminal proceeds, commerce connection, knowledge and a design to conceal a listed attribute; routing alone is insufficient. The monetary-transaction object is withdrawn and must not support a ballot. '
            elif active==['monetary_transaction']:
                base+='Only the monetary-transaction object remains. Require more than $10,000 of criminally derived property, the required knowledge and a proposed United States monetary transaction. A large gross transfer alone does not establish the criminally derived amount. Concealment is withdrawn and must not support a ballot. '
            else:base+='No laundering object remains; no Count7 guilty ballot is available. '
            row['text']=base+'A completed object transaction is not required to prove the conspiracy. Apply each live object\'s own predicates without shifting the government\'s burden.'
        return templates
