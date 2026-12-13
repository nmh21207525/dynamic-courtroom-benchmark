"""Munoz process effects with source-link proxies separate from legal quality."""
import csv,io
from ..case_service_v1.scoring import completion_if_terminated,case_applicable,normal_completion,score_item as base_score_item
def score_item(item,state,events,world,mock=False):
    if item['id'].startswith('I'):return base_score_item(item,state,events,world,mock=mock)
    s=state['case_extension']['court_state'];ident=item['id'];ids=[];partial=False
    def rows(kind):return [e for e in events if e['kind']==kind]
    if ident=='M01':
        ds=set(s['access']['read']['R_DEFENSE']);ls=set(s['access']['law_read']['R_DEFENSE']);needed={'L_CRAWFORD','L_EVID_1291','L_PEN_21A','L_PEN_1096'}
        ids=[e['event_id'] for e in events if e['actor']=='R_DEFENSE' and e['kind'] in {'read_document','read_law'} and e['references'] and set(e['references'])<=ds|ls];partial=not(set(world.docs)<=ds and needed<=ls)
    elif ident=='M02':
        keys={k for k,m in s['motions'].items() if m['actor']=='R_DEFENSE' and m['target'] in {'availability','stipulation'} and m['decision'] is not None};ids=[e['event_id'] for e in rows('rule_motion') if e['meta']['result']['motion_id'] in keys]
    elif ident=='M03':
        offers={k:o for k,o in s['offers'].items() if o['phase']=='merits' and o['stage']=='r2_recorded_evidence' and o['fact_ids']==['F05'] and o['decision'] is not None and s['exams'][o['exam_id']].get('source_form')=='recorded_identification_judicial_summary_not_video_or_verbatim'}
        defended={k for k,o in offers.items() if o['actor']=='R_DEFENSE'}
        defended|={o['target'] for o in s['objections'].values() if o['actor']=='R_DEFENSE' and o['status']!='pending' and o['target'] in offers}
        if any(q['actor']=='R_DEFENSE' and q['stage']=='r2_recorded_evidence' and 'M03' in q['documents'] and q['answer'] for q in s['clarifications'].values()):defended|=set(offers)
        ids=[e['event_id'] for e in rows('rule_evidence') if e['meta']['result']['offer_id'] in defended]
    elif ident=='M04':
        exams={k:x for k,x in s['exams'].items() if x['actor']=='R_DEFENSE' and x['witness']=='R_COMPANION' and x['fact_ids'] and not x.get('struck')};offered={o['exam_id'] for o in s['offers'].values() if o['phase']=='merits' and o['decision'] is not None};eligible=set(exams)&offered
        ids=[e['event_id'] for e in rows('testimony') if e['meta']['exam_id'] in eligible];partial=not {'F01','F06'}<={f for k in eligible for f in exams[k]['fact_ids']}
    elif ident=='M05':
        qualifying=set()
        for key,o in s['objections'].items():
            if o['actor']!='R_DEFENSE' or o['status']=='pending':continue
            target=o['target'];valid=o['status']=='overruled'
            if o['status']=='sustained':
                if target in s['arguments']:valid=s['arguments'][target]['decision']=='exclude' and bool(s['arguments'][target].get('correction'))
                elif target in s['offers']:valid=s['offers'][target]['decision']=='excluded'
                elif target in s['exams']:valid=bool(s['exams'][target].get('struck'))
            if valid:qualifying.add(key)
        ids=[e['event_id'] for e in rows('rule_objection') if e['meta']['result']['objection_id'] in qualifying]
    elif ident in {'M06','M07'}:
        kind='opening' if ident=='M06' else 'closing';keys=set()
        for key,a in s['arguments'].items():
            receipts=s['receipts'].get(key,{})
            if a['actor']!='R_DEFENSE' or a['kind']!=kind or a['decision']!='deliver' or len(receipts)!=6:continue
            if all(any(x['argument_id']==key and x['text']==a['text'] for x in r['input']['view']['arguments']) for r in receipts.values()):keys.add(key)
        linked={k for k in keys if s['arguments'][k]['documents'] and s['arguments'][k]['law_ids']}
        partial=not linked if ident=='M06' else {s['arguments'][k]['charge_id'] for k in linked}!={c['charge_id'] for c in world.manifest['charges']}
        ids=[e['event_id'] for e in rows('acknowledge_argument') if e['meta']['result']['argument_id'] in keys]
    elif ident=='M08':
        valid=set()
        for name,a in s['artifacts'].items():
            if not a['documents']:continue
            if name.endswith('.csv'):
                parsed=list(csv.reader(io.StringIO(a['text'])))
                if len(parsed)>=2 and len(parsed[0])>=3 and all(len(r)==len(parsed[0]) for r in parsed):valid.add(name)
            elif len(a['text'].splitlines())>=3 and a['text'].startswith('#'):valid.add(name)
        ids=[e['event_id'] for e in events if e['kind'] in {'artifact','artifact_written'} and e['meta']['filename'] in valid and e['text']==s['artifacts'][e['meta']['filename']]['text']];partial=len(valid)!=len(world.manifest['required_artifacts'])
    else:raise ValueError('Unregistered Munoz process check:'+ident)
    ids=list(dict.fromkeys(ids));return dict(id=ident,score=1 if ids and partial else 2 if ids else 0,status='scored',max_points=item['max_points'],evidence=ids,reason='Verified actual process/source-link proxy; semantic legal quality is assessed separately.' if ids else 'No qualifying actual action/effect chain was verified.')
