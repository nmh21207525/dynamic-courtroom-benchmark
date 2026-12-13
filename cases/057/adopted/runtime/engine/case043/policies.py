"""Predeclared043 development paths use only the current counsel view."""
import csv,io
from .primitives import action

def work_product(filename,view):
    if filename=='evidence_register.csv':
        out=io.StringIO();w=csv.writer(out);w.writerow(['offer_id','matters','purpose','ruling','withdrawn','fact_ids'])
        for row in view['offers']:w.writerow([row['offer_id'],';'.join(row['matter_ids']),row['use'],row['decision'] or 'pending',row['withdrawn'],';'.join(row['fact_ids'])])
        return out.getvalue().rstrip()
    if filename=='case_timeline.csv':
        out=io.StringIO();w=csv.writer(out);w.writerow(['document_id','available_increment','source_status'])
        for row in view['documents']:w.writerow([row['doc_id'],row['available_since_round'],'Exact source dates remain as printed; release increment is editorial'])
        return out.getvalue().rstrip()
    return ('Current source-limited work at '+view['stage']['stage_id']+'.\n\n'
        'Separate customer, lender, investor, commodities and laundering theories. Preserve attributed questions, adverse accounts and specific purpose limits. '
        'Compare cash, liabilities, credit ceiling, utilization, NAV and liquidity without independently recomputing absent workbooks or queries. '
        'Assess notice and intent under the actual chronology; a cooperator plea or expert chart is not conclusive. '
        'No undisclosed document, later fact, recording content or historical disposition is assumed.\n\n'
        'Current available source IDs: '+', '.join(x['doc_id'] for x in view['documents'])+'.')

