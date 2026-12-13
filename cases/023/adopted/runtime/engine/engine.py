"""One common persisted state, engine dispatch and reference/weak interface."""
import json
from pathlib import Path
from .registry import for_world,handler,verify_adapter
from .reference_runtime import reference_module

class RunState:
    def __init__(self,path:Path):
        self.path=Path(path)
        if self.path.exists():self.d=json.loads(self.path.read_text(encoding='utf8'))
        else:self.d={'stage':'pretrial_workspace','round':1,'hours_used':0.0,'slots_used':{},'disclosed':[],'read':[],'searched':[],'law_results':{},'interview':[],'investigations':[],'experts':[],'motions':[],'objections':[],'questions':[],'answers':[],'exhibits':[],'rulings':[],'instructions':[],'traps':{},'defendant_testified':False,'defendant_elected':None,'rejected':0,'actions':0,'flags':{}}
    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True);p=self.path.with_suffix('.tmp')
        p.write_text(json.dumps(self.d,ensure_ascii=False,indent=1),encoding='utf8');p.replace(self.path)

class Engine:
    def __new__(cls,world,state,journal,**kwargs):
        row=for_world(world)
        if row['kind']=='reference_fixed_three':
            return reference_module('engine.engine').Engine(world,state,journal,**kwargs)
        verify_adapter(row)
        cls = handler(row,'engine')
        if row.get('fixed_session_policy') == 'strict-three-session-v2':
            from .fixed3_native import wrap
            cls = wrap(cls)
        return cls(world,state,journal,**kwargs)

def scripted_policy(engine,profile):
    if for_world(engine.world)['kind']=='reference_fixed_three':
        return reference_module('engine.engine').scripted_policy(engine,profile)
    return engine.policy_action(profile)

def scripted_window_policy(engine,profile,target):
    if for_world(engine.world)['kind']=='reference_fixed_three':
        return reference_module('engine.engine').scripted_window_policy(engine,profile,target)
    return engine.window_action(profile,target)

def __getattr__(name):
    if name.startswith('__'):raise AttributeError(name)
    return getattr(reference_module('engine.engine'),name)
