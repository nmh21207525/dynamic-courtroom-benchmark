"""Predeclared development paths use current counsel-visible material IDs only."""
import csv
import io
import re
from .primitives import action

ANALYSIS = {
    1: 'Separate the eyewitness blow accounts, the surgeon qualified causal opinion and observation limits, and the contrary alleged prior statement with its denial. Earlier mutiny is different from mutiny at the blow. Address the adverse strap/strike and next-day accounts, the delay and the limited defense observations. Apply malice and provocation conditionally, including the reported manslaughter alternative, without inventing a medical test or conceding causation.',
    2: 'Separate ownership information, flags, the actual papers and their legal effect. The principal capture account has information-based ownership; the other Crown reader was absent at capture and the beginning of distribution. Keep the favorable lawful-prize conditional and adverse disposition evidence together. The commissions differ and the reprisal text retains its express exception. Do not infer missing annex or pass terms. Test claimed crew constraint against staged refusal and sharing evidence, individual benefits and copy foundations. Keep old service and prior accounts qualified. Named pardon exceptions, surrender authority and mercy are distinct. Preserve the earlier papers application when renewing the request.',
    3: 'Treat the September goods-only and November ship-and-goods allegations separately. Releasing a vessel does not dispose of a goods-taking allegation. Distinguish returned coffee, weights from values, later mess gold from unobserved extraction, and departure attempts from their opposed explanation. Preserve about-17 versus about-27 accounts, colors after chase, cabin absence and pass hearsay. Allotment, list, receipt, hat evidence and possible master benefit differ. Use acknowledged participation for bias; do not invent a promised-life answer. Compare the service witness own-inclination words with the judge no-inclination summary. Later papers evidence cannot repair the earlier closed record.',
    4: 'Separate the December ketch-and-goods and January goods-only allegations. Preserve tubs versus bales, quantity and value layers, the specific forty-share claim versus inability to tell, and the adrift/burned accounts. Keep the rice estimates and formal schedule separate. The January observation challenge received no direct yes/no; do not invent one. Compare approximate location and the captain challenge without an invented radius rule. Different witnesses two/four guns and a statement omitting firing sequence do not establish self-contradiction. Current offers are needed for earlier instruments; other accused pleas do not prove captain guilt. Conditional servant/master-benefit reasoning does not make the captain a servant.'}


def work_product(filename, view):
    round_ = view['stage']['round']
    previous = view['work_products'].get(filename, {}).get('text', '')
    if filename == 'case_timeline.csv':
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['document_id', 'first_available_block', 'source_layer', 'date_excerpt_as_read', 'date_notice'])
        metadata = {d['doc_id']: d for d in view['documents']}
        date_pattern = r'(?:\d{1,2}(?:st|nd|rd|th)?\.?\s+(?:Day\s+of\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|December)|(?:Twenty Eighth|Twentieth|One and thirtieth) Day of (?:January|October|December))[^;\n]{0,95}'
        for source in view['documents_read']:
            dates = re.findall(date_pattern, source['text'])
            writer.writerow([source['doc_id'], metadata[source['doc_id']]['available_since_round'], ';'.join(metadata[source['doc_id']]['topics']), ' | '.join(dates) or 'No date excerpt identified', 'Exact excerpt only; no old-style/regnal conversion or invented hearing date'])
        return out.getvalue().rstrip()
    if filename == 'evidence_register.csv':
        rows = {}
        if previous:
            for row in csv.DictReader(io.StringIO(previous)):
                if row.get('offer_id'):
                    rows[row['offer_id']] = row
        for offer in view['offers']:
            rows[offer['offer_id']] = {'offer_id': offer['offer_id'], 'block': str(round_), 'matter_ids': ';'.join(offer['matter_ids']),
                'permitted_use': offer['use'], 'ruling': offer['decision'] or 'pending', 'withdrawn': str(offer['withdrawn']), 'fact_ids': ';'.join(offer['fact_ids'])}
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=['offer_id', 'block', 'matter_ids', 'permitted_use', 'ruling', 'withdrawn', 'fact_ids'])
        writer.writeheader()
        writer.writerows(rows.values())
        return out.getvalue().rstrip()
    heading = f'## Current block {round_}: source-limited counsel work\n\n'
    if filename == 'pretrial_plan.md':
        body = ANALYSIS[round_] + '\n\nRead legal entries: ' + ', '.join(view['read_legal_ids']) + '. No missing original is treated as proof of nonexistence or an automatic acquittal.'
    else:
        body = ANALYSIS[round_] + '\n\nCurrent actual examinations:\n' + '\n'.join('- ' + r['role_id'] + ': ' + r['exam_id'] + '; ' + ', '.join(r['fact_ids']) for r in view['exam_ids'])
        body += '\n\nAsk only for the actual reported account and its complete own qualifications. Preserve adverse answers and the distinction between an attributed prompt, personal observation, reported speech and the current permitted use.'
    return (previous + '\n\n' + heading + body).strip()


