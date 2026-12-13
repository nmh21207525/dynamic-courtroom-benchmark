"""Shared quality-proxy dispatch; semantic model grades remain separate."""
from engine.registry import for_world,handler
from engine.reference_runtime import reference_module
VERSION='shared-court-proxies-v1'

def rules_manifest(world=None):
    if world is None or for_world(world)['kind']=='reference_fixed_three':
        return reference_module('scoring.script_quality').rules_manifest()
    return dict(version=VERSION,method='registered_case_action_effect_proxy',
        limitation='Actual source/action/recipient effects are checked. Semantic legal correctness, difficulty and formal outcome remain separate evidence.')

def check_quality(item,state,events,world,run=None,mock=False):
    row=for_world(world)
    if row['kind']=='reference_fixed_three':
        return reference_module('scoring.script_quality').check_quality(item,state,events,world,run,mock=mock)
    return handler(row,'score_item')(item,state,events,world,mock=mock)