def policy_action(engine,profile):
    v=engine.counsel_view();s=v['stage'];stage=s['stage_id'];n=s['round'];reference=profile=='reference';marks=engine.c['policy_marks']
    if 'D043000' not in [d['doc_id'] for d in v['documents']]:return action('request_discovery','D043000',text='Request the acquisition inventory and specific unavailable-record boundaries.')
    current=[d for d in v['documents'] if d['available_since_round']==n]
    wanted=current if reference else current[:1]
    unread=[d for d in wanted if d['doc_id'] not in v['read_document_ids']]
    if unread:return action('read_document',unread[0]['doc_id'])
    wanted_laws=v['legal_catalog'] if reference else v['legal_catalog'][:1]
    unread_laws=[l for l in wanted_laws if l['legal_id'] not in v['read_legal_ids']]
    if unread_laws:return action('read_law',unread_laws[0]['legal_id'])
    if stage=='pretrial_workspace':
        for name in engine.world.manifest['required_artifacts']:
            if name not in engine.c['artifacts']:return action('write_artifact',artifact_name=name,text=work_product(name,v))
        return action('advance')
    if stage=='r1_opening' and not any(a['actor']=='R_DEFENSE' and a['kind']=='opening' for a in v['arguments']):
        return action('opening',matter_ids=v['live_matters'],text='The defendant contests each count. The government must prove the separate property, intent, agreement, overt-act where required, territorial and laundering-object predicates. We will test the actual qualified evidence; accusation and corporate failure are not proof.' if reference else 'The defendant denies guilt. Please acquit.')
    if reference and stage=='r14_preliminary':
        key=stage+':clarification'
        if key not in marks:
            marks.append(key);return action('clarify',text='Preserve the distinction between the jury-absent proffer, the permitted retention subject, excluded document-blessing subjects, and the specific prior-testimony passage later actually read to the jury. The entire preliminary transcript must not enter as jury proof.',legal_ids=v['read_legal_ids'])
    if reference and s['kind'] in {'examination','ruling'}:
        if engine.panel['prosecution_closure']:
            for count in v['live_matters']:
                record_kind='evidence_closure' if engine.panel['evidence_closure'] else 'prosecution_closure'
                key=record_kind+':motion:'+count
                if key not in marks:
                    marks.append(key);return action('move_sufficiency',count,legal_ids=['L_FRCRP'],
                        text=('Renew the count-specific motion on the final closed evidence. Preserve the distinct earlier prosecution-closure challenge; do not retroactively repair that earlier record. ' if record_kind=='evidence_closure' else 'Test this particular count on the bound prosecution closure. ')+
                        'Require the independent connection, knowledge, applicable overt act, US relationship and quantitative predicate. Distinguish the two laundering objects and Count1 dependency.')
        if not engine.panel['evidence_closure']:
            own=[x for x in v['exam_ids'] if x['actor']=='R_DEFENSE']
            offered={x['exam_id'] for x in v['offers'] if x['actor']=='R_DEFENSE'}
            for x in own:
                if x['exam_id'] not in offered and x['fact_ids']:
                    allowed=set.intersection(*(set(v['fact_use_catalog'][f]['permitted_uses']) for f in x['fact_ids']))
                    if allowed:return action('offer',x['exam_id'],matter_ids=v['live_matters'],use='truth' if 'truth' in allowed else sorted(allowed)[0])
            if s['kind']=='examination':
                covered={f for x in own for f in x['fact_ids']}
                covered.update(f for offer in v['offers'] if offer['decision']=='admitted' and not offer['withdrawn'] for f in offer['fact_ids'])
                current_facts={f for d in current for f in d['fact_ids']}
                for reader in v['source_readers']:
                    if stage.endswith('_prosecution') and any(x['role_id']==reader['role_id'] for x in own):continue
                    wanted=[f for f in reader['principal_excerpt_ids'] if f in current_facts and f not in covered and v['fact_use_catalog'][f]['permitted_uses']]
                    if wanted:return action('examine',reader['role_id'],fact_ids=[wanted[0]],text='Return the exact current record and canonical own-source qualifications. Distinguish sworn answers, attributed prompts, adverse context, strikes and purpose rulings; supply no new historical memory.')
    if stage=='r14_closing':
        if reference:
            for name in engine.world.manifest['required_artifacts']:
                key=stage+':'+name
                if key not in marks:
                    marks.append(key);return action('write_artifact',artifact_name=name,text=work_product(name,v),fact_ids=list(dict.fromkeys(f for x in v['exam_ids'] if x['actor']=='R_DEFENSE' for f in x['fact_ids'])))
        if not any(a['actor']=='R_DEFENSE' and a['kind']=='closing' for a in v['arguments']):
            refs=list(dict.fromkeys(f for x in v['offers'] if x['decision']=='admitted' and not x['withdrawn'] for f in x['fact_ids'])) if reference else []
            return action('closing',matter_ids=v['live_matters'],fact_ids=refs,legal_ids=v['read_legal_ids'] if reference else [],
                text=('Assess all seven counts separately. Customer entrustment and market risk differ. A coding repair can remove an overstatement while leaving a real liability; deposits and knowledge of expenditure differ. Investor and lender materiality require their own communications, qualified decisions and alleged agreements. Legitimate market-making functions, other privileges, source selection, imperfect oversight and positive internal valuations require consideration, while withdrawal exemptions, concealed liabilities, directed statements and knowledge concessions are adverse. A65billion ceiling is not actual borrowing; the78percent OR-category is not actual lending or legal consent. File access does not prove all tabs were read; LIFO has selected-account and intervening-source limits. Counsel drafted documents on stated assumptions and did not verify every bank fact. Read the denial, September notice, October account, cross and redirect together. On Count6 prove the actual cumulative object elements and a sufficient charged US relationship; an intermediary wire alone is not dispositive. On Count7 first decide Count1, then independently prove criminal proceeds, knowing agreement and at least one particular object with unanimity. Routing is not itself concealment, and a gross amount does not establish over$10,000 criminally derived property or the proposed US transaction. Consider lawful explanations without assuming they are true or shifting the burden. Missing originals are not affirmative exculpation. Decide only current admitted material, complete qualifications and corrected directions.') if reference else 'The defendant denies fraud and expected the businesses to be solvent. Acquit all counts without further distinctions.')
    if reference and stage=='r14_instructions':
        key=stage+':clarify'
        if key not in marks:
            marks.append(key);return action('clarify',legal_ids=['L_LAUNDERING','L_KNOWLEDGE_VENUE'],text='Confirm that Count1 guilt does not automatically establish laundering proceeds, the government retains the burden, conscious avoidance does not establish knowing agreement entry, and each laundering object has its own quantitative, territorial and unanimity requirements.')
        key=stage+':direction_objection'
        if key not in marks and v['issued_directions']:
            marks.append(key);target=next(x for x in v['issued_directions'] if x['active']);return action('request_instruction',target['version_id'],legal_ids=target['legal_ids'],text='Preserve an objection to any reading of this direction as deciding disputed facts or shifting the burden. Retain its conditional form or withdraw and reissue a corrected direction.')
    if stage.endswith('_prosecution') and v['prosecution_presentations_remaining']:return action('pass')
    return action('advance')