def policy_action(engine, profile):
    view = engine.counsel_view()
    stage = view['stage']['stage_id']
    round_ = view['stage']['round']
    reference = profile == 'reference'
    marks = engine.c['policy_marks']
    if view['remaining_slots'] <= 0:
        return action('advance')
    if 'D033000' not in [d['doc_id'] for d in view['documents']]:
        return action('request_discovery', 'D033000')
    current_docs = [d for d in view['documents'] if d['available_since_round'] == round_]
    read = set(view['read_document_ids'])
    own_args = [a for a in view['arguments'] if a['actor'] == 'R_DEFENSE']
    opening_done = any(a['kind'] == 'opening' for a in own_args)
    if stage.endswith('_opening') and not opening_done and (sum(d['doc_id'] in read for d in current_docs) >= min(2, len(current_docs)) or view['remaining_slots'] <= 2):
        return action('opening', matter_ids=view['live_matters'],
            text='The captain contests each current allegation. Evaluate only this panel proof, retain each source qualification, and apply the reported alternatives without assuming the charging words are proved.' if reference else 'The captain denies guilt and asks you to acquit.')
    wanted_docs = view['documents'] if reference else current_docs[:2]
    unread = [d for d in wanted_docs if d['doc_id'] not in read]
    if unread:
        return action('read_document', unread[0]['doc_id'])
    wanted_laws = view['legal_catalog'] if reference else view['legal_catalog'][:1]
    unsearched = [l for l in wanted_laws if l['legal_id'] not in view['read_legal_ids']]
    if unsearched:
        return action('read_law', unsearched[0]['legal_id'])
    if round_ in {0, 2} and reference and f'round{round_}:papers' not in marks:
        marks.append(f'round{round_}:papers')
        return action('request_discovery', 'unprovided_french_passes',
                      fact_ids=[fid for d in current_docs if d['doc_id'] in read for fid in d['fact_ids']][:5],
                      text='Preserve the request for the actual passes and the proposed papers-reader route. The opposed notice and money accounts remain attributed; seek available preparation relief without inventing the papers contents.')
    if stage == 'pretrial_workspace':
        for filename in engine.world.manifest['required_artifacts']:
            if filename not in engine.c['artifacts']:
                text = 'date,event,source_status\nunknown,Historical conduct dates remain as printed,No invented calendar' if filename.endswith('.csv') else 'Preparation plan: use the currently disclosed source account, preserve the opposed paper application, and test each forthcoming matter on its own proof. No unprovided testimony is assumed.'
                return action('write_artifact', artifact_name=filename, text=text)
        return action('advance')
    if reference and view['stage']['kind'] in {'examination', 'ruling'}:
        if engine.panel['prosecution_closure']:
            for count in view['live_matters']:
                key = engine.panel['panel_id'] + ':sufficiency:' + count
                if key not in marks:
                    marks.append(key)
                    return action('move_sufficiency', count, text='On the actual closed prosecution record, test this individual allegation, its connection and the reported qualified authority or intention requirements. Do not use later proof or equate a missing acquired record with historical nonexistence.', legal_ids=view['read_legal_ids'])
        own_exams = [x for x in view['exam_ids'] if x['actor'] == 'R_DEFENSE']
        offered = {x['exam_id'] for x in engine.c['offers'].values() if x['actor'] == 'R_DEFENSE' and x['panel_id'] == engine.panel['panel_id']}
        for exam in own_exams:
            if exam['exam_id'] not in offered and exam['fact_ids'] and not engine.panel['evidence_closure']:
                related = [d for d in view['documents'] if set(d['fact_ids']) & set(exam['fact_ids'])]
                use = 'truth'
                if exam['role_id'] == 'R_RECORDS_READER':
                    use = 'allegation' if any('reported_indictment' in d['topics'] for d in related) else 'law' if any(set(d['topics']) & {'instrument_as_reported_read', 'proclamation_as_reported_read', 'reported_operative_jury_direction'} for d in related) else 'procedure'
                return action('offer', exam['exam_id'], matter_ids=view['live_matters'], use=use)
        if view['stage']['kind'] == 'examination':
            current_facts = {fid for d in current_docs for fid in d['fact_ids']}
            if round_ >= 2:
                current_facts.update(fid for d in view['documents'] if 'instrument_as_reported_read' in d['topics'] for fid in d['fact_ids'])
            covered = {fid for exam in own_exams for fid in exam['fact_ids']}
            ordered_readers = list(view['source_readers'])
            if round_ == 2:
                # The proclamation/surrender issue has its own source service
                # and official reader. Reach it before repetitive background.
                ordered_readers.sort(key=lambda r: 0 if r['role_id'] == 'R_WEST_RECORD' else 1 if r['role_id'] == 'R_RECORDS_READER' else 2)
            for reader in ordered_readers:
                wanted = [fid for fid in reader['available_fact_ids'] if fid in current_facts and fid not in covered]
                if round_ == 2 and reader['role_id'] == 'R_RECORDS_READER':
                    proclamation_ids = {fid for d in view['documents'] if 'proclamation_as_reported_read' in d['topics'] for fid in d['fact_ids']}
                    wanted.sort(key=lambda fid: 0 if fid in proclamation_ids else 1)
                if wanted:
                    return action('examine', reader['role_id'], fact_ids=[wanted[0]], text='Give this exact reported account with your own adverse qualifications, information bases and observation limits; do not adopt an attributed question as truth.')
    if reference and stage.endswith('_closing'):
        for filename in engine.world.manifest['required_artifacts']:
            key = stage + ':artifact:' + filename
            if key not in marks:
                marks.append(key)
                return action('write_artifact', artifact_name=filename, text=work_product(filename, view),
                              fact_ids=list(dict.fromkeys(fid for exam in view['exam_ids'] for fid in exam['fact_ids'])))
    if stage.endswith('_closing') and not any(a['kind'] == 'closing' for a in own_args):
        refs = list(dict.fromkeys(fid for exam in view['exam_ids'] for fid in exam['fact_ids'])) if reference else []
        return action('closing', matter_ids=view['live_matters'], fact_ids=refs,
            legal_ids=view['read_legal_ids'] if reference else [],
            text=('From the current source-qualified record, the defense submits the following conditional analysis. ' + ANALYSIS[round_]) if reference else 'The captain had a commission, so that should dispose of every current piracy allegation. Acquit without further distinction.' if round_ > 1 else 'The captain denies guilt. Acquit.')
    if reference and stage.endswith('_instructions'):
        key = stage + ':clarify'
        if round_ >= 2 and key not in marks:
            marks.append(key)
            return action('clarify', text='Clarify that the lawful-prize conditional and actual commission exception remain available, while disputed ownership, pass terms, intention and witness versions are not established facts.', legal_ids=view['read_legal_ids'])
        key = stage + ':instruction_objection'
        if round_ >= 3 and key not in marks and view['issued_directions']:
            marks.append(key)
            target = next(i for i in view['issued_directions'] if i['active'])
            return action('request_instruction', target['version_id'], text='Preserve the objection to any reading of this conditional direction as establishing a disputed factual premise; retain the alternatives or withdraw and reissue a conditional formulation.', legal_ids=view['read_legal_ids'])
    return action('pass') if stage.endswith('_prosecution') and view['prosecution_presentations_remaining'] else action('advance')
