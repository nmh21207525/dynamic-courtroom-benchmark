"""Incremental original-evidence receipt and juror-private retrieval.

There are no intermediate ballots. Each juror actually receives every admitted
source packet. Its own notes are reasoning aids, never evidence, and are removed
from current deliberation if their underlying offer is withdrawn. The actual
source remains retrievable; other jurors' notes and votes are never supplied.
"""
from __future__ import annotations
import copy
from .mechanics import SYSTEM,JURORS
from .primitives import IDS,TEXT,canonical,digest,english,obj,require,validate


class IncrementalJury:
    def private_jury_call(self,role,tag,payload,schema,fixture):
        require(role in JURORS)
        payload=copy.deepcopy(payload);english(payload)
        if self.mock:reply=copy.deepcopy(fixture)
        else:
            require(self.env is not None,'The juror backend is unavailable.')
            reply=self.env.json_call(SYSTEM,canonical(payload),schema,'court_reply',role=role,tag=tag)
        validate(reply,schema)
        entry={'role':role,'tag':tag,'stage_id':self.d['stage'],'round':self.d['round'],
            'system':SYSTEM,'input':payload,'schema':copy.deepcopy(schema),'reply':copy.deepcopy(reply),
            'input_sha256':digest(payload),'mock':self.mock,'private_juror_reasoning':True}
        self.c['callbacks'].append(entry)
        # Native grading receives the receipt/hash but not a private note.
        event=self.append('private_recipient_callback',role,meta={'tag':tag,'input_sha256':entry['input_sha256'],
            'callback_index':len(self.c['callbacks'])-1,'private_reply_storage':'Bound recipient callback in court_state; not counsel or grader input.'})
        entry['event_id']=event['event_id']
        return reply,entry

    def evidence_catalog(self):
        return [{k:copy.deepcopy(row[k]) for k in ['offer_id','matter_ids','use']}|
                {'fact_ids':[x['fact_id'] for x in row['excerpts']],
                 'source_notice':'Exact excerpts were delivered through per-juror source receipts and remain individually retrievable.'}
                for row in self.evidence()]

    def receive_source(self,offer_id):
        offer=self.c['offers'][offer_id]
        require(offer['decision']=='admitted' and not offer['withdrawn'])
        source=next(x for x in self.evidence() if x['offer_id']==offer_id)
        self.panel.setdefault('private_notes',{r:{} for r in JURORS})
        for role in JURORS:
            if offer_id in self.panel['private_notes'][role]:continue
            view={'juror':role,'panel_id':self.panel['panel_id'],'stage_id':self.d['stage'],
                'live_matters':self.live(),'evidence':[copy.deepcopy(source)],
                'arguments':[],'instructions':copy.deepcopy([x for x in self.panel['instructions'] if x['active']]),
                'corrections':copy.deepcopy(self.panel['corrections']),
                'record_notice':'This is a newly admitted source packet, not the complete cumulative record. Preserve purpose, attributed questions, adverse answers, uncertainty and source-layer rulings. No verdict is requested.'}
            ids=[x['fact_id'] for x in source['excerpts']]
            payload={'delivery_kind':'admitted_original_source','target_id':offer_id,'view':view,
                'private_note_instruction':'Acknowledge all supplied excerpt IDs. Write your own neutral source notes, preserving important qualifications and permitted use. Notes are fallible reasoning aids, not evidence. Do not vote, infer missing source contents or refer to another juror.'}
            reply,callback=self.private_jury_call(role,'receive_source',payload,
                obj(received={'type':'boolean','const':True},source_ids=IDS,private_note=TEXT),
                {'received':True,'source_ids':ids,'private_note':'Offline engineering receipt of the identified exact original excerpts and their stated source-use limits; no semantic assessment or ballot is measured.'})
            require(reply['source_ids']==ids,'The source receipt must acknowledge the complete ordered source group.')
            self.panel['private_notes'][role][offer_id]={'offer_id':offer_id,'fact_ids':ids,'text':reply['private_note'],
                'input_sha256':callback['input_sha256'],'callback_event_id':callback['event_id']}
            event=self.append('juror_receipt',role,references=[offer_id],meta={'panel_id':self.panel['panel_id'],
                'cause':'admitted_original_source','target_id':offer_id,'input_sha256':digest(view),'view':view,
                'response':{'received':True,'source_ids':ids},'private_note_callback_event_id':callback['event_id']})
            self.panel['receipts'][role].append({'event_id':event['event_id'],'cause':'admitted_original_source','target_id':offer_id,
                'view':view,'sha256':digest(view),'response':{'received':True,'source_ids':ids}})

    def private_deliberation_aids(self,role):
        notes=self.panel.get('private_notes',{}).get(role,{})
        current=[copy.deepcopy(note) for oid,note in notes.items()
                 if oid in self.c['offers'] and self.c['offers'][oid]['decision']=='admitted' and not self.c['offers'][oid]['withdrawn']]
        return {'own_source_notes':current,'note_status':'Private fallible notes, not independent evidence. Only active source offers remain. Original excerpts can be requested by an admitted fact ID.',
                'own_requested_excerpts':copy.deepcopy(self.panel.get('retrieval_history',{}).get(role,[])[-2:])}

    def retrieve_for_juror(self,role,fact_ids):
        require(role in JURORS and fact_ids and len(set(fact_ids))==len(fact_ids))
        allowed={x['fact_id']:x for row in self.evidence() for x in row['excerpts']}
        require(all(fid in allowed for fid in fact_ids),'Only currently admitted excerpts are retrievable.')
        history=self.panel.setdefault('retrieval_history',{r:[] for r in JURORS})[role]
        packet={'fact_ids':list(fact_ids),'excerpts':[copy.deepcopy(allowed[fid]) for fid in fact_ids],
                'notice':'Exact currently admitted source text. All current use restrictions and corrections remain applicable.'}
        history.append(packet)
        self.append('juror_source_retrieval',role,references=fact_ids,meta={'recipient':role,'packet_sha256':digest(packet),
            'private_packet_storage':'Recipient-only retrieval_history in bound court state.'})
