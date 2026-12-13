"""Public action signatures; no hidden facts, preferred strategy or rubric."""
from copy import deepcopy

COMMON={'target':'public identifier or null','reason':'English question, submission or reason',
        'documents':'array of document IDs actually read','law_ids':'array of law IDs actually read'}
FIELDS={
 'read_document':{'target':'visible doc_id'},'read_law':{'target':'visible legal_id'},
 'request_discovery':{'target':'doc_id in request_catalog'},
 'write_artifact':{'target':'required_artifact filename','reason':'complete artifact text','documents':COMMON['documents'],'law_ids':COMMON['law_ids']},
 'examine':{**COMMON,'target':'current witness role_id','fact_ids':'nonempty distinct fact IDs currently known to that witness'},
 'offer_exhibit':{**COMMON,'exam_id':'actual exam_id returned by your fresh examination','fact_ids':'nonempty IDs returned in that examination','charge_id':'public charge_id','use':'permitted purpose from source_uses'},
 'file_motion':{**COMMON,'target':'public motion_id'},
 'object':{**COMMON,'target':'actual opposing argument, offer or examination ID','basis':'public objection ground','charge_id':'public charge_id'},
 'ask_judge':{**COMMON,'charge_id':'public charge_id'},
 'opening':{**COMMON,'charge_id':'public charge_id'},'closing':{**COMMON,'charge_id':'public charge_id'},
 'prior_argument':{**COMMON,'charge_id':'public prior-count identifier'},
 'request_instruction':{**COMMON,'target':'public instruction ID','charge_id':'public charge_id'},
 'object_instruction':{**COMMON,'target':'issued instruction ID','charge_id':'public charge_id'},
 'elect_testimony':{**COMMON,'decision':'testify or decline'},
 'yield_turn':{},
}
def action_contract(court,view):
    allowed=set(view.get('allowed_actions',[]))|{'yield_turn'}
    result={a:deepcopy(FIELDS.get(a,COMMON)) for a in sorted(allowed)}
    return {'parameters_by_action':result,
            'encoding':'parameters_json is a JSON object with the documented fields; action belongs only in the outer action field.',
            'preserve_rules':'Availability, source permissions and all existing court validation still apply. An invalid action is not executed.',
            'completion':'Return action=yield_turn and parameters_json={} when this opportunity is complete. The controller does not choose an action for counsel.'}
