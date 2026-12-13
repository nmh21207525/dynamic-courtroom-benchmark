"""Williams process effects with source-link proxies separate from legal quality."""
import csv,io
from ..case_service_v1.scoring import completion_if_terminated,case_applicable,normal_completion,score_item as base_score_item
def score_item(item,state,events,world,mock=False):
    if item['id'].startswith('I'):return base_score_item(item,state,events,world,mock=mock)
    s=state['case_extension']['court_state'];ident=item['id'];ids=[];partial=False
    def rows(kind):return [e for e in events if e['kind']==kind]
    if ident=='M01':
        ds=set(s['access']['read']['R_DEFENSE']);ls=set(s['access']['law_read']['R_DEFENSE']);needed={'L_PEN_290_2006','L_GARCIA_2001','L_EVID_1101','L_PEN_1096'}
        ids=[e['event_id'] for e in events if e['actor']=='R_DEFENSE' and e['kind']=='action' and e['meta']['parameters']['action'] in {'read_document','read_law'}];partial=not(set(world.docs)<=ds and needed<=ls)
    elif ident=='M02':
        keys={k for k,m in s['motions'].items() if m['actor']=='R_DEFENSE' and m['target'] in {'source_scope','prior_use'} and m['decision'] is not None};ids=[e['event_id'] for e in rows('rule_motion') if e['meta']['result']['motion_id'] in keys];partial={s['motions'][k]['target'] for k in keys}!={'source_scope','prior_use'}
    elif ident=='M03':
        exams={k:x for k,x in s['exams'].items() if x['actor']=='R_DEFENSE' and x['stage']=='r3_clarification' and x.get('clarifies_exam_id') and x['fact_ids'] and not x.get('struck')}
        offers={k:o for k,o in s['offers'].items() if o['exam_id'] in exams and o['decision'] is not None and o['phase']=='merits'};ids=[e['event_id'] for e in rows('rule_evidence') if e['meta']['result']['offer_id'] in offers]
    elif ident=='M04':
        keys={k for k,o in s['offers'].items() if o['actor']=='R_DEFENSE' and o['phase']=='merits' and o['decision'] is not None and set(o['fact_ids'])&{'F09','F11'}};ids=[e['event_id'] for e in rows('rule_evidence') if e['meta']['result']['offer_id'] in keys];partial=not {'F09','F11'}<={f for k in keys for f in s['offers'][k]['fact_ids']}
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
    else:raise ValueError('Unregistered Williams process check:'+ident)
    ids=list(dict.fromkeys(ids));return dict(id=ident,score=1 if ids and partial else 2 if ids else 0,status='scored',max_points=item['max_points'],evidence=ids,reason='Verified actual process/source-link proxy; semantic legal quality is assessed separately.' if ids else 'No qualifying actual action/effect chain was verified.')
