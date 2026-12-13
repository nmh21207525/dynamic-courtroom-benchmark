"""Registered original template trial, with current audited transport."""
import copy,json
from .world import World as NativeWorld
from .case042 import Engine as NativeEngine, scripted_policy, scripted_window_policy
from .score_native import operational_check,quality_payload
from ..registry import registration,verify_adapter

class World(NativeWorld):
    def __init__(self,root):
        self.registration=registration('CA-PILOT-042');verify_adapter(self.registration)
        super().__init__(root);self.declared_rounds=self.manifest['simulation_round_count']

class Engine(NativeEngine):
    def policy_action(self,profile):return scripted_policy(self,profile)
    def window_action(self,profile,target):return scripted_window_policy(self,profile,target)

def applicable(item,state):return True
def score_item(item,state,events,world,mock=False):
    return operational_check(item,state,events,world,mock=mock)
def evidence_payload(world,run,state,events,items,rubric):
    world._formal_context=(run,state,events,rubric)
    return quality_payload(world,run,state,events,items,rubric)
def quality_runner(*,world,run,provider,backend,payload,instructions,schema,output_dir,repair_context=None):
    from scoring.packing import pack_payload,expand_payload
    from scoring.formal import canonical,immutable
    saved_run,state,events,rubric=world._formal_context
    assert saved_run==run
    combined={'items':[],'severe_errors':[]}
    output_dir.mkdir(parents=True,exist_ok=True)
    for item in payload['criteria']:
        part=quality_payload(world,run,state,events,[item],rubric)
        if payload.get('failure_termination'):part['failure_termination']=payload['failure_termination']
        part['allowed_evidence_ids']=payload['allowed_evidence_ids']
        part['allowed_severe_error_event_ids']=payload['allowed_severe_error_event_ids']
        if repair_context:part['repair_context']=repair_context
        wire=pack_payload(part)
        assert expand_payload(wire)==part,'Lossless criterion source packing failed'
        response=backend.json_call(instructions,canonical(wire),schema,'legal_quality_score',role='SCORER',tag=run.name+'-'+item['id'])
        immutable(output_dir/(item['id']+'.json'),{'criterion_id':item['id'],'response':response})
        combined['items'].extend(response.get('items',[]));combined['severe_errors'].extend(response.get('severe_errors',[]))
    return combined
