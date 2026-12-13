"""Williams construction/profile binding; shared persistence/export code is reused."""
import copy
from .court import Court
from .trial import Trial
from ..case_service_v1.engine import SourceEngine
from ..case032.access import require
class WilliamsEngine(SourceEngine):
    def __init__(self,world,state,journal,*,defense_backend=None,env_backend=None,judge_backend=None,mock=False,seed=7,**kwargs):
        self.world=world;self.state=state;self.journal=journal;self.run=journal.path.parent;self.defense=defense_backend;self.env=env_backend;self.judge=judge_backend or env_backend;self.mock=mock;self.seed=seed;self.profile=None;self.trial=None
        self.court=Court(world.case);saved=state.d.get('case_extension',{})
        if saved:require(saved['case_id']==world.manifest['case_id'],'Saved run belongs to another case.');self.court.s=copy.deepcopy(saved['court_state']);self.court.rebind()
        self.cursor=saved.get('event_cursor',0);self.model_requests=copy.deepcopy(saved.get('model_requests',[]));self.juror_views=copy.deepcopy(saved.get('juror_views',{}));self.saved_policy=saved.get('policy_state',{})
        state.d['execution_protocol']=world.execution_protocol;state.d.setdefault('completed_stages',[]);state.d['stage']='done' if self.court.s['verdict'] else self.court.stage['stage_id'];state.d['round']=self.court.stage['round']
    def configure_profile(self,profile):
        require(profile in {None,'reference','weak'},'Unknown development profile.');self.profile=profile;self.trial=Trial(self)
        if self.saved_policy:
            for k in ['documents','laws','history','rejections']:setattr(self.trial,k,copy.deepcopy(self.saved_policy.get(k,getattr(self.trial,k))))
        if any(getattr(b,'is_test_double',False) for b in [self.defense,self.env,self.judge] if b is not None):self.state.d['flags']['injected_backend_fixture']=True
