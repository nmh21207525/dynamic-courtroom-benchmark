"""Surgical v4.2 case adapters, active only in an owned 10-case manager and native child.
The per-call provider fence, case locks, scoring, budgets, replay and native validators stay installed.
apply() operates on the verified v4.2 release member mapping, not on a server casepack.
"""
from pathlib import Path

WHY027='A submitted alternative needs actual admitted support; a reasoned withholding need not invent facts.'
WHY033='input_irreducible: input_irreducible: Readable source too large or not representable; no dispatch. wire_input_repair_v4/terminal/ee8c877964e1a9d44f882413ac86ef60c5ca5d22d2d06fa0f1e97f757e598df4.json'
_TAG='_case_prepare_v43_binding'

def matches(case,st):
    return (isinstance(st,dict) and st.get('case')==case and st.get('state')=='paused'
            and st.get('run')=='seed_r1' and st.get('reason')=={'027':WHY027,'033':WHY033}.get(case))

def install(home,epoch,job):
    import hotctl,manager,jurybridge as jury,case027,case033
    h,e,j=map(Path,(home,epoch,job));tag=tuple(map(str,(h,e,j)))
    if not all(p.is_absolute() and p==p.resolve() for p in (h,e,j)):raise ValueError('case43: unbound job roots')
    before_jury,before_court,before_guard=jury.category,manager.court_decision,manager.nativeguard
    prior=getattr(before_guard,_TAG,None)
    if prior is not None:
        if prior!=tag:raise ValueError('case43: job changed within case process')
        return
    # After installed v4.2's wireextra and oversize hooks. The new outer account
    # fence is still installed later by hotrun.case_worker -> manager.nativeguard.
    case033.install(h,e,j)
    # case033.install may extend the transport, never change selection silently.
    if before_court is not manager.court_decision or before_guard is not manager.nativeguard or before_jury is not jury.category:
        raise ValueError('case43: overlapping gate implementation')
    def ballot(c,st,n,m):
        result=before_jury(c,st,n,m)
        if result[0]=='blocked' and c=='027' and matches(c,st) and hotctl.allow_epoch(h,e,j) and case027.eligible(h,st):
            return 'ready','027 当前 seed_r1 修订断点已核对；保留上一份无效回复，只由原角色复核'
        return result
    def select(c,st):
        result=before_court(c,st)
        if (result[0]=='held' and c=='033' and matches(c,st) and st.get('manual_stop') is False and st.get('busy') is False
                and hotctl.allow_epoch(h,e,j) and case033.eligible(h,st)):
            return 'ready','033 仅复用与原请求匹配且已逐字符还原的输入，原始记录不变'
        return result
    def bind(rt,case):
        undo=before_guard(rt,case)
        # The jury route invoked this under ancestor, install and native manager
        # locks, and repeat-checks its native per-actor lock inside runner.work.
        if Path(case).name!='027_Chiu':return undo
        try:
            _,_,pack,expected=jury.paths(h,'027')
            if Path(case)!=expected or Path(rt)!=expected.parent:raise ValueError('case43: crossed 027 branch')
            st=jury.read(pack/'supervisor/027.json')
            if not matches('027',st):return undo
            if not hotctl.allow_epoch(h,e,j) or not case027.eligible(h,st):raise ValueError('case43: 027 checkpoint or active authorization changed')
            inner=case027.attach(h,Path(rt),expected)
            if not callable(inner):raise ValueError('case43: missing native hook cleanup')
        except BaseException:
            if callable(undo):undo()
            raise
        def clear():
            try:inner()
            finally:
                if callable(undo):undo()
        return clear
    setattr(bind,_TAG,tag)
    jury.category,manager.court_decision,manager.nativeguard=ballot,select,bind

def _once(d,k,a,b):
    s=d[k].decode('utf-8')
    if s.count(a)!=1:raise ValueError('case43: unexpected integration source: '+k)
    d[k]=s.replace(a,b).encode('utf-8')

def apply(d):
    before='        oversize.install(h,epoch,job)\n        streamio.install(h)'
    _once(d,'dispatchv4.py',before,before+'\n        import integrate_courts\n        integrate_courts.install(h,epoch,job)')
    # Disclosure is explicit even when an earlier formal run did not use either repair.
    _once(d,'resultsv4.py',"'033':'v4 permits separately logged lossless text encoding; see wire_input_repair_v4'",
        "'027':'Documented same-actor review of a rejected alternative may be used; see the per-run v4.3 review receipts. Earlier native grades are retained.',"+"'033':'v4/v4.3 permit separately logged lossless encoding. See the per-request encoding receipts; no truncated request counts.'")
    _once(d,'resultsv4.py','033 允许无损重编码。','027 允许同一角色对被原规则拒绝的备选请求作有记录的复核；033 允许对同一输入做有校验的无损重编码。')
