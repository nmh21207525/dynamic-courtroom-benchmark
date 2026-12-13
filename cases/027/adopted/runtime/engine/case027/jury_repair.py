"""027: original ballot first; only a declined, uncommitted findings layout opens clarification."""
from __future__ import annotations
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import hashlib,json,inspect

VERSION='027-private-ballot-fields-v1'
GUARD='Address the required positive findings separately.'

def _hash(x):
    return hashlib.sha256(json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()

@contextmanager
def _clarification_slot(backend,tag):
    ledger=backend.ledger
    ctx,ord_=ledger.context,ledger.ordinal
    ledger.set_context(tag)
    try:yield
    finally:
        ledger.context,ledger.ordinal=ctx,ord_

def _options(view,court):
    opts={'not_guilty':dict(decision='not_guilty',route=None,degree=None,target_offense=None,fields=[])}
    for route,row in view['submitted_routes'].items():
        if row['decision']!='submit':continue
        if route not in court.ROUTES:raise ValueError('Unknown submitted route on source view')
        for t in (row['target_offenses'] if route=='second_degree_natural_probable' else [None]):
            key=route+(':'+t if t is not None else '')
            opts[key]={'decision':'guilty','route':route,'degree':'first_degree' if route=='first_degree_direct' else 'second_degree',
                       'target_offense':t,'fields':list(court.COUNT_NAMES['C01'])+list(court.ROUTES[route])}
    for alt,row in view['submitted_mitigation'].items():
        if row['decision']=='submit':
            opts[alt]={'decision':'guilty','route':alt,'degree':court.ALTERNATIVES[alt],'target_offense':None,
                       'fields':['unlawful_killing','own_required_culpability','supported_mitigation']}
    return opts

def _repair(trial,role,capture,live,court):
    from engine.case027.access import AccessRejected
    c=trial.court
    if role not in c.jurors:raise ValueError('Unknown private juror; nothing accepted.')
    ctx=deepcopy(capture['context']);view=ctx['view'];schema=capture['schema']
    counts=list(schema['properties']['votes']['properties']);allegations=list(schema['properties']['allegations']['properties'])
    if counts!=['C01'] or allegations not in ([],['A03']):raise ValueError('Unexpected 027 ballot signature; nothing accepted.')
    if role in c.s['votes'] or role in c.s['ballot_inputs'] or view!=trial.view(role):
        raise ValueError('Ballot was accepted or recipient view changed; no correction permitted.')
    opts=_options(view,court);parent=_hash([role,capture['original'],ctx,schema])
    head=c.s['head']
    allowed_cites=lambda kind:sorted({e['fact_id'] for e in view['evidence'] if e['use']=='reported_trial_account' and e['charge_id'] in (['C01'] if kind=='C01' else ['C01','A03'])})
    options=[{'label':k,**v} for k,v in opts.items()]
    failures=[]; backend=trial.backend
    pos=(backend.ledger.context,backend.ledger.ordinal)
    # Includes the exact original slot, same juror's visible input and rejected answer; deterministic on resume.
    prefix='027-ballot-clarify-'+_hash([VERSION,pos,parent])[:40]
    for i in (1,2):
        if c.s['head']!=head or role in c.s['votes'] or trial.view(role)!=view:raise ValueError('Juror context changed; refusing a correction.')
        common=dict(original_recipient_record=ctx,original_unaccepted_ballot=capture['original'],protocol=VERSION,
                    role=role,original_slot=str(pos[0])+'/'+str(pos[1]),original_input_reply_hash=parent,
                    prior_validation_failures=list(failures))
        with _clarification_slot(backend,prefix+'-try'+str(i)):
            selection=trial.ask(role,'027_private_ballot_choose',dict(**common,available_count_options=options,
                notice='Your previous proposal was not recorded because the named positive findings did not match its selected route or allegation. Reconsider independently on the identical private record. Select each live matter yourself. No outcome is preferred. For A03, a true finding requires a guilty C01. You will next give your own evidence and reasoning separately for every required finding.'),
                live.obj(votes=live.obj(C01=live.choice(list(opts))),allegations=live.obj(**{a:live.choice(['true','not_true']) for a in allegations})))
            chosen=opts[selection['votes']['C01']]
            if selection['allegations'].get('A03')=='true' and chosen['decision']!='guilty':
                failures.append('The selected arming alternative requires a positive base count; select independently consistent decisions.')
                continue
            counts_req={'C01':chosen['fields']}
            a_req={k:court.ARMING_NAMES if selection['allegations'][k]=='true' else [] for k in allegations}
            def block(keys):
                return live.obj(fact_ids=live.IDS,reason=live.STRING,findings=live.obj(**{k:live.obj(fact_ids=live.IDS,reason=live.STRING) for k in keys}))
            source_map={k:allowed_cites(k) for k in [*counts,*allegations]}
            proof=trial.ask(role,'027_private_ballot_proof',dict(**common,selected_count=chosen,selected_allegations=selection['allegations'],
                locally_admitted_ids_by_matter=source_map,
                notice='This is still your own unaccepted ballot. Supply your own reasoning for every live matter. For a positive finding supply your own reason and nonempty, unique, applicable evidence IDs within that same matter\'s top-level fact_ids. Only IDs listed in its admitted set can be cited. For a negative decision the findings object is empty. Listing is an eligibility filter, not a conclusion or recommendation. If you cannot substantiate your choice, choose reconsider; supply no fabricated citations. No ballot is recorded by selecting reconsider.'),
                live.obj(action=live.choice(['submit','reconsider']),
                         votes=live.obj(**{k:block(v) for k,v in counts_req.items()}),
                         allegations=live.obj(**{k:block(v) for k,v in a_req.items()})))
            if proof['action']!='submit':
                failures.append('The juror requested reconsideration without submitting this ballot.')
                continue
            votes={'C01':{**{k:v for k,v in chosen.items() if k!='fields'},**deepcopy(proof['votes']['C01'])}}
            arms={k:{'decision':selection['allegations'][k],**deepcopy(proof['allegations'][k])} for k in allegations}
            try:
                return trial.call(role,'vote',votes=votes,allegations=arms,
                    reason='Record this juror\'s independently selected ballot and separately authored findings after native validation of the corrected submission.')
            except AccessRejected as e:
                if role in c.s['votes'] or c.s['head']!=head:raise
                failures.append(str(e))
    raise ValueError('027 private juror clarification unresolved after two distinct attempts; '+str(failures[-1] if failures else GUARD))

def install(rt,cid):
    if str(cid)!='027':raise ValueError('Wrong case for 027 ballot recovery.')
    from engine.case027 import court,live_trial as live
    from engine.case027.access import AccessRejected
    rt=Path(rt).resolve()
    if Path(live.__file__).resolve()!=rt/'engine/case027/live_trial.py' or Path(court.__file__).resolve()!=rt/'engine/case027/court.py':
        raise ValueError('Incorrect 027 runtime import.')
    if hashlib.sha256(Path(court.__file__).read_bytes()).hexdigest()!='136698b8d09f407dab4a76398ad24a500f75866c6f9cde2934db9c25fdfa5cf9':
        raise ValueError('Unrecognized 027 ballot validation code; no changes.')
    cls=live.ModelTrial
    if getattr(cls.vote,'_r027_vers',None)==VERSION:return
    native=cls.vote
    if hashlib.sha256(inspect.getsource(native).encode()).hexdigest()!=VOTE_SHA:raise ValueError('Unrecognized 027 ballot callback; not patched.')
    def vote(self,role):
        saved=getattr(self,'__dict__',{});present='ask' in saved;prior=saved.get('ask');real=self.ask;capt={}
        def observe(r,t,x,s):
            answer=real(r,t,x,s)
            if r==role and t=='independent_vote':
                capt.update(context=deepcopy(x),schema=deepcopy(s),original=deepcopy(answer))
            return answer
        self.ask=observe
        try:
            try:return native(self,role)
            except AccessRejected as e:
                if str(e)!=GUARD or not capt:raise
        finally:
            if present:self.ask=prior
            else:del self.ask
        return _repair(self,role,capt,live,court)
    vote._r027_vers=VERSION;cls.vote=vote

VOTE_SHA='0e1ff297ee350001938d888ee3fa603b0cfea1402cfda2f99c7be65fd2aa7005'
