"""Reviewable proposal: reject invalid private record controls with feedback.

Not active until separately approved. Never expands evidence, replaces an
accepted reply, retries a complete action, or scores an environment fault.
"""
import hashlib
import inspect
import textwrap

POLICY = 'fresh8-environment-record-query-feedback-v1-20261210'


def proposed_function(records):
    source = inspect.getsource(records.BoundedRecordReview.review_record_call)
    source = textwrap.dedent(source)
    source = source.replace('    attempt=0\n', '    attempt=0\n    last_rejected_query=None\n')
    before = """            ids=reply['fact_ids'];require(ids and len(set(ids))==len(ids) and all(fid in unique for fid in ids),
                'Only exact currently authorized record IDs can be inspected.')
"""
    after = """            ids=reply['fact_ids']
            if not (ids and len(set(ids))==len(ids) and all(fid in unique for fid in ids)):
                rejected=digest({'action':'retrieve','fact_ids':ids,'record_sha256':record_sha})
                require(rejected!=last_rejected_query,'environment_record_query_repeated_invalid')
                last_rejected_query=rejected
                feedback={'error':'Only exact currently authorized record IDs can be inspected.',
                    'rejected_action':'retrieve','requested_fact_ids':copy.deepcopy(ids),
                    'authorized_record_sha256':record_sha,'authorized_record_count':len(unique),
                    'instruction':'The rejected request read no source and changed no evidence. Use only IDs already present in the current authorized catalog. If no original is authorized, respond using the existing permitted packet.'}
                bounded['record_query_feedback']=feedback
                self.append('environment_record_query_rejected',role,meta={**copy.deepcopy(feedback),
                    'callback_event_id':callback['event_id'],'recovery_policy':'fresh8-environment-record-query-feedback-v1-20261210'},audience=[role])
                attempt+=1
                continue
"""
    if source.count(before) != 1:
        raise RuntimeError('frozen_record_query_source_mismatch')
    source = source.replace(before, after)
    namespace = dict(vars(records))
    exec(compile(source, '<proposed-environment-query-feedback>', 'exec'), namespace)
    return namespace['review_record_call'], source
