"""Bounded private environment review of an exact authorized trial record.

Every original excerpt is actually supplied before the decision; cached notes
are recipient-specific, fallible aids. A deciding actor can reopen any original
excerpt. Neither later defense material nor another actor's notes enter a bound
prosecution-record decision. This does not generate historical facts.
"""
from __future__ import annotations
import copy
from .mechanics import SYSTEM
from .primitives import IDS,TEXT,canonical,choice,digest,english,obj,require,validate
from scoring.packing import pack_payload,expand_payload


class BoundedRecordReview:
    def record_callback(self,role,tag,payload,schema,fixture,private=True):
        require(role in {'R_JUDGE','R_PROSECUTOR'})
        english(payload);wire=pack_payload(payload)
        require(expand_payload(wire)==payload)
        system=SYSTEM+' Resolve exact_text_refs_v1 by its lossless text library. Private notes are fallible aids, not evidence. Never infer missing source contents or another recipient\'s beliefs.'
        if self.mock:reply=copy.deepcopy(fixture)
        else:
            backend=self.judge if role=='R_JUDGE' else self.env
            require(backend is not None,'The record-review backend is unavailable.')
            reply=backend.json_call(system,canonical(wire),schema,'court_reply',role=role,tag=tag)
        validate(reply,schema)
        entry={'role':role,'tag':tag,'stage_id':self.d['stage'],'round':self.d['round'],
            'system':system,'input':wire,'input_sha256':digest(wire),'expanded_input_sha256':digest(payload),
            'schema':copy.deepcopy(schema),'reply':copy.deepcopy(reply),'mock':self.mock,
            'private_environment_review':private}
        self.c['callbacks'].append(entry)
        event=self.append('private_recipient_callback' if private else 'model_callback',role,
            meta={'tag':tag,'input_sha256':entry['input_sha256'],'expanded_input_sha256':entry['expanded_input_sha256'],
                  'callback_index':len(self.c['callbacks'])-1,
                  **({} if private else {'accepted_reply':reply}),
                  'input_storage':'Exact capability-bound wire input and reply retained in court_state callbacks.'})
        entry['event_id']=event['event_id']
        return reply,entry

    def review_record_call(self,role,tag,payload,schema,fixture):
        closure_key='bound_evidence_closure' if 'bound_evidence_closure' in payload else 'bound_prosecution_closure'
        source=(payload[closure_key]['evidence'] if tag in {'rule_sufficiency','rule_object'} else payload['current_evidence'])
        unique={}
        for offer in source:
            for excerpt in offer['excerpts']:
                fid=excerpt['fact_id']
                if fid not in unique:unique[fid]={'fact_id':fid,'text':excerpt['text'],'use_constraints':copy.deepcopy(excerpt.get('use_constraints',[])),'uses':[],'matter_ids':[],'offer_ids':[]}
                row=unique[fid]
                require(row['text']==excerpt['text'],'One source ID cannot have conflicting current authorized text.')
                for key,value in [('uses',offer['use']),('offer_ids',offer['offer_id'])]:
                    if value not in row[key]:row[key].append(value)
                row['matter_ids']=list(dict.fromkeys(row['matter_ids']+offer['matter_ids']))
        original=list(unique.values());record_sha=digest(source)
        memories=self.c.setdefault('environment_record_notes',{}).setdefault(role,{})
        notes=[];receipts=[]
        # Transport batches do not redefine source qualification groups. All
        # batches and their continuations precede the actual decision.
        for start in range(0,len(original),12):
            batch=original[start:start+12];key=digest(batch)
            if key not in memories:
                request={'recipient':role,'task':'Review this exact original-record transport batch; no ruling or verdict is requested.',
                    'record_scope':tag,'source_batch_sha256':key,'batch_index':start//12,'source_excerpts':batch,
                    'qualification_notice':'This batch may continue an answer or qualification from another batch. Every batch is supplied before the decision. Keep speaker, purpose, uncertainty and adverse context. Repeated IDs are the same source, not independent corroboration.',
                    'note_instruction':'Acknowledge all ordered IDs and write neutral private evidence notes with source IDs. Preserve quantitative limits and qualifications. Notes are not evidence; exact originals remain retrievable.'}
                ids=[x['fact_id'] for x in batch]
                reply,callback=self.record_callback(role,'private_record_read',request,
                    obj(received={'type':'boolean','const':True},fact_ids=IDS,note=TEXT),
                    {'received':True,'fact_ids':ids,'note':'Offline engineering receipt of the exact identified original sources and their stated purposes. No semantic legal finding is measured.'})
                require(reply['fact_ids']==ids,'A complete ordered source receipt is required.')
                memories[key]={'source_batch_sha256':key,'fact_ids':ids,'note':reply['note'],
                    'callback_event_id':callback['event_id'],'actual_input_sha256':callback['input_sha256']}
            notes.append(copy.deepcopy(memories[key]));receipts.append(memories[key]['callback_event_id'])
        bounded=copy.deepcopy(payload)
        catalog=[{k:v for k,v in row.items() if k!='text'} for row in original]
        if tag in {'rule_sufficiency','rule_object'}:
            bounded[closure_key]['evidence']=catalog
            bounded[closure_key]['serialization_notice']='Native full closure is bound by its original sha256. This is a source index; original text was supplied in the listed recipient-private callbacks and remains retrievable.'
        else:bounded['current_evidence']=catalog
        bounded['authorized_record_sha256']=record_sha
        bounded['record_recipient']=role
        bounded['record_review_tag']=tag
        bounded['own_record_notes']=notes
        bounded['original_receipt_event_ids']=receipts
        bounded['record_review_notice']='These are only your own fallible notes. All original excerpts were supplied under this exact authorized record. Confirm disputed or quantitative points by retrieving their source IDs. No later source, foreign recipient note or historical verdict is available.'
        bounded['record_query_contract']={'actions':['retrieve','respond'],'source_batch_size':12,'max_requests':None,
            'instruction':'To inspect exact originals, return action=retrieve and valid fact_ids; response is ignored until action=respond. Then return the requested response object. All IDs must belong to this bound record.'}
        wrapped=obj(action=choice('retrieve','respond'),fact_ids=IDS,response=schema)
        reads=[]
        attempt=0
        while True:
            bounded['own_requested_originals']=copy.deepcopy(reads[-2:])
            reply,callback=self.record_callback(role,tag if attempt==0 else tag+'_record_query',bounded,wrapped,
                {'action':'respond','fact_ids':[],'response':copy.deepcopy(fixture)},private=True)
            if reply['action']=='retrieve':
                ids=reply['fact_ids'];require(ids and len(set(ids))==len(ids) and all(fid in unique for fid in ids),
                    'Only exact currently authorized record IDs can be inspected.')
                reads.append({'fact_ids':ids,'excerpts':[copy.deepcopy(unique[fid]) for fid in ids]})
                self.append('environment_source_retrieval',role,references=ids,
                    meta={'record_sha256':record_sha,'packet_sha256':digest(reads[-1]),'callback_event_id':callback['event_id']})
                attempt+=1
                continue
            require(not reply['fact_ids'],'A response cannot leave a source request unanswered.')
            validate(reply['response'],schema)
            callback['wire_reply']=copy.deepcopy(reply)
            callback['semantic_schema']=copy.deepcopy(schema)
            callback['reply']=copy.deepcopy(reply['response'])
            callback['tag']=tag
            self.append('model_callback',role,meta={'tag':tag,'input_sha256':callback['input_sha256'],
                'accepted_reply':reply['response'],'record_sha256':record_sha,
                'original_receipt_event_ids':receipts,'bound_record_review_callback_event_id':callback['event_id']})
            return reply['response']
