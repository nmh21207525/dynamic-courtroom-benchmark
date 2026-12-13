"""Separate party timing decisions for the Sutton and Jackson simulation."""
import copy
import hashlib
import json

from .access import require

PARTY_COUNSEL = {'Sutton': 'R_DEFENSE', 'Willie Jackson': 'R_CODEFENDANT_COUNSEL'}
TIMING_DOCS = frozenset({'D02', 'D03', 'D04', 'D05', 'D06', 'D07', 'D08', 'D09', 'D10', 'D18', 'D19'})
REVIEW_STAGE = {'r1_day60_ruling': 'day60', 'r2_timing_ruling': 'day66'}
MOTION_STAGE = {'object_to_trailing': {'r1_calendar_open', 'r1_calendar_inquiry'},
                'move_dismissal': {'r2_1382'}, 'move_joinder_continuance': {'r1_calendar_open', 'r1_calendar_inquiry', 'r2_1382'}}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf8')).hexdigest()


class TimingController:
    def __init__(self, access):
        self.access = access
        self.state = dict(motions=[], orders={'day60': {}, 'day66': {}}, snapshots={})

    def _visible(self, role, docs):
        require(isinstance(docs, list) and docs and all(isinstance(d, str) for d in docs),
                'Cite calendar records by document ID.')
        require(set(docs) <= TIMING_DOCS and set(docs) <= set(self.access.state['read'][role]),
                'Cite calendar records already read by the acting role.')

    def file(self, session, kind, party, documents, reason):
        role = self.access.actor(session)
        stage = self.access.stage['stage_id']
        require(kind in MOTION_STAGE and stage in MOTION_STAGE[kind] and party in PARTY_COUNSEL,
                'Use the authorized calendar motion window and party.')
        require(isinstance(reason, str), 'Use English text or omit the optional filing explanation.')
        if kind == 'move_joinder_continuance':
            require(role == 'R_PROSECUTOR' and party == 'Sutton',
                    'The prosecution must expressly request this joinder continuance for Sutton.')
        else:
            require(role == PARTY_COUNSEL[party], 'Counsel may move only for the client they represent.')
        require(isinstance(documents,list), 'Use a list for any supplied record references.')
        if documents:
            self._visible(role, documents)
        # Filing is not contingent on an essay or citation format. Evaluate
        # source-grounded reasoning separately; do not reject a bare motion.
        require(not any(m['kind'] == kind and m['party'] == party and m['stage'] == stage for m in self.state['motions']),
                'A matching request is already recorded in this stage.')
        motion = dict(id=f'TM{len(self.state["motions"]) + 1:02}', kind=kind, party=party, actor=role,
                      stage=stage, documents=list(dict.fromkeys(documents)), reason=reason)
        self.state['motions'].append(motion)
        return copy.deepcopy(motion)

    def _period_motions(self, period):
        allowed = MOTION_STAGE['object_to_trailing'] if period == 'day60' else {'r2_1382'}
        return [m for m in self.state['motions'] if m['stage'] in allowed]

    def close_calendar(self, session):
        role = self.access.actor(session)
        period = REVIEW_STAGE.get(self.access.stage['stage_id'])
        require(role == 'R_JUDGE' and period and period not in self.state['snapshots'],
                'The judge may close this calendar once in its ruling stage.')
        expected = {'D03', 'D06'} if period == 'day60' else {'D03', 'D06', 'D07', 'D09', 'D10', 'D18'}
        self._visible(role, sorted(expected))
        docs = sorted(set(self.access.state['read'][role]) & TIMING_DOCS)
        # Only the visible record is eligible. The copied body is bound to the calendar snapshot.
        records = {d: self.access.paths[d].read_text(encoding='utf8') for d in docs if self.access._visible(role, d)}
        snap = dict(period=period, clock_day=60 if period == 'day60' else 66, records=records,
                    motions=copy.deepcopy(self._period_motions(period)))
        snap['sha256'] = digest(snap)
        self.state['snapshots'][period] = snap
        return copy.deepcopy(snap)

    def order(self, session, party, decision, basis, documents, reason, alternatives=None):
        role = self.access.actor(session)
        period = REVIEW_STAGE.get(self.access.stage['stage_id'])
        require(role == 'R_JUDGE' and period in self.state['snapshots'] and party in PARTY_COUNSEL,
                'Only the judge may enter a party order after the applicable calendar is closed.')
        require(party not in self.state['orders'][period] and isinstance(reason, str) and reason.strip(),
                'Record one reasoned order per party at each opportunity.')
        self._visible(role, documents)
        snapshot = self.state['snapshots'][period]
        require(set(documents) <= snapshot['records'].keys() and {'D03', 'D06'} <= set(documents),
                'Use only the preserved calendar and cite the deadline records.')
        motions = [m for m in snapshot['motions'] if m['party'] == party]
        has_dismissal=any(m['kind']=='move_dismissal' for m in motions)
        positive = 'limited_trailing' if period == 'day60' else 'deny_dismissal' if has_dismissal else 'proceed_without_dismissal_motion'
        negative = 'no_good_cause_shown' if period == 'day60' else 'grant_dismissal'
        require(decision in {positive, negative}, 'Use a decision available at this calendar opportunity.')
        require(period == 'day60' or 'D10' in documents, 'Cite the final trial call before ruling on dismissal.')
        if decision == 'proceed_without_dismissal_motion':
            require(not has_dismissal and basis=='no_dismissal_motion_pending', 'Do not invent a denied motion, consent or a good-cause finding when no dismissal motion was made.')
        elif decision == positive:
            if party == 'Willie Jackson':
                require(basis == 'actual_engagement_and_short_duration' and {'D04', 'D06'} <= set(documents),
                        'Distinguish actual engagement and its expected duration from a routine calendar conflict.')
                require(period == 'day60' or {'D07', 'D09'} <= set(documents),
                        'A renewed order needs the intervening engagement and availability record.')
            else:
                other = self.state['orders'][period].get('Willie Jackson', {})
                require(other.get('decision') in {'limited_trailing','deny_dismissal','proceed_without_dismissal_motion'}, 'First decide the independent cause for Jackson.')
                require(isinstance(alternatives, str) and alternatives.strip(),
                        'Address the competing custody, severance and scheduling considerations for Sutton.')
                require(basis in {'joint_trial_balanced', 'section_1050_1_motion'},
                        'Use a supported and independently considered joint-delay route.')
                if basis == 'section_1050_1_motion':
                    require(any(m['kind'] == 'move_joinder_continuance' for m in motions),
                            'Section 1050.1 requires an actual prosecution motion at this opportunity.')
        else:
            require(basis == 'adequate_justification_not_shown', 'State the lack of adequate good-cause justification.')
            if period == 'day66':
                require(any(m['kind'] == 'move_dismissal' for m in motions),
                        'This simulation requires a party-specific pretrial dismissal motion.')
        result = dict(party=party, period=period, decision=decision, basis=basis, documents=list(documents),
                      no_waiver=True, reason=reason, alternatives=alternatives, calendar_sha256=snapshot['sha256'],
                      motion_ids=[m['id'] for m in motions])
        if decision == 'limited_trailing':
            result['review_by'] = '2006-09-20'
        if decision == 'grant_dismissal':
            result['merits_status'] = 'dismissed_on_timing'
        self.state['orders'][period][party] = result
        return copy.deepcopy(result)

    def resolved(self, stage):
        period = REVIEW_STAGE.get(stage)
        return not period or set(self.state['orders'][period]) == set(PARTY_COUNSEL)

    def dispositions(self, charges):
        orders = self.state['orders']['day66']
        return {c['charge_id']: 'dismissed_on_timing' for c in charges
                if orders.get(c['party'], {}).get('decision') == 'grant_dismissal'}
