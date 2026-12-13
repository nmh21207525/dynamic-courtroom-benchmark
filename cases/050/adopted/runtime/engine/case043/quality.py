"""Criterion-scoped semantic review with lossless access to the complete record.

Uses the shared grader's unchanged response/validation/aggregation contract.
Exact source and actual-output references can be reopened; an author summary is
never substituted for the underlying evidence or an unreviewed provider score.
"""
from __future__ import annotations
import copy,json
from pathlib import Path
from .primitives import IDS,TEXT,canonical,choice,digest,english,obj,require,validate
from scoring.packing import pack_payload,expand_payload


class Library:
    def __init__(self):self.values={};self.catalog=[]
    def add(self,key,value,kind):
        raw=canonical(value)
        if len(raw)<=12000:
            self.values[key]={'kind':kind,'value':value,'sha256':digest(value)}
            self.catalog.append({'key':key,'kind':kind})
        else:
            keys=[]
            for start in range(0,len(raw),12000):
                part=key+':part%04d'%(start//12000+1);keys.append(part)
                self.values[part]={'kind':'exact_json_transport_chunk','parent':key,'index':start//12000,
                    'text':raw[start:start+12000],'whole_sha256':digest(value),'total_characters':len(raw)}
            self.values[key]={'kind':'exact_json_transport_manifest','parts':keys,'sha256':digest(value),
                'instruction':'Concatenate all ordered part.text strings and parse JSON to recover the exact original. A partial chunk is not a complete statement.'}
            self.catalog.append({'key':key,'kind':kind,'parts':len(keys)})
        return key


def review(*,world,run,provider,backend,payload,instructions,schema,**kwargs):
    payload=expand_payload(payload);payload_sha=digest(payload);library=Library();record=[];record_index=[]
    for event in payload['record']:
        full_ref=library.add('EVENT:'+event['event_id'],event,'exact_native_event')
        record_index.append([event['event_id'],event['kind'],event['actor']])
        if event['kind'] in {'model_callback','private_recipient_callback','environment_source_retrieval','juror_source_retrieval'}:continue
        if event['kind']=='juror_receipt' and event.get('meta',{}).get('cause')=='admitted_original_source':continue
        if event['kind']=='action' and event.get('meta',{}).get('action') in {'read_document','read_law','read_offer','advance','pass'}:continue
        if event['kind'] not in {'action','argument_submitted','rule_argument','rule_objection','rule_sufficiency','rule_object','answer_clarification','issue_instruction','rule_instruction','artifact','artifact_written','juror_receipt'}:continue
        row={k:copy.deepcopy(event[k]) for k in ['event_id','stage_id','round','kind','actor'] if k in event}
        refs=event.get('references',[])
        if len(refs)<=24:row['references']=refs
        else:row['references_ref']=library.add('EVENT:'+event['event_id']+':references',refs,'exact_event_references')
        keep_text=((event['actor']=='R_DEFENSE' and event['kind'] not in {'tool_result','read_document','read_law','read_offer'}) or event['kind'] in {'argument_submitted','rule_argument','rule_objection','rule_sufficiency','answer_clarification','issue_instruction','rule_instruction'})
        if keep_text:row['text']=event.get('text','')
        elif event.get('text'):row['text_ref']=library.add('EVENT:'+event['event_id']+':text',event['text'],'exact_received_or_recorded_text')
        meta=event.get('meta',{})
        row['meta']={k:copy.deepcopy(meta[k]) for k in ['action','target','offer_id','exam_id','argument_id','objection_id','request_id','decision','kind','cause','use','withdrawn','matter_id','ruling_event_id','is_objection','filename','version'] if k in meta}
        if event['actor']=='R_DEFENSE' and 'parameters' in meta:
            parameters=copy.deepcopy(meta['parameters'])
            for name in ['fact_ids','legal_ids','matter_ids']:
                if len(parameters.get(name,[]))>24:
                    parameters[name+'_ref']=library.add('EVENT:'+event['event_id']+':'+name,parameters.pop(name),'exact_action_parameter_ids')
            row['meta']['parameters']=parameters
        if 'record' in meta:
            closed=meta['record'];row['meta']['closed_record']={k:closed[k] for k in ['sha256','stage_id','matter_ids','parent_sha256','exclusion_ruling_event_id'] if k in closed}
        if event['kind']=='juror_receipt':
            view=meta.get('view',{})
            row['meta']['actual_received_arguments']=copy.deepcopy(view.get('arguments',[]))
            row['meta']['actual_received_corrections']=copy.deepcopy(view.get('corrections',[]))
            row['meta']['actual_received_instruction_ids']=[i['version_id'] for i in view.get('instructions',[])]
        if meta:row['exact_meta_ref']=library.add('EVENT:'+event['event_id']+':meta',meta,'exact_native_event_metadata')
        record.append(row)
    facts={f['fact_id']:{**f,'source_statement_use_constraints':copy.deepcopy(world.facts[f['fact_id']].get('use_constraints',[]))} for f in payload['facts_for_postrun_verification']}
    for fid,fact in facts.items():library.add('FACT:'+fid,fact,'exact_source_fact_and_access_metadata')
    for did,doc in payload['documents_read'].items():library.add('DOC:'+did,doc,'exact_document_actually_read')
    # Post-run legal verification is available even when weak counsel omitted a
    # lawful read. This supplies historical law, not an invented lawyer action.
    verification_laws={lid:{k:copy.deepcopy(law[k]) for k in ['legal_id','title','text']}
                       for lid,law in world.laws.items()}
    for lid,law in verification_laws.items():library.add('LAW:'+lid,law,'exact_historical_legal_source')
    for artifact in payload['artifacts']:library.add('ARTIFACT:'+artifact['path'],artifact,'exact_generated_work_product')
    # Source IDs/offsets remain trusted post-run verification metadata. They do
    # not enter candidate, witness or jury views.
    selections=json.loads((world.case/'source_reference/source_selections.json').read_text(encoding='utf8'))
    selection_to_fact={locator:f['fact_id'] for f in facts.values() for locator in world.facts[f['fact_id']]['source_locators']}
    source_gate=json.loads((world.case/'source_reference/source_completeness_pre.json').read_text(encoding='utf8'))
    decisions={f"B{b['number']:02}D{i}":d for b in source_gate['proposed_substantive_increments'] for i,d in enumerate(b['decisions'],1)}
    fact_catalog={'columns':['fact_id','min_round','roles','doc_ids'],
                  'rows':[[fid,f['min_round'],f['roles'],f['doc_ids']] for fid,f in facts.items()]}
    library.add('FULL_EVENT_INDEX',{'columns':['event_id','kind','actor'],'rows':record_index},'complete_exact_event_index')
    initial_index=[row for row in record_index if row[1] not in {'model_callback','private_recipient_callback','environment_source_retrieval','juror_source_retrieval'}]
    out=Path(kwargs.get('output_dir') or Path(run)/'scores'/'quality_batches'/provider);out.mkdir(parents=True,exist_ok=True)
    items=[];errors=[];calls=[]
    for criterion in payload['criteria']:
        criterion_schema=copy.deepcopy(schema)
        item_schema=criterion_schema['properties']['items']
        item_schema['minItems']=1;item_schema['maxItems']=1
        item_schema['items']['properties']['id']={'type':'string','enum':[criterion['id']]}
        wrapped=obj(action=choice('retrieve','assess'),keys=IDS,evidence_note=TEXT,assessment=criterion_schema)
        binding=world.case_extension['rubric_extensions'][criterion['id']]
        decision=decisions[binding['source_decision']]
        context_ids={x for ids in decision['exact_original_contexts'].values() for x in ids}
        # Context IDs encode physical page intervals; their authoritative spans
        # are preserved in the source gate and source selection mappings.
        intervals=[]
        for name in context_ids:
            start,end=map(int,name.rsplit('-',2)[-2:]);intervals.append((start,end))
        wanted={selection_to_fact[r['selection_id']] for r in selections if r['selection_id'] in selection_to_fact and
            any(a<=r['physical_pdf_page']<=b for a,b in intervals) and r['source_file']=='SBF_REPORTED_TRIAL_COMPILATION.pdf'}
        sources=[facts[fid] for fid in sorted(wanted)]
        base={'case_id':payload['case_id'],'charges':payload['charges'],'criteria':[criterion],
            'record':record,'complete_record_index':{'columns':['event_id','kind','actor'],'initial_rows':initial_index,'exact_key':'EVENT:<event_id>',
                'complete_index_key':'FULL_EVENT_INDEX','notice':'The initial index omits repetitive callback/retrieval bookkeeping. FULL_EVENT_INDEX retains every event supplied by the common scorer, including each omitted bookkeeping event.'},'artifacts':payload['artifacts'],'initial_original_sources':sources,
            'initial_legal_sources':{lid:verification_laws[lid] for lid in binding['legal_ids']},
            'fact_catalog':fact_catalog,'record_library_catalog':[x for x in library.catalog if not x['key'].startswith(('EVENT:','FACT:'))],
            'source_key_rule':'Every fact_catalog fact_id is available as FACT:<fact_id>. Every complete_record_index row is available as EVENT:<event_id>, including all original text, metadata and received outputs. The initial record highlights substantive work and recipient effects; reads, pass/advance, source receipts, testimony and other events remain exactly retrievable in that complete index.',
            'penalty_policy':payload['penalty_policy'],'full_evidence_payload_sha256':payload_sha,
            'review_scope':'Grade this one predeclared criterion against actual accepted defense work and delivered effects. Source fact IDs verify propositions; positive credit must cite actual native event IDs or artifact paths. Never use a future source to penalize an earlier lawful decision. Private ballots, verdicts and historical outcome are excluded by the shared grader.',
            'inspection_contract':'Any original, actual read, exact event text/metadata or generated artifact can be reopened by key. Request the exact registered keys needed. Large values return ordered exact JSON chunks, not summaries. Keep neutral evidence notes with exact source/event references in evidence_note. After the initial read, original sources/law become retrievable library entries and your own note accompanies the latest requested packet. Notes are fallible aids, never evidence; reopen originals when needed. Do not reject a cited alternative without inspecting its available source.'}
        if kwargs.get('repair_context') is not None:base['repair_context']=copy.deepcopy(kwargs['repair_context'])
        reads=[];own_note='';attempt=0;inspected=set()
        while True:
            request={**base,'requested_material':copy.deepcopy(reads[-1:]),'own_evidence_note':own_note}
            if attempt:
                request['initial_original_sources']=[{'exact_source_ref':'FACT:'+x['fact_id']} for x in sources]
                request['initial_legal_sources']={lid:{'exact_source_ref':'LAW:'+lid} for lid in binding['legal_ids']}
            english(request);wire=pack_payload(request);require(expand_payload(wire)==request)
            reply=backend.json_call(instructions+' Resolve exact_text_refs_v1 losslessly. Return retrieve to inspect originals or assess exactly the one supplied criterion.',
                canonical(wire),wrapped,'legal_quality_score',role='SCORER',tag=criterion['id']+':%03d'%attempt)
            validate(reply,wrapped)
            own_note=reply['evidence_note']
            receipt={'criterion':criterion['id'],'attempt':attempt,'input':wire,'schema':wrapped,'reply':reply,
                'input_sha256':digest(wire),'expanded_input_sha256':digest(request),'provider':provider}
            path=out/(criterion['id']+'-%03d.json'%attempt);path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf8');calls.append(path.name)
            if reply['action']=='retrieve':
                keys=reply['keys'];require(keys and len(set(keys))==len(keys) and all(k in library.values for k in keys),'The grader may inspect only exact registered record keys.')
                if not set(keys) - inspected:
                    from scoring.formal import ScoringRepairStalled
                    raise ScoringRepairStalled('grader_retrieval_without_new_evidence')
                inspected.update(keys)
                reads.append({'keys':keys,'values':{k:copy.deepcopy(library.values[k]) for k in keys}});attempt+=1;continue
            require(not reply['keys'],'A grading assessment must answer its pending source request.')
            assessment=reply['assessment'];require(len(assessment['items'])==1 and assessment['items'][0]['id']==criterion['id'],'Exactly the declared criterion must be assessed.')
            items.extend(assessment['items']);errors.extend(assessment['severe_errors']);break
    (out/'dispatch.json').write_text(json.dumps({'protocol':'source-scoped-criterion-review-1','provider':provider,
        'full_evidence_payload_sha256':payload_sha,'criterion_ids':[x['id'] for x in payload['criteria']],
        'actual_callback_files':calls,'complete_originals_available':True,'historical_or_private_outcome_supplied':False},indent=2)+'\n',encoding='utf8')
    return {'items':items,'severe_errors':errors}
