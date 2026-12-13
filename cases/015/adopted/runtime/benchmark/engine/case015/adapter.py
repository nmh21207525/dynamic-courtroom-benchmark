"""Adapter preserves the native two-round engine and original check semantics."""
import copy, json
from pathlib import Path
from .world import World as NativeWorld
from .case015 import Engine as NativeEngine, scripted_policy, scripted_window_policy
from .checks import evaluate
from ..registry import registration, verify_adapter

class World(NativeWorld):
    def __init__(self, root):
        self.registration=registration('CA-PILOT-015');verify_adapter(self.registration)
        super().__init__(root)
        self.declared_rounds=2

class Engine(NativeEngine):
    def policy_action(self,profile):return scripted_policy(self,profile)
    def window_action(self,profile,target):return scripted_window_policy(self,profile,target)

def applicable(item,state):return True

def score_item(item,state,events,world,mock=False):
    result=evaluate(item,state,events,mock=mock,case_id=world.manifest['case_id'])
    result['evidence']=result.pop('event_ids',[])
    return result

def evidence_payload(world,run,state,events,items,rubric):
    criteria=copy.deepcopy(items)
    for item in criteria:
        item['local_proxy_anchors']=item['anchors']
        item['anchors']=item['semantic_quality_anchors']
    artifacts=[{'path':p.relative_to(run).as_posix(),'text':p.read_text()} for p in sorted((run/'artifacts').rglob('*')) if p.is_file()]
    record=[e for e in events if e['kind'] not in {'verdict','jury_vote','run_completed','run_summary'}]
    return {'case_id':world.manifest['case_id'],'charges':world.manifest['charges'],
      'criteria':criteria,'record':record,'artifacts':artifacts,
      'documents':{k:{'text':v['text'],'visibility':v['visibility'],'release':v['release']} for k,v in world.docs.items()},
      'legal_sources':world.corpus,'facts_for_postrun_verification':list(world.facts.values()),
      'note':'Use the original semantic_quality_anchors, as the native dual-model scorer does. Local proxy anchors are not model scores. Source-only postrun material must not be treated as material already known by counsel; verify actual reads, release stages and private role boundaries. No historical outcome is supplied. No extra penalties or changed weights.'}
