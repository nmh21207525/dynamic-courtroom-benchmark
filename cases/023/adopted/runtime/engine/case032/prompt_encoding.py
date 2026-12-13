"""Lossless per-call value deduplication; no cross-role or cross-phase library."""
import copy,json
from collections import Counter
from scoring.packing import pack_payload,expand_payload
def canonical(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':'))
def encode_tables(payload):
    def encode(v):
        if isinstance(v,list):
            if len(v)>=3 and all(isinstance(x,dict) for x in v):
                columns=list(v[0])
                if columns and all(set(x)==set(columns) for x in v):return {'$table':[columns,[[encode(x[k]) for k in columns] for x in v]]}
            return [encode(x) for x in v]
        if isinstance(v,dict):return {k:encode(x) for k,x in v.items()}
        return v
    result=encode(payload);result['table_encoding']=dict(format='exact_row_tables_v1',instruction='An object containing only $table represents an ordered list of objects. Its value is [columns, rows]; zip each row to the listed columns, recursively. Row order and every complete field value are preserved. Decode value references, then text references, then these row tables. No observation, qualification, action or source text is summarized.');return result
def decode_tables(payload):
    if payload.get('table_encoding',{}).get('format')!='exact_row_tables_v1':return payload
    def decode(v):
        if isinstance(v,dict):
            if set(v)=={'$table'}:
                columns,rows=v['$table']
                if len(set(columns))!=len(columns) or any(len(r)!=len(columns) for r in rows):raise ValueError('Invalid model-input row table.')
                return [{k:decode(x) for k,x in zip(columns,row)} for row in rows]
            return {k:decode(x) for k,x in v.items()}
        if isinstance(v,list):return [decode(x) for x in v]
        return v
    return decode({k:v for k,v in payload.items() if k!='table_encoding'})
def expand_values(payload):
    if payload.get('value_encoding',{}).get('format')!='exact_values_v1':return copy.deepcopy(payload)
    library=payload['value_library']
    def expand(v,active=()):
        if isinstance(v,dict):
            if set(v)=={'$value_ref'}:
                key=v['$value_ref']
                if key in active or key not in library:raise ValueError('Invalid model-input value reference.')
                return expand(library[key],active+(key,))
            return {k:expand(x,active) for k,x in v.items()}
        if isinstance(v,list):return [expand(x,active) for x in v]
        return v
    return expand({k:v for k,v in payload.items() if k not in {'value_library','value_encoding'}})
def encode_context(context):
    text_packed=pack_payload(encode_tables(context));counts=Counter();values={}
    def visit(v):
        if isinstance(v,(dict,list,str)):
            key=canonical(v)
            if len(key)>=128:counts[key]+=1;values[key]=v
        if isinstance(v,dict):
            for x in v.values():visit(x)
        elif isinstance(v,list):
            for x in v:visit(x)
    # Do not replace the root with a reference to itself.
    for x in text_packed.values():visit(x)
    selected=sorted(k for k,n in counts.items() if n>=2 and len(k)*(n-1)>96*n)
    ids={k:f'V{i:04}' for i,k in enumerate(selected,1)};used=set()
    def encode(v,skip=None):
        if isinstance(v,(dict,list,str)):
            key=canonical(v)
            if key in ids and key!=skip:used.add(key);return {'$value_ref':ids[key]}
        if isinstance(v,dict):return {k:encode(x) for k,x in v.items()}
        if isinstance(v,list):return [encode(x) for x in v]
        return v
    packed={k:encode(v) for k,v in text_packed.items()};library={}
    while set(library)!={ids[k] for k in used}:
        for key in sorted(used):
            if ids[key] not in library:library[ids[key]]=encode(values[key],skip=key)
    packed['value_library']=library
    packed['value_encoding']=dict(format='exact_values_v1',instruction='Every object with only $value_ref resolves to the complete value in value_library, recursively. Expand these value references first, then the supplied text_library references. Complete words, source qualifications, object/list kinds, event order and role/phase boundaries survive unchanged. This library belongs only to this actual current input; it contains no other role or future material.')
    if len(canonical(packed))>=len(canonical(text_packed)):packed=text_packed
    if decode_context(packed)!=context:raise ValueError('Model-input lossless round-trip failed.')
    return packed
def decode_context(payload):return decode_tables(expand_payload(expand_values(payload)))
